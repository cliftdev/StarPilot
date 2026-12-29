"""Ram HD, comma four: a thin line on the road under the car the truck is following. Off unless "Lead Indicator" is on.

Upstream's two bars show what the camera sees in each picture. On this truck's drives that came and went 33 times in ten minutes,
mostly for under a second, and the second bar is no second car but the model's guess at the same car two seconds ahead.

This line answers one question: which car is the gas and brake working for? So it is there only while openpilot drives the pedals
and the plan has followed that car for a moment, or brakes for it. A closer car takes it over at once, a farther one after it has
lasted. When the car is lost for a moment, in a bend for example, the line moves on with it, fades and is gone after a second.
It sits under the car itself, not in the middle of our path: if it marks a car in the next lane, that should show.
Gliding to a closer car instead of jumping is firestarsdog's idea (StarPilot, path_markers.py).
"""
import math

import numpy as np

from openpilot.cereal import log
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA
from openpilot.starpilot.ui.raylib import rl

Source = log.LongitudinalPlan.LongitudinalPlanSource
FOLLOWS = (Source.lead0, Source.lead1)
CAR = "RAM_HD_5TH_GEN"

FOLLOW_S, FOLLOW_ON, FOLLOW_OFF = 1.0, 0.5, 0.1  # the plan switches between car and set speed many times a second
BRAKES = -0.5  # m/s2, braking for a car: shown at once
HOLD_S = 1.0  # a lost car: the line goes on with the last speed difference
JUMP_M, JUMP_SHARE = 4.0, 0.15  # a bigger change of distance is another car, or a flicker
SIDE_M = 1.5  # and so is this much to the side
FARTHER_S = 0.7
GLIDE_S, SIDE_S, FADE_S = 0.2, 0.4, 0.2
FARTHEST_M = 120.0

HALF_WIDTH_M = 0.95
MIN_WIDTH, MAX_WIDTH = 34.0, 150.0  # px of 476, which are 1.8 in: 3 mm (0.12 in) at least
THICKNESS = (5.0, 8.0)  # px, far and near
OPACITY = 0.9


def applies(CP) -> bool:
  return getattr(CP, "carFingerprint", None) == CAR


def drives_pedals(CP, enabled: bool, cruise: bool) -> bool:
  from opendbc.car.chrysler.values import ram_hd_long
  return bool(enabled and cruise and (CP.openpilotLongitudinalControl or ram_hd_long(CP)))


