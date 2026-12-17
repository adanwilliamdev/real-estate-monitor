"""
src/alerts/notifier.py

Entrega os alertas do pipeline por **webhook** (Slack/Discord/n8n/Zapier),
**Telegram** e **e-mail (SMTP)**. Um resumo (digest) por execução, não uma
mensagem por alerta, para não inundar o canal.

Princípios:
- Nunca derruba o pipeline: toda falha de envio é logada e devolvida em
  `send()` como `False` para aquele canal.
- Não vaza segredos: tokens/senhas são mascarados nas mensagens de erro.
- Só alertas **globais** (sem `user_id`) são enviados aqui; alertas pessoais de
  buscas salvas continuam restritos ao usuário (painel/API).
"""
from __future__ import annotations

import smtplib
from email.message import EmailMessage
from typing import Dict, Iterable, List, Optional

import requests

from config.settings import settings
from src.logging_setup import logger

SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
SEVERITY_ICON = {"info": "ℹ️", "warning": "⚠️", "critical": "🚨"}
MAX_LINES = 15


class Notifier:
    def __init__(
        self,
        webhook_url: str = "",
        telegram_token: str = "",
        telegram_chat_id: str = "",
        smtp_host: str = "",
        smtp_port: int = 587,
        smtp_user: str = "",
        smtp_password: str = "",
        smtp_from: str = "",
        email_to: Iterable[str] = (),
        min_severity: str = "info",
        categories: Iterable[str] = (),
        timeout: int = 10,
    ):
        self.webhook_url = webhook_url
        self.telegram_token = telegram_token
        self.telegram_chat_id = telegram_chat_id
        self.smtp_host, self.smtp_port = smtp_host, smtp_port
        self.smtp_user, self.smtp_password = smtp_user, smtp_password
        self.smtp_from = smtp_from or smtp_user
        self.email_to = [e.strip() for e in email_to if e and e.strip()]
        self.min_severity = min_severity if min_severity in SEVERITY_RANK else "info"
        self.categories = {c.strip() for c in categories if c and c.strip()}
        self.timeout = timeout

    @classmethod
    def from_settings(cls) -> "Notifier":
        return cls(
            webhook_url=settings.NOTIFY_WEBHOOK_URL,
            telegram_token=settings.TELEGRAM_BOT_TOKEN,
            telegram_chat_id=settings.TELEGRAM_CHAT_ID,
            smtp_host=settings.SMTP_HOST,
            smtp_port=settings.SMTP_PORT,
            smtp_user=settings.SMTP_USER,
            smtp_password=settings.SMTP_PASSWORD,
            smtp_from=settings.SMTP_FROM,
            email_to=settings.NOTIFY_EMAIL_TO.split(","),
            min_severity=settings.NOTIFY_MIN_SEVERITY,
            categories=settings.NOTIFY_CATEGORIES.split(","),
        )

    # ------------------------------------------------------------------
    @property
    def channels(self) -> List[str]:
        out = []
        if self.webhook_url:
            out.append("webhook")
        if self.telegram_token and self.telegram_chat_id:
            out.append("telegram")
        if self.smtp_host and self.email_to and self.smtp_from:
            out.append("email")
        return out

    @property
    def enabled(self) -> bool:
        return bool(self.channels)

    def select(self, alerts: Iterable[Dict]) -> List[Dict]:
        """Alertas globais que passam pelos filtros de severidade e categoria."""
        floor = SEVERITY_RANK[self.min_severity]
        picked = []
        for a in alerts or []:
            if a.get("user_id"):
                continue
            if SEVERITY_RANK.get(a.get("severity", "info"), 0) < floor:
                continue
            if self.categories and a.get("category") not in self.categories:
                continue
            picked.append(a)
        picked.sort(key=lambda a: -SEVERITY_RANK.get(a.get("severity", "info"), 0))
        return picked

    @staticmethod
    def format_digest(alerts: List[Dict], title: str = "Real Estate Monitor") -> str:
        lines = [f"🏠 {title} — {len(alerts)} alerta(s)"]
        for a in alerts[:MAX_LINES]:
            icon = SEVERITY_ICON.get(a.get("severity", "info"), "•")
            lines.append(f"{icon} {a.get('message', '')}")
        if len(alerts) > MAX_LINES:
            lines.append(f"… e mais {len(alerts) - MAX_LINES}.")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    def send(self, alerts: Iterable[Dict], title: str = "Real Estate Monitor") -> Dict[str, bool]:
        """Envia o digest por todos os canais configurados. Nunca levanta exceção."""
        if not self.enabled:
            return {}
        picked = self.select(alerts)
        if not picked:
            return {}
        return self.send_text(self.format_digest(picked, title), payload={"alerts": picked}, subject=title)

    def send_text(self, text: str, payload: Optional[Dict] = None, subject: str = "Real Estate Monitor") -> Dict[str, bool]:
        results: Dict[str, bool] = {}
        for channel in self.channels:
            try:
                if channel == "webhook":
                    self._send_webhook(text, payload or {})
                elif channel == "telegram":
                    self._send_telegram(text)
                elif channel == "email":
                    self._send_email(subject, text)
                results[channel] = True
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"Falha ao notificar via {channel}: {self._mask(str(exc))}")
                results[channel] = False
        return results

    def _mask(self, message: str) -> str:
        for secret in (self.telegram_token, self.smtp_password, self.webhook_url):
            if secret:
                message = message.replace(secret, "***")
        return message

    def _send_webhook(self, text: str, payload: Dict) -> None:
        # `text` (Slack) e `content` (Discord) juntos: o mesmo corpo serve para os dois.
        r = requests.post(
            self.webhook_url, json={"text": text, "content": text, **payload}, timeout=self.timeout
        )
        r.raise_for_status()

    def _send_telegram(self, text: str) -> None:
        r = requests.post(
            f"https://api.telegram.org/bot{self.telegram_token}/sendMessage",
            json={"chat_id": self.telegram_chat_id, "text": text[:4000], "disable_web_page_preview": True},
            timeout=self.timeout,
        )
        r.raise_for_status()

    def _send_email(self, subject: str, text: str) -> None:
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, self.smtp_from, ", ".join(self.email_to)
        msg.set_content(text)
        with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=self.timeout) as smtp:
            smtp.starttls()
            if self.smtp_user:
                smtp.login(self.smtp_user, self.smtp_password)
            smtp.send_message(msg)
