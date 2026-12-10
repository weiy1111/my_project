"""Read evidence produced by the A-share news-research skill.

The provider deliberately has no network client. A skill/CLI/MCP adapter writes
JSONL first; the monitor then validates, filters and archives that immutable
handoff before recommendation and MiMo evaluation.
"""

from __future__ import annotations

import json
import logging
import shlex
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from .normalizer import normalize_code
from .news import classify_title

logger = logging.getLogger(__name__)


def _parse_time(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc)


def _clean_item(item: dict[str, Any], fallback_code: str = "") -> dict[str, Any] | None:
    code = normalize_code(item.get("code") or fallback_code)
    title = str(item.get("title") or "").strip()
    source = str(item.get("source") or "").strip()
    if not code or not title or not source:
        return None
    classification = classify_title(title)
    sentiment = str(item.get("sentiment") or classification["sentiment"]).lower()
    if sentiment not in {"positive", "neutral", "negative"}:
        sentiment = "neutral"
    try:
        score = max(-40.0, min(40.0, float(item.get("news_score", classification["news_score"]) or 0)))
    except (TypeError, ValueError):
        score = float(classification["news_score"])
    try:
        relevance = max(0.0, min(1.0, float(item.get("relevance", 0.5) or 0.5)))
    except (TypeError, ValueError):
        relevance = 0.5
    quality = str(item.get("evidence_quality") or "unverified").lower().strip()
    if quality not in {"live", "cached", "unverified"}:
        quality = "unverified"
    published_at = str(item.get("published_at") or item.get("date") or "").strip()
    event_types = item.get("event_types") or classification["event_types"]
    if not isinstance(event_types, list):
        event_types = [str(event_types)]
    return {
        "code": code,
        "title": title,
        "source": source,
        "url": str(item.get("url") or "").strip(),
        "published_at": published_at,
        "published_precision": str(item.get("published_precision") or ("date" if len(published_at) == 10 else "datetime")),
        "event_types": [str(value) for value in event_types if str(value).strip()],
        "sentiment": sentiment,
        "news_score": round(score, 2),
        "relevance": round(relevance, 3),
        "evidence_quality": quality,
        "evidence_type": str(item.get("evidence_type") or "news").strip(),
        "category": str(item.get("category") or "").strip(),
    }


