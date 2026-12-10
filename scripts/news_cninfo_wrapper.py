"""Read stock candidates from stdin and emit CNInfo announcement JSONL."""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

from data.cninfo_announcements import CninfoAnnouncementClient


def main() -> int:
    parser = argparse.ArgumentParser(description="为候选A股获取巨潮资讯正式公告")
    parser.add_argument("--limit", type=int, default=5, help="每只股票最多公告数")
    parser.add_argument("--workers", type=int, default=4, help="并发请求数")
    parser.add_argument("--timeout", type=float, default=10.0, help="单请求超时秒数")
    args = parser.parse_args()
    try:
        candidates = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError) as exc:
        print(f"invalid candidate JSON: {exc}", file=sys.stderr)
        return 2
    if not isinstance(candidates, list):
        print("candidate input must be a JSON array", file=sys.stderr)
        return 2
    client = CninfoAnnouncementClient(timeout=args.timeout)
    results: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 8))) as executor:
        futures = {
            executor.submit(client.fetch, str(row.get("code", "")), args.limit): row
            for row in candidates
            if isinstance(row, dict) and row.get("code")
        }
        for future in as_completed(futures):
            row = futures[future]
            code = str(row.get("code", ""))
            try:
                items = future.result()
            except Exception as exc:
                print(f"CNInfo {code} failed: {exc}", file=sys.stderr)
                continue
            if items:
                results[code] = {"code": code, "name": str(row.get("name", "")), "items": items}
    for row in candidates:
        code = str(row.get("code", "")) if isinstance(row, dict) else ""
        if code in results:
            print(json.dumps(results[code], ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
