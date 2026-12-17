"""Histórico por anúncio: dias no mercado, série de preço, saídas e reaparecimentos."""
from datetime import timedelta

import pandas as pd
import pytest

from src.data_processing.tracking import (
    add_days_on_market,
    market_velocity,
    neighborhood_velocity,
    recent_changes,
)
from src.data_storage.database import DatabaseManager
from src.utils.time import utcnow

T0 = pd.Timestamp("2026-01-01 12:00:00").to_pydatetime()


def _batch(ids, price=500_000.0, city="São Paulo", hood="Pinheiros", prices=None):
    prices = prices or {}
    return pd.DataFrame(
        [
            {
                "source": "t", "source_id": i, "price": prices.get(i, price), "area": 70.0,
                "rooms": 2, "address": f"Rua {i}", "city": city, "neighborhood": hood,
                "url": f"https://x/{i}",
            }
            for i in ids
        ]
    )


@pytest.fixture
def db(tmp_path):
    return DatabaseManager(db_url=f"sqlite:///{tmp_path / 'track.db'}")


class TestRecordObservations:
    def test_first_batch_creates_tracks_and_one_price_point(self, db):
        counts = db.record_observations(_batch(["a", "b"]), observed_at=T0)
        assert counts["new"] == 2 and counts["removed"] == 0
        t = db.get_tracking()
        assert set(t["status"]) == {"active"} and (t["initial_price"] == 500_000).all()
        assert len(db.get_price_history("t|a")) == 1

    def test_price_change_is_recorded_once_and_unchanged_price_is_not(self, db):
        db.record_observations(_batch(["a"]), observed_at=T0)
        db.record_observations(_batch(["a"]), observed_at=T0 + timedelta(days=1))
        assert len(db.get_price_history("t|a")) == 1  # sem mudança, sem ponto novo
        c = db.record_observations(_batch(["a"], prices={"a": 450_000.0}), observed_at=T0 + timedelta(days=2))
        assert c["price_changes"] == 1
        row = db.get_tracking().iloc[0]
        assert row["previous_price"] == 500_000 and row["last_price"] == 450_000
        assert row["min_price"] == 450_000 and row["price_changes"] == 1
        assert list(db.get_price_history("t|a")["price"]) == [500_000, 450_000]

    def test_missing_listing_is_marked_removed_with_timestamp(self, db):
        db.record_observations(_batch(["a", "b"]), observed_at=T0)
        c = db.record_observations(_batch(["a"]), observed_at=T0 + timedelta(days=3))
        assert c["removed"] == 1
        t = db.get_tracking().set_index("key")
        assert t.loc["t|b", "status"] == "removed"
        assert pd.Timestamp(t.loc["t|b", "removed_at"]) == pd.Timestamp(T0 + timedelta(days=3))
        assert t.loc["t|a", "status"] == "active"

    def test_removal_is_scoped_to_collected_cities(self, db):
        db.record_observations(_batch(["a"], city="São Paulo"), observed_at=T0)
        db.record_observations(_batch(["z"], city="Curitiba"), observed_at=T0)
        # coletar só Curitiba não pode "remover" o anúncio de São Paulo
        c = db.record_observations(_batch(["z"], city="Curitiba"), observed_at=T0 + timedelta(days=1))
        assert c["removed"] == 0
        assert db.get_tracking(city="São Paulo")["status"].iloc[0] == "active"

    def test_relisting_reactivates_and_counts(self, db):
        db.record_observations(_batch(["a", "b"]), observed_at=T0)
        db.record_observations(_batch(["a"]), observed_at=T0 + timedelta(days=1))
        c = db.record_observations(_batch(["a", "b"]), observed_at=T0 + timedelta(days=2))
        assert c["reactivated"] == 1
        row = db.get_tracking().set_index("key").loc["t|b"]
        assert row["status"] == "active" and row["relistings"] == 1 and pd.isna(row["removed_at"])

    def test_empty_or_keyless_input_is_a_noop(self, db):
        assert db.record_observations(pd.DataFrame())["new"] == 0
        assert db.record_observations(None)["new"] == 0


