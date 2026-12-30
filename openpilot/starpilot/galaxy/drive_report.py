"""The report of one recorded drive of the Ram 2500 HD: who drove when, where the driver stepped in, and how calm the steering was.

The trip log's reader feeds it. It keeps a few numbers per hundredth of a second (a third of a megabyte a minute) and works
them out minute by minute. A minute is settled as soon as the three after it are there. After that only what was found in
it is kept, so the report of a long drive is ready a moment after its last second. Whether a drive is read in one go or
in pieces makes no difference to any number.

What is measured and what is an estimate:
- Miles, buttons, pedals and who had the pedals come from the truck, see trip_summary.SIGNALS.
- Why the driver took the wheel is an estimate from how the wheel moved just before. Checked on 172 pushes in 39 drives
  against a list made separately from the same recordings: 68 of 74 swings and 13 of 14 cut curves agree. 66 have no reason.
- Calm is an estimate, and nobody has confirmed yet that it matches what the driver feels: how much the truck swayed at
  0.2 to 0.7 Hz on straight road with the hands off, against the driver's own hands at the same speed. It follows the
  steering wheel's own sensor (0.95). The driver's own drives differ among themselves from 0.72 to 1.29, hence the limits.
No position is read or kept.
"""

from array import array
from bisect import bisect_right
from collections import Counter
from functools import lru_cache
import json

import numpy as np


HZ = 100
MPH = 2.23694
BUTTONS, LANE_BUTTON = 0x23a, 0x28a
SLOW_MPH = 36.0  # the steering box takes no torque below about 35 mph, so there the driver steers. Nobody took over and nothing failed.
SLOW_END_MPH = 36.5
SLOW_NAMES = frozenset(('belowSteerSpeed', 'steerTempUnavailable', 'steerTempUnavailableSilent'))  # what openpilot may say then
# In the strip: 0 the driver, 1 the driver below 36 mph or the truck's cruise, 2 openpilot, 3 not recorded

PUSH, HOLD = 120.0, 60.0  # the wheel's torque sensor. openpilot itself takes 120 for the driver steering
LIMIT = .97  # share of the most torque the steering box accepts
SWING_DEG = 8.0
CURVE, STRAIGHT = .5, .3  # m/s^2 to the side
SWAYED = .15  # m/s^2 over eight seconds. The driver's own hands pass it in less than one of a hundred

PART_S, BEFORE_S, AFTER_S = 60, 60, 180  # worked out at once, and how far it looks to both sides
SLACK_S = 5
CELLS, MAX_PLACES, MAX_WINDOWS = 1200, 150, 200
KINDS = frozenset(('carState', 'carOutput', 'gyroscope', 'accelerometer', 'modelV2', 'radarState', 'onroadEvents', 'initData'))

MORE, CALMER = 1.3, .7  # outside of what the driver's own hands do from drive to drive
MIN_CALM_S, MIN_OWN_S, OWN_S = 120, 240, 900  # of straight road: to judge a drive, and the driver's own at that speed: at least, and looked at
UNEVEN = 1.8
WINDOW_S, MIN_WINDOW_S = 10, 4
FAST_MPH = 60.0


def _runs(mask):
  edges = np.flatnonzero(np.diff(np.concatenate(([0], np.asarray(mask, np.int8), [0]))))
  return [(int(start), int(end)) for start, end in zip(edges[::2], edges[1::2], strict=True)]


def _mean(values, count):
  """Running mean over an odd number of samples, the ends repeated."""
  half = count // 2
  total = np.concatenate(([0.0], np.cumsum(np.concatenate((np.full(half, values[0]), values, np.full(half, values[-1]))))))
  return (total[count:] - total[:-count]) / count


def _near(mask, count):
  """Within so many samples of a true one."""
  total = np.concatenate(([0], np.cumsum(mask)))
  index = np.arange(len(mask))
  return total[np.minimum(index + count + 1, len(mask))] > total[np.maximum(index - count, 0)]


def _closed(mask, gap):
  """Without its holes of up to so many samples."""
  mask = np.array(mask, bool)
  for start, end in _runs(~mask):
    if start > 0 and end < len(mask) and end - start <= gap:
      mask[start:end] = True
  return mask


