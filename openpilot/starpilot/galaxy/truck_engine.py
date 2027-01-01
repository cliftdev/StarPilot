"""What a gauge in the OBD port asks the engine computer, and what its answers say about one drive, for the page Engine (engine.py).

Nothing is ever asked here. The gauge asks for about thirty values twice a second, the answers pass the comma on the truck's own bus and are in
every recording. Without the gauge there are none, and the page says so.

The answers were checked on 93 recorded drives (26 hours): speed, engine speed, boost, coolant, intake air and transmission against the truck's own
messages, the temperatures against each other after a night, pressures with the engine off against the air's.

What is kept of a drive, always sums and peaks, never a list of moments:
- systems: eleven values, each only from moments that are alike, so that one drive can be compared with another. While the filter cleans itself the
  engine runs in another way (vanes open, no exhaust gas sent back), so those minutes never count. How far the middle of a drive is from that
  of another, by chance: turbo 0.4%, vanes 1.2%, cooler 2%, fresh air 2.5%, compressor 3%, exhaust pressure 4%, filter 8% at the same load, rail
  100 psi, converter 1.6 rpm.
- pull: the two seconds with the most fuel. Not with the most horsepower: in a gear change the torque and the engine's speed don't belong together
  for a moment, and that would always win.
- cruise: the same values at a steady 65 to 75 mph. peaks: the highest of the drive.
- at_speed: the same values for each ten mph, with tow/haul on and off, for the Towing log. Only at a steady speed on a road that is about level.

It must survive anything on that address: halves of long answers, refusals, another device that asks for other things, a gauge that asks for less or
is unplugged on the way. What isn't there costs only what is made of it.
"""

from bisect import bisect_right
from collections import deque
import functools

from openpilot.starpilot.galaxy.truck_course import TOO_STEEP
from openpilot.starpilot.galaxy.truck_live import KPA_PER_PSI, LITERS_PER_GALLON, TRUCK_BUS


ANSWERS = TRUCK_BUS, 0x7e8  # of the engine computer
PID, DATA = 0x41, 0x62  # the first byte of an answer: a standard value, or one of Cummins' own
LB_PER_MIN = 60 / 453.59237  # in a gram a second
# What an answer holds: name, bytes, and how to get from the number in it to US units.
VALUES = {
  (PID, 0x10): ('air', 2, LB_PER_MIN / 100, 0), (PID, 0x33): ('outsidePsi', 1, 1 / KPA_PER_PSI, 0), (PID, 0x5d): ('timing', 2, 1 / 128, -210),
  (DATA, 0xa055): ('rpm', 4, 1 / 8, 0), (DATA, 0xa03b): ('mph', 4, 1 / 128 / 1.609344, 0), (DATA, 0xa054): ('boost', 2, 1 / 64 / KPA_PER_PSI, 0),
  (DATA, 0xa0e4): ('turbo', 2, 1 / 128, 0), (DATA, 0xa0e6): ('vanes', 2, 1 / 128, 0), (DATA, 0xa10c): ('beforeTurbo', 4, 1 / 20 / KPA_PER_PSI, 0),
  (DATA, 0xa0e9): ('density', 2, 1 / 4096, 0), (DATA, 0xa0f0): ('compressedF', 2, 1.8, 32), (DATA, 0xa0ee): ('cooledF', 2, 1.8 / 64, 32),
  (DATA, 0xa05b): ('manifoldF', 2, 1.8 / 128, 32), (DATA, 0xa0bd): ('exhaustF', 4, 1, 0), (DATA, 0xa06a): ('asked', 4, 14.503774 / 128, 0),
  (DATA, 0xa067): ('rail', 4, 14.503774 / 128, 0), (DATA, 0xa0ba): ('filter', 2, 1 / 32 / KPA_PER_PSI, 0), (DATA, 0xa113): ('fluid', 4, 1 / KPA_PER_PSI, 0),
  (DATA, 0xb016): ('outsideF', 2, 1 / 64, 0), (DATA, 0xb028): ('slip', 2, 1, 0), (DATA, 0xb02c): ('line', 1, 1, 0),
}
LOOK_NS, FRESH_NS = 480_000_000, 1_000_000_000  # how often, and how old a value may be: the gauge needs half a second for a round, 0.6 at most
WARM_F = 160

