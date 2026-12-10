#!/usr/bin/env python3
"""Normalize skill output into the project's per-stock JSONL evidence contract."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def normalize_code(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text.startswith(("sh", "sz", "bj")):
        text = text[2:]
    return text.zfill(6) if text.isdigit() else ""


def clean_item(item: dict[str, Any]) -> dict[str, Any] | None:
    code = normalize_code(item.get("code"))
    title = str(item.get("title") or "").strip()
    source = str(item.get("source") or "").strip()
    url = str(item.get("url") or "").strip()
    if not code or not title or not source:
        return None
    quality = str(item.get("evidence_quality") or "unverified").strip().lower()
    if quality not in {"live", "cached", "unverified"}:
        quality = "unverified"
    sentiment = str(item.get("sentiment") or "neutral").strip().lower()
    if sentiment not in {"positive", "neutral", "negative"}:
        sentiment = "neutral"
    try:
        score = max(-40.0, min(40.0, float(item.get("news_score", 0) or 0)))
    except (TypeError, ValueError):
        score = 0.0
    try:
        relevance = max(0.0, min(1.0, float(item.get("relevance", 0.5) or 0.5)))
    except (TypeError, ValueError):
        relevance = 0.5
    return {
        "code": code,
        "title": title,
        "source": source,
        "url": url,
        "published_at": str(item.get("published_at") or item.get("date") or "").strip(),
        "published_precision": str(item.get("published_precision") or "datetime").strip(),
        "event_types": [str(value) for value in (item.get("event_types") or []) if str(value).strip()],
        "sentiment": sentiment,
        "news_score": round(score, 2),
        "relevance": round(relevance, 3),
        "evidence_quality": quality,
        "evidence_type": str(item.get("evidence_type") or "news").strip(),
        "category": str(item.get("category") or "").strip(),
    }


def iter_items(row: dict[str, Any]):
    code = normalize_code(row.get("code"))
    nested = row.get("items") or row.get("evidence")
    if isinstance(nested, list):
        for item in nested:
            if isinstance(item, dict):
                yield clean_item({**item, "code": item.get("code") or code})
    else:
        yield clean_item(row)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    unique: dict[tuple[str, str, str], dict[str, Any]] = {}
    with args.input.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                print(f"skip line {number}: invalid JSON ({exc})", file=sys.stderr)
                continue
            if not isinstance(row, dict):
                continue
            for item in iter_items(row):
                if item:
                    unique[(item["code"], item["title"], item["url"])] = item
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as stream:
        for item in sorted(unique.values(), key=lambda value: (value["code"], value["published_at"], value["title"]), reverse=False):
            stream.write(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
