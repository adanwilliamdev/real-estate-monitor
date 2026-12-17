"""Endpoints de monitoramento, exportação CSV e notificações."""
import io

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from config.settings import settings
from src.data_storage.database import DatabaseManager
from src.orchestration.pipeline import run_pipeline


@pytest.fixture(scope="module", autouse=True)
def seeded(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("api3") / "t.db"
    original = settings.DATABASE_URL
    settings.DATABASE_URL = f"sqlite:///{db_path}"
    try:
        # duas coletas: a segunda gera novos/removidos/reduções
        run_pipeline(city="sao-paulo", source="demo", n_listings=80, notify=False)
        run_pipeline(city="sao-paulo", source="demo", n_listings=80, notify=False)
        yield
    finally:
        settings.DATABASE_URL = original


@pytest.fixture
def client():
    from src.api.main import app

    return TestClient(app)


class TestMonitorEndpoints:
    def test_recent_changes(self, client):
        r = client.get("/monitor/recent?days=7")
        assert r.status_code == 200
        body = r.json()
        assert set(body["counts"]) == {"new", "removed", "price_drops"}
        assert body["counts"]["removed"] > 0 and body["counts"]["new"] > 0
        assert body["price_drops"][0]["change_pct"] <= -3

    def test_recent_rejects_bad_window(self, client):
        assert client.get("/monitor/recent?days=0").status_code == 422
        assert client.get("/monitor/recent?days=9999").status_code == 422

    def test_velocity(self, client):
        body = client.get("/market/velocity").json()
        assert body["summary"]["active"] > 0 and body["summary"]["removed"] > 0
        assert isinstance(body["neighborhoods"], list)

    def test_velocity_for_unknown_city_is_empty_not_error(self, client):
        body = client.get("/market/velocity?city=Atlantida").json()
        assert body["summary"]["active"] == 0

    def test_price_history_found_and_missing(self, client):
        track = DatabaseManager().get_tracking()
        key = track.loc[track["price_changes"] > 0, "key"].iloc[0]
        r = client.get("/listings/price-history", params={"key": key})
        assert r.status_code == 200 and len(r.json()) >= 2
        assert client.get("/listings/price-history", params={"key": "nao|existe"}).status_code == 404


class TestExportCsv:
    def test_csv_is_excel_friendly_and_excludes_review_by_default(self, client):
        r = client.get("/opportunities/export.csv?top_n=50")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/csv")
        assert "attachment" in r.headers["content-disposition"]
        assert r.content.startswith(b"\xef\xbb\xbf")  # BOM p/ acentos no Excel
        df = pd.read_csv(io.BytesIO(r.content), sep=";", decimal=",", encoding="utf-8-sig")
        assert {"score", "discount_pct", "price"} <= set(df.columns)
        assert not df["needs_review"].any()

    def test_csv_neutralizes_formula_injection(self):
        from src.data_processing.serialization import df_to_safe_csv

        raw = pd.DataFrame({"address": ["=HYPERLINK(\"http://evil\")", "+1", "@x", "Rua normal"]})
        out = df_to_safe_csv(raw).decode("utf-8-sig")
        assert "'=HYPERLINK" in out and "'+1" in out and "'@x" in out and "'Rua normal" not in out


class TestPipelineEndpointSafety:
    def test_file_source_is_not_exposed_over_http(self, client):
        """Aceitaria um caminho de arquivo do servidor vindo do cliente."""
        r = client.post("/pipeline/run", json={"city": "sao-paulo", "source": "file"})
        assert r.status_code == 422

    def test_run_reports_source_and_tracking(self, client):
        r = client.post("/pipeline/run", json={"city": "sao-paulo", "source": "demo", "n_listings": 40})
        assert r.status_code == 200
        body = r.json()
        assert body["source_used"] == "demo" and "new" in body["tracking"]


class TestNotificationsTest:
    def test_returns_400_without_channels(self, client, monkeypatch):
        for attr in ("NOTIFY_WEBHOOK_URL", "TELEGRAM_BOT_TOKEN", "SMTP_HOST"):
            monkeypatch.setattr(settings, attr, "")
        assert client.post("/notifications/test").status_code == 400

    def test_requires_api_key_when_configured(self, client, monkeypatch):
        monkeypatch.setattr(settings, "PIPELINE_API_KEY", "segredo")
        assert client.post("/notifications/test").status_code == 401
