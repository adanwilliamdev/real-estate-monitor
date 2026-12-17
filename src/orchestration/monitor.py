"""
src/orchestration/monitor.py

Monitoramento contínuo: roda o pipeline para uma lista de cidades a cada
`interval_minutes`, isolando falhas (uma cidade com erro não impede as demais
nem derruba o laço) e sem acumular execuções sobrepostas.

    python main.py monitor --cities sao-paulo,curitiba --interval 60
"""
from __future__ import annotations

import time
from typing import Callable, Dict, Iterable, List, Optional

from src.logging_setup import logger
from src.orchestration.pipeline import run_pipeline


def run_cycle(
    cities: Iterable[str],
    source: str = "demo",
    n_listings: int = 300,
    file_path: Optional[str] = None,
    runner: Callable[..., Dict] = run_pipeline,
) -> List[Dict]:
    """Uma rodada: uma execução do pipeline por cidade. Retorna um resumo por cidade."""
    summaries: List[Dict] = []
    for city in cities:
        try:
            result = runner(city=city, source=source, n_listings=n_listings, file_path=file_path)
            ev = result.get("listing_events", {}) or {}
            summaries.append(
                {
                    "city": city,
                    "ok": True,
                    "saved": result.get("saved_count", 0),
                    "new": ev.get("new", 0),
                    "removed": ev.get("removed", 0),
                    "price_drops": ev.get("price_drops", 0),
                    "alerts": len(result.get("alerts", [])),
                    "source_used": result.get("source_used"),
                    "notified": result.get("notifications", {}),
                }
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Monitor: falha em '{city}': {exc}")
            summaries.append({"city": city, "ok": False, "error": str(exc)})
    return summaries


def run_forever(
    cities: Iterable[str],
    interval_minutes: float = 60.0,
    source: str = "demo",
    n_listings: int = 300,
    file_path: Optional[str] = None,
    max_cycles: Optional[int] = None,
    sleep: Callable[[float], None] = time.sleep,
    runner: Callable[..., Dict] = run_pipeline,
) -> int:
    """Executa rodadas em sequência. `max_cycles=None` roda até Ctrl+C. Retorna
    quantas rodadas foram concluídas."""
    cities = list(cities)
    if not cities:
        raise ValueError("Informe ao menos uma cidade.")
    if interval_minutes <= 0:
        raise ValueError("interval_minutes deve ser > 0.")

    done = 0
    try:
        while max_cycles is None or done < max_cycles:
            started = time.monotonic()
            for s in run_cycle(cities, source, n_listings, file_path, runner):
                logger.info(f"Monitor · {s}")
            done += 1
            if max_cycles is not None and done >= max_cycles:
                break
            # Descontando o tempo da própria rodada: o intervalo é entre inícios.
            wait = max(0.0, interval_minutes * 60 - (time.monotonic() - started))
            logger.info(f"Próxima rodada em {wait / 60:.1f} min")
            sleep(wait)
    except KeyboardInterrupt:
        logger.info("Monitor interrompido pelo usuário.")
    return done
