"""Display only: keep the last map speed limit on screen through short ambiguous gaps.

On divided highways the map matcher regularly sees two equally likely roads (parallel carriageways, ramps, collector
lanes) and reports "unknown" for a few seconds before matching again. Replaying the Ram 2500 HD's 12-07 drive on I-15
through mapd and MapSource gave 70 mph on 64% of samples and UNKNOWN on the rest. In display-only mode every UNKNOWN
clears the sign, so it blinked. Holding the last valid map limit through UNKNOWN for at most HOLD_NS keeps the sign
steady.

Not applied when the speed-limit controller can act on the limit (control mode), and never across STALE (map provider
gone or GPS lost) or ABSENT (a road with no posted limit): those clear the hold at once.
"""
from openpilot.starpilot.speed_limits import acceptance as acc

HOLD_NS = 10_000_000_000


class MapDisplayHold:
  def __init__(self, hold_ns: int = HOLD_NS):
    self.hold_ns = hold_ns
    self.reset()

  def reset(self) -> None:
    self._held: acc.Observation | None = None
    self._held_ns = 0

  def step(self, observation: acc.Observation, *, now_boot_ns: int, display_only: bool) -> acc.Observation:
    if not display_only:
      self.reset()
      return observation
    if observation.kind is acc.ObservationKind.VALID:
      self._held, self._held_ns = observation, now_boot_ns
      return observation
    if (observation.kind is acc.ObservationKind.UNKNOWN and self._held is not None and
        0 <= now_boot_ns - self._held_ns <= self.hold_ns):
      return self._held
    self.reset()
    return observation
