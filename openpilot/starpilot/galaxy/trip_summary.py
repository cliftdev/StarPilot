"""One recorded drive of the Ram 2500 HD in a few numbers, from its full logs.

Everything comes from what the truck said on its own bus. The rounded values (temperatures, boost, power, modes)
use the Truck page's decoder, so both pages always agree. Only messages that were checked against a second source on
recorded drives are used, see SIGNALS. A value that was never seen stays None. Of the comma's GPS only the
height and the direction of travel are read. No position is read or kept.
"""

from collections import deque
from collections.abc import Iterable
import math

from openpilot.starpilot.galaxy.drive_analysis import MAX_PAIR_SECONDS, MAX_SPEED_MPS
from openpilot.starpilot.galaxy.drive_report import BUTTONS, KINDS, LANE_BUTTON, MILES, SLOW_MPH, DriveReport
from openpilot.starpilot.galaxy.drive_shares import MIN_TAKEOVER_SPEED_MPS
from openpilot.starpilot.galaxy.lateral_stats import aol_statistics
from openpilot.starpilot.galaxy.log_follow import USUAL, WORD, can_frames, opened
from openpilot.starpilot.galaxy.truck_engine import ANSWERS
from openpilot.starpilot.galaxy.truck_extras import FRAMES as EXTRA_FRAMES, NEWEST as EXTRA_NEWEST, Extras
from openpilot.starpilot.galaxy.truck_facts import FLUIDS, GEARBOX, PARKED, SERVICE, SLOW_KEYS, SOURCES as FACT_SOURCES, TruckFacts
from openpilot.starpilot.galaxy.truck_live import (BATTERY, BOOST, CAMERA_BUS, CRUISE, ENGINE, FINGERPRINT, FUEL, GEAR, KM_PER_MILE, LITERS_PER_GALLON,
                                                   MAX_ODOMETER_MILES, OUTSIDE, SENT_BUS, SOURCES, SPEED, TEMPERATURES, TIRES, TRANSMISSION, TRUCK_BUS,
                                                   VALUE_MAX_AGE_S, Pedals, _word, decode)
from openpilot.starpilot.galaxy.truck_weight import STEERING
from openpilot.starpilot.galaxy.way_form import Way