# Alike. Each window was chosen so that the drive-to-drive scatter is small and neither speed nor weather explains what is left of it.
STEADY_TURBO, STEADY_BOOST = 2.5, 1.0  # thousand rpm and psi, since the last look
HELD_LOOKS, HELD_BOOST = 6, 1.5  # the air's temperatures follow slowly: boost within so much of each of the last three seconds
TURBO_BOOST, TURBO_AIR = 8.0, (1.6, 1.95)  # psi; air for each turn of the wheel: the same place on the compressor's map
CRUISE_RPM, CRUISE_BOOST = (1500, 1750), (4.0, 8.0)  # for the vanes, the fresh air and the exhaust pressure
COOLER_MPH, COOLER_BOOST = (60, 80), 6.0
RAIL_PSI, RAIL_STEADY_PSI = 22_000, 600  # under load, where a filter that clogs shows first. While cruising the engine asks for about 15,000
FILTER_MPH, FILTER_AIR, FILTER_F = 55, (100 * LB_PER_MIN, 200 * LB_PER_MIN), (330, 400)  # the pressure also follows the heat of the gas
FILTER_SHOWN_AIR = 20  # lb/min: what the filter's pressure is shown for
LINE_LBFT, LOCKED_RPM = 400, 25
LOCKED_MPH = 50
# In a gear change the converter opens, then the slip isn't steady. 46 of 15,000 looks still are of an open one, so none counts for more than 200.
SLIP_LBFT, SLIP_STEADY_RPM, SLIP_MOST_RPM = 300, 20, 200
# The DEF pump waits for a hot exhaust. After a minute of that it was on in all of 56,000 looks. The fluid freezes at 12 F, then it waits longer.
FLUID_F, FLUID_LOOKS, FLUID_OUTSIDE_F = 300, 120, 20
LEAST_AIR_PSI = 7  # of 19,000 feet: less is no answer about the air
CRUISE_MPH = 65, 75
# The turbo's speed is shown as if it always made the same pressure out of the same air: 20 psi at 77 F and 5,000 feet.
GAS, HEATS = 287.05, .2857  # of air: J/kg K, and (k - 1) / k
SHOWN_K, SHOWN_RATIO = 298.15, 1 + 20 / 12.2
CYLINDERS_M3 = 6.69e-3
DIESEL_KG_PER_LITER = .8412

PULL_LOOKS, PULL_LITERS_PER_HOUR = 4, 20.0
SHOWN = {'rpm': 0, 'mph': 0, 'boost': 1, 'turbo': 1, 'vanes': 0, 'exhaust': 1, 'asked': 0, 'rail': 0, 'exhaustF': 0, 'timing': 1}
PEAKS = {'boost': 1, 'turbo': 1, 'exhaust': 1, 'rail': 0, 'exhaustF': 0}
DIGITS = {'turbo': 2, 'compressor': 1, 'vanes': 1, 'air': 1, 'cooler': 1, 'exhaust': 3, 'filter': 3, 'fluid': 1, 'rail': 0, 'line': 1, 'converter': 1}
# At a steady speed: within so much for three seconds, and a pitch of one percent at most, without what it always shows too much. 97% of these moments
# were on a grade of less than 1.5% by the heights, in 90 drives.
EVEN_MPH, LEVEL_PITCH, LEAST_LOOKS = 1.5, .01, 10
AT_SPEED = {'boost': 1, 'turbo': 1, 'exhaust': 1, 'exhaustF': 0, 'rail': 0, 'vanes': 0, 'line': 0, 'rpm': 0, 'horsepower': 0, 'gallonsPerHour': 2}
CLASSES = 25, 35, 45, 55, 65, 75, 85  # mph, as in truck_facts


def kelvin(fahrenheit: float) -> float:
  return (fahrenheit - 32) / 1.8 + 273.15