def _sway(values):
  """The part at 0.2 to 0.7 Hz: a second-order Butterworth band, forward and back."""
  pad = min(len(values) - 1, 20 * HZ)
  if pad < 1:
    return np.zeros(len(values))
  padded = np.concatenate((2 * values[0] - values[pad:0:-1], values, 2 * values[-1] - values[-2:-pad - 2:-1]))
  low, high = (np.tan(np.pi * edge / HZ) for edge in (.2, .7))
  spectrum = np.fft.rfft(padded)
  angle = np.tan(np.pi * np.arange(1, len(spectrum)) / len(padded))
  spectrum[0] = 0
  spectrum[1:] /= 1 + ((angle * angle - low * high) / ((high - low) * angle)) ** 4
  return np.fft.irfft(spectrum, len(padded))[pad:pad + len(values)]


class _Series:
  """Rows of numbers with their times, a few bytes each."""

  def __init__(self, width, kind='f'):
    self.width, self.times, self.rows = width, array('d'), array(kind)

  def add(self, seconds, *row):
    self.times.append(seconds)
    self.rows.extend(row)

  def arrays(self):
    times = np.array(self.times, np.float64)  # copies: an array can't grow while numpy looks at it
    rows = np.array(self.rows, self.rows.typecode).reshape(-1, self.width)
    if len(times) > 1 and np.any(np.diff(times) < 0):
      order = np.argsort(times, kind='stable')
      return times[order], rows[order]
    return times, rows

  def forget(self, before):
    """Everything older, except the last row of it: that one still holds."""
    if (count := bisect_right(self.times, before) - 1) > 0:
      del self.times[:count], self.rows[:count * self.width]


def _held(moments, times, values, otherwise=0.0):
  """The last value before each moment."""
  if not len(times):
    return np.full(len(moments), otherwise, dtype=float)
  index = np.searchsorted(times, moments, side='right') - 1
  return np.where(index >= 0, values[np.maximum(index, 0)], otherwise)


class _Found:
  """What the minutes so far came to."""

  def __init__(self):
    self.minutes = 0
    self.events: list[dict] = []
    self.windows: dict[str, list] = {'openpilot': [], 'you': []}
    # Of each second: how many hundredths of it who steered and who had the pedals (four states each), and the speed at its beginning.
    self.states, self.speeds = bytearray(), array('H')

  def copy(self):
    other = _Found()
    other.minutes, other.states, other.speeds = self.minutes, self.states[:], self.speeds[:]
    other.events, other.windows = [dict(event) for event in self.events], {who: rows[:] for who, rows in self.windows.items()}
    return other