# Raise this when a summary gains or changes a value: drives whose logs still exist are then read once more.
TRIP_VERSION = 6
FUEL_FLOW = 0x2a0
# Bytes 3-6 of the tank gauge's message are the odometer in tenths of a kilometer. counterStart and counterEnd are kept in tenths of a mile
# above 140,000 miles: what 0x3ac shows, which older versions read. That one starts over every 10,000 miles, next at 150,000, this one doesn't.
COUNTER_ZERO = 1_400_004
COUNTER_STEP = 10  # a mile, from one message to the next. It comes once a second
FUEL_FLOW_LITERS_PER_HOUR = 1 / 128
# Every message this file reads: what is taken from it, and what it was checked against on recorded drives.
SIGNALS = {
  (TRUCK_BUS, SPEED): ('speed, bytes 4-5', "the truck's odometer: within 0.15 miles on each of 79 whole drives"),
  (TRUCK_BUS, FUEL_FLOW): ('fuel, bytes 4-5, liters per hour in 1/128, ten times a second, zero while the truck pushes the engine. Our own decoding',
                           "the dash's average economy (DASH_FITS) and the tank gauge (GAUGE_FELL_FASTER). Bytes 2 and 3 are the oil's, see truck_facts"),
  (TRUCK_BUS, ENGINE): ('engine speed and torque', 'see truck_live. The peaks end at 372 hp and 849 lb-ft, the engine is rated 370 and 850'),
  (TRUCK_BUS, TRANSMISSION): ('tow/haul', 'see truck_live'),
  (TRUCK_BUS, BOOST): ('boost and the exhaust brake switch, not whether it is braking', 'see truck_live'),
  (TRUCK_BUS, TEMPERATURES): ('coolant', 'see truck_live'),
  (TRUCK_BUS, OUTSIDE): ('outside temperature', 'see truck_live. Too warm until the truck has moved, see below'),
  (TRUCK_BUS, TIRES): ('four pressures, bytes 3-6. Which wheel is which is unknown', 'see truck_live'),
  (CAMERA_BUS, CRUISE): ('cruise on', "openpilot's own cruise state: the same seconds on every drive"),
  (SENT_BUS, CRUISE): ("the same message as the truck got it: with other gas or brake openpilot has the pedals, else the truck's cruise has them",
                       'see truck_live.Pedals'),
  (TRUCK_BUS, BUTTONS): ('cancel and the two cruise buttons on the wheel, byte 0 bits 0, 6 and 7', 'the cruise goes off within 0.1 s of them'),
  (TRUCK_BUS, LANE_BUTTON): ('the lane keeping button, byte 7 bit 1', 'the steering goes off with it'),
  (TRUCK_BUS, BATTERY): ('battery, byte 6, tenths of a volt', 'see truck_live'),
  (TRUCK_BUS, GEAR): ('the gear it is really in, byte 2, upper half', 'see truck_live'),
  (TRUCK_BUS, STEERING): ("the steering wheel's angle, bytes 0-1, half degrees from 2048", "openpilot's own angle: the same on four whole drives"),
  (TRUCK_BUS, FUEL): ('tank gauge, byte 1, half liters, and the odometer, bytes 3-6, tenths of a kilometer',
                      "see truck_live. The odometer: 0x3ac in 899 moments of 80 drives, always 140,000.4 miles above it, and the owner's about 148,000"),
  (TRUCK_BUS, GEARBOX): ('transmission temperature, byte 1, degrees Celsius plus 50', 'see truck_facts'),
  (TRUCK_BUS, FLUIDS): ('exhaust cleaning, steps of its filter and DEF in percent, bytes 0, 1 and 5', 'see truck_facts'),
  (TRUCK_BUS, SERVICE): ('kilometers, percent of oil life and engine hours since the oil change, bytes 0-4', 'see truck_facts'),
  (TRUCK_BUS, PARKED): ('minutes the truck stood before this start, bytes 6-7', "the comma's clock, see truck_facts"),
  (TRUCK_BUS, 0x144): ('the gear the transmission wants and is in, byte 1, and the speeds of its output and input, bytes 3-6', 'see truck_shifts'),
  ANSWERS: ('what a gauge in the OBD port asked the engine computer, never asked by the comma', 'see truck_engine'),
}
# The fuel scale that fits the dash's own average best, over three chains of drives: (miles, milliliters per hour and unit).
DASH_FITS = ((301, 7.78), (93, 7.84), (75, 7.91))
DASH_TOLERANCE = .02
# Over almost a full tank the gauge fell this much faster than the engine's count. The gauge moves in steps and unevenly:
# over two shorter stretches it was 14% faster and 1% slower. So the count can be low, and the page says so.
GAUGE_FELL_FASTER = .09
DECODED = {(TRUCK_BUS, address) for address in (ENGINE, TRANSMISSION, BOOST, TEMPERATURES, OUTSIDE)} | {(CAMERA_BUS, CRUISE)}
WANTED = {key: SOURCES[key] for key in DECODED | {(TRUCK_BUS, SPEED), (TRUCK_BUS, TIRES)}} | {
  (TRUCK_BUS, FUEL_FLOW): 6, (SENT_BUS, CRUISE): 8, (TRUCK_BUS, BUTTONS): 2, (TRUCK_BUS, LANE_BUTTON): 8} | FACT_SOURCES | {(TRUCK_BUS, FUEL): 7, ANSWERS: 3}
for key, length in (*EXTRA_FRAMES.items(), *EXTRA_NEWEST.items()):
  WANTED[key] = max(length, WANTED.get(key, 0))
LOWEST_BYTES = frozenset(address & 0xff for _, address in WANTED)

SAMPLE_NS = 95_000_000  # ten a second; the bus delivers every 10 ms
MAX_STEP_S = 1.0  # a longer hole in the log is a gap and never bridged
MAX_AGE_S = 1.0  # speed, fuel, engine and modes; the slow messages come once a second
STANDING_MPH = 0.5
RUNNING_RPM = 400
# The outside sensor sits in the engine's heat while the truck stands. It has settled after a mile and only at some speed.
OUTSIDE_AFTER_MILES, OUTSIDE_FROM_MPH = 1.0, 15.0
MPS_PER_MPH = KM_PER_MILE / 3.6
GPS = 'gpsLocationExternal'  # only its height and the direction of travel are read, once a second, see _height and _compass
MAX_GPS_ERROR_M, FEET_PER_M = 25.0, 3.28084
COMPASS_FROM_MPS, MAX_COMPASS_ERROR = 5.0, 20.0  # slower than that GPS doesn't know where the truck is headed
MOTION = frozenset(('accelerometer', 'gyroscope'))
RETAIN = KINDS | MOTION | frozenset(('can', 'carControl', 'carParams', 'clocks', 'selfdriveState', 'userBookmark', GPS))
MIN_WALL_NS, MAX_WALL_NS = 1_700_000_000 * 10**9, 4_000_000_000 * 10**9