class FollowedCar:
  def __init__(self):
    self.reset()

  def reset(self) -> None:
    self.distance = self.side = self.closing = 0.0  # what is drawn, m from the camera, m to the right, m/s
    self.alpha = 0.0
    self._share = 0.0
    self._following = False
    self._last: tuple[float, float] | None = None  # the last accepted reading, moved on while the car is lost
    self._lost_s = self._other_s = 0.0

  def _accept(self, car: tuple[float, float, float] | None, dt: float) -> bool:
    """Is this reading the car the line is on, or one that takes over from it now?"""
    if car is None:
      return False
    if self._last is None:
      return True
    distance, side = self._last
    jump = abs(car[0] - distance) > max(JUMP_M, JUMP_SHARE * distance) or abs(car[1] - side) > SIDE_M
    if not jump or car[0] < distance - JUMP_M:
      return True
    self._other_s += dt
    return self._other_s >= FARTHER_S

  def update(self, car: tuple[float, float, float] | None, *, plan_follows: bool, accel: float, active: bool, dt: float) -> None:
    """One picture. car: distance from the camera, side, speed difference; None when none is seen."""
    if not active:
      alpha = self.alpha
      self.reset()
      self.alpha = max(0.0, alpha - dt / FADE_S)
      return
    follows = plan_follows and car is not None
    self._share += dt / (FOLLOW_S + dt) * (follows - self._share)
    if follows and accel < BRAKES:
      self._share = 1.0
    self._following = self._share > FOLLOW_ON or (self._following and self._share > FOLLOW_OFF)

    if self._accept(car, dt):
      assert car is not None
      new = self._last is None or self.alpha <= 0.0
      self._last, self.closing, self._lost_s, self._other_s = car[:2], car[2], 0.0, 0.0
      if new:
        self.distance, self.side = self._last
    elif self._last is not None:
      if car is None:
        self._other_s = 0.0
      self._lost_s += dt
      self._last = max(1.0, self._last[0] + self.closing * dt), self._last[1]
      if self._lost_s > HOLD_S:
        self._last = None
    if self._last is not None:
      self.distance += self.closing * dt  # so that the filter lags on neither a closing nor a leaving car
      self.distance += dt / (GLIDE_S + dt) * (self._last[0] - self.distance)
      self.side += dt / (SIDE_S + dt) * (self._last[1] - self.side)
    target = 0.0
    if self._following and self._last is not None and self.distance < FARTHEST_M:
      target = 1.0 - 0.6 * min(1.0, self._lost_s / HOLD_S)
    self.alpha += float(np.clip(target - self.alpha, -dt / FADE_S, dt / FADE_S))

  def line(self, transform: np.ndarray, path: np.ndarray, height: float) -> tuple[float, float, float, float] | None:
    """x, y, width, thickness on the screen, on the road at the car's distance."""
    if self.alpha <= 0.0 or not len(path):
      return None
    z = float(np.interp(self.distance, path[:, 0], path[:, 2])) + height
    ends = transform @ np.array([[self.distance] * 2, [self.side - HALF_WIDTH_M, self.side + HALF_WIDTH_M], [z] * 2])
    if not np.isfinite(ends).all() or (ends[2] < 1e-6).any():
      return None
    (left, right), (a, b) = ends[:2] / ends[2]
    width = float(np.clip(right - left, MIN_WIDTH, MAX_WIDTH))
    share = (width - MIN_WIDTH) / (MAX_WIDTH - MIN_WIDTH)
    return float(left + right) / 2 - width / 2, float(a + b) / 2, width, THICKNESS[0] + share * (THICKNESS[1] - THICKNESS[0])


def seen_car(sm) -> tuple[float, float, float] | None:
  lead = sm["radarState"].leadOne if sm.valid["radarState"] else None
  if lead is None or not lead.present:
    return None
  car = float(lead.dRel) + RADAR_TO_CAMERA, -float(lead.yRel), float(lead.vRel)
  return car if car[0] > 0 and all(math.isfinite(value) for value in car) else None


def update(marker: FollowedCar, sm, CP, dt: float) -> None:
  plan_valid = bool(sm.valid["longitudinalPlan"])
  plan = sm["longitudinalPlan"]
  marker.update(seen_car(sm), plan_follows=plan_valid and plan.longitudinalPlanSource in FOLLOWS,
                accel=float(plan.aTarget) if plan_valid else 0.0, dt=dt,
                active=drives_pedals(CP, bool(sm["selfdriveState"].enabled), bool(sm["carState"].cruiseState.enabled)))


def draw(marker: FollowedCar, rect: rl.Rectangle, line: tuple[float, float, float, float] | None, color: rl.Color | None) -> None:
  if line is None:
    return
  x, y, width, thickness = line
  if not (rect.y < rect.y + y < rect.y + rect.height - 6 and -width < x < rect.width):
    return
  alpha = OPACITY * marker.alpha
  box = rl.Rectangle(rect.x + x, rect.y + y, width, thickness)
  edge = rl.Rectangle(box.x - 1.5, box.y - 1.5, box.width + 3, box.height + 3)
  rl.draw_rectangle_rounded(edge, 1.0, 6, rl.Color(0, 0, 0, int(130 * alpha)))  # for light concrete
  ink = color if color is not None else rl.Color(255, 255, 255, 255)
  rl.draw_rectangle_rounded(box, 1.0, 6, rl.Color(ink.r, ink.g, ink.b, int(255 * alpha)))