class NewsResearchProvider:
    """Load and validate skill-produced news evidence from a JSONL file."""

    name = "a-share-news-research-skill"

    def __init__(
        self,
        path: str | Path = "data/news_research.jsonl",
        limit: int = 5,
        max_age_seconds: int = 86400,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.path = Path(path).expanduser()
        self.limit = max(1, min(int(limit), 20))
        self.max_age_seconds = max(0, int(max_age_seconds))
        self._now = now or (lambda: datetime.now(timezone.utc))

    def _read(self) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        if not self.path.is_file():
            return grouped
        try:
            stream = self.path.open(encoding="utf-8")
        except OSError:
            return grouped
        with stream:
            for line_number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning("invalid news evidence JSON at %s:%s", self.path, line_number)
                    continue
                if not isinstance(row, dict):
                    continue
                fallback_code = normalize_code(row.get("code"))
                nested = row.get("items") or row.get("evidence")
                candidates = nested if isinstance(nested, list) else [row]
                for candidate in candidates:
                    if not isinstance(candidate, dict):
                        continue
                    item = _clean_item(candidate, fallback_code)
                    if item:
                        grouped.setdefault(item["code"], []).append(item)
        return grouped

    def fetch(self, quotes: Sequence[Any]) -> dict[str, dict[str, Any]]:
        grouped = self._read()
        now = self._now()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        result: dict[str, dict[str, Any]] = {}
        for quote in quotes:
            code = normalize_code(getattr(quote, "code", ""))
            items = []
            for item in grouped.get(code, []):
                published = _parse_time(item.get("published_at"))
                if self.max_age_seconds and published is not None:
                    effective_time = published
                    if item.get("published_precision") == "date":
                        effective_time = min(now, published + timedelta(days=1) - timedelta(seconds=1))
                    age = (now - effective_time).total_seconds()
                    if age < -300 or age > self.max_age_seconds:
                        continue
                # A live label without an URL or timestamp cannot be treated as
                # verified, even if the upstream skill supplied that label.
                item = dict(item)
                if item["evidence_quality"] == "live" and (not item["url"] or not item["published_at"]):
                    item["evidence_quality"] = "unverified"
                items.append(item)
            unique: dict[tuple[str, str], dict[str, Any]] = {}
            for item in items:
                unique[(item["title"], item["url"])] = item
            items = list(unique.values())[: self.limit]
            if not items:
                result[code] = {
                    "news_source": self.name,
                    "news_quality": "unavailable",
                    "news_score": 0.0,
                    "news_summary": "消息 skill 未提供可用的近期证据",
                    "news_positive_count": 0,
                    "news_negative_count": 0,
                    "news_events": [],
                    "news_evidence": [],
                    "news_error": f"evidence file unavailable or no fresh record: {self.path}",
                    "news_updated_at": now.isoformat(),
                }
                continue
            score = max(-40.0, min(40.0, sum(float(item["news_score"]) * float(item["relevance"]) for item in items)))
            positive = sum(item["sentiment"] == "positive" for item in items)
            negative = sum(item["sentiment"] == "negative" for item in items)
            live_count = sum(item["evidence_quality"] == "live" for item in items)
            quality = "live" if live_count else "cached"
            if score >= 16:
                summary = "消息面偏积极"
            elif score <= -16:
                summary = "消息面偏谨慎"
            elif positive > negative:
                summary = "消息面略偏积极"
            elif negative > positive:
                summary = "消息面略偏谨慎"
            else:
                summary = "消息面中性"
            result[code] = {
                "news_source": self.name,
                "news_quality": quality,
                "news_score": round(score, 2),
                "news_summary": summary,
                "news_positive_count": positive,
                "news_negative_count": negative,
                "news_events": items,
                "news_evidence": items,
                "news_live_count": live_count,
                "news_updated_at": now.isoformat(),
            }
        return result


class CommandNewsResearchProvider(NewsResearchProvider):
    """Run an explicitly configured skill/MCP wrapper before reading evidence.

    The command receives a JSON array on stdin and must print normalized JSONL
    records to stdout. No shell is used; an empty command is never executed.
    """

    name = "a-share-news-research-command"

    def __init__(self, command: str, timeout: float = 60.0, **kwargs: Any) -> None:
        self.max_symbols = max(1, min(int(kwargs.pop("max_symbols", 8)), 50))
        self.refresh_interval_seconds = max(0, int(kwargs.pop("refresh_interval_seconds", 900)))
        super().__init__(**kwargs)
        self.command = tuple(shlex.split(command))
        if not self.command:
            raise ValueError("news research command must not be empty")
        self.timeout = max(1.0, float(timeout))

    @staticmethod
    def _payload(quotes: Sequence[Any]) -> list[dict[str, Any]]:
        return [
            {
                "code": str(getattr(quote, "code", "")),
                "name": str(getattr(quote, "name", "")),
                "price": float(getattr(quote, "price", 0.0) or 0.0),
                "pct_change": float(getattr(quote, "pct_change", 0.0) or 0.0),
                "timestamp": getattr(getattr(quote, "timestamp", None), "isoformat", lambda: "")(),
                "sector": str(getattr(quote, "metadata", {}).get("primary_sector", "")),
                "concepts": list(getattr(quote, "metadata", {}).get("concepts", []) or []),
            }
            for quote in quotes
        ]

    def _refresh(self, quotes: Sequence[Any]) -> None:
        if self.path.is_file() and self.refresh_interval_seconds:
            try:
                age = self._now().timestamp() - self.path.stat().st_mtime
                if age < self.refresh_interval_seconds:
                    return
            except OSError:
                pass
        try:
            completed = subprocess.run(
                list(self.command),
                input=json.dumps(self._payload(quotes[: self.max_symbols]), ensure_ascii=False),
                text=True,
                capture_output=True,
                timeout=self.timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("news research command failed: %s", exc)
            return
        if completed.returncode != 0:
            logger.warning("news research command exited %s: %s", completed.returncode, completed.stderr.strip()[-500:])
            return
        output = completed.stdout.strip()
        if not output:
            logger.warning("news research command returned no evidence")
            return
        for line_number, line in enumerate(output.splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("news research command returned invalid JSONL at line %s", line_number)
                return
            if not isinstance(row, dict):
                logger.warning("news research command returned a non-object at line %s", line_number)
                return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as stream:
                stream.write(output)
                stream.write("\n")
                temporary = Path(stream.name)
            temporary.replace(self.path)
        except OSError as exc:
            logger.warning("cannot persist news research evidence: %s", exc)
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def fetch(self, quotes: Sequence[Any]) -> dict[str, dict[str, Any]]:
        self._refresh(quotes)
        return super().fetch(quotes)
