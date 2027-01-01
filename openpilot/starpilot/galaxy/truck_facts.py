"""What one drive says about the truck itself, for the pages Truck health, Towing log and Fuel (truck_pages).

Fed by trip_summary, ten times a second with the values it has decoded anyway, and once a second with the slow messages.
It keeps sums and peaks, never a list of moments. A value that was never seen stays None. Of the comma's GPS
only the height is used, see truck_course. No position is read or kept.

What the slow messages mean was checked on 97 recorded drives:
- Oil temperature and transmission temperature: after more than ten hours of standing both are within 1 °F or two of the
  coolant (26 starts). A gauge plugged into the truck gets the transmission's number from the engine computer, with other
  scaling: the same within half a degree. It rises with the slip of the converter and not with the engine's load, the oil
  the other way round.
- Oil pressure: zero with the engine off, higher with the engine's speed, lower with warm oil. Its unit isn't proven. So it
  is kept as the truck sends it, and the page only says whether it changed.
- Exhaust cleaning: while the flag is on the engine burns three times the fuel at the same idle and the exhaust is hotter.
  The filter's steps climb from 0 to 4 over about 330 miles and fall back to 0 with the flag on, and now and then by one
  without it. Both cleanings began at 4, and nobody has seen a 5: 4 is not known to be full.
- DEF: falls evenly with the fuel burned, 0.6 to 0.9% a gallon, and rose once by 48%. Never seen below 41 or above 89, so
  where empty and full are isn't proven.
- Oil life: the miles in the same message grow with the truck's odometer, the hours with the time recorded, and
  the percentage is those miles out of 15,000, within 1.
- Minutes parked: against the comma's clock on 17 stands from 6 minutes to 32 hours, 2% short on all of them. Ends at 68 hours.
"""

from collections import deque

from openpilot.starpilot.galaxy.truck_course import Course
from openpilot.starpilot.galaxy.truck_engine import Engine
from openpilot.starpilot.galaxy.truck_hills import Hills
from openpilot.starpilot.galaxy.truck_live import (BATTERY, FUEL, GEAR, KM_PER_MILE, LITERS_PER_GALLON, OUTSIDE, TEMPERATURES, TIRES, TRUCK_BUS,
                                                   _fahrenheit, _word)


OIL, GEARBOX, FLUIDS, SERVICE, PARKED = 0x2a0, 0x178, 0x212, 0x30b, 0x270
# Only these are needed beyond what the trip summary reads for itself, with the shortest payload that holds the value.
SOURCES = {(TRUCK_BUS, BATTERY): 7, (TRUCK_BUS, GEAR): 3, (TRUCK_BUS, FUEL): 2, (TRUCK_BUS, GEARBOX): 2, (TRUCK_BUS, FLUIDS): 6, (TRUCK_BUS, SERVICE): 5,
           (TRUCK_BUS, PARKED): 8}

SECOND_S = .95
GEARS = 6
SPEEDS = (25, 35, 45, 55, 65, 75, 85)  # the borders of the classes on the page
STEADY_S, STEADY_MPH = 10, 3.0  # a speed counts when it stayed within so much for so long, else the hill start before it would be blamed on it
WARM_ENGINE_F, COLD_ENGINE_F = 190, 160
WARM_OIL_F = 185
RUNNING_RPM = 400
STANDING_MPH = .5
MOVING_MPH = 25.0
SETTLED_S = 900.0  # the transmission takes so long to get warm
CHARGING_V, NOT_YET_V, CHARGING_WITHIN_S = 13.0, 12.8, 60.0
CHARGED_AFTER_S, CHARGING_RPM = 300.0, 1100
IDLE_RPM, CRUISE_RPM = (650, 750), (1600, 1800)  # where the oil pressure is compared
BRAKING_LBFT, BRAKING_MPH, BRAKING_LITERS_PER_HOUR = -100, 8.0, .3
HARD_HP = 200
AIR_PSI, AIR_STEPS, AIR_WITHIN_S = 3, 3, 180.0  # pumping shows as many small steps, a sensor waking up is a single jump
FILL_GALLONS = 5.0
GAUGE_S = 10
WARM_AT = {'oil': 160, 'transmission': 140}  # for the page Cold starts
UNSEEN_S = 10.0  # without a value for longer, nobody knows when it got warm