# A mark is often pressed after the event, when the driver has long taken over. So it also says who drove before that.
MARK_LOOKBACK_S = 120.0
MIN_DRIVING_S = 1.0  # shorter spells of cruise or steering are flicker
MAX_MARKS = 200

SUMS = ('miles', 'seconds', 'gallons', 'idleSeconds', 'idleGallons', 'towMiles', 'towSeconds', 'exhaustBrakeMiles', 'exhaustBrakeSeconds',
        'steeringSeconds', 'cruiseSeconds', 'takeovers')
HIGHEST = ('coolantMaxF', 'boostMaxPsi', 'horsepowerMax', 'torqueMaxLbFt', 'outsideMaxF')
LOWEST = ('outsideMinF',)
SUMMARY_KEYS = (*SUMS, *HIGHEST, *LOWEST, 'coolantStartF', 'tiresPsi', 'counterStart', 'counterEnd')


class OtherVehicle(Exception):
  pass


def counter_of(fuel: bytes) -> int | None:
  """The odometer out of the tank gauge's message, on the scale of counterStart. None for what no odometer shows."""
  miles = int.from_bytes(fuel[3:7], 'big') / 10 / KM_PER_MILE
  return round(miles * 10) - COUNTER_ZERO if 0 < miles < MAX_ODOMETER_MILES else None


class _Switch:
  """How long something was on: the same as aol_statistics over every sample, but only the changes are kept."""

  def __init__(self):
    self.changes: list[tuple[int, bool, bool]] = []
    self.last = None
    self.gap = False

  def add(self, stamp, on):
    if self.last is not None and not 0 < stamp - self.last <= MAX_PAIR_SECONDS * 1e9:
      self.gap = True
    if not self.changes or self.changes[-1][2] != on:
      self.changes.append((stamp, True, on))
    self.last = stamp

  def seconds(self, first, last):
    if self.gap or self.last is None or max(self.changes[0][0] - first, last - self.last) > MAX_PAIR_SECONDS * 1e9:
      return None, None
    result = aol_statistics([*self.changes, (self.last, True, False)] if self.last > self.changes[-1][0] else self.changes, first, last,
                            max_pair_seconds=math.inf)
    return result['aolSeconds'], result['aolPercent']


class DriveStatistics:
  """The numbers of the Truck page's "Last drives", the same as Galaxy's drive statistics have for this drive (drive_analysis, drive_shares).

  Those read the short log. The recorder puts every tenth of these messages there, so here every tenth counts too.
  """
  KINDS = ('carState', 'carControl', 'selfdriveState')
  EVERY = 10

  def __init__(self):
    self.counts = dict.fromkeys(self.KINDS, 0)
    self.steering, self.cruise = _Switch(), _Switch()
    self.first: dict[str, int] = {}
    self.last: dict[str, int] = {}
    self.before = None
    self.distance, self.takeovers, self.cruise_on, self.gap = 0.0, 0, False, False

  def wants(self, kind) -> bool:
    self.counts[kind] += 1
    return self.counts[kind] % self.EVERY == 1

  def add(self, kind, stamp, event):
    if stamp <= 0 or not event.valid:
      return
    if kind == 'carControl':
      self.steering.add(stamp, bool(event.carControl.latActive))
      return
    late = kind in self.last and stamp <= self.last[kind]
    if kind == 'carState':
      speed = float(event.carState.vEgo)
      if late or not -.5 <= speed <= MAX_SPEED_MPS:
        self.gap, self.before = True, None
        return
      speed, cruise = max(0.0, speed), bool(event.carState.cruiseState.enabled)
      self.takeovers += self.cruise_on and not cruise and speed > MIN_TAKEOVER_SPEED_MPS
      self.cruise_on = cruise
      self.cruise.add(stamp, cruise)
      if self.before is not None:
        if (seconds := (stamp - self.before[0]) / 1e9) > MAX_PAIR_SECONDS:
          self.gap = True
        else:
          self.distance += (self.before[1] + speed) * .5 * seconds
      self.before = stamp, speed
    elif late:
      self.gap = True
      return
    self.first.setdefault(kind, stamp)
    self.last[kind] = stamp

  def result(self) -> dict | None:
    if self.gap or len(self.first) < 2 or (last := max(self.last.values())) <= (first := min(self.first.values())):
      return None
    steering, cruise = self.steering.seconds(first, last), self.cruise.seconds(first, last)
    return {'distanceMeters': round(self.distance, 2), 'durationSeconds': round((last - first) / 1e9, 3), 'steeringPercent': steering[1],
            'cruisePercent': cruise[1], 'takeovers': self.takeovers if cruise[0] is not None else None}


