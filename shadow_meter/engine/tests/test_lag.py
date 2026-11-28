"""A sub-meter that reports later than the mains must not leave fake devices in the residual."""

from __future__ import annotations

import numpy as np

from shadow_meter.detection.lag import LagFilter
from shadow_meter.detection.pipeline import Detector, PhaseConfig
from shadow_meter.models import Sample, Step

T0 = 1_700_000_000.0
DAY = 86400


def _house(days: int, plug_lag_s: float) -> dict[str, list[Sample]]:
    """Phase a: a fridge (unmetered, 40 W, 15 min on / 30 min off) and an airfryer on a plug that heats in
    1.4 kW cycles (60 s on / 90 s off, 20 cycles at lunch every day); the plug reports `plug_lag_s` late."""
    t = np.arange(T0, T0 + days * DAY, 5.0)
    fridge = np.where(((t - T0) % 2700) < 900, 40.0, 0.0)

    def airfryer(at: np.ndarray) -> np.ndarray:
        s = (at - T0) % DAY - 12 * 3600
        return np.where((s >= 0) & (s < 20 * 150) & ((s % 150) < 60), 1400.0, 0.0)

    mains = 150 + fridge + airfryer(t)
    plug = airfryer(t - plug_lag_s)
    return {
        "sensor.mains": [Sample(float(a), float(b)) for a, b in zip(t, mains, strict=True)],
        "sensor.plug": [Sample(float(a), float(b)) for a, b in zip(t, plug, strict=True)],
    }


def _run(samples: dict[str, list[Sample]], days: int) -> Detector:
    det = Detector([PhaseConfig("a", "sensor.mains", ("sensor.plug",))])
    for d in range(days):
        s, e = T0 + d * DAY, T0 + (d + 1) * DAY
        det.process({k: [x for x in v if s - 5 <= x.ts < e] for k, v in samples.items()}, [], s, e)
        det.maintain()
    return det


def test_late_plug_leaves_no_fake_heater() -> None:
    det = _run(_house(3, plug_lag_s=40), 3)
    cands = det.candidates()
    assert not [c for c in cands if c["source"] == "pattern" and c["power_w"] > 500]
    fridge = [c for c in cands if c["type"] == "refrigerator"]
    assert len(fridge) == 1 and abs(fridge[0]["power_w"] - 40) < 5


def test_real_step_without_sub_meter_change_is_kept() -> None:
    f = LagFilter(5.0)
    f.add(T0, [np.zeros(200)])
    f.feed([Step(T0 + 300, "a", 1500.0)])
    assert [s.ts for s in f.release()] == [T0 + 300]
    assert f.dropped == 0


def test_step_matching_a_late_sub_meter_change_is_dropped() -> None:
    f = LagFilter(5.0)
    plug = np.zeros(200)
    plug[68:] = 1500.0  # reports 40 s after the mains step at index 60
    f.add(T0, [plug])
    f.feed([Step(T0 + 300, "a", 1500.0), Step(T0 + 340, "a", -1500.0)])
    assert f.release() == []
    assert f.dropped == 2


def test_steps_wait_for_the_window() -> None:
    f = LagFilter(5.0)
    f.add(T0, [np.zeros(70)])  # data until T0 + 350
    f.feed([Step(T0 + 300, "a", 1500.0)])
    assert f.release() == []  # 90 s after the step are not known yet
    f.add(T0 + 350, [np.zeros(30)])
    assert len(f.release()) == 1
