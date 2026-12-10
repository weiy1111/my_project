from copy import deepcopy

from features.trin_guidance import add_trin_guidance


def inputs():
    days = [f"2026-10-{i:02d}" for i in (20, 21, 22, 23, 26, 27)]
    row = {"quality": "fresh", "date": days[-1], "phase_bars": [
        {"date": d, "close": c} for d, c in zip(days, [10, 10, 10, 10, 9, 12])]}
    breadth = {"date": days[-1], "quality": "fresh", "trin": {
        "date": days[-1], "quality": "fresh", "groups": {
            "chinext": {"trin": .6, "advances": 800, "declines": 500},
            "total": {"trin": .7, "advances": 3000, "declines": 2000}}}}
    return breadth, {"indexes": {"sz399006": row}}


def test_joint_conditions_and_real_ma5_reclaim_without_mutating_snapshot():
    breadth, context = inputs()
    original = deepcopy(breadth)
    groups = add_trin_guidance(breadth, context, "2026-10-27")["trin"]["groups"]
    g = groups["chinext"]
    assert all(c["met"] for c in g["guidance"]["checks"])
    assert "非买入信号" in g["guidance"]["status"]
    assert g["price_reference"]["ma5"] == 10.2
    assert g["price_reference"]["reclaimed_today"]
    assert "price_reference" not in groups["total"]
    assert breadth == original


def test_low_trin_with_widespread_declines_does_not_trigger():
    breadth, context = inputs()
    breadth["trin"]["groups"]["chinext"].update(advances=108, declines=1300)
    row = add_trin_guidance(breadth, context, "2026-10-27")["trin"]["groups"]["chinext"]
    assert "跌多涨少" in row["state"]
    assert "条件未齐" in row["guidance"]["status"]


def test_pending_stale_partial_and_missing_price_do_not_confirm():
    for quality, expected in [("provisional", "2026-10-26"), ("partial", "2026-10-27"),
                              ("fresh", "2026-10-28")]:
        breadth, context = inputs()
        breadth["quality"] = quality
        row = add_trin_guidance(breadth, context, expected)["trin"]["groups"]["chinext"]
        assert all(c["met"] is None for c in row["guidance"]["checks"])
        assert "暂停" in row["guidance"]["status"]
    breadth, context = inputs()
    context["indexes"]["sz399006"]["quality"] = "cached"
    row = add_trin_guidance(breadth, context, "2026-10-27")["trin"]["groups"]["chinext"]
    assert row["guidance"]["checks"][-1]["met"] is None
    assert "暂停" in row["guidance"]["status"]


def test_zero_trin_and_legacy_empty_payload_are_not_buy_signals():
    assert add_trin_guidance({}, {}, "2026-10-27") == {}
    breadth, context = inputs()
    breadth["trin"]["groups"]["chinext"].update(trin=0, advances=0)
    row = add_trin_guidance(breadth, context, "2026-10-27")["trin"]["groups"]["chinext"]
    assert "暂停" in row["guidance"]["status"]