class TripSummary:
  """Fed with messages in log order; result() at any time. All it knows is a few numbers, so it can be saved and go on later."""

  def __init__(self, marks: Iterable[int] = ()):
    """marks: times (logMonoTime) at which the phone's button was pressed during this drive."""
    self.pressed: set[int] = set()
    self.presses: list[int] = []
    self.press(marks)
    self.marks: list[dict] = []
    self.speeds: deque[tuple[int, float | None]] = deque(maxlen=600)  # of the last minute
    self.gear = None
    self.statistics = DriveStatistics()
    self.driving: deque[tuple[int, tuple[bool, str] | None]] = deque(maxlen=200)  # since when, who
    self.segments: list[tuple[int, int]] = []  # first bus message, number
    self.segment: int | None = None
    self.mph = None
    self.pedals = Pedals()
    self.sums = dict.fromkeys(SUMS, 0.0) | {'takeovers': 0}
    self.seen: set[str] = set()
    self.extremes: dict[str, float] = {}
    self.power: deque[tuple[float, float]] = deque(maxlen=10)
    self.latest: dict = {}
    self.steering = (0, False)
    self.first = self.last = None
    self.wall_offset_ns = None
    self.vehicle = False
    self.heights = 0  # GPS messages so far
    self.coolant_start = self.tires = self.counter_start = self.counter_end = self.counter_seen = None
    self.cruise_on = False
    self.report: DriveReport | None = DriveReport()
    self.miles = dict.fromkeys(MILES, 0.0)
    self.facts: TruckFacts | None = TruckFacts()
    self.extras = Extras()
    self.way: Way | None = Way()

  def press(self, marks: Iterable[int]):
    """More presses of the phone's button. One that comes late is still put where it belongs if that was in the last minute."""
    self.presses = sorted({*self.presses, *(set(marks) - self.pressed)})
    self.pressed.update(self.presses)

  def take(self, kind: str, raw: bytes):
    """One message as it stands in the log."""
    if kind == 'can':
      self._can(*can_frames(raw, LOWEST_BYTES, WANTED))
    elif kind == GPS:
      self.heights += 1
      if self.heights % 10 == 1:
        self.add(opened(raw))
    elif kind != 'selfdriveState':
      self.add(opened(raw), kind if raw.startswith(USUAL, WORD) else None)
    elif self.statistics.wants(kind):
      event = opened(raw)
      self.statistics.add(kind, int(event.logMonoTime), event)

  def add(self, event, kind=None):
    """kind: if it's known already, asking the message costs more than most of its values."""
    kind, stamp = kind or event.which(), int(event.logMonoTime)
    if kind in DriveStatistics.KINDS and self.statistics.wants(kind):
      self.statistics.add(kind, stamp, event)
    if kind == 'carControl' or kind in KINDS:
      self._report(lambda report: report.add(kind, stamp, event))
    if kind in MOTION:
      self._motion(stamp, kind, getattr(event, kind))
    elif kind == 'can':
      self._can(stamp, [(key, bytes(frame.dat)) for frame in event.can if (key := (frame.src, frame.address)) in WANTED])
    elif kind == 'carControl' and event.valid:
      control = event.carControl
      self.steering = stamp, bool(control.latActive)
      pose = control.orientationNED
      if self.facts is not None:
        self.facts.course.pose(pose[1] if len(pose) == 3 else None)
      if self.way is not None:
        self.way.yaw = pose[2] if len(pose) == 3 else None
    elif kind == GPS:
      self._height(event.gpsLocationExternal)
      self._compass(event.gpsLocationExternal)
    elif kind == 'userBookmark':
      self._mark(stamp, 'screen')
    elif kind == 'clocks':
      # Not valid until the comma knows the time. The last one counts for the whole drive.
      if event.valid and MIN_WALL_NS <= event.clocks.wallTimeNanos <= MAX_WALL_NS:
        self.wall_offset_ns = int(event.clocks.wallTimeNanos) - stamp
    elif kind == 'carParams' and event.valid:
      if str(event.carParams.carFingerprint) != FINGERPRINT:
        raise OtherVehicle
      self.vehicle = True

  def _motion(self, stamp, kind, sensor):
    which = sensor.which()
    if which in ('gyroUncalibrated', 'gyro', 'acceleration') and len(values := getattr(sensor, which).v) == 3:
      taken, at = sensor.timestamp / 1e9, stamp / 1e9
      self.extras.give('motion', taken if abs(taken - at) < .5 else at, kind, *values)

  def _height(self, gps):
    """The height and how good it is. Nothing else of this message: where the truck is must never get into the trip log."""
    # Before the first sample there is no course yet that it could belong to.
    if self.facts is not None and self.first is not None and gps.hasFix and 0 < gps.verticalAccuracy <= MAX_GPS_ERROR_M and -1500 < gps.altitude < 20_000:
      self.facts.course.height(gps.altitude * FEET_PER_M)

  def _compass(self, gps):
    """Where the truck is headed, and again nothing else."""
    if self.first is not None and gps.hasFix and gps.speed >= COMPASS_FROM_MPS and 0 < gps.bearingAccuracyDeg <= MAX_COMPASS_ERROR:
      self._way(lambda way: way.compass(gps.bearingDeg))

  def _way(self, use):
    """Like the report: an extra that can fail without costing the trip log anything."""
    if self.way is not None:
      try:
        return use(self.way)
      except Exception:
        self.way = None

  def _can(self, stamp, frames):
    if self.segment is not None:
      if self.segment > 0 and not self.segments:  # the first logs are gone
        if self.way is not None:
          self.way.late = True
        if self.facts is not None:
          self.facts.unseen()
      self.segments.append((stamp, self.segment))
      self.segment = None
    for key, data in frames:
      self.latest[key] = stamp, data
      if key == ANSWERS and self.facts is not None:
        self.facts.engine.answer(stamp, data)
      if key in EXTRA_FRAMES and len(data) >= WANTED[key]:
        self.extras.give('frame', stamp, key[1], data)
      if key[1] in (BUTTONS, LANE_BUTTON) and len(data) >= WANTED[key]:
        self._report(lambda report, key=key, data=data: report.button(stamp, key[1], data))
    if (camera := self._frame(stamp, (CAMERA_BUS, CRUISE), Pedals.MAX_AGE_S)) is not None:
      self.pedals.compare(stamp, camera, self._frame(stamp, (SENT_BUS, CRUISE), Pedals.MAX_AGE_S), self.latest[CAMERA_BUS, CRUISE][0])
    if self.last is None or stamp - self.last >= SAMPLE_NS:
      self._sample(stamp)

  def settle(self):
    """Works out what can be, so that little is left for the end."""
    if self.first is not None:
      self._report(lambda report: report.settle(self.first))

  def _report(self, use):
    """The report is an extra: whatever goes wrong in it costs the report and never the trip log's numbers."""
    if self.report is not None:
      try:
        return use(self.report)
      except Exception:
        self.report = None

  def _frame(self, stamp, key, max_age_s=MAX_AGE_S):
    received, data = self.latest.get(key, (None, b''))
    return data if len(data) >= WANTED[key] and 0 <= stamp - received <= max_age_s * 1e9 else None

  def _sum(self, **amounts):
    for name, amount in amounts.items():
      self.sums[name] += amount
      self.seen.add(name)

  def _extreme(self, name, value, pick):
    if value is not None:
      self.extremes[name] = pick(value, self.extremes.get(name, value))

  def _sample(self, stamp):
    frames = {key: data for key in DECODED if (data := self._frame(stamp, key, VALUE_MAX_AGE_S if key[1] == OUTSIDE else MAX_AGE_S)) is not None}
    raw_speed, flow = self._frame(stamp, (TRUCK_BUS, SPEED)), self._frame(stamp, (TRUCK_BUS, FUEL_FLOW))
    if self.first is None:
      if raw_speed is None:
        return  # The log starts a moment before the truck's messages do.
      self.first = self.last = stamp
    step = (stamp - self.last) / 1e9
    self.last = stamp
    if step > MAX_STEP_S:
      if self.way is not None:
        self.way.lost += step
      step = 0.0
      self.power.clear()
      self.cruise_on = False
      self.driving.clear()
    values = decode(frames)
    speed = _word(raw_speed, 4) * .0078125 / KM_PER_MILE if raw_speed is not None else None
    if speed is not None and speed > 130:
      speed = None
    self.mph, self.gear = speed, values['gear']
    self.speeds.append((stamp, speed))
    hours = step / 3600
    self._sum(seconds=step)
    gallons = _word(flow, 4) * FUEL_FLOW_LITERS_PER_HOUR / LITERS_PER_GALLON * hours if flow is not None else None
    if gallons is not None:
      self._sum(gallons=gallons)
    steering_at, steering = self.steering
    controls = abs(stamp - steering_at) <= MAX_AGE_S * 1e9  # another process writes these, so one can come a moment early
    if controls:
      self._sum(steeringSeconds=step * steering)
    if speed is not None:
      self._sum(miles=speed * hours)
      if values['engineRpm'] is not None:
        idling = values['engineRpm'] >= RUNNING_RPM and speed < STANDING_MPH
        self._sum(idleSeconds=step * idling)
        if gallons is not None:
          self._sum(idleGallons=gallons * idling)
      for name, on in (('tow', values['towHaul']), ('exhaustBrake', values['exhaustBrake'])):
        if on is not None:
          self._sum(**{f'{name}Miles': speed * hours * on, f'{name}Seconds': step * on})
      if self.sums['miles'] >= OUTSIDE_AFTER_MILES and speed >= OUTSIDE_FROM_MPH:
        self._extreme('outsideMinF', values['outsideF'], min)
        self._extreme('outsideMaxF', values['outsideF'], max)
    if values['cruise'] is not None:
      active = values['cruise'] == 'active'
      # The same rule as on the Truck page: cruise that ends in a standstill is not somebody taking over.
      ended = self.cruise_on and not active and speed is not None and speed * MPS_PER_MPH > MIN_TAKEOVER_SPEED_MPS
      self._sum(cruiseSeconds=step * active, takeovers=int(ended))
      self.cruise_on = active

    who = self.pedals.who(stamp, values['cruise'])
    self._report(lambda report: report.who(stamp, who))
    if speed is not None:
      if controls:
        self.miles['steering' if steering else 'slow'] += speed * hours * (steering or speed < SLOW_MPH)
      if who in ('openpilot', 'cruise'):
        self.miles[who] += speed * hours
    who = (steering, who) if controls and who is not None else None
    if not self.driving or self.driving[-1][1] != who:
      self.driving.append((stamp, who))
    while self.presses and self.presses[0] <= stamp:
      self._mark(self.presses.pop(0), 'phone')

    self._extreme('coolantMaxF', values['coolantF'], max)
    self._extreme('boostMaxPsi', values['boostPsi'], max)
    if self.coolant_start is None:
      self.coolant_start = values['coolantF']
    power = None
    if values['horsepower'] is not None:
      # Averaged over a second: a gear change makes the torque jump for a few hundredths of one.
      self.power.append((values['horsepower'], values['torqueLbFt']))
      if len(self.power) == self.power.maxlen:
        power = [max(0, round(sum(pair[column] for pair in self.power) / len(self.power))) for column in (0, 1)]
        for name, highest in zip(('horsepowerMax', 'torqueMaxLbFt'), power, strict=True):
          self._extreme(name, highest, max)
    if (tires := self._frame(stamp, (TRUCK_BUS, TIRES), VALUE_MAX_AGE_S)) is not None and all(5 <= pressure <= 120 for pressure in tires[3:7]):
      # The lowest per tire: a sensor that has not reported yet still shows the warm value from before. The truck's own order is kept.
      self.tires = [min(pair) for pair in zip(tires[3:7], self.tires or tires[3:7], strict=True)]
    if (fuel := self._frame(stamp, (TRUCK_BUS, FUEL), VALUE_MAX_AGE_S)) is not None and (counter := counter_of(fuel)) is not None:
      # A single damaged message must not become the beginning or the end of a drive: a value counts once the one next to it agrees.
      seen, self.counter_seen = self.counter_seen, (self.latest[(TRUCK_BUS, FUEL)][0], counter)
      if seen is not None and seen[0] != self.counter_seen[0] and abs(counter - seen[1]) <= COUNTER_STEP:
        self.counter_end = counter
        self.counter_start = seen[1] if self.counter_start is None else self.counter_start
    self._facts(stamp, step, speed, gallons, values, power)
    self.extras.give('look', self.latest)
    self.extras.give('sample', stamp, step, speed, gallons, values, power)
    self._way(lambda way: way.drive(step, speed * hours if speed is not None else 0.0, values['gear']))

  def _facts(self, stamp, step, speed, gallons, values, power):
    """Like the report: an extra that can fail without costing the trip log anything."""
    if self.facts is not None:
      try:
        self.facts.hills.brakes(self._frame(stamp, (TRUCK_BUS, SPEED)))
        self.facts.add(step, speed, gallons, values, power)
        self.facts.engine.truck(stamp, step, gallons, values, power, self._frame(stamp, (TRUCK_BUS, FLUIDS), VALUE_MAX_AGE_S),
                                self.facts.course.pitch)
        if self.facts.due():
          self.facts.second(speed, values, {key: data for key in SLOW_KEYS if (data := self._frame(stamp, key, VALUE_MAX_AGE_S)) is not None})
      except Exception:
        self.facts = None

  def _facts_result(self) -> dict | None:
    try:
      return self.facts.result() | self.extras.result() if self.facts is not None and self.first is not None else None
    except Exception:
      return None

  def _mark(self, stamp, source):
    spells = [spell for spell in self.driving if spell[0] <= stamp]
    known = next(((at, mph) for at, mph in reversed(self.speeds) if at <= stamp), None)
    if source == 'phone' and (known is None or stamp - known[0] > 2 * MAX_AGE_S * 1e9) or len(self.marks) >= MAX_MARKS:
      return  # that moment wasn't recorded
    mph = known and known[1]
    place = next(((start, number) for start, number in reversed(self.segments) if start <= stamp), None)
    now = spells[-1][1] if spells else None
    before = ended = None
    for (since, who), (until, _) in zip(reversed(spells[:-1]), reversed(spells[1:]), strict=True):
      if stamp - until > MARK_LOOKBACK_S * 1e9:
        break
      if who is not None and who != now and until - since >= MIN_DRIVING_S * 1e9:
        before, ended = who, max(0.0, round((stamp - until) / 1e9, 1))
        break
    self.marks.append({'monoNs': stamp, 'source': source, 'segment': place and place[1], 'second': place and round((stamp - place[0]) / 1e9, 1),
                       'speedMph': None if mph is None else round(mph), 'driving': now and list(now),
                       'before': before and list(before), 'beforeSeconds': ended})

  def form(self) -> dict | None:
    """The form of the way, see way_form. It isn't part of the result: that goes into the trip log and its answers, and this doesn't."""
    return self._way(lambda way: way.result()) if self.first is not None else None

  def result(self) -> dict:
    digits = {'miles': 3, 'gallons': 4, 'idleGallons': 4, 'towMiles': 3, 'exhaustBrakeMiles': 3, 'takeovers': None}
    summary = {name: round(self.sums[name], digits.get(name, 1)) if name in self.seen else None for name in SUMS}
    summary |= {name: self.extremes.get(name) for name in (*HIGHEST, *LOWEST)}
    start = (self.first + self.wall_offset_ns) / 1e9 if self.first is not None and self.wall_offset_ns is not None else None
    marks = [mark | {'atSeconds': round((mark['monoNs'] - self.first) / 1e9, 1)} for mark in self.marks] if self.first is not None else []
    return summary | {'startTime': start and round(start, 1), 'coolantStartF': self.coolant_start, 'tiresPsi': self.tires,
                      'counterStart': self.counter_start, 'counterEnd': self.counter_end, 'marks': marks, 'parked': self.gear == 'P',
                      'statistics': self.statistics.result(), 'truck': self._facts_result(),
                      'report': self._report(lambda report: report.result(self.first, self.miles)) if self.first is not None else None}
