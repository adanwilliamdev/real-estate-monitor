"""
src/data_processing/tracking.py

Métricas de **velocidade de mercado** calculadas sobre o histórico por anúncio
(`listing_tracking`, ver `DatabaseManager.record_observations`):

- **Dias no mercado (DOM)** de cada anúncio: do primeiro avistamento até a saída
  (ou até agora, se ainda ativo).
- **Tempo até sair do ar** (mediana dos removidos): proxy de "quanto leva para vender".
- **Taxa de redução**: % dos anúncios ativos que já baixaram o preço e o corte médio.
- **Anúncios encalhados**: ativos há mais de `stale_days` dias.
- **Mudanças recentes**: novos, retirados e reduções de preço numa janela de dias.

Limitação importante: o DOM conta a partir do **início do monitoramento**, não da
data real de publicação do anúncio (a maioria dos portais não a expõe). Quanto
mais tempo o monitor roda, mais confiável a métrica fica.
"""
from __future__ import annotations

from typing import Dict, Optional

import numpy as np
import pandas as pd

from src.utils.time import utcnow

SECONDS_PER_DAY = 86_400.0


def _empty_velocity() -> Dict:
    return {
        "active": 0,
        "removed": 0,
        "median_dom_active": None,
        "p75_dom_active": None,
        "median_days_to_removal": None,
        "stale_count": 0,
        "stale_share_pct": None,
        "price_cut_share_pct": None,
        "avg_cut_pct": None,
        "relisted": 0,
    }


def add_days_on_market(track: pd.DataFrame, now: Optional[pd.Timestamp] = None) -> pd.DataFrame:
    """Acrescenta `days_on_market` (float, em dias) e `cut_pct` (queda acumulada
    sobre o preço inicial; positivo = baixou)."""
    if track is None or track.empty:
        return pd.DataFrame() if track is None else track.assign(days_on_market=[], cut_pct=[])

    t = track.copy()
    now_ts = pd.Timestamp(now or utcnow())
    first = pd.to_datetime(t["first_seen"])
    removed = pd.to_datetime(t["removed_at"]) if "removed_at" in t else pd.Series(pd.NaT, index=t.index)
    end = removed.where(t["status"].eq("removed") & removed.notna(), now_ts)
    t["days_on_market"] = ((end - first).dt.total_seconds() / SECONDS_PER_DAY).clip(lower=0)

    initial = pd.to_numeric(t["initial_price"], errors="coerce")
    last = pd.to_numeric(t["last_price"], errors="coerce")
    t["cut_pct"] = ((initial - last) / initial * 100).where(initial > 0)
    return t


def market_velocity(
    track: pd.DataFrame,
    city: Optional[str] = None,
    stale_days: float = 90.0,
    now: Optional[pd.Timestamp] = None,
) -> Dict:
    """Resumo de velocidade do mercado (opcionalmente de uma cidade)."""
    out = _empty_velocity()
    if track is None or track.empty:
        return out
    t = add_days_on_market(track, now)
    if city:
        t = t[t["city"].fillna("").str.contains(city, case=False, regex=False)]
    if t.empty:
        return out

    active = t[t["status"] == "active"]
    removed = t[t["status"] == "removed"]
    out["active"], out["removed"] = int(len(active)), int(len(removed))
    out["relisted"] = int((t["relistings"].fillna(0) > 0).sum()) if "relistings" in t else 0

    if not active.empty:
        out["median_dom_active"] = round(float(active["days_on_market"].median()), 1)
        out["p75_dom_active"] = round(float(active["days_on_market"].quantile(0.75)), 1)
        stale = active[active["days_on_market"] > stale_days]
        out["stale_count"] = int(len(stale))
        out["stale_share_pct"] = round(100 * len(stale) / len(active), 1)
        cut = active[active["cut_pct"] > 0]
        out["price_cut_share_pct"] = round(100 * len(cut) / len(active), 1)
        if not cut.empty:
            out["avg_cut_pct"] = round(float(cut["cut_pct"].mean()), 1)
    if not removed.empty:
        out["median_days_to_removal"] = round(float(removed["days_on_market"].median()), 1)
    return out


def neighborhood_velocity(
    track: pd.DataFrame, min_listings: int = 3, now: Optional[pd.Timestamp] = None
) -> pd.DataFrame:
    """Velocidade por (cidade, bairro): DOM mediano dos ativos, saídas, % com redução."""
    cols = ["city", "neighborhood", "active", "removed", "median_dom_active", "price_cut_share_pct"]
    if track is None or track.empty:
        return pd.DataFrame(columns=cols)
    t = add_days_on_market(track, now)
    t["neighborhood"] = t["neighborhood"].fillna("N/D")
    rows = []
    for (city, hood), g in t.groupby(["city", "neighborhood"], dropna=False):
        active = g[g["status"] == "active"]
        if len(g) < min_listings:
            continue
        rows.append(
            {
                "city": city,
                "neighborhood": hood,
                "active": int(len(active)),
                "removed": int((g["status"] == "removed").sum()),
                "median_dom_active": round(float(active["days_on_market"].median()), 1)
                if len(active)
                else np.nan,
                "price_cut_share_pct": round(100 * float((active["cut_pct"] > 0).mean()), 1)
                if len(active)
                else np.nan,
            }
        )
    if not rows:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame(rows, columns=cols).sort_values("median_dom_active", ascending=False).reset_index(drop=True)


def recent_changes(
    track: pd.DataFrame,
    days: float = 7.0,
    min_drop_pct: float = 3.0,
    now: Optional[pd.Timestamp] = None,
) -> Dict[str, pd.DataFrame]:
    """O que mudou nos últimos `days` dias: novos, retirados e reduções de preço."""
    empty = pd.DataFrame()
    if track is None or track.empty:
        return {"new": empty, "removed": empty, "price_drops": empty}

    now_ts = pd.Timestamp(now or utcnow())
    since = now_ts - pd.Timedelta(days=days)
    t = track.copy()
    for col in ("first_seen", "removed_at", "last_price_change_at"):
        t[col] = pd.to_datetime(t[col]) if col in t else pd.NaT

    # "Novo" = apareceu depois da PRIMEIRA coleta da sua cidade (a primeira coleta
    # inteira não é novidade) e dentro da janela; reaparecimentos não contam.
    baseline = t.groupby(t["city"].fillna("")) ["first_seen"].transform("min")
    new = t[(t["first_seen"] > baseline) & (t["first_seen"] >= since) & (t["relistings"].fillna(0) == 0)]
    removed = t[(t["status"] == "removed") & (t["removed_at"] >= since)]

    drops = t[(t["last_price_change_at"] >= since) & t["previous_price"].notna()].copy()
    if not drops.empty:
        drops["change_pct"] = (drops["last_price"] - drops["previous_price"]) / drops["previous_price"] * 100
        drops = drops[drops["change_pct"] <= -min_drop_pct].sort_values("change_pct")

    keep = ["city", "neighborhood", "address", "url", "area", "rooms",
            "initial_price", "previous_price", "last_price", "first_seen", "removed_at",
            "last_price_change_at", "change_pct"]

    def _shape(frame: pd.DataFrame) -> pd.DataFrame:
        if frame is None or frame.empty:
            return pd.DataFrame(columns=keep)
        return frame.reindex(columns=keep).reset_index(drop=True)

    return {"new": _shape(new), "removed": _shape(removed), "price_drops": _shape(drops)}
