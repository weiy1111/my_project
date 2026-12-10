from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Sequence

from domain.models import Decision, Recommendation


class SQLiteRepository:
    def __init__(self, path: str | Path = "data/monitor.db") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        # Schema initialization and the monitor loop can overlap with the
        # dashboard's short read/write transactions. Wait for a transient
        # SQLite lock instead of failing the whole monitor at startup.
        conn = sqlite3.connect(self.path, timeout=30.0)
        conn.execute("PRAGMA busy_timeout=30000")
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS recommendations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    code TEXT NOT NULL,
                    name TEXT NOT NULL,
                    action TEXT NOT NULL,
                    score REAL NOT NULL,
                    risk_level TEXT NOT NULL,
                    strategy_version TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_recommendations_code_time
                    ON recommendations(code, created_at);
                CREATE INDEX IF NOT EXISTS idx_recommendations_created_at
                    ON recommendations(created_at);
                CREATE TABLE IF NOT EXISTS decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    code TEXT NOT NULL,
                    action TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    provider TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notifications (
                    event_id TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    sent_at TEXT NOT NULL,
                    success INTEGER NOT NULL,
                    code TEXT,
                    name TEXT,
                    recommendation_action TEXT,
                    decision_action TEXT,
                    decision_provider TEXT,
                    decision_raw_json TEXT,
                    PRIMARY KEY(event_id, channel)
                );
                CREATE TABLE IF NOT EXISTS market_context_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    observed_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_market_context_observed_at
                    ON market_context_snapshots(observed_at);
                """
            )
            # Existing databases predate the dashboard fields. SQLite has no
            # IF NOT EXISTS form for ADD COLUMN, so migrate each column safely.
            columns = {row[1] for row in conn.execute("PRAGMA table_info(notifications)")}
            for name, definition in (
                ("code", "TEXT"),
                ("name", "TEXT"),
                ("recommendation_action", "TEXT"),
                ("decision_action", "TEXT"),
                ("decision_provider", "TEXT"),
                ("decision_raw_json", "TEXT"),
            ):
                if name not in columns:
                    conn.execute(f"ALTER TABLE notifications ADD COLUMN {name} {definition}")
            # Preserve the earliest retained send before the cooldown table
            # overwrites it. Legacy rows have no exact price snapshot.
            conn.execute("""CREATE TABLE IF NOT EXISTS notification_first_records AS
                SELECT *, NULL AS quote_json FROM notifications WHERE 0""")
            conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_first_notification
                ON notification_first_records(event_id, channel)""")
            conn.execute("""INSERT OR IGNORE INTO notification_first_records
                SELECT *, NULL FROM notifications WHERE success=1""")

    def save_market_context(self, payload: dict, observed_at: str) -> None:
        # Readers only use the newest row. Overwrite it instead of appending a
        # multi-megabyte copy on every index refresh; insert only when empty.
        body = json.dumps(payload, ensure_ascii=False)
        with self._connect() as conn:
            cursor = conn.execute(
                """UPDATE market_context_snapshots SET observed_at=?, payload_json=?
                   WHERE id = (SELECT MAX(id) FROM market_context_snapshots)""",
                (observed_at, body),
            )
            if cursor.rowcount == 0:
                conn.execute(
                    "INSERT INTO market_context_snapshots(observed_at, payload_json) VALUES (?, ?)",
                    (observed_at, body),
                )

    def latest_market_context(self) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT observed_at, payload_json FROM market_context_snapshots ORDER BY observed_at DESC, id DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row[1])
        except (TypeError, ValueError, json.JSONDecodeError):
            payload = {}
        return {"observed_at": row[0], "payload": payload}

    def save_run(self, recommendations: Sequence[Recommendation], decisions: Sequence[Decision]) -> None:
        with self._connect() as conn:
            for item in recommendations:
                conn.execute(
                    "INSERT INTO recommendations(created_at, code, name, action, score, risk_level, strategy_version, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (item.created_at.isoformat(), item.code, item.name, item.action, item.score, item.risk_level, item.strategy_version, json.dumps(item.to_dict(), ensure_ascii=False)),
                )
            for item in decisions:
                conn.execute(
                    "INSERT INTO decisions(created_at, code, action, confidence, provider, payload_json) VALUES (?, ?, ?, ?, ?, ?)",
                    (item.created_at.isoformat(), item.code, item.action, item.confidence, item.provider, json.dumps(item.to_dict(), ensure_ascii=False)),
                )

    def record_notification(
        self,
        event_id: str,
        channel: str,
        sent_at: str,
        success: bool,
        *,
        code: str | None = None,
        name: str | None = None,
        recommendation_action: str | None = None,
        decision_action: str | None = None,
        decision_provider: str | None = None,
        decision_raw: dict | None = None,
        quote: dict | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO notifications(
                    event_id, channel, sent_at, success, code, name,
                    recommendation_action, decision_action, decision_provider,
                    decision_raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event_id, channel, sent_at, int(success), code, name,
                    recommendation_action, decision_action, decision_provider,
                    json.dumps(decision_raw or {}, ensure_ascii=False),
                ),
            )
            if success:
                conn.execute("""INSERT OR IGNORE INTO notification_first_records
                    SELECT *, ? FROM notifications WHERE event_id=? AND channel=?""",
                    (json.dumps(quote, ensure_ascii=False) if quote else None, event_id, channel))

    def notification_recent(self, event_id: str, channel: str, cooldown_seconds: int = 1800) -> bool:
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=max(0, int(cooldown_seconds)))).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM notifications WHERE event_id=? AND channel=? AND sent_at>=? AND success=1 LIMIT 1",
                (str(event_id), str(channel), cutoff),
            ).fetchone()
        return row is not None

    def model_call_recent(self, code: str, cooldown_seconds: int = 1800) -> bool:
        cutoff = (datetime.now(timezone.utc) - timedelta(seconds=max(0, int(cooldown_seconds)))).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM decisions WHERE code=? AND created_at>=? AND json_extract(payload_json, '$.raw.model_called')=1 LIMIT 1",
                (str(code), cutoff),
            ).fetchone()
        return row is not None

    def observation_stable(self, code: str, window: int = 5, minimum: int = 3) -> bool:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT action FROM recommendations WHERE code=? ORDER BY created_at DESC LIMIT ?",
                (str(code), max(1, int(window))),
            ).fetchall()
        return sum(row[0] == "观察" for row in rows) >= max(1, int(minimum))