class TestVelocity:
    def _seed(self, db):
        db.record_observations(_batch(["a", "b", "c", "d"]), observed_at=T0)
        # dia 10: d sai, a baixa 10%
        db.record_observations(
            _batch(["a", "b", "c"], prices={"a": 450_000.0}), observed_at=T0 + timedelta(days=10)
        )
        return db.get_tracking()

    def test_days_on_market_active_vs_removed(self, db):
        t = add_days_on_market(self._seed(db), now=pd.Timestamp(T0 + timedelta(days=30)))
        t = t.set_index("key")
        assert t.loc["t|b", "days_on_market"] == pytest.approx(30)  # ativo: até agora
        assert t.loc["t|d", "days_on_market"] == pytest.approx(10)  # removido: até a saída

    def test_market_velocity_summary(self, db):
        v = market_velocity(self._seed(db), stale_days=20, now=pd.Timestamp(T0 + timedelta(days=30)))
        assert v["active"] == 3 and v["removed"] == 1
        assert v["median_dom_active"] == pytest.approx(30)
        assert v["median_days_to_removal"] == pytest.approx(10)
        assert v["stale_count"] == 3 and v["stale_share_pct"] == 100.0
        assert v["price_cut_share_pct"] == pytest.approx(33.3, abs=0.1)
        assert v["avg_cut_pct"] == pytest.approx(10.0)

    def test_velocity_on_empty_is_safe(self):
        assert market_velocity(pd.DataFrame())["active"] == 0
        assert recent_changes(pd.DataFrame())["new"].empty

    def test_neighborhood_velocity_needs_min_listings(self, db):
        t = self._seed(db)
        assert neighborhood_velocity(t, min_listings=5).empty
        assert len(neighborhood_velocity(t, min_listings=3)) == 1


class TestRecentChanges:
    def test_first_batch_is_not_news_but_later_arrivals_are(self, db):
        db.record_observations(_batch(["a", "b"]), observed_at=T0)
        assert recent_changes(db.get_tracking(), days=30, now=pd.Timestamp(T0))["new"].empty
        db.record_observations(_batch(["a", "b", "c"]), observed_at=T0 + timedelta(days=1))
        ch = recent_changes(db.get_tracking(), days=7, now=pd.Timestamp(T0 + timedelta(days=2)))
        assert list(ch["new"]["address"]) == ["Rua c"]

    def test_drops_respect_threshold_and_window(self, db):
        db.record_observations(_batch(["a", "b"]), observed_at=T0)
        db.record_observations(
            _batch(["a", "b"], prices={"a": 400_000.0, "b": 495_000.0}),  # -20% e -1%
            observed_at=T0 + timedelta(days=1),
        )
        t = db.get_tracking()
        now = pd.Timestamp(T0 + timedelta(days=2))
        drops = recent_changes(t, days=7, now=now)["price_drops"]
        assert list(drops["address"]) == ["Rua a"]  # -1% é ruído
        assert drops["change_pct"].iloc[0] == pytest.approx(-20.0)
        # fora da janela -> some
        assert recent_changes(t, days=7, now=pd.Timestamp(T0 + timedelta(days=60)))["price_drops"].empty

    def test_removed_listing_appears_in_window(self, db):
        db.record_observations(_batch(["a", "b"]), observed_at=T0)
        db.record_observations(_batch(["a"]), observed_at=T0 + timedelta(days=1))
        ch = recent_changes(db.get_tracking(), days=7, now=pd.Timestamp(T0 + timedelta(days=2)))
        assert list(ch["removed"]["address"]) == ["Rua b"]


def test_utcnow_is_naive_and_current():
    now = utcnow()
    assert now.tzinfo is None
    assert abs((utcnow() - now).total_seconds()) < 5
