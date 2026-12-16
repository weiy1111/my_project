from __future__ import annotations

from datetime import datetime, timedelta

from etf_t0.recorder import CN_TZ, FactorRecorder, RecorderConfig
from etf_t0.signals import (A_WEIGHTS, K_WEIGHTS, AsyncNotifier, PaperSignalEngine, SignalConfig,
                            format_signal, replay_day)
from etf_t0.store import FactorStore


def rows(price, premium, a=100.0, k=100.0, bid=None, ask=None, iopv=3.3):
    out = [{"symbol": "sh513310", "source": "tencent", "price": price, "premium_pct": premium, "iopv": iopv,
            "bid1": price - 0.001 if bid is None else bid, "ask1": price if ask is None else ask}]
    out += [{"symbol": s, "source": "tencent", "price": a} for s in A_WEIGHTS]
    out += [{"symbol": s, "source": "naver", "price": k} for s in K_WEIGHTS]
    return out


def at(hh, mm, ss=0):
    return datetime(2026, 12, 17, hh, mm, ss, tzinfo=CN_TZ)


def run(engine, start, steps, fn):
    """Feed `steps` 10-second cycles; fn(i) returns the rows for cycle i."""
    out = []
    for i in range(steps):
        out += engine.on_cycle(start + timedelta(seconds=10 * i), fn(i))
    return out


def test_entry_then_premium_spike_exit_once_per_day():
    engine = PaperSignalEngine()
    # 6 flat minutes, then baskets rise 0.3% over 5 minutes while the premium sits at its low.
    flat = run(engine, at(10, 0), 36, lambda i: rows(3.70, 11.0))
    assert flat == []
    rising = run(engine, at(10, 6), 31, lambda i: rows(3.70, 11.0, a=100 * (1 + 0.003 * i / 30), k=100.1))
    entries = [s for s in rising if s.kind == "entry"]
    assert len(entries) == 1 and entries[0].price == 3.70
    # Premium jumps 0.8 points after 4 minutes of holding: spike exit at the bid.
    held = run(engine, at(10, 12), 24, lambda i: rows(3.70, 11.0, a=100.3, k=100.1))
    spike = run(engine, at(10, 16), 12, lambda i: rows(3.73, 11.0 + min(i, 6) * 0.15, a=100.3, k=100.1))
    exits = [s for s in held + spike if s.kind == "exit"]
    assert len(exits) == 1 and "溢价" in exits[0].reason and exits[0].price == 3.729
    assert round(exits[0].ret_pct, 2) == round((3.729 / 3.70 - 1) * 100, 2)
    # max_trades_per_day = 1: the same setup later in the morning does not re-enter.
    again = run(engine, at(10, 20), 60, lambda i: rows(3.70, 11.0, a=100.3 * (1 + 0.003 * i / 30), k=100.2))
    assert [s for s in again if s.kind == "entry"] == []


def test_no_entry_when_premium_far_above_low_or_capped():
    engine = PaperSignalEngine()
    run(engine, at(10, 0), 36, lambda i: rows(3.70, 11.0))  # sets today's low at 11.0
    up = run(engine, at(10, 6), 31, lambda i: rows(3.75, 12.2, a=100 * (1 + 0.003 * i / 30), k=100.1))
    assert up == []  # 12.2 is more than 1 point above the 11.0 low
    capped = PaperSignalEngine()
    run(capped, at(10, 0), 36, lambda i: rows(3.80, 13.6))
    assert run(capped, at(10, 6), 31, lambda i: rows(3.80, 13.6, a=100 * (1 + 0.003 * i / 30), k=100.1)) == []


def test_force_exit_at_1125_and_no_entry_after_1100():
    engine = PaperSignalEngine()
    run(engine, at(10, 50), 30, lambda i: rows(3.70, 11.0))
    entry = run(engine, at(10, 55), 31, lambda i: rows(3.70, 11.0, a=100 * (1 + 0.003 * i / 30), k=100.1))
    assert [s.kind for s in entry] == ["entry"]
    out = run(engine, at(11, 0, 10), 6 * 26, lambda i: rows(3.70, 11.0, a=100.3, k=100.1))
    assert [s.kind for s in out] == ["exit"] and "11:25" in out[0].reason

    late = PaperSignalEngine()
    run(late, at(10, 56), 30, lambda i: rows(3.70, 11.0))
    assert run(late, at(11, 1), 31, lambda i: rows(3.70, 11.0, a=100 * (1 + 0.003 * i / 30), k=100.1)) == []


def test_stop_loss_is_immediate():
    engine = PaperSignalEngine()
    run(engine, at(10, 0), 36, lambda i: rows(3.70, 11.0))
    run(engine, at(10, 6), 31, lambda i: rows(3.70, 11.0, a=100 * (1 + 0.003 * i / 30), k=100.1))
    out = engine.on_cycle(at(10, 11, 20), rows(3.66, 11.0, a=100.3, k=100.1))
    assert [s.kind for s in out] == ["exit"] and out[0].reason.startswith("止损")


