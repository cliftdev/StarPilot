"""Ram HD (5th gen): how bright the comma four's screen is while driving, from the wide road camera's exposure.

openpilot expects that camera near 100% exposure in the dark. Behind this truck's headlights it uses only 10-29% (median
15%), so the automatic brightness stayed at 74% all night, against 99% by day, and openpilot's own night mode never got
near its floor. The curve below was fitted to 16 of the truck's drives (sun from 26 degrees above to 42 below the horizon):
daylight is as before, dusk about 35-60%, full night about 25%. It also moves slowly in the dark, so street lights and
oncoming cars don't make the screen breathe, and quickly once there is daylight again (a tunnel or garage exit).

A warning never gets harder to see. The brightness without this file is always calculated as well, as `as_before`, and it is what
the screen shows, from the first picture on, while there is any alert that isn't plain information, while the truck waits for the
driver's push, with a car beside the truck on the side of the turn signal, without a usable reading of the camera's exposure, for a
car that isn't known yet, and after any error in here.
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
INFORMATION = frozenset(("laneChange", "reverseGear", "selfdriveInitializing", "userBookmark", "userBookmarkNotPaired", "personalityChanged"))
# Before an automatic lane change selfdrived writes "Steer Left" (0.05 s in all 15 recorded ones) and "Automatic Lane Change Pending"
# (about a second). They need nothing from the driver, and the screen shouldn't flash before every lane change. So these wordings are
# information too, but only while a small sign stands for them: calm_notices.py keeps this up to date, picture by picture. At full
# size, and with any other wording, they are as bright as before.
LANE_CHANGE_AHEAD = frozenset(("preLaneChangeLeft", "preLaneChangeRight"))
small_wordings: frozenset[str] = frozenset()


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
  information = name in INFORMATION or name in LANE_CHANGE_AHEAD and alert.alertText1 in small_wordings
  return not (information and str(alert.alertStatus) == "normal" and str(alert.alertSound) == "none")


def asks_to_steer(alert, model, control) -> bool:
  """"Steer left/right" while only the steering is on: the screen draws it by itself, selfdrived shows nothing."""
  return bool(not alert.enabled and control.latActive and str(model.meta.laneChangeState) == "preLaneChange")


def car_beside(car, model) -> bool:
  """A car on the side of the turn signal or the lane change: the screen warns by itself, with a red edge, also without selfdrived."""
  if not (car.leftBlindspot or car.rightBlindspot):
    return False
  direction = str(model.meta.laneChangeDirection) if str(model.meta.laneChangeState) != "off" else "none"
  return bool(car.leftBlindspot and (car.leftBlinker or direction == "left") or car.rightBlindspot and (car.rightBlinker or direction == "right"))


def warns(sm) -> bool:
  alert, model = sm["selfdriveState"], sm["modelV2"]
  return (not sm.alive["selfdriveState"] or needs_light(alert) or asks_to_steer(alert, model, sm["carControl"]) or
          car_beside(sm["carState"], model))


class NightScreen:
  def __init__(self, level: float):
    self.level = level
    self._last: float | None = None

  def brightness(self, as_before: float, exposure: float, sm, now: float) -> float:
    level = self.update(exposure, now)
    return max(level, as_before) if warns(sm) else level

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
