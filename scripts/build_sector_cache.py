"""Build the local industry/concept cache from archived recommendation inputs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from datetime import datetime, timezone


def build(archive_root: Path, output: Path) -> int:
    stocks: dict[str, dict] = {}
    files = sorted(archive_root.glob("*/recommendation_input.jsonl"))
    for path in files:
        try:
            stream = path.open(encoding="utf-8")
        except OSError:
            continue
        with stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                record = row.get("recommendation_input") or row
                quote = record.get("quote") or {}
                metadata = quote.get("metadata") or {}
                code = str(quote.get("code") or "").strip()
                sector = str(metadata.get("primary_sector") or metadata.get("industry") or "").strip()
                if not code or not sector or metadata.get("concept_quality") != "live":
                    continue
                observed_at = str(row.get("observed_at") or record.get("observed_at") or "")
                current = stocks.get(code)
                if current and current.get("updated_at", "") >= observed_at:
                    continue
                stocks[code] = {
                    "industry": str(metadata.get("industry") or ""),
                    "regional_sector": str(metadata.get("regional_sector") or ""),
                    "concepts": list(metadata.get("concepts") or []),
                    "sector_labels": list(metadata.get("sector_labels") or metadata.get("concepts") or []),
                    "primary_sector": sector,
                    "concept_source": str(metadata.get("concept_source") or "archive"),
                    "updated_at": observed_at or datetime.now(timezone.utc).isoformat(),
                }
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(
        json.dumps({"schema_version": "stock-sector-cache.v1", "stocks": stocks}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(output)
    return len(stocks)


def main() -> int:
    parser = argparse.ArgumentParser(description="从本地行情归档构建股票行业概念缓存")
    parser.add_argument("--archive-root", default="data/market_data")
    parser.add_argument("--output", default="data/stock_sector_cache.json")
    args = parser.parse_args()
    count = build(Path(args.archive_root), Path(args.output))
    print(f"sector cache: {count} stocks -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
