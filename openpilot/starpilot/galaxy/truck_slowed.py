"""What slowed the truck on one drive: the pads, the air and the tires, the engine without fuel, the exhaust brake. For the drive report.
Only for looking: nobody is graded, nothing here ever alerts.

Every moment counts in which something takes speed away: brakes on, no fuel, or the truck pushing the engine. What each part takes comes from the truck's
own messages (brake pressure, torque, gear, speed) and seven fixed numbers, found on half of the recorded drives up to 1 Jan 2027. On the 40 others the
share of the pads was checked against what the truck really lost, with the slope taken out: 38 within 5 points of 100, nine out of ten within 2.7.
For a single stop that isn't good enough, so there is none of it here. Energy for each kilogram of the truck, so the weight doesn't matter. Of a trailer
only what the truck does is seen, not its own brakes and its wind.
"""

from functools import lru_cache
import json
from statistics import quantiles

from openpilot.starpilot.galaxy.truck_live import LITERS_PER_GALLON, TRUCK_BUS


SPEED, GEAR = 0x11c, 0x2a8
FRESH_NS = 1_000_000_000
MPS_PER_MPH, NM_PER_LBFT = .44704, 1.3558179
LONGEST_STEP_S = 1.0
# Pads, for each thousand of the pressure: more with it at first, a little less at high pressure and at speed
PADS, PADS_MORE, PADS_FAST, FAST_MPS = 1.3388, -.0799, -.1385, 12.0
ENGINE = .5568  # of the push back that its torque makes by the gears
ROLLING, AIR = .1679, .1455  # m/s2, and for a thousand of the speed squared
KG, AXLE, TIRE_M = 3700.0, 3.73, .4235
GEARS = (3.231, 1.837, 1.410, 1.0, .816, .625)
LEAST_PRESSURE, NO_FUEL, EXHAUST_NM, MOVING_MPS = 40, .3, -135, 1.0
PARTS = ('pads', 'air', 'engine', 'exhaust')


class Slowed:
  NEWEST = {SPEED: 2, GEAR: 3}

  def __init__(self):
    self.newest: dict[int, tuple[int, bytes]] = {}
    self.sums = [[0.0] * len(PARTS), [0.0] * len(PARTS)]  # with tow/haul off and on

  def look(self, latest):
    self.newest = {address: latest[key] for address in self.NEWEST if (key := (TRUCK_BUS, address)) in latest}

  def _data(self, stamp, address) -> bytes | None:
    at, data = self.newest.get(address, (-FRESH_NS, b''))
    return data if len(data) >= self.NEWEST[address] and 0 <= stamp - at <= FRESH_NS else None

  def sample(self, stamp, step, speed, gallons, values, power):
    if not 0 < step <= LONGEST_STEP_S or speed is None or values['gear'] != 'D' or (mps := speed * MPS_PER_MPH) <= MOVING_MPS:
      return
    pressing, gear, torque = self._data(stamp, SPEED), self._data(stamp, GEAR), values['torqueLbFt']
    if pressing is None or torque is None or gear is None or not 1 <= gear[2] >> 4 <= len(GEARS):
      return
    pressure, newton_meters = (pressing[0] & 15) << 8 | pressing[1], torque * NM_PER_LBFT
    no_fuel = gallons is not None and gallons * LITERS_PER_GALLON * 3600 / step < NO_FUEL
    if pressure <= LEAST_PRESSURE and newton_meters >= 0 and not no_fuel:
      return
    way, sums = mps * step, self.sums[bool(values['towHaul'])]
    if pressure > LEAST_PRESSURE:
      thousands = pressure / 1000
      sums[0] += way * thousands * (PADS + PADS_MORE * thousands + PADS_FAST * (mps - FAST_MPS) / 10)
    sums[1] += way * (ROLLING + AIR * mps * mps / 1000)
    held = ENGINE * max(0.0, -newton_meters) * GEARS[(gear[2] >> 4) - 1] * AXLE / TIRE_M / KG
    sums[3 if values['exhaustBrake'] and newton_meters < EXHAUST_NM and no_fuel else 2] += way * held

  def result(self) -> list | None:
    """Joules for each kilogram, in the order of PARTS, with tow/haul off and on. They can be added to those of other drives."""
    return [[round(value) for value in sums] for sums in self.sums] if any(map(any, self.sums)) else None


# ---- For the report

LEAST_MILES, LEAST_DRIVES, NEAREST = 2.0, 10, 100  # of a drive, before there is a usual range, and looked at for it
MOST = 1e9


@lru_cache(maxsize=512)  # the same text as long as nobody has written the drive again, and a page asks every minute
def parse_slowed(text: str | None) -> tuple[tuple[float, ...], ...] | None:
  """Out of a drive's text in the trip log: joules for each kilogram with tow/haul off and on. None for a drive that was read before there were any."""
  try:
    value = json.loads(text)['slowed'] if text else None
    sides = tuple(tuple(own) for own in value) if value is not None else ()
  except (ValueError, TypeError, KeyError, RecursionError):
    return None
  right = len(sides) == 2 and all(len(own) == len(PARTS) and all(type(number) in (int, float) and 0 <= number <= MOST for number in own) for own in sides)
  return sides if right and sum(map(sum, sides)) > 0 else None


def percents(sides) -> dict[str, int]:
  """Whole ones that make a hundred together."""
  own = [sum(pair) for pair in zip(*sides, strict=True)]
  exact = [100 * value / sum(own) for value in own]
  whole = [int(value) for value in exact]
  for index in sorted(range(len(own)), key=lambda index: whole[index] - exact[index])[:100 - sum(whole)]:
    whole[index] += 1
  return dict(zip(PARTS, whole, strict=True))


def slowed(chosen: dict, trips: list[dict]) -> dict | None:
  """What slowed the truck on one drive, and how much of it the pads did on the other drives without tow/haul. None: nobody knows."""
  if (own := parse_slowed(chosen['truck'])) is None:
    return None
  result = {'needed': LEAST_MILES, 'percent': None, 'tow': sum(own[1]) > 0, 'usual': None}
  if (chosen['miles'] or 0) < LEAST_MILES:
    return result
  place, others = trips.index(chosen), []
  for index in sorted((index for index in range(len(trips)) if index != place), key=lambda index: abs(index - place)):
    if (trips[index]['miles'] or 0) >= LEAST_MILES and (sides := parse_slowed(trips[index]['truck'])) is not None and not sum(sides[1]):
      others.append(100 * sides[0][0] / sum(sides[0]))
      if len(others) == NEAREST:
        break
  tenths = quantiles(others, n=10, method='inclusive') if len(others) >= LEAST_DRIVES else None
  return result | {'percent': percents(own), 'usual': tenths and [round(tenths[0]), round(tenths[-1])]}