def answer(data: bytes) -> tuple[str, float] | None:
  """Name and value of an answer that stands whole in one message. None for everything else that can be there."""
  size = data[0] if data else 0
  if not 3 <= size <= 7 or len(data) <= size:
    return None
  key, start = ((DATA, data[2] << 8 | data[3]), 4) if data[1] == DATA else ((data[1], data[2]), 3)
  if (kind := VALUES.get(key)) is None or size + 1 - start != kind[1]:
    return None
  number = int.from_bytes(data[start:size + 1], 'big', signed=kind[0] == 'slip')
  return kind[0], number * kind[2] + kind[3]


def head(ratio: float, inlet: float) -> float:
  """The work a pound of air needs to be compressed so far, as degrees: without any loss it would get so much warmer."""
  return inlet * (ratio ** HEATS - 1)


def _extra(method):
  """Whatever goes wrong here costs this page's values and nothing else of the drive."""
  @functools.wraps(method)
  def guarded(self, *arguments):
    if not self.broken:
      try:
        return method(self, *arguments)
      except Exception:
        self.broken = True
    return None
  return guarded


class Engine:
  def __init__(self):
    self.broken = False
    self.values: dict[str, tuple[int, float]] = {}
    self.looked = None
    self.seconds = 0.0  # with the gauge
    self.burned = [0.0, 0.0]  # since the last look: seconds and gallons
    self.complete = True
    self.before: dict[str, float] = {}  # the last look, nothing after a hole
    self.held: deque[float] = deque(maxlen=HELD_LOOKS)
    self.sums: dict[str, list[float]] = {}
    self.cruise: dict[str, list[float]] = {}
    self.locked = [0, 0]
    self.hot = 0  # looks with a hot exhaust
    self.peaks: dict[str, float] = {}
    self.window: deque[tuple[dict[str, float], float, float | None, bool | None]] = deque(maxlen=PULL_LOOKS)
    self.hardest, self.pull = PULL_LITERS_PER_HOUR, None
    self.speeds: deque[float] = deque(maxlen=HELD_LOOKS)
    self.even: dict[tuple[int, int], dict[str, list[float]]] = {}  # by the class of the speed and tow/haul

  @_extra
  def answer(self, stamp: int, data: bytes):
    if (found := answer(data)) is not None:
      self.values[found[0]] = stamp, found[1]

  @_extra
  def truck(self, stamp: int, step: float, gallons: float | None, values: dict, power: list | None, fluids: bytes | None, pitch: float | None = None):
    """Ten times a second, with what the truck says itself. fluids: the message that knows whether the filter cleans itself. pitch: openpilot's own."""
    self.burned[0] += step
    self.burned[1] += gallons or 0.0
    self.complete &= gallons is not None and step > 0
    if self.looked is not None and 0 <= stamp - self.looked < LOOK_NS:
      return
    passed = None if self.looked is None else stamp - self.looked
    (seconds, burned), complete = self.burned, self.complete
    self.looked, self.burned, self.complete = stamp, [0.0, 0.0], True
    now = {name: value for name, (at, value) in self.values.items() if abs(stamp - at) <= FRESH_NS}
    if now.get('outsidePsi', LEAST_AIR_PSI) < LEAST_AIR_PSI:
      del now['outsidePsi']
    if not now or passed is None or not 0 < passed <= FRESH_NS:
      self.before = {}
      self.held.clear()
      self.window.clear()
      self.speeds.clear()
      if not now:
        return
    self.seconds += seconds if self.before else 0.0
    if 'beforeTurbo' in now and 'outsidePsi' in now:
      now['exhaust'] = now['beforeTurbo'] - now['outsidePsi']
    cleaning = None if not fluids else fluids[0] != 0
    self._look(now, values, cleaning)
    warm = (values['coolantF'] or 0) >= WARM_F
    self._pull(now, power, burned * LITERS_PER_GALLON * 3600 / seconds if complete and seconds else None, cleaning, warm)
    self._at_speed(now, power, burned * 3600 / seconds if complete and seconds else None, warm and cleaning is False, values.get('towHaul'), pitch)
    self.before = now
    if 'boost' in now:
      self.held.append(now['boost'])
    else:
      self.held.clear()

  # ---- twice a second

  def _add(self, name: str, value: float):
    total = self.sums.setdefault(name, [0.0, 0])
    total[0] += value
    total[1] += 1

  def _look(self, now: dict, truck: dict, cleaning: bool | None):
    get, before = now.get, self.before.get
    for name in PEAKS:
      if (value := get(name)) is not None and value > self.peaks.get(name, -1e9):
        self.peaks[name] = value
    rpm, mph, boost, turbo, vanes, air, outside, slip = map(get, ('rpm', 'mph', 'boost', 'turbo', 'vanes', 'air', 'outsidePsi', 'slip'))
    warm = (truck['coolantF'] or 0) >= WARM_F
    gas = get('exhaustF')
    self.hot += warm and gas is not None and gas > FLUID_F
    torque, line = truck['torqueLbFt'] or 0, get('line')
    now['torque'] = torque
    if cleaning is not False:
      return
    if mph is not None and slip is not None and mph > LOCKED_MPH:
      self.locked[0] += abs(slip) < LOCKED_RPM
      self.locked[1] += 1
      if torque > SLIP_LBFT and abs(slip - before('slip', 1e9)) < SLIP_STEADY_RPM:
        self._add('converter', min(abs(slip), SLIP_MOST_RPM))
    # The pressure follows the torque, so that has to have been there half a second ago as well.
    if line is not None and slip is not None and min(torque, before('torque', 0)) > LINE_LBFT and abs(slip) < LOCKED_RPM and mph is not None and mph > 20:
      self._add('line', line)
    fluid, outside_f = get('fluid'), get('outsideF')
    if fluid is not None and outside is not None and self.hot > FLUID_LOOKS and warm and gas is not None and gas > FLUID_F and \
       outside_f is not None and outside_f > FLUID_OUTSIDE_F:
      self._add('fluid', max(0, fluid - outside))
    asked, rail = get('asked'), get('rail')
    if asked is not None and rail is not None and asked > RAIL_PSI and abs(asked - before('asked', 1e9)) < RAIL_STEADY_PSI:
      self._add('rail', asked - rail)
    if not warm or mph is None:
      return
    if (pressure := get('filter')) is not None and gas is not None and air is not None and mph > FILTER_MPH and \
       FILTER_AIR[0] < air < FILTER_AIR[1] and FILTER_F[0] < gas < FILTER_F[1]:
      self._add('filter', pressure / air * FILTER_SHOWN_AIR)
    if boost is None or outside is None:
      return
    density, compressed, cooled = map(get, ('density', 'compressedF', 'cooledF'))
    inlet = outside * KPA_PER_PSI * 1000 / GAS / density if density else None
    work = head(1 + boost / outside, inlet) if inlet is not None and boost > 0 else None
    if len(self.held) == HELD_LOOKS and all(abs(boost - other) < HELD_BOOST for other in self.held):
      if compressed is not None and work is not None and boost > TURBO_BOOST and kelvin(compressed) > inlet + 10:
        self._add('compressor', work / (kelvin(compressed) - inlet) * 100)
      if compressed is not None and cooled is not None and outside_f is not None and boost > COOLER_BOOST and \
         COOLER_MPH[0] < mph < COOLER_MPH[1] and compressed > outside_f + 20:
        self._add('cooler', (compressed - cooled) / (compressed - outside_f) * 100)
    turbo_before, boost_before = before('turbo'), before('boost')
    if turbo is None or turbo_before is None or boost_before is None or abs(turbo - turbo_before) >= STEADY_TURBO or \
       abs(boost - boost_before) >= STEADY_BOOST:
      return
    if air is not None and turbo and work is not None and boost > TURBO_BOOST and TURBO_AIR[0] < air / LB_PER_MIN / (density * turbo) < TURBO_AIR[1]:
      self._add('turbo', turbo * (head(SHOWN_RATIO, SHOWN_K) / work) ** .5)
    if rpm is not None and CRUISE_RPM[0] < rpm < CRUISE_RPM[1] and CRUISE_BOOST[0] < boost < CRUISE_BOOST[1]:
      if vanes is not None:
        self._add('vanes', vanes)
      if (exhaust := get('exhaust')) is not None:
        self._add('exhaust', exhaust / boost)
      if air is not None and (manifold := get('manifoldF')) is not None:
        holds = (boost + outside) * KPA_PER_PSI * 1000 / GAS / kelvin(manifold) * CYLINDERS_M3 * rpm / 120 * 1000 * LB_PER_MIN
        self._add('air', air / holds * 100)

  def _pull(self, now: dict, power: list | None, liters: float | None, cleaning: bool | None, warm: bool):
    if liters is None:
      self.window.clear()
      return
    self.window.append((now, liters, None if power is None else power[0], cleaning))
    mph, mph_before = now.get('mph'), self.before.get('mph')
    if warm and cleaning is False and mph is not None and mph_before is not None and CRUISE_MPH[0] <= mph <= CRUISE_MPH[1] and abs(mph - mph_before) < 1:
      for name, value in (('liters', liters), *now.items()):
        if name in SHOWN or name in ('liters', 'air'):
          total = self.cruise.setdefault(name, [0.0, 0])
          total[0] += value
          total[1] += 1
    if len(self.window) == PULL_LOOKS and (fuel := sum(look[1] for look in self.window) / PULL_LOOKS) > self.hardest:
      self.hardest = fuel
      means = {name: sum(look[0][name] for look in self.window) / PULL_LOOKS for name in (*SHOWN, 'air') if all(name in look[0] for look in self.window)}
      powers = [look[2] for look in self.window if look[2] is not None]
      self.pull = self._shown(means, fuel) | {'horsepower': round(sum(powers) / len(powers)) if powers else None,
                                              'cleaning': any(look[3] for look in self.window)}

  def _at_speed(self, now: dict, power: list | None, per_hour: float | None, usual: bool, tow: bool | None, pitch: float | None):
    if (mph := now.get('mph')) is None:
      self.speeds.clear()
      return
    self.speeds.append(mph)
    if not usual or tow is None or not pitch or abs(pitch - TOO_STEEP) > LEVEL_PITCH or not CLASSES[0] <= mph < CLASSES[-1] or \
       len(self.speeds) < HELD_LOOKS or max(self.speeds) - min(self.speeds) > EVEN_MPH:
      return
    own = self.even.setdefault((bisect_right(CLASSES, mph) - 1, int(tow)), {'looks': [0.0, 0]})
    own['looks'][1] += 1
    for name in AT_SPEED:
      if (value := power and power[0] if name == 'horsepower' else per_hour if name == 'gallonsPerHour' else now.get(name)) is not None:
        total = own.setdefault(name, [0.0, 0])
        total[0] += value
        total[1] += 1

  @staticmethod
  def _shown(means: dict, liters: float | None) -> dict:
    shown = {name: round(means[name], digits or None) if name in means else None for name, digits in SHOWN.items()}
    air_fuel = means['air'] / LB_PER_MIN * 3.6 / (liters * DIESEL_KG_PER_LITER) if 'air' in means and liters else None
    return shown | {'airFuel': None if air_fuel is None else round(air_fuel, 1)}

  # ---- at any time

  @_extra
  def result(self) -> dict:
    """Without the gauge only that: nothing heard. Then a drive that was read without this module can be told from one without the gauge."""
    if not self.seconds:
      return {'seconds': 0}
    means = {name: total / count for name, (total, count) in self.cruise.items()}
    looks = self.cruise['mph'][1] if self.cruise else 0
    return {'seconds': round(self.seconds), 'systems': {name: [round(total / count, DIGITS[name] or None), count] for name,
                                                        (total, count) in self.sums.items()},
            'pull': self.pull, 'cruise': self._shown(means, means.pop('liters')) | {'looks': looks} if looks else None,
            'peaks': {name: round(self.peaks[name], digits or None) if name in self.peaks else None for name, digits in PEAKS.items()},
            'locked': self.locked[:]}

  @_extra
  def at_speed(self) -> list[list]:
    """A line for each class of speed, without and with tow/haul: the class, tow/haul, how many looks, and the means of AT_SPEED in that order."""
    mean = lambda own, name, digits: round(own[name][0] / own[name][1], digits or None) if name in own else None  # noqa: E731
    return [[index, tow, own['looks'][1], *(mean(own, name, digits) for name, digits in AT_SPEED.items())]
            for (index, tow), own in sorted(self.even.items()) if own['looks'][1] >= LEAST_LOOKS]
