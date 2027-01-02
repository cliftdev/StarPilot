"""How much the truck weighs, alone and with whatever is behind it, from how hard the engine pushes and how the truck answers. For the trailer's page and
the Towing log. Only for looking: nothing here ever alerts, and it knows nothing of what may be towed.

Push at the wheels = torque of the engine x gear x axle, less a usual loss. The comma's own accelerometer feels what that does to the truck, uphill too:
it can't tell a climb from speeding up, and for the weight both are the same. Pounds are how much more push there is for how much more the truck feels.

Only whole seconds that are clean count: over 25 mph, converter locked, no gear change around, no brakes, the wheel about straight, and not while the
exhaust brake holds. Each is taken against the clean ones of the minute before and after it. So whatever stays the same for a minute falls out: wind,
tires, the lean of the sensor. The drag of the air follows the speed and is found beside the weight, so a tall trailer isn't taken for a heavy one.

Tried on 90 recorded drives, the method chosen on half of them. On the other half the truck alone weighed 8,333 lb in the middle, nine out of ten drives
within 371, and every drive of 8 miles or more had a number. That level comes from the rated gears alone and has never been on a scale. Trailers of a
known weight were only made up, by adding their push to drives of the truck alone: see OFF. Slow roads make it about 400 lb more than the freeway, why
isn't known. The pitch of the road instead of the accelerometer doesn't work (nine out of ten within 1,100 lb), nor does every tenth look at the sensor.
"""

from collections import deque
import math
from statistics import NormalDist, median

import numpy as np

from openpilot.starpilot.galaxy.truck_live import TRUCK_BUS


STEERING, SPEED, GEAR = 0x102, 0x11c, 0x2a8
STRAIGHT_DEG, CENTER_DEG = 40, 3.2  # the wheel stands that far right when the lifted truck drives straight, as in carstate
FRESH_NS = 500_000_000
TURNS = {3: 12.05, 4: 8.542, 5: 6.973, 6: 5.338}  # of the engine for a meter, in radians: measured, and the rated gears with an axle of 3.73
KEPT = {3: .90, 4: .92, 5: .90, 6: .89}  # of the engine's push by the time it is at the wheels: usual, not measured here
ENGINE_KGM2, WHEELS_KG = 1.5, 137.0  # what turns has to be sped up as well
LOCKED, LOOSE, LEAST_MPS, LEAST_NM, NO_BRAKES, NO_TRAVEL = .01, .025, 11.0, 30, 3, 5  # LOOSE: a single look, LOCKED: the whole second
NM_PER_LBFT, MPS_PER_MPH, LB_PER_KG = 1.3558179, .44704, 2.20462
# Samples, ten a second. A second counts when the gear was the same from 1.5 s before it until 1 s after it.
SECOND, BEFORE, LINE = 10, 15, 36
LONGEST_STEP_S = .2
AROUND_S = 60.0
# Single odd seconds count less the farther they are off (Huber). For that some hundred are kept as they are. Older ones only as sums.
OPEN, FOLDED, ROUNDS, ODD = 300, 150, 15, 1.5
PIECE_S, PIECES = 30.0, 48  # for how far chance can move it: the same without one piece after the other
SIDES = ('alone', 'tow')  # by the button of tow/haul


def solve(sums) -> tuple[float, float] | None:
  """Tonnes, and the drag for the speed squared."""
  xx, xz, zz, xy, zy = sums[:5]
  size = xx * zz - xz * xz
  if size > 1e-6 * xx * zz > 0:
    return (zz * xy - xz * zy) / size, (xx * zy - xz * xy) / size
  return (xy / xx, 0.0) if xx > 0 else None


def products(rows: np.ndarray, weights: np.ndarray) -> np.ndarray:
  x, z, y = rows.T
  return np.array([x * x, x * z, z * z, x * y, z * y]) * weights


