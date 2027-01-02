"""How much the truck shakes in time with its turning wheels and with its driveshaft, for two lines on Trends.

A wheel that is out of balance, bent or worn pushes once a turn, 12 times a second at 75 mph, and a driveshaft 3.73 times as often. So of each stretch
of 128 wheel turns at a steady 64 to 80 mph, the comma's motion sensors are asked how much comes exactly that often, above what comes a little faster or
slower: that is the road and the engine. Curves make no difference. Wheels: turning left and right. Driveshaft: up and down.

Found on one half of 90 recorded drives and then tried on the other one: both were there in every drive, with 48 and 14 times the power of what is beside
them. From drive to drive the same truck differs by 16%. By arithmetic one wheel that shakes twice as much makes it a third more; a small lost weight
wouldn't show. None of it says anything about the steering: no trembling of the steering wheel was ever found, and its sensors are too coarse for it.

The wheels' turns come out of the truck's speed, which it works out from them. With another tire size set in the truck, or with other axles, the line isn't
where it is looked for. Then what is beside it is as large, and whoever uses these numbers has to ask for that: see parse_shakes() in trends.
"""

from array import array
from bisect import bisect_left
import math

import numpy as np


TURNS_A_MILE = 586.3  # of a wheel, in miles as the truck's speed shows them: the same on all drives within .1%
TURNS, AGAIN = 128, 32  # of a stretch. When it wasn't steady, the next one begins so many turns after it did
SLOWEST, FROM_MPH, TO_MPH = 30.7, 64.0, 80.0
STEADY, MOST = .02, .08  # the speed's scatter in a stretch, and from its lowest to its highest
LISTEN_MPH = FROM_MPH * (1 - MOST)  # a stretch that was slower for a moment doesn't count, so there is no need to listen
GAP_S, HOLE_S, LEAST_A_SECOND = .25, .2, 80
LINES = {'wheels': ('gyroscope', 1.0), 'shaft': ('accelerometer', 3.732)}  # the sensor and how often in a turn of the wheels
STEP = 1 / 256
PLACES = np.arange(-38, 39)  # around it, in STEP
ON, BESIDE = np.abs(PLACES) <= 4, np.abs(PLACES) >= 11
WINDOW_BINS = 3.0  # over how many places a pure tone is spread by the window, in power
# How the power follows the speed, from the same half of the drives: at 65, 67.. 79 mph, as part of that at 76
CURVE_MPH = range(65, 80, 2)
CURVE = {'wheels': (.559, 1.028, 1.268, 1.213, 1.234, 1.158, .842, .989), 'shaft': (.430, .496, .654, .629, .840, 1.061, .939, .639)}
SHOWN = {'wheels': 1e3, 'shaft': 1e3}  # thousandths of a radian a second and of a meter a second squared
ENOUGH, LEAST = 8, {'wheels': 3.0, 'shaft': 2.0}
MOST_VALUES = 5000  # of each sensor, three times what a stretch has. More come only while the truck's own messages are missing


class Shakes:
  def __init__(self):
    self.turns = 0.0
    self.samples = [array('d'), array('d'), array('d')]  # of this stretch: when, turns so far, mph
    self.sensors = {kind: [array('d'), array('d')] for kind, _ in LINES.values()}  # when, and what
    self.listening = False
    self.stretches, self.mph = 0, 0.0
    self.sums = {name: [0.0, 0.0, 0.0] for name in LINES}  # power, what the speed makes of it, power beside it

  def motion(self, at, kind, x, y, z):
    if self.listening:
      when, what = self.sensors[kind]
      if len(when) >= MOST_VALUES:
        del when[:], what[:]
      when.append(at)
      what.append(x)

  def sample(self, stamp, step, speed, gallons, values, power):
    speed = speed or 0.0
    self.turns += speed * step / 3600 * TURNS_A_MILE
    self.listening = speed >= LISTEN_MPH
    if speed < SLOWEST:
      return
    when, turns, mph = self.samples
    when.append(stamp / 1e9)
    turns.append(self.turns)
    mph.append(speed)
    if self.turns - turns[0] < TURNS:
      return
    if steady := self._steady():
      self._stretch()
    begin = len(turns) - 1 if steady else bisect_left(turns, turns[0] + AGAIN)
    for own in self.samples:
      del own[:begin]
    self._forget(when[0])

  def _forget(self, before):
    for own in self.sensors.values():
      begin = bisect_left(own[0], before)
      del own[0][:begin], own[1][:begin]

  def _steady(self) -> bool:
    when, mph = np.array(self.samples[0]), np.array(self.samples[2])
    return bool(np.diff(when).max() < GAP_S and mph.std() < STEADY * mph.mean() and np.ptp(mph) < MOST * mph.mean())

  def _stretch(self):
    when, turns, mph = (np.array(own) for own in self.samples)
    speed = float(mph.mean())
    if not FROM_MPH <= speed < TO_MPH:
      return
    found = {}
    for name, (kind, often) in LINES.items():
      at, what = (np.array(own) for own in self.sensors[kind])
      inside = (at >= when[0]) & (at < when[-1])
      at, what = at[inside], what[inside]
      if len(at) < LEAST_A_SECOND * (when[-1] - when[0]) or np.diff(at).max() > HOLE_S or not np.isfinite(what).all():
        return
      found[name] = power_around(at, what, np.interp(at, when, turns) - turns[0], often)
    self.stretches += 1
    self.mph += speed
    for name, power in found.items():
      beside = float(power[BESIDE].mean())
      for index, value in enumerate(((float(power[ON].sum()) - beside * int(ON.sum())) / WINDOW_BINS, float(np.interp(speed, CURVE_MPH, CURVE[name])), beside)):
        self.sums[name][index] += value

  def result(self) -> dict | None:
    """For each line the size, as if the truck always had driven 76 mph, and how many times the power of what is beside it."""
    if not self.stretches:
      return None
    return {'stretches': self.stretches, 'mph': round(self.mph / self.stretches, 1),
            **{name: [round(math.sqrt(max(0.0, power / expected)) * SHOWN[name], 2), round(power / beside, 1)]
               for name, (power, expected, beside) in self.sums.items()}}


def power_around(at, what, turns, often):
  """The power at PLACES around so many times a turn, through a smooth window over the stretch. A message counts for the time around it.
  Sums only and no matrices: numpy hands those to threads that wait by turning round and round, a hundred times the processor time of this."""
  window = np.hanning(len(at) + 2)[1:-1] * np.gradient(at)
  angle = -2j * np.pi * turns
  waves = np.empty((len(PLACES), len(at)), complex)
  waves[0] = np.exp(angle * (often + PLACES[0] * STEP)) * window * (what - what.mean())
  waves[1:] = np.exp(angle * STEP)
  return np.abs(2 * np.multiply.accumulate(waves, out=waves).sum(1) / window.sum()) ** 2
