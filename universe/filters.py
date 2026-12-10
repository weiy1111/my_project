from __future__ import annotations

from collections.abc import Iterable


def eligible_codes(codes: Iterable[str], include_star: bool = False) -> list[str]:
    result = []
    for raw in codes:
        code = str(raw).strip().zfill(6)
        if not code.isdigit() or len(code) != 6:
            continue
        if not include_star and code.startswith(("688", "689")):
            continue
        if code.startswith(("4", "8")):
            continue
        result.append(code)
    return list(dict.fromkeys(result))

