"""Ram 2500 HD torque map: soft around centre, firmer in big turns.

Measured on this truck (steady engaged driving above 45 mph, StarPilot and sunnypilot logs, Nov-Dec 2026), lateral
acceleration per unit of applied steering torque rises with the size of the turn: about 1.65 at 0.4-0.8 m/s^2, 1.72 at
0.8-1.2 m/s^2 and 1.9-2.0 at 1.2-1.8 m/s^2. A linear map at the learned factor (about 1.3) over-torques around centre,
where the driving model's perception lag then turns the extra push into a 4-6 s side-to-side ping-pong. A linear map at
2.24 (what sunnypilot effectively ran on this truck) stops the ping-pong but under-feeds big turns and leaves the
integrator to make up the rest. This map keeps the centre slope at the configured factor and firms up to TURN_FACTOR in
turns.

2026-12-16: TURN_FACTOR 1.8 -> 2.24, so at the truck's pinned 2.24 the map is linear again (as sunnypilot ran it).
The firmer turns made curves jerky ("straight solid, turns super jerky", Dalton): on real drives the 0.5-2.5 s
side-to-side in curves was ~0.13 m/s^2 on sunnypilot vs ~0.2 on StarPilot, and in closed-loop replays of 10 drives
(Off Policy v9) the linear map cut it 8-11% in curves and 12-13% overall, with centring 3% better and the same lane
departures. Softer-than-centre turns (2.5-2.8) were no better on centring. The shape is kept for a factor above 2.24.

  torque slope = 1 / latAccelFactor            for |a| <= CENTRE_END
                 blends linearly to 1/TURN_FACTOR  between CENTRE_END and TURN_START
                 = 1 / TURN_FACTOR             for |a| >= TURN_START
The turn slope is never softer than the centre slope, so with latAccelFactor <= TURN_FACTOR this is exactly linear.
"""
import math

CENTRE_END = 0.6   # m/s^2
TURN_START = 1.2   # m/s^2
TURN_FACTOR = 2.24  # m/s^2 per unit torque in big turns (1.8 until 2026-12-16)


def _slopes(lat_accel_factor: float) -> tuple[float, float]:
  centre = 1.0 / max(float(lat_accel_factor), 1e-3)
  return centre, max(centre, 1.0 / TURN_FACTOR)


def _knees(centre: float, turn: float) -> tuple[float, float, float]:
  width = TURN_START - CENTRE_END
  t1 = centre * CENTRE_END
  t2 = t1 + centre * width + (turn - centre) * width / 2
  return width, t1, t2


def torque_from_lateral_accel(lateral_acceleration: float, torque_params) -> float:
  centre, turn = _slopes(torque_params.latAccelFactor)
  width, t1, t2 = _knees(centre, turn)
  x = abs(float(lateral_acceleration))
  if x <= CENTRE_END:
    torque = centre * x
  elif x <= TURN_START:
    u = x - CENTRE_END
    torque = t1 + centre * u + (turn - centre) * u * u / (2 * width)
  else:
    torque = t2 + turn * (x - TURN_START)
  return math.copysign(torque, lateral_acceleration)


def lateral_accel_from_torque(torque: float, torque_params) -> float:
  centre, turn = _slopes(torque_params.latAccelFactor)
  width, t1, t2 = _knees(centre, turn)
  y = abs(float(torque))
  if y <= t1:
    x = y / centre
  elif y <= t2:
    k = (turn - centre) / width
    if k < 1e-12:
      u = (y - t1) / centre
    else:
      u = (-centre + math.sqrt(centre * centre + 2 * k * (y - t1))) / k
    x = CENTRE_END + u
  else:
    x = TURN_START + (y - t2) / turn
  return math.copysign(x, torque)
