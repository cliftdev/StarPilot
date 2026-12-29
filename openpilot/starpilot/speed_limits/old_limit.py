"""Ram HD, display only: how long the map's last limit is worth showing once the map has no answer.

The screen went on showing the drive's last number, for miles and looking like a current one. On this truck's drives with the map
(181 minutes moving) that was 60 minutes. Now it is drawn dimmed (speed_limit_widget.py) and taken away when it is worth nothing.
For the first 10 seconds the number still counts as current (map_display_hold.py): most gaps are on the same road. After a turn that ends
after 4 seconds, and after 2 when the map says that the number isn't around any more (display_map.py). Ending it at once would be right a
little more often and make the sign dim twice as often as it does.

What tells a good old number from a bad one is the turn, not the age (all 510 gaps in which the truck drove on, compared with the map's
next answer): without a turn the map came back with the same number in 97% of the gaps under a quarter mile and in all 15 longer ones on
the interstate, up to a mile and a half; after a turn and a quarter mile in one of nine. So it goes away
- after a turn of 45 degrees since the last answer,
- on a road that the map knows without a limit: that is another road,
- after a quarter mile, or a mile and a half with an interstate's number, which are the longest ways the drives can vouch for,
- when the truck slows by 20 mph with an interstate's number: an exit, before its bend,
- after 75 seconds.
Gone is gone until the map answers again. Nothing here reaches the speed: it only clears a number that the screen reads.
"""
import math

from openpilot.common.constants import CV
from openpilot.starpilot.speed_limits import acceptance as acc

CAR = "RAM_HD_5TH_GEN"
TURN_RAD = math.radians(45)
FAR_M = 400.0
INTERSTATE_MPS, INTERSTATE_FAR_M = 59.5 * CV.MPH_TO_MS, 2400.0
SLOWED_MPS = 20.0 * CV.MPH_TO_MS
OLD_S = 75.0
TURNED_HOLD_S = 4.0
MAX_STEP_S = 1.0  # a longer pause: the way and the turn aren't known


def applies(CP, display_only: bool) -> bool:
  return bool(display_only and getattr(CP, "carFingerprint", None) == CAR)


class OldLimit:
  def __init__(self):
    self.reset()

  def reset(self) -> None:
    self.gone = False
    self._limit: float | None = None  # the last answer, with the time and the truck's speed then
    self._answer_ns = self._last_ns = 0
    self._speed = self._way = self._turn = 0.0

  def turned_off(self, now_ns: int) -> bool:
    """The number must not count as current any longer."""
    return self._limit is not None and abs(self._turn) > TURN_RAD and now_ns - self._answer_ns > TURNED_HOLD_S * 1e9

  def step(self, answer: acc.Observation, *, no_limit: bool, now_ns: int, speed_mps: float, curvature: float) -> None:
    """Every frame, with the map's own answer from before the hold. no_limit: it found the road, which has none."""
    if answer.kind is acc.ObservationKind.VALID and answer.candidate is not None:
      self.gone, self._limit = False, answer.candidate.speed_mps
      self._answer_ns = self._last_ns = now_ns
      self._speed, self._way, self._turn = speed_mps, 0.0, 0.0
      return
    if self._limit is None:
      return
    if math.isfinite(speed_mps) and math.isfinite(curvature):
      dt = (now_ns - self._last_ns) / 1e9
      self._last_ns = now_ns
      self._way += speed_mps * dt
      self._turn += curvature * speed_mps * dt
      self.gone |= not 0 <= dt <= MAX_STEP_S
    interstate = self._limit > INTERSTATE_MPS
    self.gone |= bool(no_limit or abs(self._turn) > TURN_RAD or
                      self._way > (INTERSTATE_FAR_M if interstate else FAR_M) or
                      interstate and self._speed - speed_mps > SLOWED_MPS or
                      now_ns - self._answer_ns > OLD_S * 1e9)
