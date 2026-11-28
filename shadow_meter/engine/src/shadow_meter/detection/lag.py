"""Drop residual steps that are only echoes of a sub-meter reporting at another moment than the mains.

The residual is mains minus sub-meters. Many smart plugs report their power 10-60 s after the whole-home
meter (some poll, some only report larger changes), a few report earlier. When such a device switches on,
the residual first jumps by its power (the mains already shows it, the plug not yet) and drops back when
the plug reports: a short on/off "cycle" of a device that does not exist. A 1.4 kW airfryer heating in
on/off cycles leaves hundreds of such 1-2 minute "heating elements".

A residual step is therefore an echo if a sub-meter on the same phase changes by about the same amount
(within TOLERANCE) less than LAG_S before or after it. Echo steps are not paired into cycles. A real
unmetered device switching within LAG_S of a metered device of the same size is lost as well; that is
rare and costs one cycle, while the echoes would cost a whole fake device.

The decision needs the sub-meter values up to LAG_S after the step, so steps are released with that
delay. Only phases with sub-meters use this filter.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from ..models import Step
from .grid import FloatArray

LAG_S = 90.0
TOLERANCE = 0.25  # |sub-meter change| within 25 % of |residual step|
_MED = 3  # same step measure as StepDetector: median of 3 samples after minus median of 3 before


def sub_steps(v: FloatArray) -> FloatArray:
    """Step size at every position (median of the 3 values from i on minus the 3 values before i).

    Works along the first axis (one column per sub-meter). NaN where any of the 6 values is unknown;
    positions without a full window are NaN as well."""
    out = np.full(v.shape, np.nan)
    if v.shape[0] < 2 * _MED:
        return out
    med = np.median(np.lib.stride_tricks.sliding_window_view(v, _MED, axis=0), axis=-1)
    # med[j] = median(v[j..j+2]); the step at i is med[i] - med[i - 3]
    out[_MED : v.shape[0] - _MED + 1] = med[_MED:] - med[:-_MED]
    return out


class LagFilter:
    """Echo filter of one phase. Per chunk: `add` the sub-meter values, `feed` the steps, `release`."""

    def __init__(self, step_s: float = 5.0) -> None:
        self.step_s = step_s
        self._t0 = 0.0
        self._v: FloatArray = np.empty((0, 0))  # grid values, one column per sub-meter
        self._pending: list[Step] = []
        self.dropped = 0

    @property
    def _end(self) -> float:
        return float(self._t0 + self._v.shape[0] * self.step_s)

    def add(self, start: float, values: Sequence[FloatArray]) -> list[Step]:
        """Append the grid values of a chunk. Returns steps released early because of a gap in the data."""
        chunk = np.column_stack(values) if values else np.empty((0, 0))
        released: list[Step] = []
        if self._v.size and (chunk.shape[1] != self._v.shape[1] or not math.isclose(self._end, start)):
            released = self._pending  # not contiguous: the steps cannot be checked, keep them
            self._pending = []
            self._v = np.empty((0, 0))
        if not self._v.size:
            self._t0 = start
            self._v = chunk
        else:
            self._v = np.concatenate([self._v, chunk])
        return released

    def feed(self, steps: Sequence[Step]) -> None:
        self._pending.extend(steps)

    def release(self) -> list[Step]:
        """Steps whose window is complete and that are not echoes, in time order."""
        end = self._end
        out: list[Step] = []
        waiting: list[Step] = []
        for s in self._pending:
            if s.ts + LAG_S + _MED * self.step_s > end:
                waiting.append(s)
            elif self._is_echo(s):
                self.dropped += 1
            else:
                out.append(s)
        self._pending = waiting
        # keep the values that a waiting step or the next chunk's steps may still need
        oldest = min([end - 2 * LAG_S, *(s.ts - LAG_S for s in waiting)]) - 2 * _MED * self.step_s
        drop = int(max(0.0, (oldest - self._t0) // self.step_s))
        if drop:
            self._v = self._v[drop:]
            self._t0 += drop * self.step_s
        return out

    def _is_echo(self, s: Step) -> bool:
        a = math.floor((s.ts - LAG_S - self._t0) / self.step_s) - _MED
        b = math.ceil((s.ts + LAG_S - self._t0) / self.step_s) + _MED + 1
        window = self._v[max(a, 0) : max(b, 0)]
        if window.shape[0] < 2 * _MED:
            return False
        size = abs(s.delta_w)
        d = np.abs(sub_steps(window))
        with np.errstate(invalid="ignore"):
            return bool(np.any(np.abs(d - size) <= TOLERANCE * size))
