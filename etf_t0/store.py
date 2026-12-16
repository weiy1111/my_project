"""SQLite storage for recorded factor quotes.

Kept in its own database file so recording never contends with the
monitor's ``monitor.db`` write lock.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .sources import ROW_FIELDS


class FactorStore:
    def __init__(self, path: str | Path = "data/etf_t0/factors.db") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""CREATE TABLE IF NOT EXISTS quotes (
                observed_at TEXT NOT NULL,
                symbol TEXT NOT NULL, name TEXT, source TEXT NOT NULL, source_time TEXT,
                price REAL, prev_close REAL, pct_change REAL, volume REAL, amount REAL,
                bid1 REAL, bid1_volume REAL, ask1 REAL, ask1_volume REAL,
                iopv REAL, premium_pct REAL, nav REAL)""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_quotes_symbol_time ON quotes(symbol, observed_at)")
            conn.execute("""CREATE TABLE IF NOT EXISTS nav_history (
                fund_code TEXT NOT NULL, date TEXT NOT NULL, nav REAL NOT NULL, pct_change REAL,
                PRIMARY KEY(fund_code, date))""")
            # Simulated (paper) strategy signals; see etf_t0/signals.py.
            conn.execute("""CREATE TABLE IF NOT EXISTS paper_signals (
                day TEXT NOT NULL, ts TEXT NOT NULL, kind TEXT NOT NULL, reason TEXT NOT NULL,
                price REAL, premium REAL, iopv REAL, ret_pct REAL, detail_json TEXT,
                PRIMARY KEY(ts, kind))""")
        self._columns = ("observed_at",) + ROW_FIELDS

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30.0)
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def append(self, observed_at: str, rows: Iterable[dict[str, Any]]) -> int:
        values = [(observed_at, *(row.get(key) for key in ROW_FIELDS)) for row in rows]
        if not values:
            return 0
        placeholders = ",".join("?" * len(self._columns))
        with self._connect() as conn:
            conn.executemany(f"INSERT INTO quotes({','.join(self._columns)}) VALUES ({placeholders})", values)
        return len(values)

    def upsert_nav(self, fund_code: str, rows: Iterable[dict[str, Any]]) -> int:
        values = [(fund_code, row["date"], row["nav"], row.get("pct_change")) for row in rows]
        with self._connect() as conn:
            conn.executemany("INSERT OR REPLACE INTO nav_history(fund_code, date, nav, pct_change) VALUES (?,?,?,?)",
                             values)
        return len(values)

    def record_signal(self, signal: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT OR IGNORE INTO paper_signals(day, ts, kind, reason, price, premium, iopv, ret_pct, detail_json)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (signal["day"], signal["ts"], signal["kind"], signal["reason"], signal.get("price"),
                 signal.get("premium"), signal.get("iopv"), signal.get("ret_pct"),
                 json.dumps(signal.get("detail") or {}, ensure_ascii=False, default=str)),
            )

    def signals_for_day(self, day: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT * FROM paper_signals WHERE day=? ORDER BY ts", (day,)).fetchall()
        return [dict(r) for r in rows]
