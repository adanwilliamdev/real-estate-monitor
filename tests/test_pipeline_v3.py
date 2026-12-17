"""Pipeline v3: fonte 'file', fallback do 'live', histórico por anúncio e notificações."""
import pandas as pd
import pytest

from src.data_storage.database import DatabaseManager
from src.orchestration.pipeline import SYNTHETIC_SOURCE, run_pipeline


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    import src.data_processing.ml_models as ml_module
    import src.orchestration.pipeline as pipeline_module

    db_url = f"sqlite:///{tmp_path / 'v3.db'}"
    monkeypatch.setattr(pipeline_module, "DatabaseManager", lambda: DatabaseManager(db_url=db_url))
    monkeypatch.setattr(ml_module, "MODEL_PATH", tmp_path / "model.joblib")
    return DatabaseManager(db_url=db_url)


def _csv(tmp_path, name, rows):
    header = "id,preco,area,quartos,banheiros,bairro,cidade,endereco\n"
    body = "".join(
        f"{i},{p},{a},{q},1,{b},São Paulo,Rua {i}\n" for i, p, a, q, b in rows
    )
    path = tmp_path / name
    path.write_text(header + body, encoding="utf-8")
    return str(path)


def _market(n=40, drop_ids=(), price_override=None):
    price_override = price_override or {}
    hoods = ["Pinheiros", "Moema", "Tatuapé", "Mooca"]
    rows = []
    for i in range(n):
        if i in drop_ids:
            continue
        area = 50 + (i * 7) % 60
        base = {"Pinheiros": 14000, "Moema": 13000, "Tatuapé": 9000, "Mooca": 8000}[hoods[i % 4]]
        rows.append((i, price_override.get(i, area * base), area, 1 + area // 40, hoods[i % 4]))
    return rows


class TestFileSource:
    def test_file_source_requires_a_path(self, isolated):
        with pytest.raises(ValueError, match="file_path"):
            run_pipeline(city="sao-paulo", source="file")

    def test_two_imports_produce_events_and_tracking(self, isolated, tmp_path):
        v1 = _csv(tmp_path, "v1.csv", _market())
        v2 = _csv(tmp_path, "v2.csv", _market(drop_ids={0, 1, 2}, price_override={5: 1_000_000 // 2}))

        first = run_pipeline(source="file", file_path=v1, notify=False)
        assert first["source_used"] == "file" and first["listing_events"]["is_first_snapshot"]
        assert first["tracking"]["new"] == first["saved_count"]

        second = run_pipeline(source="file", file_path=v2, notify=False)
        assert second["listing_events"]["removed"] == 3
        assert second["tracking"]["removed"] == 3
        track = isolated.get_tracking()
        assert (track["status"] == "removed").sum() == 3
        assert second["velocity"]["removed"] == 3

    def test_tracking_uses_raw_price_not_the_clipped_one(self, isolated, tmp_path):
        """O limpador faz clipping por quantil do lote; o histórico deve guardar o
        preço coletado, senão surgem 'mudanças' fantasmas entre coletas."""
        rows = _market(n=60)
        run_pipeline(source="file", file_path=_csv(tmp_path, "a.csv", rows), notify=False)
        second = run_pipeline(source="file", file_path=_csv(tmp_path, "b.csv", rows[:-3]), notify=False)
        assert second["tracking"]["price_changes"] == 0


class TestLiveFallback:
    def _fail_live(self, monkeypatch):
        import src.orchestration.pipeline as pipeline_module

        monkeypatch.setattr(
            pipeline_module.RealEstateScraper, "scrape_zapimoveis", lambda self, city: pd.DataFrame()
        )

    def test_fallback_is_reported_and_flagged_in_the_report(self, isolated, monkeypatch):
        self._fail_live(monkeypatch)
        res = run_pipeline(city="sao-paulo", source="live", n_listings=60, notify=False)
        assert res["source_used"] == "demo-fallback"
        assert "DADOS SINTÉTICOS" in res["report"]

    def test_fallback_never_overwrites_real_data(self, isolated, tmp_path, monkeypatch):
        run_pipeline(source="file", file_path=_csv(tmp_path, "real.csv", _market()), notify=False)
        before = isolated.get_listings()
        assert (before["source"] == "file").all()

        self._fail_live(monkeypatch)
        res = run_pipeline(city="sao-paulo", source="live", n_listings=60, notify=False)

        assert res["skipped"] is True and res["saved_count"] == 0
        after = isolated.get_listings()
        assert len(after) == len(before) and (after["source"] == "file").all()

    def test_fallback_over_synthetic_data_still_runs(self, isolated, monkeypatch):
        run_pipeline(city="sao-paulo", source="demo", n_listings=50, notify=False)
        self._fail_live(monkeypatch)
        res = run_pipeline(city="sao-paulo", source="live", n_listings=50, notify=False)
        assert not res.get("skipped") and res["saved_count"] > 0
        assert set(isolated.get_listings()["source"]) == {SYNTHETIC_SOURCE}


class TestNotificationsInPipeline:
    def test_alerts_are_sent_once_as_a_digest(self, isolated, monkeypatch):
        import src.orchestration.pipeline as pipeline_module

        sent = []

        class Spy:
            def send(self, alerts, title=""):
                sent.append((list(alerts), title))
                return {"webhook": True}

        monkeypatch.setattr(pipeline_module.Notifier, "from_settings", classmethod(lambda cls: Spy()))
        run_pipeline(city="sao-paulo", source="demo", n_listings=80)
        res = run_pipeline(city="sao-paulo", source="demo", n_listings=80)
        assert len(sent) == 2  # uma chamada por execução (digest), não por alerta
        assert res["notifications"] == {"webhook": True} and "São Paulo" in sent[-1][1]

    def test_notify_false_skips_sending(self, isolated, monkeypatch):
        import src.orchestration.pipeline as pipeline_module

        monkeypatch.setattr(
            pipeline_module.Notifier, "from_settings",
            classmethod(lambda cls: pytest.fail("não deveria notificar")),
        )
        res = run_pipeline(city="sao-paulo", source="demo", n_listings=60, notify=False)
        assert res["notifications"] == {}