class Weight:
  NEWEST = {STEERING: 2, SPEED: 4, GEAR: 3}

  def __init__(self):
    self.newest: dict[int, tuple[int, bytes]] = {}
    self.felt = [0.0, 0]  # by the accelerometer since the last sample
    self.line: deque[tuple] = deque(maxlen=LINE)
    self.torque = None  # at the last sample
    self.turn = 0
    # For both sides of SIDES: the clean seconds of the last two minutes (time, felt, push, speed squared), and how many of them are in the next list already.
    self.around: list[deque[tuple[float, float, float, float]]] = [deque(), deque()]
    self.done = [0, 0]
    self.open: list[list[tuple[float, float, float, float]]] = [[], []]  # time, and the three against the minutes around
    self.pieces: list[list[list[float]]] = [[], []]  # until when, and five sums
    self.piece_s = [PIECE_S, PIECE_S]
    self.seconds = [0, 0]

  def look(self, latest):
    self.newest = {address: latest[key] for address in self.NEWEST if (key := (TRUCK_BUS, address)) in latest}

  def motion(self, at, kind, x, y, z):
    if kind == 'accelerometer':
      self.felt[0] -= z
      self.felt[1] += 1

  def _data(self, stamp, address) -> bytes | None:
    at, data = self.newest.get(address, (-FRESH_NS, b''))
    return data if len(data) >= self.NEWEST[address] and 0 <= stamp - at <= FRESH_NS else None

  def sample(self, stamp, step, speed, gallons, values, power):
    (felt, count), self.felt = self.felt, [0.0, 0]
    if not 0 < step <= LONGEST_STEP_S:
      self.line.clear()
      self.turn, self.torque = 0, values['torqueLbFt']
      return
    rpm, now, gear = values['engineRpm'], values['torqueLbFt'], self._data(stamp, GEAR)
    # Between the two samples, as long as the sensor was heard for. By the torque at its end alone two tows weighed 200 lb less.
    torque, self.torque = now if now is None or self.torque is None else (now + self.torque) / 2, now
    number = gear[2] >> 4 if gear is not None and values['gear'] == 'D' else 0
    mps = (speed or 0.0) * MPS_PER_MPH
    clean = count > 0 and number in TURNS and mps > LEAST_MPS and rpm is not None and torque is not None and values['towHaul'] is not None and \
      abs(rpm * math.pi / 30 / mps / TURNS[number] - 1) < LOOSE and (not values['exhaustBrake'] or torque * NM_PER_LBFT > LEAST_NM) and self._free(stamp)
    self.line.append((stamp / 1e9, mps, number, clean, torque, felt / count if clean else 0.0, bool(values['towHaul']), rpm))
    self.turn += 1
    if len(self.line) == LINE and self.turn % SECOND == 0:
      self._second()

  def _free(self, stamp) -> bool:
    """Neither brakes nor a turn."""
    steering, brakes = self._data(stamp, STEERING), self._data(stamp, SPEED)
    return steering is not None and brakes is not None and ((brakes[0] & 15) << 8 | brakes[1]) < NO_BRAKES and \
      (brakes[2] << 8 | brakes[3]) <= NO_TRAVEL and abs(((steering[0] & 63) << 8 | steering[1]) * .5 - 2048 + CENTER_DEG) < STRAIGHT_DEG

  def _second(self):
    line = list(self.line)
    second = line[BEFORE:BEFORE + SECOND]
    now, gear = second[SECOND // 2][0], second[0][2]
    for side in range(2):
      self._settle(side, now)
    if not all(look[3] for look in second) or any(look[2] != gear for look in line[1:]):
      return
    mean = lambda looks, column: sum(look[column] for look in looks) / SECOND  # noqa: E731
    if abs(mean(second, 7) * math.pi / 30 / mean(second, 1) / TURNS[gear] - 1) >= LOCKED:
      return
    before, after = line[BEFORE - 5:BEFORE + 5], line[BEFORE + 5:BEFORE + 15]
    faster = (mean(after, 1) - mean(before, 1)) / (mean(after, 0) - mean(before, 0))
    push = mean(second, 4) * NM_PER_LBFT * TURNS[gear] * KEPT[gear] - (ENGINE_KGM2 * TURNS[gear] ** 2 + WHEELS_KG) * faster
    side = int(sum(look[6] for look in second) * 2 > SECOND)
    self.around[side].append((now, mean(second, 5), sum(look[1] ** 2 for look in second) / SECOND / 100, push / 1000))
    self.seconds[side] += 1

  # ---- Each second against the minutes around it

  def _against(self, side, index) -> tuple[float, float, float, float]:
    at = self.around[side][index][0]
    near = [item for item in self.around[side] if abs(item[0] - at) <= AROUND_S]
    own = self.around[side][index]
    return at, *(own[column] - sum(item[column] for item in near) / len(near) for column in (1, 2, 3))

  def _settle(self, side, now):
    around = self.around[side]
    while self.done[side] < len(around) and around[self.done[side]][0] < now - AROUND_S - 1:
      self.open[side].append(self._against(side, self.done[side]))
      self.done[side] += 1
    while around and around[0][0] < now - 2 * AROUND_S - 2 and self.done[side]:
      around.popleft()
      self.done[side] -= 1
    if len(self.open[side]) >= OPEN:
      weights = self._fit(side, self.open[side])[1]
      self._fold(side, self.pieces[side], self.open[side][:FOLDED], weights[:FOLDED])
      del self.open[side][:FOLDED]

  def _fit(self, side, seconds) -> tuple[tuple[float, float], np.ndarray]:
    rows = np.array(seconds)[:, 1:]
    old = np.sum([piece[1:] for piece in self.pieces[side]], axis=0) if self.pieces[side] else np.zeros(5)
    weights, found = np.ones(len(rows)), (0.0, 0.0)
    for _ in range(ROUNDS):
      found = solve(old + products(rows, weights).sum(axis=1)) or (0.0, 0.0)
      left = rows[:, 2] - rows[:, 0] * found[0] - rows[:, 1] * found[1]
      usual = 1.4826 * float(np.median(np.abs(left - np.median(left)))) + 1e-9
      weights = 1 / np.maximum(1, np.abs(left) / (ODD * usual))
    return found, weights

  def _fold(self, side, pieces, seconds, weights):
    for (at, *row), weight in zip(seconds, weights.tolist(), strict=True):
      if not pieces or at >= pieces[-1][0]:
        pieces.append([at + self.piece_s[side], 0.0, 0.0, 0.0, 0.0, 0.0])
      for index, value in enumerate(products(np.array([row]), np.array([weight]))[:, 0].tolist()):
        pieces[-1][index + 1] += value
    if len(pieces) > PIECES:
      pieces[:] = [[pair[-1][0], *(sum(values) for values in zip(*(piece[1:] for piece in pair), strict=True))]
                   for pair in (pieces[index:index + 2] for index in range(0, len(pieces), 2))]
      self.piece_s[side] *= 2

  def _side(self, side) -> list | None:
    seconds = self.open[side] + [self._against(side, index) for index in range(self.done[side], len(self.around[side]))]
    pieces = [piece[:] for piece in self.pieces[side]]
    if not seconds or self.seconds[side] < 20:
      return None
    own = self.piece_s[side]
    self._fold(side, pieces, seconds, self._fit(side, seconds)[1])
    self.piece_s[side] = own
    total = [sum(values) for values in zip(*(piece[1:] for piece in pieces), strict=True)]
    if (found := solve(total)) is None:
      return None
    others = [other[0] for piece in pieces if (other := solve([whole - part for whole, part in zip(total, piece[1:], strict=True)])) is not None]
    middle = sum(others) / len(others) if others else found[0]
    off = math.sqrt((len(others) - 1) / len(others) * sum((other - middle) ** 2 for other in others)) if len(others) >= 4 else None
    return [self.seconds[side], *(round(value, 3) for value in total), None if off is None else round(off * 1000 * LB_PER_KG)]

  def result(self) -> dict:
    """For each side: clean seconds, five sums that can be added to those of other drives, and how many pounds chance can move it. A side with next to
    nothing is left out, so a drive without any can still be told from one that was read before there was this."""
    return {name: one for side, name in enumerate(SIDES) if (one := self._side(side)) is not None}


def pounds(sums) -> float | None:
  """Out of the sums of a drive, or of several added up."""
  found = solve(sums)
  return None if found is None else found[0] * 1000 * LB_PER_KG


# ---- For the pages

ENOUGH_S, ENOUGH_MILES = 240, 6  # clean seconds for a number, and about how many miles have them: nine out of ten drives alone within 6.5
ALONE_DRIVES, NEAREST = 5, 60  # of the truck alone before there is a usual weight, and at most so many: the ones closest in time
# Made-up trailers on drives of the truck alone: nine out of ten numbers were within so much, on the worse half of the drives. In pounds.
OFF = ((3000, 800), (6000, 1200), (10_000, 1600))
NINE_OF_TEN = 1.645  # standard deviations
ONE_IN_TWENTY = .05
TOGETHER_S = 12 * 3600  # drives with a shorter break between them are one tow
LIMITS = ((0, 1e6), (0, 1e7), (-1e7, 1e7), (0, 1e9), (-1e7, 1e7), (-1e8, 1e8))


def parse_weight(value) -> dict | None:
  """The sums of a drive as they stand in the trip log, for each side None without them. Nothing at all for a drive that was read before there were any."""
  if not isinstance(value, dict):
    return None
  result = {}
  for name in SIDES:
    one = value.get(name)
    right = isinstance(one, list) and len(one) == 7 and all(type(number) in (int, float) for number in one[:6]) and \
      all(low <= number <= high for number, (low, high) in zip(one, LIMITS, strict=False)) and (one[6] is None or type(one[6]) is int and one[6] >= 0)
    result[name] = one if right and pounds(one[1:6]) is not None else None
  return result


def _sums(trips, side) -> list[list]:
  return [trip['facts']['weight'][side] for trip in trips if trip['facts']['weight'] is not None and trip['facts']['weight'][side] is not None]


def within(trailer: float) -> float:
  """How many pounds a trailer can be off."""
  for (light, narrow), (heavy, wide) in zip(OFF, OFF[1:], strict=False):
    if trailer < heavy:
      return narrow + (wide - narrow) * max(0.0, trailer - light) / (heavy - light)
  return trailer * OFF[-1][1] / OFF[-1][0]


def _each(own: list[list], trailer: float) -> np.ndarray:
  """How many pounds each drive by itself can be off: a short one more, and one that says itself that it scatters. Pieces of 20 to 400 seconds of recorded
  drives of the truck alone: at least 88 of 100 were within it, for made-up trailers too."""
  return np.array([max(within(trailer) * math.sqrt(max(1.0, ENOUGH_S / one[0])), NINE_OF_TEN * (one[6] or 0)) for one in own])


def _one_load(each: np.ndarray, off: np.ndarray) -> bool:
  """Whether chance alone can put the drives as far apart as they are. The more drives, the farther the two farthest ones: each pair gets its share of the
  one case in twenty in which this is wrong for a trailer that never changes."""
  pairs = len(each) * (len(each) - 1)
  if not pairs:
    return True
  return bool(np.max(np.abs(each[:, None] - each) / np.hypot(off[:, None], off)) * NINE_OF_TEN <= NormalDist().inv_cdf(1 - ONE_IN_TWENTY / pairs))


def _ends(own: list[list], each: np.ndarray) -> tuple[int, int]:
  """The lightest and the heaviest drive. One that is too short for a number of its own only when the others are out of its reach."""
  enough = [index for index, one in enumerate(own) if one[0] >= ENOUGH_S] or list(range(len(own)))
  low, high = min(enough, key=lambda index: each[index]), max(enough, key=lambda index: each[index])
  for index in np.argsort([-one[0] for one in own], kind='stable').tolist():
    off = _each([own[index]], each[index])[0]
    if each[index] > each[high] + off:
      high = index
    elif each[index] < each[low] - off:
      low = index
  return low, high


def weighed(towed: list[dict], alone: list[dict]) -> dict | None:
  """What these drives with tow/haul on weigh together and without the truck. alone: all drives of the truck alone. None: none of them was read for it.
  The pounds are None with too little. One load that explains every drive gives trailer, or light: the most that a trailer can be which the scatter hides.
  Else there is no single number, only low and high, from the lightest drive to the heaviest."""
  own = _sums(towed, 'tow')
  if all(trip['facts']['weight'] is None for trip in towed):
    return None
  seconds = sum(one[0] for one in own)
  result = {'seconds': seconds, 'needed': ENOUGH_S, 'miles': ENOUGH_MILES, 'together': None, 'alone': None, 'trailer': None, 'within': None, 'light': None,
            'low': None, 'high': None, 'drives': len(own)}
  middle = towed[len(towed) // 2]['when']
  near = sorted((trip for trip in alone if any(one[0] >= ENOUGH_S for one in _sums([trip], 'alone'))), key=lambda trip: abs(trip['when'] - middle))[:NEAREST]
  if len(near) >= ALONE_DRIVES:
    result['alone'] = round(median(pounds(one[1:6]) for one in _sums(near, 'alone')), -2)
  if seconds < ENOUGH_S or result['alone'] is None:
    return result
  together = pounds([sum(values) for values in zip(*(one[1:6] for one in own), strict=True)])
  trailer = round(together, -2) - result['alone']
  each = np.maximum(0, np.array([pounds(one[1:6]) for one in own]) - result['alone'])  # a trailer can't weigh less than nothing
  up = lambda value: math.ceil(value / 100) * 100  # noqa: E731
  if not _one_load(each, _each(own, trailer)):
    ends = {end: round(float(each[end]), -2) for end in _ends(own, each)}
    result |= {'low': min(ends.values()), 'high': max(ends.values()), 'within': up(max(float(_each([own[end]], lb)[0]) for end, lb in ends.items()))}
  else:
    # A drive's own scatter. Without it nobody knows, and then there isn't much of that drive. And no drive that is enough by itself may say anything else.
    chance = math.sqrt(sum((one[1] * (one[6] or 0)) ** 2 for one in own)) / sum(one[1] for one in own)
    off = up(max(within(trailer), 2 * chance, *(abs(pound - max(0, trailer)) for pound, one in zip(each.tolist(), own, strict=True) if one[0] >= ENOUGH_S)))
    light = trailer <= off
    result |= {'together': round(together, -2), 'trailer': None if light else trailer, 'within': off, 'light': max(off, trailer + off) if light else None}
  return {key: None if value is None else int(value) for key, value in result.items()}


def with_last(towed: list[dict], alone: list[dict], tow: list[dict]) -> dict | None:
  """weighed, and when one load doesn't explain it, last: what the last tow weighs, else the last drive by itself. tow: the drives of the last tow."""
  result = weighed(towed, alone)
  if result is None or result['low'] is None:
    return result and result | {'last': None}
  for drives in (tow, tow[-1:]):
    last = weighed(drives, alone)
    if last is not None and last['within'] is not None and last['low'] is None:
      break
  return result | {'last': {'day': tow[-1]['day'].isoformat(), 'tow': len(drives) == len(tow), **{
    key: last and last[key] for key in ('trailer', 'within', 'light')}}}


def or_none(make, *values):
  """The pages these numbers stand on are about more than them: a mistake here never costs the page."""
  try:
    return make(*values)
  except Exception:
    return None


def last_tow(trips: list[dict], towed: list[dict], behind) -> list[dict]:
  """The newest drive with tow/haul on and those right before it, with the same trailer and without a drive of the truck alone between them."""
  names, found = {trip['id'] for trip in towed}, []
  for trip in reversed(trips):
    if trip['id'] not in names:
      if found and trip['miles'] >= 1:
        break
    elif found and (found[-1]['when'] - trip['when'] - (trip['seconds'] or 0) > TOGETHER_S or behind.get(trip['id']) != behind.get(found[-1]['id'])):
      break
    else:
      found.append(trip)
  return found[::-1]
