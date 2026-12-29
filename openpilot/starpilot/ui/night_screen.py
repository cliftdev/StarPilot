"""Ram HD (5th gen): how bright the comma four's screen is while driving, from the wide road camera's exposure.

openpilot expects that camera near 100% exposure in the dark. Behind this truck's headlights it uses only 10-29% (median
15%), so the automatic brightness stayed at 74% all night, against 99% by day, and openpilot's own night mode never got
near its floor. The curve below was fitted to 16 of the truck's drives (sun from 26 degrees above to 42 below the horizon):
daylight is as before, dusk about 35-60%, full night about 25%. It also moves slowly in the dark, so street lights and
oncoming cars don't make the screen breathe, and quickly once there is daylight again (a tunnel or garage exit).

Any alert that isn't plain information lights the screen as brightly as before, at once: a warning never gets harder to see.
"""

import math

import numpy as np

NIGHT_CAR = "RAM_HD_5TH_GEN"
FLOOR = 18.0  # openpilot's own night floor; below 30% the picture is darkened instead of the backlight
DAYLIGHT = 1.0  # % exposure. At night it never went below 2.8% once the camera had settled

# % exposure -> % brightness
CURVE_EXPOSURE = (1.0, 2.0, 4.0, 8.0, 15.0, 30.0, 100.0)
CURVE_LEVEL = (97.9, 80.0, 58.0, 36.0, 26.0, 20.0, FLOOR)

# seconds (first order)
DAYLIGHT_RISE = 3.0
NIGHT_RISE = 20.0
DIM_FAST = 10.0  # down to DIM_FAST_ABOVE, then slowly
DIM_SLOW = 30.0
DIM_FAST_ABOVE = 40.0

# These only confirm what the driver just did or show a state; everything else on the screen counts as a warning.
INFORMATION = frozenset(("laneChange", "preLaneChangeLeft", "preLaneChangeRight", "reverseGear", "selfdriveInitializing",
                         "userBookmark", "userBookmarkNotPaired", "personalityChanged"))
# selfdrived also puts "Car Detected in Blindspot" and "Automatic Change Unavailable" into the preLaneChange alerts.
LANE_CHANGE_WORDING = ("Steer Left", "Steer Right", "Automatic Lane Change Pending")


def supported(car_params) -> bool:
  return getattr(car_params, "carFingerprint", None) == NIGHT_CAR


def daylight_level(exposure: float, floor: float) -> float:
  """openpilot's curve (CIE 1931 lightness), from the wide camera's exposure in %."""
  light = min(max(100.0 - exposure, 0.0), 100.0)
  luminance = light / 903.3 if light <= 8 else ((light + 16.0) / 116.0) ** 3
  return floor + (100.0 - floor) * luminance


def target_level(exposure: float) -> float:
  if exposure <= DAYLIGHT:
    return daylight_level(exposure, FLOOR)
  return float(np.interp(math.log(exposure), np.log(CURVE_EXPOSURE), CURVE_LEVEL))


def needs_light(alert) -> bool:
  """True while the screen shows an alert that isn't plain information."""
  if str(alert.alertSize) == "none":
    return False
  name = alert.alertType.split("/", 1)[0]
  if name.startswith("preLaneChange") and not alert.alertText1.startswith(LANE_CHANGE_WORDING):
    return True
  return not (name in INFORMATION and str(alert.alertStatus) == "normal" and str(alert.alertSound) == "none")


def lane_change_blocked(car, model) -> bool:
  """A car beside the truck on the side of the turn signal: with only the steering on, the screen warns without selfdrived."""
  if str(model.meta.laneChangeState) != "preLaneChange":
    return False
  direction = str(model.meta.laneChangeDirection)
  return bool(direction == "left" and car.leftBlindspot or direction == "right" and car.rightBlindspot)


class NightScreen:
  def __init__(self, level: float):
    self.level = level
    self._last: float | None = None

  def update(self, exposure: float, now: float) -> float:
    dt = 0.0 if self._last is None else min(max(now - self._last, 0.0), 1.0)
    self._last = now
    if not math.isfinite(exposure):
      return self.level
    target = target_level(exposure)
    if target > self.level:
      seconds = DAYLIGHT_RISE if exposure <= DAYLIGHT else NIGHT_RISE
    else:
      seconds = DIM_FAST if self.level > DIM_FAST_ABOVE else DIM_SLOW
    self.level += (target - self.level) * dt / (seconds + dt)
    return self.level
