#!/usr/bin/env python3
"""汇总建仓配比 skill 所需的市场上下文：ETF 指标、指数日线、市场宽度/TRIN。

只读监控进程写入的本地缓存，不请求任何行情接口，不写任何文件。
输出为紧凑 JSON（stdout），缺失的数据源放入 `missing`，不伪造数值。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def find_data_dir(explicit: str | None) -> Path | None:
    if explicit:
        candidate = Path(explicit).expanduser()
        return candidate if candidate.is_dir() else None
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        candidate = base / "data"
        if (candidate / "etf_regime_cache.json").is_file():
            return candidate
    return None


def _num(value, digits=2):
    return round(value, digits) if isinstance(value, (int, float)) else None


def load_etf(data_dir: Path, missing: list[str], warnings: list[str]) -> dict:
    path = data_dir / "etf_regime_cache.json"
    if not path.is_file():
        missing.append("etf: data/etf_regime_cache.json 不存在（需先运行 scripts.run_monitor）")
        return {}
    try:
        payload = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        missing.append(f"etf: etf_regime_cache.json 解析失败：{exc}")
        return {}
    rows = []
    for entry in payload.get("etfs") or []:
        tech = entry.get("technical") or {}
        history = tech.get("history") or []
        last = history[-1] if history else {}
        prov = entry.get("daily_provisional") or {}
        intr = entry.get("intraday") or {}
        rows.append({
            "code": entry.get("code"),
            "name": entry.get("name"),
            "sector": entry.get("sector"),
            "date": entry.get("date"),
            "close": _num(entry.get("close"), 3),
            "k": _num(entry.get("k"), 1),
            "d": _num(entry.get("d"), 1),
            "j": _num(entry.get("j"), 1),
            "label": entry.get("label"),
            "signal": entry.get("signal"),
            "last_golden_cross": entry.get("last_golden_cross"),
            "last_death_cross": entry.get("last_death_cross"),
            "above_trend": entry.get("above_trend"),
            "below_trend": entry.get("below_trend"),
            "oversold_days": entry.get("oversold_days"),
            "overbought_days": entry.get("overbought_days"),
            "rsi14": _num(last.get("rsi14"), 1),
            "trend": last.get("trend"),
            "trend_label": last.get("trend_label"),
            "ma20": _num(last.get("ma20"), 3),
            "ma60": _num(last.get("ma60"), 3),
            "support": _num(last.get("support"), 3),
            "resistance": _num(last.get("resistance"), 3),
            "wyckoff_event": last.get("event_label"),
            "wyckoff_quality": last.get("wyckoff_quality"),
            "daily_provisional": {
                "date": prov.get("date"),
                "close": _num(prov.get("close"), 3),
                "k": _num(prov.get("k"), 1),
                "d": _num(prov.get("d"), 1),
                "j": _num(prov.get("j"), 1),
                "label": prov.get("label"),
            } if prov else None,
            "intraday": {
                "date": intr.get("date"),
                "k": _num(intr.get("k"), 1),
                "d": _num(intr.get("d"), 1),
                "j": _num(intr.get("j"), 1),
                "label": intr.get("label"),
            } if intr else None,
            "quality": entry.get("quality"),
            "source": entry.get("source"),
        })
    rows.sort(key=lambda row: (row.get("j") is None, -(row.get("j") or 0)))
    if not rows:
        missing.append("etf: 缓存里没有 ETF 条目")
    return {
        "as_of": payload.get("as_of"),
        "expected_date": payload.get("expected_date"),
        "source": payload.get("source"),
        "count": len(rows),
        "rows": rows,
    }


def load_breadth(data_dir: Path, missing: list[str]) -> dict:
    path = data_dir / "hot_universe_tencent.breadth.json"
    if not path.is_file():
        missing.append("breadth: data/hot_universe_tencent.breadth.json 不存在（需完成一次全代码扫描）")
        return {}
    try:
        payload = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        missing.append(f"breadth: 解析失败：{exc}")
        return {}
    trin_payload = payload.get("trin") or {}
    groups = {}
    for key, group in (trin_payload.get("groups") or {}).items():
        groups[key] = {
            "label": group.get("label"),
            "samples": group.get("samples"),
            "advances": group.get("advances"),
            "declines": group.get("declines"),
            "trin": _num(group.get("trin"), 3),
            "state": group.get("state"),
        }
    return {
        "date": payload.get("date"),
        "quality": payload.get("quality"),
        "closed": payload.get("closed"),
        "samples": payload.get("samples"),
        "scope": payload.get("scope"),
        "advances": payload.get("advances"),
        "declines": payload.get("declines"),
        "unchanged": payload.get("unchanged"),
        "advance_pct": _num(payload.get("advance_pct"), 1),
        "equal_weight_return": _num(payload.get("equal_weight_return"), 2),
        "median_return": _num(payload.get("median_return"), 2),
        "amount": payload.get("amount"),
        "quote_time_min": payload.get("quote_time_min"),
        "quote_time_max": payload.get("quote_time_max"),
        "trin_groups": groups,
    }


def _index_row(entry: dict) -> dict:
    tech = entry.get("technical") or {}
    last = tech.get("latest") or {}
    prov = entry.get("daily_provisional") or {}
    intr = entry.get("intraday") or {}
    return {
        "code": entry.get("code"),
        "name": entry.get("name"),
        "weight": entry.get("weight"),
        "date": entry.get("date"),
        "close": _num(entry.get("close"), 2),
        "k": _num(entry.get("k"), 1),
        "d": _num(entry.get("d"), 1),
        "j": _num(entry.get("j"), 1),
        "label": entry.get("label"),
        "oversold_days": entry.get("oversold_days"),
        "overbought_days": entry.get("overbought_days"),
        "bottom_confirmed": entry.get("bottom_confirmed"),
        "top_confirmed": entry.get("top_confirmed"),
        "last_golden_cross": entry.get("last_golden_cross"),
        "last_death_cross": entry.get("last_death_cross"),
        "above_trend": entry.get("above_trend"),
        "below_trend": entry.get("below_trend"),
        "rsi14": _num(last.get("rsi14"), 1),
        "trend": last.get("trend"),
        "trend_label": last.get("trend_label"),
        "ma20": _num(last.get("ma20"), 1),
        "ma60": _num(last.get("ma60"), 1),
        "support": _num(last.get("support"), 1),
        "resistance": _num(last.get("resistance"), 1),
        "volume_ratio": _num(last.get("volume_ratio"), 2),
        "headline": last.get("headline"),
        "notes": last.get("notes") or [],
        "daily_provisional": {
            "date": prov.get("date"),
            "close": _num(prov.get("close"), 2),
            "k": _num(prov.get("k"), 1),
            "d": _num(prov.get("d"), 1),
            "j": _num(prov.get("j"), 1),
            "label": prov.get("label"),
        } if prov else None,
        "intraday": {
            "date": intr.get("date"),
            "k": _num(intr.get("k"), 1),
            "d": _num(intr.get("d"), 1),
            "j": _num(intr.get("j"), 1),
            "label": intr.get("label"),
        } if intr else None,
    }


def load_index_regime(data_dir: Path, missing: list[str], warnings: list[str]) -> dict:
    archive_root = data_dir / "market_data"
    candidates: list[Path] = []
    if archive_root.is_dir():
        for day_dir in sorted(archive_root.iterdir(), reverse=True):
            path = day_dir / "index_regime.jsonl"
            if path.is_file() and path.stat().st_size > 0:
                candidates.append(path)
    if not candidates:
        missing.append("index: data/market_data/<日期>/index_regime.jsonl 不存在（需先运行 scripts.run_monitor）")
        return {}
    path = candidates[0]
    if len(candidates) > 1 and path.parent.name != candidates[1].parent.name:
        pass
    last_line = None
    with path.open() as handle:
        for line in handle:
            if line.strip():
                last_line = line
    if last_line is None:
        missing.append(f"index: {path} 没有有效行")
        return {}
    try:
        payload = json.loads(last_line)
    except json.JSONDecodeError as exc:
        missing.append(f"index: {path} 解析失败：{exc}")
        return {}
    regime = payload.get("index_regime") or {}
    if regime.get("as_of"):
        warnings.append(f"index: 日线确认口径截至 {regime.get('as_of')}，文件 {path.parent.name}")
    return {
        "archive_date": path.parent.name,
        "observed_at": payload.get("observed_at"),
        "state": regime.get("state"),
        "label": regime.get("label"),
        "advice": regime.get("advice"),
        "quality": regime.get("quality"),
        "as_of": regime.get("as_of"),
        "bottom_confirm_score": regime.get("bottom_confirm_score"),
        "top_confirm_score": regime.get("top_confirm_score"),
        "bottom_index_count": regime.get("bottom_index_count"),
        "top_index_count": regime.get("top_index_count"),
        "indexes": [_index_row(entry) for entry in (regime.get("indexes") or {}).values()],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", help="数据目录，默认自动定位项目 data/")
    args = parser.parse_args()

    data_dir = find_data_dir(args.data_dir)
    if data_dir is None:
        print(json.dumps({"error": "未找到 data/etf_regime_cache.json，请在项目目录运行或用 --data-dir 指定"}, ensure_ascii=False))
        return 1

    missing: list[str] = []
    warnings: list[str] = []
    context = {
        "data_dir": str(data_dir),
        "etf": load_etf(data_dir, missing, warnings),
        "index_regime": load_index_regime(data_dir, missing, warnings),
        "breadth": load_breadth(data_dir, missing),
        "missing": missing,
        "warnings": warnings,
    }
    json.dump(context, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
