"""Laço de monitoramento: isolamento de falhas, intervalo e parada."""
import pytest

from src.orchestration.monitor import run_cycle, run_forever


def _ok(**kw):
    return {"saved_count": 10, "listing_events": {"new": 2, "removed": 1, "price_drops": 3},
            "alerts": [1, 2], "source_used": "demo", "notifications": {}}


def test_one_failing_city_does_not_stop_the_others():
    def runner(city, **kw):
        if city == "ruim":
            raise RuntimeError("falhou")
        return _ok()

    out = run_cycle(["sao-paulo", "ruim", "curitiba"], runner=runner)
    assert [o["ok"] for o in out] == [True, False, True]
    assert out[1]["error"] == "falhou" and out[0]["new"] == 2 and out[0]["alerts"] == 2


def test_runs_max_cycles_and_sleeps_between_them_only():
    calls, sleeps = [], []
    done = run_forever(["a"], interval_minutes=30, max_cycles=3, sleep=sleeps.append,
                       runner=lambda **kw: calls.append(kw) or _ok())
    assert done == 3 and len(calls) == 3
    assert len(sleeps) == 2 and all(0 < s <= 1800 for s in sleeps)  # sem dormir após a última


def test_keyboard_interrupt_stops_cleanly():
    def runner(**kw):
        raise KeyboardInterrupt

    assert run_forever(["a"], runner=runner, sleep=lambda s: None) == 0


@pytest.mark.parametrize("kwargs", [{"cities": []}, {"cities": ["a"], "interval_minutes": 0}])
def test_invalid_arguments(kwargs):
    with pytest.raises(ValueError):
        run_forever(runner=_ok, sleep=lambda s: None, max_cycles=1, **kwargs)