def slow_values(frames) -> dict:
  """The slow messages in US units, None for what isn't there or can't be."""
  oil, gearbox, fluids, service, parked = (frames.get((TRUCK_BUS, address)) for address in (OIL, GEARBOX, FLUIDS, SERVICE, PARKED))
  gear, battery, fuel = (frames.get((TRUCK_BUS, address)) for address in (GEAR, BATTERY, FUEL))
  temperature = oil and _fahrenheit(oil[3])
  transmission = round((gearbox[1] - 50) * 1.8 + 32) if gearbox and gearbox[1] < 0xfe else None
  return {
    'oilF': temperature if temperature is not None and temperature <= 330 else None, 'oilPressure': oil[2] if oil and oil[2] < 0xfe else None,
    'transmissionF': transmission if transmission is not None and transmission <= 330 else None,
    'filter': fluids[1] if fluids and fluids[1] <= 20 else None, 'cleaning': bool(fluids[0]) if fluids else None,
    'defPercent': fluids[5] if fluids and fluids[5] <= 100 else None,
    'oilMiles': _word(service, 0) / KM_PER_MILE if service and service[0] < 0xff else None, 'oilLife': service[2] if service and service[2] <= 100 else None,
    'oilHours': _word(service, 3) if service and service[3] < 0xff else None,
    'parkedMinutes': _word(parked, 6) if parked and parked[6] < 0xff else None,
    'gear': gear[2] >> 4 if gear and 1 <= gear[2] >> 4 <= GEARS else None,
    'batteryVolts': battery[6] / 10 if battery and 60 <= battery[6] <= 180 else None,
    'fuelGallons': fuel[1] * .5 / LITERS_PER_GALLON if fuel and fuel[1] < 0xfe else None,
  }


class _Mean:
  """The average of a value over the seconds that fit."""

  def __init__(self):
    self.total = self.seconds = 0.0

  def add(self, value, seconds):
    if value is not None:
      self.total += value * seconds
      self.seconds += seconds

  def result(self, digits=1, at_least=0.0):
    return round(self.total / self.seconds, digits) if self.seconds > at_least else None


class _Tire:
  """One tire: its pressure before the drive, and whether it got air during a stop."""

  def __init__(self):
    self.start = self.last = None
    self.changed = self.filled = False
    self.steps: list[tuple[float, int]] = []

  def add(self, at, psi, standing):
    if self.last is None:
      self.start = psi
    elif psi != self.last:
      # The sensor can still show the last drive's warm value: then its first change is a fall, and the start isn't known.
      if not self.changed and psi < self.last:
        self.start = None
      self.changed = True
    if not standing:
      self.steps = []
    elif not self.steps or psi != self.steps[-1][1]:
      self.steps = [step for step in self.steps if at - step[0] <= AIR_WITHIN_S] + [(at, psi)]
      low = min(range(len(self.steps)), key=lambda index: self.steps[index][1])
      rises = sum(after[1] > before[1] for before, after in zip(self.steps[low:], self.steps[low + 1:], strict=False))
      self.filled |= psi - self.steps[low][1] >= AIR_PSI and rises >= AIR_STEPS
    self.last = psi


class _Part:
  """Sums and peaks of the part of a drive with tow/haul on, or of the whole drive."""
  PEAKS = ('coolantF', 'oilF', 'transmissionF', 'boostPsi', 'torqueLbFt', 'horsepower', 'engineRpm', 'speedMph')

  def __init__(self):
    self.seconds = self.miles = self.gallons = self.braking = self.hard = self.idle = 0.0
    self.peaks: dict[str, float] = {}
    self.gears = [0.0] * GEARS
    self.coolant, self.outside = _Mean(), _Mean()

  def fast(self, step, miles, gallons, values, power, braking):
    self.seconds += step
    self.miles += miles
    self.gallons += gallons
    self.braking += step * braking
    if power is not None:
      self.hard += step * (power[0] >= HARD_HP)
      self.peak('horsepower', power[0])
      self.peak('torqueLbFt', power[1])
    self.peak('boostPsi', values['boostPsi'])
    self.peak('engineRpm', values['engineRpm'])

  def peak(self, name, value):
    if value is not None and value > self.peaks.get(name, -1e9):
      self.peaks[name] = value

  def slow(self, seconds, speed, values, slow, outside):
    for name, value in (('coolantF', values['coolantF']), ('speedMph', speed), ('oilF', slow['oilF']), ('transmissionF', slow['transmissionF'])):
      self.peak(name, value)
    if speed is not None and speed < STANDING_MPH and (values['engineRpm'] or 0) >= RUNNING_RPM:
      self.idle += seconds
    if speed is not None and speed >= STANDING_MPH and slow['gear'] is not None and (values['gear'] or '')[:1] == 'D':
      self.gears[slow['gear'] - 1] += seconds
    self.coolant.add(values['coolantF'], seconds)
    self.outside.add(outside, seconds)

  def result(self) -> dict:
    peak = lambda name: round(self.peaks[name]) if name in self.peaks else None  # noqa: E731
    return {'seconds': round(self.seconds), 'miles': round(self.miles, 2), 'gallons': round(self.gallons, 3) if self.gallons else None,
            'idleSeconds': round(self.idle), 'brakingSeconds': round(self.braking), 'hardSeconds': round(self.hard),
            'gears': [round(gear) for gear in self.gears],
            'coolantF': self.coolant.result(), 'outsideF': self.outside.result(), 'coolantMaxF': peak('coolantF'), 'oilMaxF': peak('oilF'),
            'transmissionMaxF': peak('transmissionF'), 'boostMaxPsi': peak('boostPsi'), 'torqueMaxLbFt': peak('torqueLbFt'),
            'horsepowerMax': peak('horsepower'), 'rpmMax': peak('engineRpm'), 'speedMaxMph': peak('speedMph')}


