"""Notificações: filtros, canais, resiliência a falhas e não-vazamento de segredos."""
import smtplib

import pytest
import requests

from src.alerts.notifier import MAX_LINES, Notifier

ALERTS = [
    {"severity": "info", "category": "new_listings", "message": "5 novos"},
    {"severity": "warning", "category": "price_drop", "message": "queda forte"},
    {"severity": "critical", "category": "anomaly_spike", "message": "pico"},
    {"severity": "info", "category": "opportunity", "message": "pessoal", "user_id": 7},
]


class _Resp:
    def raise_for_status(self):
        pass


class TestSelection:
    def test_personal_alerts_are_never_sent(self):
        picked = Notifier(webhook_url="http://x").select(ALERTS)
        assert all(not a.get("user_id") for a in picked)

    def test_min_severity_and_order(self):
        picked = Notifier(webhook_url="http://x", min_severity="warning").select(ALERTS)
        assert [a["severity"] for a in picked] == ["critical", "warning"]

    def test_category_filter(self):
        picked = Notifier(webhook_url="http://x", categories=["new_listings"]).select(ALERTS)
        assert [a["category"] for a in picked] == ["new_listings"]

    def test_digest_is_capped(self):
        many = [{"severity": "info", "message": f"m{i}"} for i in range(MAX_LINES + 5)]
        text = Notifier.format_digest(many)
        assert "e mais 5" in text and text.count("\n") == MAX_LINES + 1


class TestChannels:
    def test_disabled_by_default_and_partial_config_is_off(self):
        assert not Notifier().enabled
        assert Notifier(telegram_token="t").channels == []  # falta chat_id
        assert Notifier(smtp_host="h", smtp_from="a@b.c").channels == []  # falta destinatário

    def test_webhook_payload_works_for_slack_and_discord(self, monkeypatch):
        sent = {}
        monkeypatch.setattr(requests, "post", lambda url, json=None, timeout=None: sent.update(url=url, body=json) or _Resp())
        res = Notifier(webhook_url="http://hook").send(ALERTS)
        assert res == {"webhook": True}
        assert sent["body"]["text"] == sent["body"]["content"] and "pico" in sent["body"]["text"]

    def test_telegram_request(self, monkeypatch):
        sent = {}
        monkeypatch.setattr(requests, "post", lambda url, json=None, timeout=None: sent.update(url=url, body=json) or _Resp())
        Notifier(telegram_token="TOK", telegram_chat_id="42").send(ALERTS)
        assert sent["url"] == "https://api.telegram.org/botTOK/sendMessage"
        assert sent["body"]["chat_id"] == "42"

    def test_email_uses_starttls_and_login(self, monkeypatch):
        calls = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=None):
                calls.append(("connect", host, port))
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def starttls(self): calls.append(("starttls",))
            def login(self, u, p): calls.append(("login", u))
            def send_message(self, msg): calls.append(("send", msg["To"], msg["Subject"]))

        monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
        n = Notifier(smtp_host="smtp.x", smtp_port=587, smtp_user="u", smtp_password="p",
                     smtp_from="from@x", email_to=["a@x", " b@x "])
        assert n.send(ALERTS, title="Título") == {"email": True}
        assert [c[0] for c in calls] == ["connect", "starttls", "login", "send"]
        assert calls[-1][1] == "a@x, b@x"

    def test_nothing_to_send_makes_no_request(self, monkeypatch):
        monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("não deveria enviar"))
        assert Notifier(webhook_url="http://x", min_severity="critical").send(
            [{"severity": "info", "message": "x"}]
        ) == {}


class TestResilience:
    def test_failure_never_raises_and_other_channels_still_run(self, monkeypatch):
        def fake_post(url, json=None, timeout=None):
            if "hook" in url:
                raise requests.ConnectionError("boom")
            return _Resp()

        monkeypatch.setattr(requests, "post", fake_post)
        res = Notifier(webhook_url="http://hook", telegram_token="T", telegram_chat_id="1").send(ALERTS)
        assert res == {"webhook": False, "telegram": True}

    def test_secrets_are_masked_in_logs(self, monkeypatch):
        from loguru import logger

        messages = []
        sink = logger.add(lambda m: messages.append(str(m)), level="WARNING")

        def fake_post(url, json=None, timeout=None):
            raise requests.ConnectionError(f"falha em {url}")

        monkeypatch.setattr(requests, "post", fake_post)
        try:
            Notifier(telegram_token="SEGREDO123", telegram_chat_id="1").send(ALERTS)
        finally:
            logger.remove(sink)
        joined = "".join(messages)
        assert "Falha ao notificar via telegram" in joined and "SEGREDO123" not in joined
