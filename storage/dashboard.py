from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _event_id(code: str, decision_action: str, strategy_version: str) -> str:
    raw = f"{code}|{decision_action}|{strategy_version}"
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def _parse_json(value: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}


class DashboardRepository:
    """Read notification history in a shape suitable for the local dashboard.

    New notification rows contain their stock metadata. Older databases only
    stored the event hash, so the small backfill resolver reconstructs those
    fields by matching the hash against nearby recommendation/decision rows.
    """

    def __init__(self, path: str | Path = "data/monitor.db") -> None:
        self.path = Path(path)
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        # The monitor writes this database continuously. A short timeout
        # keeps dashboard requests responsive when a large monitor commit is
        # in progress instead of hanging the whole page indefinitely.
        conn = sqlite3.connect(self.path, timeout=2.0)
        conn.execute("PRAGMA busy_timeout=2000")
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_schema(self) -> None:
        if not self.path.exists():
            return
        # Dashboard can be started independently of the monitor process. Do a
        # read-only schema check first; current databases already have all of
        # these objects, so startup does not acquire a write lock every time.
        try:
            with self._connect() as conn:
                tables = {row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
                columns = {row[1] for row in conn.execute("PRAGMA table_info(notifications)")}
                required_columns = {
                    "code", "name", "recommendation_action", "decision_action",
                    "decision_provider", "decision_raw_json",
                }
                required_tables = {
                    "recommendations", "decisions", "notifications",
                    "market_context_snapshots", "notification_first_records",
                }
                if required_tables <= tables and required_columns <= columns:
                    return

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
                conn.execute("CREATE INDEX IF NOT EXISTS idx_recommendations_created_at ON recommendations(created_at)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_decisions_created_at ON decisions(created_at)")
                conn.execute("""CREATE TABLE IF NOT EXISTS market_context_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    observed_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )""")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_market_context_observed_at ON market_context_snapshots(observed_at)")
                conn.execute("""CREATE TABLE IF NOT EXISTS notification_first_records AS
                    SELECT *, NULL AS quote_json FROM notifications WHERE 0""")
                conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_first_notification
                    ON notification_first_records(event_id, channel)""")
                conn.execute("""INSERT OR IGNORE INTO notification_first_records
                    SELECT *, NULL FROM notifications WHERE success=1""")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower():
                raise
            # Existing schemas remain readable while the monitor owns the
            # write lock. A later dashboard restart can finish a legacy
            # migration once the monitor is stopped.

    @staticmethod
    def _category(decision_action: str, raw: dict[str, Any]) -> str:
        if raw.get("api_decision") == "allow" or decision_action == "重点观察":
            return "qualified"
        # A successful notification that is not an automatic allow is a
        # manual-review event in the current pipeline. Keep the dashboard to
        # the two user-facing states requested by the product.
        if raw.get("api_decision") == "review" or decision_action == "人工复核":
            return "manual_review"
        return "manual_review"

    @staticmethod
    def _decision_raw(payload: dict[str, Any]) -> dict[str, Any]:
        nested = payload.get("raw")
        return nested if isinstance(nested, dict) else payload

    def _resolve_legacy(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any] | None:
        sent_at = str(row["sent_at"])
        try:
            stamp = datetime.fromisoformat(sent_at)
        except ValueError:
            return None
        # Notification is written immediately after a decision. The first
        # narrow lookup keeps the dashboard fast; the wider one handles an
        # interrupted or unusually slow notification cycle.
        for seconds in (30, 300):
            start = (stamp - timedelta(seconds=seconds)).isoformat()
            end = (stamp + timedelta(seconds=seconds)).isoformat()
            recs = conn.execute(
                "SELECT * FROM recommendations WHERE created_at BETWEEN ? AND ?",
                (start, end),
            ).fetchall()
            decisions = conn.execute(
                "SELECT * FROM decisions WHERE created_at BETWEEN ? AND ?",
                (start, end),
            ).fetchall()
            for decision in decisions:
                raw = self._decision_raw(_parse_json(decision["payload_json"]))
                for recommendation in recs:
                    if recommendation["code"] != decision["code"]:
                        continue
                    if _event_id(
                        str(recommendation["code"]),
                        str(decision["action"]),
                        str(recommendation["strategy_version"]),
                    ) != str(row["event_id"]):
                        continue
                    rec_payload = _parse_json(recommendation["payload_json"])
                    return {
                        "event_id": row["event_id"],
                        "channel": row["channel"],
                        "sent_at": row["sent_at"],
                        "success": bool(row["success"]),
                        "code": recommendation["code"],
                        "name": recommendation["name"],
                        "recommendation_action": recommendation["action"],
                        "decision_action": decision["action"],
                        "decision_provider": decision["provider"],
                        "decision_raw": raw,
                        "recommendation": rec_payload,
                        "category": self._category(str(decision["action"]), raw),
                    }
        return None

    def events(self, *, first_records: bool = False) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        with self._connect() as conn:
            table = "notification_first_records" if first_records else "notifications"
            # New notification rows carry the stock code directly. They are
            # cheap to read and are sufficient for current dashboards. Legacy
            # rows without a code require an expensive time-window join over
            # recommendation history, so only fall back to that path when the
            # database contains no modern rows at all.
            rows = conn.execute(
                f"SELECT * FROM {table} WHERE success=1 AND code IS NOT NULL ORDER BY sent_at DESC"
            ).fetchall()
            legacy_rows = []
            if not rows:
                legacy_rows = conn.execute(
                    f"SELECT * FROM {table} WHERE success=1 ORDER BY sent_at DESC"
                ).fetchall()
            result: list[dict[str, Any]] = []
            for row in rows:
                raw = self._decision_raw(_parse_json(row["decision_raw_json"]))
                result.append({
                    "event_id": row["event_id"],
                    "channel": row["channel"],
                    "sent_at": row["sent_at"],
                    "success": bool(row["success"]),
                    "code": row["code"],
                    "name": row["name"] or row["code"],
                    "recommendation_action": row["recommendation_action"] or "",
                    "decision_action": row["decision_action"] or "",
                    "decision_provider": row["decision_provider"] or "",
                    "decision_raw": raw,
                    # New notifications persist the exact recommendation
                    # snapshot used for scoring inside the decision raw.
                    "recommendation": raw.get("recommendation_snapshot", {}),
                    "first_quote": _parse_json(row["quote_json"]) if first_records else {},
                    "category": self._category(row["decision_action"] or "", raw),
                })
            if not rows:
                for row in legacy_rows:
                    resolved = self._resolve_legacy(conn, row)
                    if resolved:
                        result.append(resolved)
            return result

    def stocks(self) -> list[dict[str, Any]]:
        events = self.events()
        grouped: dict[str, dict[str, Any]] = {}
        for event in events:
            code = str(event["code"])
            item = grouped.setdefault(code, {
                "code": code,
                "name": event["name"],
                "category": event["category"],
                "push_count": 0,
                "first_pushed_at": event["sent_at"],
                "last_pushed_at": event["sent_at"],
                "channels": set(),
                "events": [],
                "latest": event,
            })
            # Console and Feishu are two channels for one event; count the
            # event once while retaining every channel for transparency.
            event_ids = {entry["event_id"] for entry in item["events"]}
            if event["event_id"] not in event_ids:
                item["push_count"] += 1
                item["events"].append(event)
            item["channels"].add(event["channel"])
            if event["sent_at"] < item["first_pushed_at"]:
                item["first_pushed_at"] = event["sent_at"]
            if event["sent_at"] > item["last_pushed_at"]:
                item["last_pushed_at"] = event["sent_at"]
                item["latest"] = event
            # A later qualified push reflects the current state of the stock.
            if event["category"] == "qualified":
                item["category"] = "qualified"
        output = []
        for item in grouped.values():
            item["channels"] = sorted(item["channels"])
            item["events"] = sorted(item["events"], key=lambda row: row["sent_at"], reverse=True)
            item["latest"] = item["events"][0] if item["events"] else item["latest"]
            output.append(item)
        self._attach_prices(output)
        return sorted(output, key=lambda row: row["last_pushed_at"], reverse=True)

    @staticmethod
    def price(value: Any) -> float | None:
        try:
            price = float(value)
            return price if math.isfinite(price) and price > 0 else None
        except (TypeError, ValueError):
            return None

    def _attach_prices(self, stocks: list[dict]) -> None:
        if not stocks:
            return
        first_by_code = {}
        for event in self.events(first_records=True):
            if event["code"] not in first_by_code or event["sent_at"] < first_by_code[event["code"]]["sent_at"]:
                first_by_code[event["code"]] = event
        with self._connect() as conn:
            for stock in stocks:
                first = first_by_code.get(stock["code"])
                stamp = first["sent_at"] if first else stock["first_pushed_at"]
                stock["first_pushed_at"] = stamp
                features = first.get("first_quote", {}) if first else {}
                exact = bool(features)
                if not exact:
                    # Only recover a price from a recommendation that existed
                    # before the send, never from a later scan or daily close.
                    lower = (datetime.fromisoformat(stamp) - timedelta(minutes=5)).isoformat()
                    row = conn.execute("""SELECT payload_json FROM recommendations
                        WHERE code=? AND created_at BETWEEN ? AND ?
                        ORDER BY created_at DESC LIMIT 1""", (stock["code"], lower, stamp)).fetchone()
                    features = _parse_json(row[0]).get("features", {}) if row else {}
                stock["first_push_price"] = self.price(features.get("price"))
                stock["first_push_price_at"] = features.get("timestamp")
                stock["return_basis"] = "first_push" if exact else "earliest_retained_push"
                latest = conn.execute("""SELECT payload_json FROM recommendations
                    WHERE code=? ORDER BY created_at DESC LIMIT 1""", (stock["code"],)).fetchone()
                latest_features = _parse_json(latest[0]).get("features", {}) if latest else {}
                stock["latest_price"] = self.price(latest_features.get("price"))
                stock["latest_price_at"] = latest_features.get("timestamp")
                stock["latest_price_source"] = "recorded"

    def stock(self, code: str) -> dict[str, Any] | None:
        stock = next((item for item in self.stocks() if item["code"] == str(code).zfill(6)), None)
        if stock is not None:
            self._attach_scoring_record(stock)
        return stock

    def latest_market_context(self) -> dict[str, Any] | None:
        if not self.path.exists():
            return None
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
        return {"observed_at": row[0], **(payload if isinstance(payload, dict) else {})}

    def _attach_scoring_record(self, stock: dict[str, Any]) -> None:
        """Prefer the push snapshot; never substitute a later scan's score."""
        event = stock["latest"]
        snapshot = (event.get("decision_raw") or {}).get("recommendation_snapshot")
        if isinstance(snapshot, dict) and snapshot:
            event["recommendation"] = snapshot
            stock["scoring_source"] = "push_snapshot"
            return
        stock["scoring_source"] = "unavailable"
        # The legacy identity resolver uses a wider time window; only the
        # strictly preceding records below are suitable for score display.
        event["recommendation"] = {}
        try:
            stamp = datetime.fromisoformat(event["sent_at"])
        except (TypeError, ValueError):
            return
        lower = (stamp - timedelta(minutes=5)).isoformat()
        with self._connect() as conn:
            rows = conn.execute("""SELECT payload_json, strategy_version FROM recommendations
                WHERE code=? AND created_at BETWEEN ? AND ?
                ORDER BY created_at DESC, id DESC""",
                (stock["code"], lower, event["sent_at"])).fetchall()
        for row in rows:
            if _event_id(stock["code"], event["decision_action"], row["strategy_version"]) != event["event_id"]:
                continue
            candidate = _parse_json(row["payload_json"])
            if event.get("recommendation_action") and candidate.get("action") != event["recommendation_action"]:
                continue
            event["recommendation"] = candidate
            stock["scoring_source"] = "historical_match"
            return