class DriveReport:
  """Fed with events in log order. settle() now and then, result() at any time."""

  def __init__(self):
    self.found = _Found()
    self.level = _Series(7)  # each second: speed, gyro, accelerometer
    self.car, self.flags = _Series(3), _Series(1, 'B')
    self.sent, self.gyro, self.accelerometer = _Series(2), _Series(3), _Series(3)
    self.lanes, self.lead, self.pedals = _Series(7), _Series(1), _Series(1, 'B')
    # Each since when: why openpilot must stop, and whether the attention alarm keeps it from starting; a button that ends the
    # cruise or the steering is held; openpilot is switching the truck's cruise off.
    self.reasons: list[tuple[float, frozenset, bool]] = []
    self.buttons: list[tuple[float, bool]] = []
    self.cancels: list[tuple[float, bool]] = []
    self.held: dict[int, bool] = {}
    self.steering = False
    self.software = None
    self.skipped = 0

  def add(self, kind, stamp, event):
    at = stamp / 1e9
    if kind == 'carState':
      car = event.carState
      self.car.add(at, car.vEgo, car.steeringAngleDeg, car.steeringTorque)
      self.flags.add(at, car.steeringPressed | (car.leftBlinker or car.rightBlinker) << 1 | car.brakePressed << 2 | car.gasPressed << 3 |
                     car.cruiseState.enabled << 4)
    elif kind == 'carControl':
      control = event.carControl
      self.steering = bool(control.latActive)
      if (cancel := bool(control.cruiseControl.cancel)) != bool(self.cancels and self.cancels[-1][1]):
        self.cancels.append((at, cancel))
    elif kind == 'carOutput':
      self.sent.add(at, abs(event.carOutput.actuatorsOutput.torque), self.steering)
    elif kind in ('gyroscope', 'accelerometer'):
      if kind == 'accelerometer':
        self.skipped = (self.skipped + 1) % 5  # only says where down is
        if self.skipped:
          return
      sensor = getattr(event, kind)
      which = sensor.which()
      if which in ('gyroUncalibrated', 'gyro', 'acceleration') and len(values := getattr(sensor, which).v) == 3:
        taken = sensor.timestamp / 1e9
        (self.gyro if kind == 'gyroscope' else self.accelerometer).add(taken if abs(taken - at) < .5 else at, *values)
    elif kind == 'modelV2':
      model = event.modelV2
      if len(lines := model.laneLines) == 4 and len(model.laneLineProbs) == len(model.laneLineStds) == 4:
        self.lanes.add(at, lines[1].y[0], lines[2].y[0], model.laneLineProbs[1], model.laneLineProbs[2], model.laneLineStds[1], model.laneLineStds[2],
                       model.meta.laneChangeState.raw)
    elif kind == 'radarState':
      lead = event.radarState.leadOne
      self.lead.add(at, lead.dRel if lead.present else np.nan)
    elif kind == 'onroadEvents':
      names = [(str(item.name), item.immediateDisable or item.softDisable) for item in event.onroadEvents]
      state = frozenset(name for name, ends in names if ends and name != 'pedalPressed'), any(name == 'tooDistracted' for name, _ in names)
      if not self.reasons or self.reasons[-1][1:] != state:
        self.reasons.append((at, *state))
    elif kind == 'initData' and self.software is None:
      self.software = str(event.initData.gitCommit)[:10] or None

  def button(self, stamp, address, data):
    """The truck's own message about the buttons on the wheel: cancel and the two for the cruise, or the one for lane keeping."""
    self.held[address] = bool(data[0] & 0xc1) if address == BUTTONS else bool(data[7] & 2)
    if (pressed := any(self.held.values())) != bool(self.buttons and self.buttons[-1][1]):
      self.buttons.append((stamp / 1e9, pressed))

  def who(self, stamp, pedals):
    """As trip_summary found it: 'you', 'cruise', 'openpilot' or None."""
    if not self.pedals.rows or self.pedals.rows[-1] != (pedals == 'openpilot'):
      self.pedals.add(stamp / 1e9, pedals == 'openpilot')

  @staticmethod
  def _between(states, start, end):
    """The states of a list like self.reasons from start to end, the one at start included."""
    first = max(bisect_right(states, start, key=lambda item: item[0]) - 1, 0)
    return [item for item in states[first:] if item[0] <= end]

  def _how(self, at, braking, own):
    """Who or what ended the steering or the cruise. own: with the cruise alone, openpilot can also have switched
    the truck's off. It does that too when the driver brakes or presses cancel: then it was the driver."""
    pressed = lambda start: any(held for _, held in self._between(self.buttons, at - start, at + .3))  # noqa: E731
    states = self._between(self.reasons, at - .6, at + .3)
    names = frozenset().union(*(names for _, names, _ in states))
    if any('istract' in name or 'nrespons' in name for name in names):
      return 'attention', names
    if names:
      return 'itself', names
    if own and not braking and not pressed(.3) and any(asked for _, asked in self._between(self.cancels, at - .1, at)):
      return 'attention' if any(locked for *_, locked in states) else 'itself', names
    return 'brake' if braking else 'button' if pressed(1.2) else 'unknown', names

  def _seconds(self, until):
    """Adds the seconds up to there to self.level: their means."""
    begin = len(self.level.times)
    if until <= begin:
      return
    edges = self.first + np.arange(begin, until + 1)
    means = []
    for series in (self.car, self.gyro, self.accelerometer):
      times, rows = series.arrays()
      total = np.concatenate((np.zeros((1, series.width)), np.cumsum(rows, axis=0, dtype=float)))
      place = np.searchsorted(times, edges)
      with np.errstate(invalid='ignore'):
        means.append((total[place[1:]] - total[place[:-1]]) / np.diff(place)[:, None])
    for second, row in enumerate(np.concatenate((means[0][:, :1], *means[1:]), axis=1).tolist(), begin):
      self.level.add(second, *row)

  def _upright(self, until):
    """Which way is down for the comma, and what its gyro says while the truck stands, from the drive up to there.
    It leans back about 5 degrees, so its own yaw also feels the cab rock."""
    self._seconds(until)
    rows = np.asarray(self.level.arrays()[1][:until], float)
    rows = rows[np.isfinite(rows).all(axis=1)]
    speed, turn = rows[:, 0], rows[:, 1:4]
    straight = (speed > 15) & (np.abs(turn[:, 0] * speed) < 1.5)
    gravity = rows[straight, 4:].mean(axis=0) if straight.sum() >= 10 else np.array([.996, -.03, .087])
    gravity = gravity / np.linalg.norm(gravity)
    yaw = -(turn @ gravity)
    still = speed < .02
    picked = still if still.sum() >= 3 else straight
    return gravity, float(np.median(yaw[picked])) if picked.any() else 0.0

  def settle(self, first_ns: int):
    """Works out every minute that has all it looks at, and forgets what no later one needs."""
    self.first = first_ns / 1e9
    while self.car.times and self.car.times[-1] - self.first >= (self.found.minutes + 1) * PART_S + AFTER_S:
      begin = self.found.minutes * PART_S
      self._part(self.found, begin, begin + PART_S, begin + PART_S + AFTER_S)
      for series in (self.car, self.flags, self.sent, self.gyro, self.accelerometer, self.lanes, self.lead, self.pedals):
        series.forget(self.first + begin + PART_S - BEFORE_S - SLACK_S)

  def result(self, first_ns: int, miles: dict) -> dict | None:
    """The report up to now. first_ns: the moment from which a drive's minutes count."""
    self.settle(first_ns)
    if not self.car.times or not self.gyro.times:
      return None
    count = int((self.car.times[-1] - self.first) * HZ) + 1
    if not 10 * HZ < count < 24 * 3600 * HZ:
      return None
    level, found = len(self.level.times), self.found.copy()
    try:
      while found.minutes * PART_S * HZ < count:
        begin = found.minutes * PART_S
        self._part(found, begin, min(begin + PART_S, count / HZ), min(begin + PART_S + AFTER_S, count / HZ))
    finally:
      del self.level.times[level:], self.level.rows[level * self.level.width:]  # these seconds may not be whole yet
    found.events.sort(key=lambda event: event['t'])
    self._limits(found.events)
    hands = [event for event in found.events if event['kind'] == 'hands' and not event['lane']]
    ends = Counter(event['how'] for event in found.events if event['kind'] == 'end')
    step = max(1, -(-count // (HZ * CELLS)))
    states = np.frombuffer(bytes(found.states), np.uint8).reshape(-1, 2, 4).astype(int)
    strip: list[list[int]] = []
    for cell in np.add.reduceat(states, range(0, len(states), step)).argmax(axis=2).tolist():
      if strip and strip[-1][:2] == cell:
        strip[-1][2] += 1
      else:
        strip.append([*cell, 1])
    return {
      'miles': {key: round(value, 3) for key, value in miles.items()}, 'hands': len(hands), 'why': dict(Counter(event['why'] for event in hands)),
      'gas': sum(event['kind'] == 'gas' for event in found.events), 'brake': ends['brake'], 'itself': ends['itself'], 'attention': ends['attention'],
      'unknown': ends['unknown'], 'step': step, 'strip': strip, 'speed': found.speeds[::10 * step].tolist(), 'places': self._places(found.events)[:MAX_PLACES],
      'windows': {who: windows[::-(-len(windows) // MAX_WINDOWS) or 1] for who, windows in found.windows.items()}, 'software': self.software}

  def _part(self, found, opens, closes, seen):
    """Adds everything that begins between opens and closes to found. seen: how far it may look ahead. All in seconds of the drive."""
    gravity, bias = self._upright(int(seen))
    core, core_end, start, end = (round(value * HZ) for value in (opens, closes, max(0, opens - BEFORE_S), seen))
    at = self.first + np.arange(start, end) / HZ
    total = len(at)
    inside = slice(core - start, core_end - start)
    ours = lambda index: inside.start <= index < inside.stop  # noqa: E731
    add = lambda index, kind, **rest: found.events.append({'t': (start + index) / HZ, 'mph': int(round(speed[index] * MPH)), 'kind': kind, **rest})  # noqa: E731

    car_at, car = self.car.arrays()
    index = np.clip(np.searchsorted(car_at, at), 1, len(car_at) - 1)
    missing = (car_at[index] - car_at[index - 1] > .1) & (at > car_at[0])
    speed, torque = (np.interp(at, car_at, car[:, column]) for column in (0, 2))
    angle = _held(at, car_at, car[:, 1])
    flags = _held(at, car_at, self.flags.arrays()[1][:, 0]).astype(int)
    pressed, blinker, brake, gas, cruise = (flags >> bit & 1 == 1 for bit in range(5))
    sent_at, sent = self.sent.arrays()
    # The torque and whether openpilot steers come together, a hundred times a second.
    limit, steering = _held(at, sent_at, sent[:, 0]) > LIMIT, _closed((_held(at, sent_at, sent[:, 1]) > .5) & ~missing, 35)
    cruise = _closed(cruise, 5)

    turn_at, turn = self.gyro.arrays()
    yaw = -sum(share * np.interp(at, turn_at, turn[:, axis]) for axis, share in enumerate(gravity))
    aside = (yaw - bias) * speed  # to the right, m/s^2
    steady = _mean(aside, 301)

    lane_at, lane = self.lanes.arrays()
    changing, offset = np.zeros(total, bool), np.full(total, np.nan)
    if len(lane_at):
      picked = slice(max(0, int(np.searchsorted(lane_at, at[0])) - 60), int(np.searchsorted(lane_at, at[-1])) + 60)
      lane_at, lane = lane_at[picked], np.asarray(lane[picked], float)
    if len(lane_at) > 1:
      middle, width = (lane[:, 0] + lane[:, 1]) / 2, lane[:, 1] - lane[:, 0]
      good = (lane[:, 2:4] > .6).all(axis=1) & (lane[:, 4:6] < .3).all(axis=1) & (width > 2.6) & (width < 4.8)
      jumped = np.concatenate(([False], np.abs(np.diff(middle)) > .8)) & (lane[:, 2] > .3)
      changing = np.interp(at, lane_at, (_near(jumped, 40) | _near(lane[:, 6] > 0, 40)).astype(float)) > 0
      index = np.clip(np.searchsorted(lane_at, at, side='right') - 1, 0, len(lane_at) - 1)
      offset = np.where(good[index] & (np.abs(lane_at[index] - at) < .2), -middle[index], np.nan)
    change_asked = _held(at, lane_at, lane[:, 6]) > 0 if len(lane_at) else np.zeros(total, bool)

    has = _held(at, *(lambda times, rows: (times, rows[:, 0]))(*self.pedals.arrays())) > .5
    steer = np.where(missing, 3, np.where(steering, 2, np.where(speed * MPH < SLOW_MPH, 1, 0)))
    pedals = np.where(missing, 3, np.where(cruise, np.where(has, 2, 1), 0))
    for second in range(inside.start, inside.stop, HZ):
      for states in (steer, pedals):
        found.states += bytes(np.bincount(states[second:min(second + HZ, inside.stop)], minlength=4).tolist())
    found.speeds.extend(max(0, int(round(value * MPH))) for value in speed[inside][::HZ])

    steering_runs, cruise_runs = _runs(steering), _runs(cruise)
    since = np.full(total, 999.0)
    for begin, _ in steering_runs:
      if begin:
        since[begin:] = np.arange(total - begin) / HZ
    self._ends(add, ours, at, speed, steering_runs, cruise_runs, brake, missing)
    self._hands(add, ours, torque, angle, steady, offset, since, steering, steering_runs, change_asked, blinker)
    self._cruise(add, ours, at, speed, cruise, brake, gas, missing, pedals)
    for begin, stop in _runs(_closed(limit, 50) & steering):
      if stop - begin >= HZ and ours(begin):
        add(begin, 'limit', seconds=(stop - begin) / HZ)

    # Straight road without the driver's hands, blinker, lane change or brake. And the same with only his hands.
    straight = ~_near(missing, HZ) & (speed > 16.1) & ~_near(blinker, 3 * HZ) & ~changing & (np.abs(steady) < STRAIGHT) & ~_near(brake, HZ)
    sway = _sway(aside)
    power = sway * sway
    alone = straight & steering & ~_near(pressed, HZ) & (since > 3)
    for who, mask in (('openpilot', alone), ('you', straight & ~_near(steering, 2 * HZ))):
      for begin, stop in _runs(mask[inside]):
        if stop - begin >= MIN_WINDOW_S * HZ:
          edges = np.linspace(begin, stop, max(1, round((stop - begin) / (WINDOW_S * HZ))) + 1).astype(int) + inside.start
          found.windows[who] += [[int(b - a), int(round(float(power[a:b].mean()) * 1e7)), int(speed[a:b].mean() * MPH >= FAST_MPH)]
                                for a, b in zip(edges[:-1], edges[1:], strict=True)]
    known = _mean(alone.astype(float), 8 * HZ + 1)
    rough = np.sqrt(np.maximum(_mean(np.where(alone, power, 0.0), 8 * HZ + 1), 0) / np.maximum(known, .01))
    rough[(known < .75) | ~alone] = 0
    while rough.max() > SWAYED:
      peak = int(np.argmax(rough))
      if ours(peak):
        add(peak, 'sway')
      rough[max(0, peak - 12 * HZ):peak + 12 * HZ] = 0
    found.minutes += 1

  def _ends(self, add, ours, at, speed, steering_runs, cruise_runs, brake, missing):
    """How the steering and the cruise went off. Both within a moment are one ending, and so is one foot on the brake."""
    def ends(runs):  # not where the recording ends or has a hole
      return [end for _, end in runs if end < len(at) - 50 and not missing[end:end + 50].any()]
    steering, cruise = ends(steering_runs), ends(cruise_runs)
    braked = []
    for end in cruise:
      if any(-150 <= other - end <= HZ for other in steering):
        continue  # counted with the steering
      how, _ = self._how(at[end], brake[max(end - 60, 0):end + 30].any(), True)
      if how == 'brake':
        braked.append(end)
      if ours(end):
        add(end, 'end', what='cruise', how=how)
    for end in steering:
      both = any(-HZ <= other - end <= 150 for other in cruise)
      how, names = self._how(at[end], brake[max(end - 60, 0):end + (150 if both else 30)].any(), False)
      if not both and speed[end] * MPH < SLOW_END_MPH and names <= SLOW_NAMES:
        continue  # Below 36 mph the steering box takes nothing, and the cruise goes on. That is how this truck is: no takeover, no fault.
      if ours(end) and not (how == 'brake' and any(0 < end - other <= 3 * HZ for other in braked)):
        add(end, 'end', what='both' if both else 'steering', how=how)

  def _hands(self, add, ours, torque, angle, steady, offset, since, steering, steering_runs, change_asked, blinker):
    """Every time the driver turned the wheel while openpilot steered. Pushes less than two seconds apart are one."""
    push, wheel = np.abs(_mean(torque, 11)), _mean(angle, 11)
    found: list[list[int]] = []
    for begin, end in _runs((push > HOLD) & steering):
      if (push[begin:end] > PUSH).sum() < 20:
        continue
      if found and begin - found[-1][1] < 2 * HZ and steering[found[-1][1]:begin].all():
        found[-1][1] = end
        found[-1][2] += 1
      else:
        found.append([begin, end, 1])
    for begin, end, pushes in found:
      until = next((stop for _, stop in steering_runs if stop >= end - 5), len(steering)) - end
      if not ours(begin) or since[begin] < 3 or until < 1.5 * HZ:
        continue  # his hands at switching it on or off
      free = [abs(wheel[i + HZ] - wheel[i]) for i in range(max(begin - 270, 0), max(begin - HZ, 0)) if (push[i:i + HZ] < HOLD).mean() > .9]
      beside = offset[max(begin - 30, 0):begin + 10]
      beside = float(np.nanmean(beside)) if np.isfinite(beside).any() else None
      turn = float(steady[begin])
      outward = float(np.sign(torque[begin:begin + HZ].sum())) * turn > 0
      why = 'unknown'
      if pushes >= 5 and end - begin >= 5 * HZ:
        why = 'along'
      elif max(free, default=0) >= SWING_DEG:
        why = 'swing'
      if abs(turn) >= CURVE and beside is not None and beside * np.sign(turn) >= .2 and outward:
        why = 'cut'
      add(begin, 'hands', why=why, curve=abs(turn) >= CURVE, seconds=(end - begin) / HZ,
          lane=bool(change_asked[max(begin - 200, 0):end + 200].any() or blinker[max(begin - 300, 0):end + 200].any()))

  def _cruise(self, add, ours, at, speed, cruise, brake, gas, missing, pedals):
    """The gas over the cruise, and the cruise braking hard."""
    pull = np.gradient(_mean(speed, 41), 1 / HZ)
    owner = lambda index: 'openpilot' if pedals[index] == 2 else 'cruise'  # noqa: E731
    for begin, end in _runs(_closed(gas, 200) & cruise):
      if end - begin >= 30 and begin >= 60 and cruise[begin - 50:begin].all() and ours(begin):
        lost = float(speed[max(begin - 1000, 0):begin].max() - speed[begin]) * MPH
        add(begin, 'gas', seconds=(end - begin) / HZ, who=owner(begin - 20), slowed=bool(pull[max(begin - 500, 0):begin].min() <= -1 or lost >= 4))
    lead_at, lead = self.lead.arrays()
    last = -9999
    for begin, end in _runs(cruise & ~brake & ~gas & (_mean(pull, 21) < -1.0) & ~missing):
      if end - begin < 40 or begin < 100 or not cruise[begin - 100:begin].all():
        continue
      again, last = begin - last < 400, end
      if again or not ours(begin):
        continue
      gaps = np.asarray(lead[(lead_at > at[begin] - 3) & (lead_at < at[begin] + .5), 0], float)
      seen, cut_in = np.isfinite(gaps), False
      if len(gaps) > 5:
        cut_in = bool((np.nan_to_num(np.diff(gaps)) < -7.6).any() or (~seen[:-1] & seen[1:] & (np.nan_to_num(gaps[1:], nan=999) < 61)).any())
      add(begin, 'braked', who=owner(begin), ahead='cut in' if cut_in else 'car' if len(gaps) and seen.mean() >= .8 else 'none')

  @staticmethod
  def _limits(events):
    """His hands in a curve where the steering gave all it has: that is the reason, unless it cut the curve."""
    limits = [event for event in events if event['kind'] == 'limit']
    for event in events:
      if event['kind'] == 'hands' and event['why'] != 'cut' and event['curve'] and \
         any(limit['t'] - 3 <= event['t'] <= limit['t'] + limit['seconds'] + 3 for limit in limits):
        event['why'] = 'limit'

  @staticmethod
  def _places(events):
    """The list on the page: moments in order, the same one again within a minute as one line."""
    hands = [event for event in events if event['kind'] == 'hands']
    lines: list[dict] = []
    for event in events:
      kind, line = event['kind'], {'t': event['t'], 'until': event['t'], 'mph': event['mph'], 'n': 1}
      if kind == 'hands':
        if event['lane']:
          continue
        line |= {'kind': event['why']} | ({'seconds': round(event['seconds'])} if event['why'] == 'along' else {})
      elif kind == 'limit':
        if event['seconds'] < 3 or any(abs(item['t'] - event['t']) < 12 for item in hands):
          continue
        line |= {'kind': 'weak'}
      elif kind == 'gas':
        line |= {'kind': 'gas', 'who': event['who'], 'slowed': event['slowed'], 'seconds': round(event['seconds'])}
      else:
        line |= {key: event[key] for key in ('kind', 'who', 'ahead', 'what', 'how') if key in event}
      before = lines[-1] if lines else None
      if before and line['t'] - before['until'] <= 12 and {line['kind'], before['kind']} == {'sway', 'swing'}:
        before |= {'kind': 'steadied', 'until': line['t']}  # swaying and the hand that ends it are one place
      else:
        lines.append(line)
    result: list[dict] = []
    same = lambda line: ('hand',) if line['kind'] in ('along', 'unknown') else tuple(  # noqa: E731
      line.get(key) for key in ('kind', 'who', 'ahead', 'what', 'how', 'slowed')) + (line.get('seconds', 0) >= 20 and line['seconds'],)
    for line in lines:
      if result and line['t'] - result[-1]['until'] <= 60 and same(line) == same(result[-1]):
        result[-1] |= {'n': result[-1]['n'] + 1, 'until': line['t']} | ({'kind': 'along'} if same(line) == ('hand',) else {})
      else:
        result.append(line)
    return [line | {'t': int(line['t']), 'until': int(line['until'])} for line in result]


MILES = ('steering', 'slow', 'openpilot', 'cruise')  # openpilot steers, too slow for it; openpilot has gas and brake, the truck's cruise has them
KEYS = ('hands', 'gas', 'brake', 'itself', 'attention', 'unknown')
REASONS = ('swing', 'cut', 'limit', 'along', 'unknown')
PLACES = (*REASONS, 'sway', 'steadied', 'weak', 'gas', 'braked', 'end')
WORDS = {'who': ('openpilot', 'cruise'), 'ahead': ('cut in', 'car', 'none'), 'what': ('steering', 'cruise', 'both'),
         'how': ('attention', 'itself', 'brake', 'button', 'unknown')}


def _whole(value, high, low=0):
  return type(value) is int and low <= value <= high


def _rows(value, most, *limits):
  """A list of rows of whole numbers, each between its limits."""
  right = lambda row: len(row) == len(limits) and all(_whole(item, high, low) for item, (low, high) in zip(row, limits, strict=True))  # noqa: E731
  return len(value) <= most and all(map(right, value))


def _place(value):
  if not (all(_whole(value[key], 100_000) for key in ('t', 'until', 'mph', 'n')) and value['kind'] in PLACES and _whole(value.get('seconds', 0), 100_000) and
          all(value[key] in words for key, words in WORDS.items() if key in value)):
    raise ValueError('Invalid place')
  return {key: value[key] for key in ('t', 'until', 'mph', 'n', 'kind', 'seconds', 'slowed', *WORDS) if key in value}


def parse_report(text: str | None) -> dict | None:
  """A report as it was stored, None if there is none or anything about it is not as it should be."""
  try:
    value = json.loads(text) if text else None
    if value is None:
      return None
    miles, why, windows, software = value['miles'], value['why'], value['windows'], value['software']
    right = (all(_whole(value[key], 100_000) for key in KEYS) and _whole(value['step'], 3600, 1) and
             set(miles) == set(MILES) and all(type(item) in (int, float) and 0 <= item <= 10_000 for item in miles.values()) and
             set(why) <= set(REASONS) and all(_whole(item, 100_000) for item in why.values()) and
             value['strip'] and _rows(value['strip'], 2 * CELLS, (0, 3), (0, 3), (1, CELLS + 1)) and
             0 < len(value['speed']) <= CELLS and all(_whole(item, 200) for item in value['speed']) and
             set(windows) == {'openpilot', 'you'} and all(_rows(rows, 2 * MAX_WINDOWS, (1, 100_000), (0, 10**12), (0, 1)) for rows in windows.values()) and
             (software is None or type(software) is str and len(software) <= 40) and len(value['places']) <= MAX_PLACES)
    places = [_place(place) for place in value['places']] if right else []
  except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
    return None
  return {key: value[key] for key in (*KEYS, 'miles', 'why', 'step', 'strip', 'speed', 'windows', 'software')} | {'places': places} if right else None


def reference(own: list[list]) -> dict[int, list]:
  """The driver's own hands, from this drive and those before it, the newest drive first: up to 15 minutes below and above 60 mph."""
  result: dict[int, list] = {0: [], 1: []}
  so_far = {0: 0, 1: 0}
  for rows in own:
    for length, power, fast in rows:
      if so_far[fast] < OWN_S * HZ:
        result[fast].append((length, power))
        so_far[fast] += length
  return result


def enough(own: dict[int, list]) -> bool:
  return all(sum(row[0] for row in rows) >= OWN_S * HZ for rows in own.values())


def calm(windows: list, own: dict[int, list]) -> dict:
  """The word for a drive: more, same or calmer than the driver's own hands at the same speed; short if that can't be said."""
  return dict(_calm(tuple(map(tuple, windows)), tuple(tuple(map(tuple, own[speed])) for speed in (0, 1))))


@lru_cache(maxsize=128)  # a page shows up to fifteen drives and asks again every minute
def _calm(windows: tuple, own: tuple) -> dict:
  seconds = sum(row[0] for row in windows) / HZ
  if not seconds:
    return {'word': 'none', 'minutes': 0, 'ratio': None}
  unsure = {'word': 'short', 'minutes': round(seconds / 60, 1), 'ratio': None}
  length, power, fast = np.array(windows, float).T
  speeds = sorted(set(fast.astype(int).tolist()))
  if seconds < MIN_CALM_S or any(sum(row[0] for row in own[speed]) < MIN_OWN_S * HZ for speed in speeds):
    return unsure
  hands = {speed: np.array(own[speed], float).T for speed in speeds}
  level = lambda speed, pick: (hands[speed][0][pick] * hands[speed][1][pick]).sum(-1) / hands[speed][0][pick].sum(-1)  # noqa: E731
  usual = {speed: level(speed, np.arange(hands[speed].shape[1])) for speed in speeds}
  expected = sum(length[fast == speed].sum() * usual[speed] for speed in speeds)
  if not expected > 0:
    return unsure
  ratio = float(np.sqrt((length * power).sum() / expected))
  # How far this could be chance: the same with windows drawn again and again. Always the same draws, so the word never changes by itself.
  random = np.random.default_rng(5)
  drawn = random.integers(0, len(length), (2000, len(length)))
  again = {speed: level(speed, random.integers(0, hands[speed].shape[1], (2000, hands[speed].shape[1]))) for speed in speeds}
  below = sum((length[drawn] * (fast[drawn] == speed)).sum(1) * again[speed] for speed in speeds)
  low, high = np.percentile(np.sqrt((length[drawn] * power[drawn]).sum(1) / np.maximum(below, 1e-9)), [5, 95])
  word = 'more' if ratio >= MORE and low > 1 else 'calmer' if ratio <= CALMER and high < 1 else 'same' if high <= UNEVEN * low else 'short'
  return unsure if word == 'short' else {'word': word, 'minutes': round(seconds / 60, 1), 'ratio': round(ratio, 2)}