class _Warming:
  """How long the oil or the transmission takes to get warm. Only a time that was really seen: not after a hole in the log, and none for a warm start."""

  def __init__(self, warm_f):
    self.warm_f = warm_f
    self.start = self.seconds = None
    self.warm, self.sure, self.last = False, True, 0.0

  def add(self, at, degrees):
    if degrees is None:
      return
    self.sure &= at - self.last <= UNSEEN_S
    self.last = at
    if self.start is None and self.sure:
      self.start = degrees
    if not self.warm and degrees >= self.warm_f:
      self.warm = True
      self.seconds = round(at) if self.sure and self.start < self.warm_f else None

  def result(self) -> list | None:
    """Its temperature at the start, the seconds until it was warm, and whether it ever was."""
    return [self.start, self.seconds, int(self.warm)] if self.last else None


class TruckFacts:
  def __init__(self):
    self.whole, self.tow = _Part(), _Part()
    self.at = 0.0  # seconds of the drive so far
    self.running = 0.0  # of them with the engine on
    self.piece = [0.0, 0.0, 0.0]  # since the last whole second: seconds, miles, gallons
    self.complete = True  # whether speed and fuel were known all that time
    self.warm = False
    self.speeds: deque[tuple[float, float, float, bool]] = deque(maxlen=STEADY_S)
    self.counted = 0  # how many of them are in the sums already
    self.steady = [[[0.0, 0.0] for _ in SPEEDS[1:]] for _ in range(2)]
    self.cold, self.hot = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    self.coolant, self.oil, self.transmission, self.battery = _Mean(), _Mean(), _Mean(), _Mean()
    self.idle_pressure, self.cruise_pressure = _Mean(), _Mean()
    self.cleaning_seconds = self.cleaning_miles = 0.0
    self.cleaning_seen = False
    self.cleaning_from = self.cleaning_until = None  # miles into the drive
    self.tires = [_Tire() for _ in range(4)]
    self.first: dict[str, float] = {}
    self.latest: dict[str, float] = {}
    self.lowest_volts = None
    self.charging_at = None
    self.gauge: deque[float] = deque(maxlen=GAUGE_S)
    self.gauge_low = self.gauge_start = self.fill = None
    self.course, self.hills = Course(), Hills()
    self.warming = {name: _Warming(warm_f) for name, warm_f in WARM_AT.items()}
    self.engine = Engine()

  def unseen(self):
    """Some of the drive isn't there: a hole in the log, or its first minutes. How long something took from the start isn't known after that."""
    for part in self.warming.values():
      part.sure = False

  # ---- ten times a second

  def add(self, step, speed, gallons, values, power):
    """gallons in this step; power: horsepower and torque averaged over the last second. None for whatever isn't known."""
    if not step:  # the first moment, or the first after a hole in the log
      self.speeds.clear()
      self.counted = 0
      if self.at:
        self.unseen()
    miles = (speed or 0.0) * step / 3600
    self.at += step
    self.piece[0] += step
    self.piece[1] += miles
    self.piece[2] += gallons or 0.0
    self.complete &= speed is not None and gallons is not None
    torque = values['torqueLbFt']
    braking = bool(values['exhaustBrake'] and torque is not None and torque < BRAKING_LBFT and speed is not None and speed > BRAKING_MPH and
                   gallons is not None and gallons * LITERS_PER_GALLON * 3600 < BRAKING_LITERS_PER_HOUR * step)
    self.whole.fast(step, miles, gallons or 0.0, values, power, braking)
    if values['towHaul']:
      self.tow.fast(step, miles, gallons or 0.0, values, power, braking)
    self.course.fast(step, miles, values['gear'], bool(values['towHaul']))
    self.hills.fast(step, speed, gallons, values, braking, len(self.course.cells))

  def due(self) -> bool:
    return self.piece[0] >= SECOND_S

  # ---- once a second

  def second(self, speed, values, frames):
    """frames: the newest of every message, only fresh ones."""
    (seconds, miles, gallons), complete = self.piece, self.complete
    self.piece, self.complete = [0.0, 0.0, 0.0], True
    slow = slow_values(frames)
    tow, rpm, coolant = bool(values['towHaul']), values['engineRpm'], values['coolantF']
    outside = values['outsideF'] if self.whole.miles >= 1.0 and speed is not None and speed >= 15 else None
    self.whole.slow(seconds, speed, values, slow, outside)
    if tow:
      self.tow.slow(seconds, speed, values, slow, outside)
    for name, part in self.warming.items():
      part.add(self.at, slow[f'{name}F'])
    temperatures = {'coolantF': coolant, 'oilF': slow['oilF'], 'transmissionF': slow['transmissionF']}
    self.course.slow(temperatures)
    self.hills.slow(seconds, speed, slow['gear'], (values['gear'] or '')[:1] == 'D', temperatures)
    running = rpm is not None and rpm >= RUNNING_RPM
    self.running += seconds * running
    self.warm |= coolant is not None and coolant >= WARM_ENGINE_F
    for name, value in (('outsideF', values['outsideF']), ('parkedMinutes', slow['parkedMinutes']), ('defPercent', slow['defPercent']),
                        ('filter', slow['filter'])):
      if value is not None:
        self.first.setdefault(name, value)
    self.latest |= {name: value for name in ('defPercent', 'filter', 'oilMiles', 'oilLife', 'oilHours') if (value := slow[name]) is not None}

    if speed is not None and speed >= MOVING_MPH:
      if self.warm:
        self.coolant.add(coolant, seconds)
        if (slow['oilF'] or 0) >= WARM_OIL_F - 5:
          self.oil.add(slow['oilF'], seconds)
      if self.running >= SETTLED_S:
        self.transmission.add(slow['transmissionF'], seconds)
    if (slow['oilF'] or 0) >= WARM_OIL_F and rpm is not None and speed is not None:
      if speed < STANDING_MPH and IDLE_RPM[0] <= rpm <= IDLE_RPM[1]:
        self.idle_pressure.add(slow['oilPressure'], seconds)
      elif speed > 50 and CRUISE_RPM[0] <= rpm <= CRUISE_RPM[1]:
        self.cruise_pressure.add(slow['oilPressure'], seconds)
    if slow['cleaning'] is not None:
      self.cleaning_seen = True
      if slow['cleaning'] and running:
        self.cleaning_seconds += seconds
        self.cleaning_miles += miles
        self.cleaning_until = self.whole.miles
        self.cleaning_from = self.whole.miles - miles if self.cleaning_from is None else self.cleaning_from
    self._volts(slow['batteryVolts'], seconds, rpm)
    self._economy(seconds, miles, gallons if complete else None, speed, tow, coolant)
    self._tires(frames.get((TRUCK_BUS, TIRES)), speed)
    self._gauge(slow['fuelGallons'])

  def _volts(self, volts, seconds, rpm):
    if volts is None:
      return
    self.first.setdefault('volts', volts)
    if self.charging_at is None:
      if volts >= CHARGING_V:
        self.charging_at = self.at
      else:
        self.lowest_volts = volts if self.lowest_volts is None else min(volts, self.lowest_volts)
    if self.running >= CHARGED_AFTER_S and rpm is not None and rpm >= CHARGING_RPM:
      self.battery.add(volts, seconds)

  def _economy(self, seconds, miles, gallons, speed, tow, coolant):
    if gallons is not None and coolant is not None:
      part = self.cold if coolant < COLD_ENGINE_F else self.hot
      part[0] += seconds
      part[1] += miles
      part[2] += gallons
    if gallons is None or speed is None or coolant is None or coolant < COLD_ENGINE_F:
      self.speeds.clear()
      self.counted = 0
      return
    self.counted = max(0, self.counted - (len(self.speeds) == STEADY_S))
    self.speeds.append((speed, miles, gallons, tow))
    if len(self.speeds) == STEADY_S and max(item[0] for item in self.speeds) - min(item[0] for item in self.speeds) <= STEADY_MPH:
      # Not the first second: its speed is steady only at its end, and the fuel before that went into getting there.
      for mph, driven, burned, towing in list(self.speeds)[max(1, self.counted):]:
        for index, (low, high) in enumerate(zip(SPEEDS, SPEEDS[1:], strict=False)):
          if low <= mph < high:
            self.steady[towing][index][0] += driven
            self.steady[towing][index][1] += burned
      self.counted = STEADY_S

  def _tires(self, data, speed):
    if data is not None and all(5 <= psi <= 120 for psi in data[3:7]):
      for tire, psi in zip(self.tires, data[3:7], strict=True):
        tire.add(self.at, psi, speed is not None and speed < STANDING_MPH)

  def _gauge(self, gallons):
    """The tank gauge moves with the fuel in curves, by up to 1.7 gallons. So it goes by the middle of ten seconds, and a fill-up is a rise by five."""
    if gallons is None:
      return
    self.gauge.append(gallons)
    if len(self.gauge) < GAUGE_S:
      return
    level = sorted(self.gauge)[GAUGE_S // 2]
    if self.gauge_start is None:
      self.gauge_start = level
    self.gauge_low = level if self.gauge_low is None else min(level, self.gauge_low)
    if level - self.gauge_low >= FILL_GALLONS:
      if self.fill is None:
        self.fill = {'gallons': 0.0, 'miles': round(self.whole.miles, 2), 'used': round(self.whole.gallons, 3)}
      self.fill['gallons'] = max(self.fill['gallons'], round(level - self.gauge_low, 1))

  # ---- at any time

  def result(self) -> dict:
    volts = self.lowest_volts if self.first.get('volts', CHARGING_V) < NOT_YET_V and self.charging_at is not None and \
      self.charging_at <= CHARGING_WITHIN_S else None
    amounts = lambda pairs: [[round(miles, 2), round(gallons, 3)] for miles, gallons in pairs]  # noqa: E731
    economy = lambda part: [round(part[0]), round(part[1], 2), round(part[2], 3)] if part[0] else None  # noqa: E731
    gauge = sorted(self.gauge)[len(self.gauge) // 2] if len(self.gauge) == GAUGE_S else None
    way = self.course._way()
    return {
      'whole': self.whole.result(), 'tow': self.tow.result() if self.tow.seconds else None,
      'coolantF': self.coolant.result(at_least=120), 'warmSeconds': round(self.coolant.seconds), 'oilF': self.oil.result(at_least=120),
      'transmissionF': self.transmission.result(at_least=120), 'batteryV': self.battery.result(2, 60), 'batteryStartV': volts,
      'oilIdle': self.idle_pressure.result(1, 20), 'oilCruise': self.cruise_pressure.result(1, 45),
      'tiresStart': [tire.start for tire in self.tires], 'tiresFilled': [tire.filled for tire in self.tires],
      'outsideStartF': self.first.get('outsideF'), 'parkedMinutes': self.first.get('parkedMinutes'),
      'defStart': self.first.get('defPercent'), 'defEnd': self.latest.get('defPercent'), 'filterStart': self.first.get('filter'),
            'filterEnd': self.latest.get('filter'),
      'cleaningSeconds': round(self.cleaning_seconds) if self.cleaning_seen else None,
            'cleaningMiles': round(self.cleaning_miles, 1) if self.cleaning_seen else None,
            'cleaningFrom': None if self.cleaning_from is None else round(self.cleaning_from, 1),
            'cleaningUntil': None if self.cleaning_until is None else round(self.cleaning_until, 1),
      'oilLife': self.latest.get('oilLife'), 'oilHours': self.latest.get('oilHours'),
            'oilMiles': round(self.latest['oilMiles']) if 'oilMiles' in self.latest else None,
      'steady': amounts(self.steady[False]), 'steadyTow': amounts(self.steady[True]) if self.tow.seconds else None,
      'cold': economy(self.cold), 'hot': economy(self.hot),
      'gaugeStart': None if self.gauge_start is None else round(self.gauge_start, 1), 'gaugeEnd': None if gauge is None else round(gauge, 1), 'fill': self.fill,
      'course': self.course.result(way), 'hills': self.hills.result(self.course, way), 'warming': {name: part.result() for name, part in self.warming.items()},
      'engine': self.engine.result(), 'atSpeed': self.engine.at_speed(),
    }


CLASSES = (TruckFacts, _Part, _Mean, _Tire, _Warming)  # Course has a module of its own, see trip_reader.SAVED
SLOW_KEYS = frozenset(SOURCES) | {(TRUCK_BUS, address) for address in (OIL, TEMPERATURES, OUTSIDE, TIRES)}
