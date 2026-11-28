"""Heating candidates that run in the same sessions are parts of one appliance (e.g. a hob)."""

from __future__ import annotations

from typing import Any

from shadow_meter.detection.pipeline import _link_sessions

DAY = 86400.0


def _heat(cid: str, power: float, count: int, phase: str = "a") -> dict[str, Any]:
    return {"id": cid, "source": "pattern", "type": "heating", "phase": phase, "power_w": power,
            "confidence": 0.8, "explained_by": None, "features": {"count": float(count)}}  # fmt: skip


def test_parts_used_together_are_linked_a_kettle_on_its_own_is_not() -> None:
    meals = [d * DAY + h * 3600 for d in range(30) for h in (12, 19)]
    starts = {
        "big": [m + k * 120 for m in meals for k in range(3)],  # 1.6 kW plate, 3 cycles per meal
        "small": [m + 300 for m in meals],  # 0.9 kW plate in the same sessions
        "kettle": [d * DAY + 7 * 3600 for d in range(30)] + meals[:5],  # breakfast, rarely with a meal
        "other_phase": [m + 60 for m in meals],  # same times, but another phase
    }
    cands = [
        _heat("big", 1600, 180),
        _heat("small", 900, 60),
        _heat("kettle", 2000, 35),
        _heat("other_phase", 1200, 60, phase="b"),
    ]
    _link_sessions(cands, starts)
    assert {c["id"]: c["explained_by"] for c in cands} == {
        "big": None,
        "small": "big",
        "kettle": None,
        "other_phase": None,
    }


def test_links_are_transitive_and_point_to_the_largest() -> None:
    t = [d * DAY + 12 * 3600 for d in range(20)]
    starts = {"a": t, "b": [x + 600 for x in t], "c": [x + 1200 for x in t]}  # a-b and b-c close, a-c not
    cands = [_heat("a", 2000, 50), _heat("b", 1200, 40), _heat("c", 800, 30)]
    _link_sessions(cands, starts)
    assert [c["explained_by"] for c in cands] == [None, "a", "a"]


def test_only_unexplained_heating_patterns() -> None:
    t = [d * DAY + 12 * 3600 for d in range(20)]
    fridge = {**_heat("fridge", 40, 500), "type": "refrigerator"}
    cands = [_heat("plate", 1500, 50), fridge, {**_heat("light", 1200, 30), "source": "entity"}]
    _link_sessions(cands, {"plate": t, "fridge": t, "light": t})
    assert all(c["explained_by"] is None for c in cands)