def test_suspension_blocks_entry_and_warns_once_with_position():
    engine = PaperSignalEngine()
    halted = run(engine, at(9, 30, 10), 60, lambda i: rows(3.68, 12.5, a=100 * (1 + 0.003 * i / 30), k=100.1,
                                                         bid=0, ask=0))
    assert halted == []
    run(engine, at(10, 0), 36, lambda i: rows(3.70, 11.0))
    run(engine, at(10, 6), 31, lambda i: rows(3.70, 11.0, a=100 * (1 + 0.003 * i / 30), k=100.1))
    assert engine.position is not None
    warn = run(engine, at(10, 12), 10, lambda i: rows(3.70, 11.0, a=100.3, k=100.1, bid=0, ask=0))
    assert [s.kind for s in warn] == ["warn"]


def test_stale_source_blocks_entry_in_live_mode():
    engine = PaperSignalEngine()
    start = at(10, 0)
    for i in range(36):
        engine.on_cycle(start + timedelta(seconds=10 * i), rows(3.70, 11.0), ok_sources=["tencent", "naver"])
    out = []
    for i in range(31):  # Naver stops answering for 5 minutes
        out += engine.on_cycle(at(10, 6) + timedelta(seconds=10 * i),
                               rows(3.70, 11.0, a=100 * (1 + 0.003 * i / 30), k=100.1), ok_sources=["tencent"])
    assert out == []


def test_restart_restores_position_from_store(tmp_path):
    store = FactorStore(tmp_path / "f.db")
    engine = PaperSignalEngine(store=store)
    run(engine, at(10, 0), 36, lambda i: rows(3.70, 11.0))
    run(engine, at(10, 6), 31, lambda i: rows(3.70, 11.0, a=100 * (1 + 0.003 * i / 30), k=100.1))
    assert [r["kind"] for r in store.signals_for_day("2026-12-17")] == ["entry"]

    restarted = PaperSignalEngine(store=store)
    restarted.on_cycle(at(10, 20), rows(3.70, 11.0, a=100.3, k=100.1))
    assert restarted.position is not None and restarted.trades == 1
    out = restarted.on_cycle(at(11, 25), rows(3.71, 11.0, a=100.3, k=100.1))
    assert [s.kind for s in out] == ["exit"]
    assert [r["kind"] for r in store.signals_for_day("2026-12-17")] == ["entry", "exit"]


def test_format_signal_marks_simulation():
    engine = PaperSignalEngine()
    run(engine, at(10, 0), 36, lambda i: rows(3.70, 11.0))
    [entry] = run(engine, at(10, 6), 31, lambda i: rows(3.70, 11.0, a=100 * (1 + 0.003 * i / 30), k=100.1))
    text = format_signal(entry)
    assert text.startswith("【模拟信号】513310 模拟买入") and "不构成交易建议" in text and "3.700" in text


def test_async_notifier_sends_and_survives_errors():
    from dataclasses import replace

    sent = []

    class Sender:
        def send_text(self, text, event_id):
            if "boom" in text:
                raise RuntimeError("lark-cli down")
            sent.append((event_id, text))
            return True

    engine = PaperSignalEngine()
    run(engine, at(10, 0), 36, lambda i: rows(3.70, 11.0))
    [entry] = run(engine, at(10, 6), 31, lambda i: rows(3.70, 11.0, a=100 * (1 + 0.003 * i / 30), k=100.1))
    notifier = AsyncNotifier(Sender())
    notifier(replace(entry, reason="boom"))  # first send fails ...
    notifier(entry)                          # ... the worker keeps running
    notifier.flush(5)
    assert len(sent) == 1 and sent[0][0] == entry.event_id and "boom" not in sent[0][1]


def test_recorder_hook_gets_rows_and_failures_do_not_stop_recording(tmp_path):
    class Sources:
        def names(self):
            return ["tencent", "naver"]

        def fetch(self, source):
            if source == "naver":
                raise ConnectionError("timeout")
            return [{"symbol": "sh513310", "name": "x", "source": "tencent", "price": 3.7}]

        def fetch_nav_history(self, code):
            return []

    calls = []

    def hook(now, cycle_rows, ok):
        calls.append((len(cycle_rows), ok))
        raise ValueError("strategy bug")

    recorder = FactorRecorder(Sources(), FactorStore(tmp_path / "f.db"), RecorderConfig(),
                              clock=lambda: at(10, 0), on_cycle=hook)
    stats = recorder.poll_once()
    assert stats["written"] == 1 and stats["errors"] == 1
    assert calls == [(1, ["tencent"])]


def test_replay_runs_on_recorded_rows(tmp_path):
    store = FactorStore(tmp_path / "f.db")
    start = at(10, 0)
    for i in range(36):
        store.append((start + timedelta(seconds=10 * i)).isoformat(), rows(3.70, 11.0))
    for i in range(31):
        store.append((at(10, 6) + timedelta(seconds=10 * i)).isoformat(),
                     rows(3.70, 11.0, a=100 * (1 + 0.003 * i / 30), k=100.1))
    signals = replay_day(tmp_path / "f.db", "2026-12-17", SignalConfig())
    assert [s.kind for s in signals] == ["entry"]
