"""Read-only live values of the Ram 2500 HD for Galaxy's Truck page.

The truck sends all of this on its own bus; nothing is requested or sent. No
subscription exists until an authenticated request arrives. The worker reads
once a second and sleeps after six seconds without a viewer.

Worker and subscription then stay until Galaxy ends, for the next viewer:
- A `can` queue has 64 places for readers and never gives one back. When they
  run out, every reader is thrown off for a moment, the driving processes too.
  A phone that locks and wakes with this page open must not use them up.
- With every message the sender signals the thread that subscribed, by number,
  also after it has ended. A living thread keeps its number from becoming that
  of something else. The signal is blocked in it, so it doesn't wake for it.

While the phone's Dashboard is open the same worker reads ten times a second and also keeps rows, see truck_rows.

Only values that were checked on recorded drives are decoded here (each against
a second source: the engine computer's own answers, the comma, the truck's
speed, or the same value in another unit). Byte positions are for the Cummins
RAM_HD_5TH_GEN only, so any other vehicle gets no values.
"""

from collections import deque
import math
import signal
import threading
from struct import pack
import time

from openpilot.starpilot.galaxy.fuel_range import Gauge


FINGERPRINT = 'RAM_HD_5TH_GEN'
SAMPLE_INTERVAL_S = 1.0
CLIENT_IDLE_S = 6.0
VEHICLE_CHECK_S = 30.0
# The slowest messages come once a second. Older values are left out, never held.
VALUE_MAX_AGE_S = 3.5
MAX_EVENTS = 1000

TRUCK_BUS, CAMERA_BUS = 0, 2
SENT_BUS = 128  # what the panda passed on to the truck
ENGINE, SPEED, TRANSMISSION, TEMPERATURES, BATTERY, GEAR = 0x108, 0x11c, 0x170, 0x180, 0x200, 0x2a8
CRUISE, CRUISE_SPEED = 0x1f4, 0x1f5
TIRES, BOOST, RANGE, FUEL, BODY, ECONOMY, OUTSIDE = 0x305, 0x30a, 0x30e, 0x310, 0x334, 0x3aa, 0x3c9
SOURCES = {(TRUCK_BUS, address): 8 for address in (ENGINE, SPEED, TRANSMISSION, TEMPERATURES, BATTERY, GEAR, TIRES, BOOST, RANGE, FUEL, BODY,
                                                  ECONOMY)}
SOURCES |= {(TRUCK_BUS, OUTSIDE): 4, (CAMERA_BUS, CRUISE): 8, (CAMERA_BUS, CRUISE_SPEED): 8}

LITERS_PER_GALLON = 3.785411784
KM_PER_MILE = 1.609344
MAX_ODOMETER_MILES = 1_000_000
KPA_PER_PSI = 6.894757
NM_PER_LBFT = 1.3558179
DOORS = ('driver', 'passenger', 'rearLeft', 'rearRight')
VALUE_KEYS = ('speedMph', 'gear', 'engineRpm', 'torqueLbFt', 'horsepower', 'boostPsi', 'coolantF', 'intakeF', 'outsideF', 'batteryVolts',
              'fuelGallons', 'rangeMiles', 'economyMpg', 'tiresPsi', 'towHaul', 'exhaustBrake', 'cruise', 'cruiseSetMph', 'doorsOpen', 'locked',
              'odometerMiles')


def _word(data, index):
  return data[index] << 8 | data[index + 1]


def _fahrenheit(raw):
  """One byte, degrees Celsius plus 40. 0xff and 0xfe mean no reading."""
  return round((raw - 40) * 1.8 + 32) if raw < 0xfe else None


def _within(value, low, high, digits=0):
  if not low <= value <= high:
    return None
  return round(value, digits) if digits else round(value)


def decode(frames):
  """Project fresh frames, {(bus, address): bytes}, onto a fixed list of values in US units; absent stays None, never zero."""
  result = dict.fromkeys(VALUE_KEYS)

  if engine := frames.get((TRUCK_BUS, ENGINE)):
    rpm = _within(_word(engine, 0), 0, 6000)
    torque = ((engine[2] & 0x1f) << 8 | engine[3]) * .25 - 500
    result['engineRpm'] = rpm
    if rpm is not None and -500 < torque <= 1500:
      # Below zero the engine is being pushed: engine braking.
      result['torqueLbFt'] = round(torque / NM_PER_LBFT) if rpm else 0
      result['horsepower'] = max(0, round(torque / NM_PER_LBFT * rpm / 5252))
  if speed := frames.get((TRUCK_BUS, SPEED)):
    result['speedMph'] = _within(_word(speed, 4) * .0078125 / KM_PER_MILE, 0, 130)

  if transmission := frames.get((TRUCK_BUS, TRANSMISSION)):
    gear = {0: 'P', 1: 'R', 2: 'N', 4: 'D'}.get(transmission[0] >> 2 & 7)
    actual = frames.get((TRUCK_BUS, GEAR))
    if gear == 'D' and actual and 1 <= actual[2] >> 4 <= 6:
      gear = f'D{actual[2] >> 4}'
    result['gear'] = gear
    result['towHaul'] = bool(transmission[1] & 0x02)
  if boost := frames.get((TRUCK_BUS, BOOST)):
    result['boostPsi'] = round(boost[6] / KPA_PER_PSI) if boost[6] < 0xfe else None
    result['exhaustBrake'] = bool(boost[2] & 0x80)

  if temperatures := frames.get((TRUCK_BUS, TEMPERATURES)):
    result['intakeF'], result['coolantF'] = _fahrenheit(temperatures[0]), _fahrenheit(temperatures[1])
  if outside := frames.get((TRUCK_BUS, OUTSIDE)):
    # Degrees Fahrenheit plus 40; the next byte repeats it in Celsius.
    if abs((outside[1] - 40) * 1.8 + 32 - (outside[0] - 40)) <= 2:
      result['outsideF'] = outside[0] - 40
  if battery := frames.get((TRUCK_BUS, BATTERY)):
    result['batteryVolts'] = _within(battery[6] / 10, 6, 18, 1)

  if fuel := frames.get((TRUCK_BUS, FUEL)):
    result['fuelGallons'] = round(fuel[1] * .5 / LITERS_PER_GALLON, 1) if fuel[1] < 0xfe else None
    result['odometerMiles'] = _within(int.from_bytes(fuel[3:7], 'big') / 10 / KM_PER_MILE, .1, MAX_ODOMETER_MILES, 1)
  if distance := frames.get((TRUCK_BUS, RANGE)):
    kilometers = (distance[0] & 0x0f) << 8 | distance[1]
    result['rangeMiles'] = round(kilometers / KM_PER_MILE) if kilometers < 0xffe else None
  if economy := frames.get((TRUCK_BUS, ECONOMY)):
    result['economyMpg'] = _within(_word(economy, 0) / 10, .1, 60, 1)
  if tires := frames.get((TRUCK_BUS, TIRES)):
    pressures = list(tires[3:7])  # in the truck's own order. Which wheel is which isn't proven: see TIRES_PROVEN in truck.js
    result['tiresPsi'] = pressures if 5 <= min(pressures) and max(pressures) <= 120 else None

  cruise, set_speed = frames.get((CAMERA_BUS, CRUISE)), frames.get((CAMERA_BUS, CRUISE_SPEED))
  if cruise:
    active = bool(cruise[2] & 0x20)
    result['cruise'] = 'active' if active else 'ready' if cruise[2] & 0x10 else 'off'
    if active and set_speed:
      result['cruiseSetMph'] = _within(set_speed[2], 1, 130)

  if body := frames.get((TRUCK_BUS, BODY)):
    result['doorsOpen'] = [name for index, name in enumerate(DOORS) if body[2] >> index + 1 & 1]
    # Set means unlocked: it clears by itself at about 15 mph and sets when a front door is opened in Park.
    result['locked'] = not body[0] & 0x40
  return result


class Pedals:
  """Whose foot is on gas and brake while the cruise is on. The trip log and the Dashboard both ask this, so they can't disagree.

  openpilot does gas and brake on this truck by changing the camera's cruise message on its way to the truck. So that
  message is compared with the copy the truck got. carControl.longActive can't tell: it is off even while openpilot does it.
  What openpilot sent, on eight recorded drives: 6127 of 6141 frames differ with it on the pedals, 10 of 43897 without, all at a change.
  """
  WINDOW_S = 0.5  # goes by most frames of this time, so a single odd one changes nothing
  MAX_AGE_S = 0.1

  def __init__(self):
    self.pairs: deque[tuple[int, bool]] = deque()  # when, whether openpilot had changed the camera's gas or brake
    self.compared = None

  def compare(self, now, camera, sent, received):
    """Both frames not older than MAX_AGE_S, or None. The counter in byte 6 says which belong together. received: when the camera's came."""
    if camera is None or sent is None or camera[6] >> 4 != sent[6] >> 4 or received == self.compared:
      return
    self.compared = received
    self.pairs.append((now, camera[:6] != sent[:6]))
    while now - self.pairs[0][0] > self.WINDOW_S * 1e9:
      self.pairs.popleft()

  def who(self, now, cruise):
    """'you', 'cruise' or 'openpilot'. None: the cruise is on but nothing says whose, or nobody knows whether it is on."""
    if cruise != 'active':
      return None if cruise is None else 'you'
    if not self.pairs or now - self.pairs[-1][0] > self.WINDOW_S * 1e9:
      return None
    return 'openpilot' if 2 * sum(changed for _, changed in self.pairs) > len(self.pairs) else 'cruise'


def boot_ns():
  """The clock of pandad's stamps. It also runs through a suspend, so a frame from before one is simply old."""
  return time.clock_gettime_ns(getattr(time, 'CLOCK_BOOTTIME', time.CLOCK_MONOTONIC))


FRAME_BYTES = 16  # of one entry in the list of frames: address, bus and a pointer to the payload


def _mark(address, bus):
  return pack('<IHBB', address, 0, bus, 0)


def _start(message, frames):
  """Where the list of frames begins in the raw message. None: not laid out as cereal does it today, or not certain."""
  if len(frames) < 2 or not frames[0].address:
    return None
  start = message.find(_mark(frames[0].address, frames[0].src))
  return start if start >= 0 and message.startswith(_mark(frames[1].address, frames[1].src), start + FRAME_BYTES) else None


def _places(message, frames, start, key):
  """Where in the list the frames with this address and bus are, the last one first."""
  if start is None:  # look at every one
    yield from (place for place in reversed(range(len(frames))) if (frames[place].src, frames[place].address) == key)
    return
  # The pointer behind each address never looks like one: bytes 4 and 5 of a mark are zero, a pointer has its kind there.
  at = start + len(frames) * FRAME_BYTES
  while (at := message.rfind(_mark(key[1], key[0]), start, at)) >= 0:
    yield (at - start) // FRAME_BYTES


def newest_frames(messages, parse, sources=SOURCES):
  """Newest payload and time stamp per wanted frame, from raw `can` messages, oldest first.

  Looking at each frame is the expensive part: there are 5,000 a second. So a message is first searched for the address
  of a frame that is still missing, and its bytes then tell where in the list that frame is.
  """
  found, missing = {}, {key: key[1].to_bytes(4, 'little') for key in sources}
  for message in reversed(messages):
    here = [key for key, address in missing.items() if address in message]
    if not here:
      continue
    event = parse(message)
    frames, stamp = event.can, int(event.logMonoTime)
    start = _start(message, frames)
    for key in here:
      # After a hold-up one message can carry the same frame twice; the last is the newest.
      if data := next((data for place in _places(message, frames, start, key) if len(data := bytes(frames[place].dat)) >= sources[key]), None):
        found[key] = (stamp, data)
        del missing[key]
    if not missing:
      break
  return found


class CanReader:
  def __init__(self, clock_ns=boot_ns):
    from openpilot.cereal import messaging

    self.messaging, self.clock_ns = messaging, clock_ns
    self.sock = messaging.sub_sock('can', conflate=False)
    self.latest, self.seen = {}, []
    self.messages, self.pedals = None, Pedals()  # only the Dashboard needs these

  def sample(self):
    """Fresh frames only, judged by their own time stamp: a queue left by a stopped publisher or a pause never shows."""
    raw = (self.seen + self.messaging.drain_sock_raw(self.sock))[-MAX_EVENTS:]
    self.seen = []
    self.latest.update(newest_frames(raw, self.messaging.log_from_bytes))
    return self._fresh(VALUE_MAX_AGE_S)

  def _fresh(self, seconds):
    now = self.clock_ns()
    self.latest = {key: (stamp, data) for key, (stamp, data) in self.latest.items() if 0 <= now - stamp <= VALUE_MAX_AGE_S * 1e9}
    return {key: data for key, (stamp, data) in self.latest.items() if now - stamp <= seconds * 1e9}

  def row(self):
    """One row for the Dashboard, None while the truck sends nothing. What sample() needs is looked for in these messages once a second."""
    from openpilot.starpilot.galaxy.truck_rows import CRUISE_BYTES, CRUISE_SOURCES, FAST_SOURCES, FRESH_S, Messages, project

    if self.messages is None:
      self.messages = Messages()  # nothing can have arrived there yet
      return None
    raw = self.messaging.drain_sock_raw(self.sock)[-MAX_EVENTS:]
    self.seen = (self.seen + raw)[-MAX_EVENTS:]
    for message in raw:
      # Every one of the cruise frames, as in the trip log: who has the pedals goes by most of them.
      if CRUISE_BYTES in message and (found := newest_frames((message,), self.messaging.log_from_bytes, CRUISE_SOURCES)):
        self.latest.update(found)
        stamp = max(at for at, _ in found.values())
        camera, sent = (data if 0 <= stamp - at <= Pedals.MAX_AGE_S * 1e9 else None
                        for at, data in (self.latest.get(key, (0, None)) for key in CRUISE_SOURCES))
        self.pedals.compare(stamp, camera, sent, self.latest.get((CAMERA_BUS, CRUISE), (0, None))[0])
    self.latest.update(newest_frames(raw, self.messaging.log_from_bytes, FAST_SOURCES))
    messages, frames, now = self.messages.sample(), self._fresh(FRESH_S), self.clock_ns()
    return project(frames, messages, lambda cruise: self.pedals.who(now, cruise)) if frames else None

  def forget(self):
    """Drops what piled up while nobody was looking."""
    self.messaging.drain_sock_raw(self.sock)
    self.latest, self.seen = {}, []
    if self.messages is not None:
      self.messages.forget()

  def close(self):
    self.sock = self.messages = None


class TruckLive:
  def __init__(self, vehicle, reader_factory=CanReader, clock=time.monotonic):
    """vehicle returns the fingerprint of the running or last known vehicle, or None."""
    self.vehicle, self.reader_factory, self.clock = vehicle, reader_factory, clock
    self.lock = threading.Lock()
    self.stop_event = threading.Event()
    self.viewer = threading.Event()
    self.worker = None  # one for all viewers, see above
    self.last_request = self.last_sample = 0.0
    self.last_rows_request = -math.inf
    self.rows = None  # the Dashboard's, once one was open
    self.rows_failed = False
    self.supported = None
    self.vehicle_checked = -math.inf
    self.values = None
    self.gauge = Gauge()  # of the tank, for the miles left
    self.failed = self.closed = False

  def _supported(self):
    now = self.clock()
    if self.supported is not True and now - self.vehicle_checked >= 2.0 or now - self.vehicle_checked >= VEHICLE_CHECK_S:
      try:
        self.supported = self.vehicle() == FINGERPRINT
      except (OSError, RuntimeError, AttributeError, KeyError, TypeError, ValueError):
        self.supported = None
      self.vehicle_checked = now
    return self.supported

  def snapshot(self, after=None):
    """state: current, waiting (just opened), off (the truck sends nothing), other-vehicle or unavailable.

    With after, the time of the newest row a phone has or 0, this is for the Dashboard and brings the rows since then.
    """
    with self.lock:
      if self.closed:
        raise OSError('Truck reader closed')
      supported = self._supported()
      if supported:
        self.last_request = self.clock()
        if after is not None:
          self.last_rows_request = self.last_request
        self.viewer.set()
        if self.worker is None:
          self.worker = threading.Thread(target=self._run, daemon=True, name='galaxy-truck')
          self.worker.start()
      sampled = self.last_sample and self.clock() - self.last_sample <= VALUE_MAX_AGE_S
      if not supported:
        state = 'unavailable' if supported is None else 'other-vehicle'
      elif self.failed or after is not None and self.rows_failed:
        state = 'unavailable'
      elif not sampled:
        state = 'waiting'
      else:
        state = 'current' if self.values is not None else 'off'
      result = {'schemaVersion': 1, 'state': state, 'values': dict(self.values) if state == 'current' else None}
      if after is not None:
        rows = list(self.rows or ()) if state == 'current' else []
        # A time from the future is from before the comma's last start.
        result['rows'] = rows if rows and after > rows[-1]['ms'] else [row for row in rows if row['ms'] > after]
      return result

  def tank(self) -> float | None:
    """Gallons in the tank by the middle of the last minute, None while the truck sends nothing."""
    with self.lock:
      return self.gauge.level() if self.values is not None else None

  def _second_of_rows(self, reader):
    """An error here costs the Dashboard its rows and nothing else: the Truck page's values are read as ever."""
    from openpilot.starpilot.galaxy.truck_rows import ROW_INTERVAL_S, ROWS_KEPT

    if self.rows is None:
      self.rows = deque(maxlen=ROWS_KEPT)
    try:
      for _ in range(round(SAMPLE_INTERVAL_S / ROW_INTERVAL_S)):
        if self.stop_event.wait(ROW_INTERVAL_S):
          return
        if (row := reader.row()) is not None:
          with self.lock:
            self.rows.append({'ms': boot_ns() // 1_000_000} | row)
      failed = False
    except Exception:
      failed = True
      self.stop_event.wait(SAMPLE_INTERVAL_S)
    with self.lock:
      self.rows_failed = failed
      if failed:
        self.rows.clear()

  def _run(self):
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR2})
    reader, resumed = None, True
    while not self.stop_event.is_set():
      self.viewer.wait()
      try:
        if reader is None:
          reader = self.reader_factory()
        elif resumed:
          reader.forget()
        resumed = False
        if self.clock() - self.last_rows_request < CLIENT_IDLE_S:
          self._second_of_rows(reader)
        else:
          self.stop_event.wait(SAMPLE_INTERVAL_S)
        if self.stop_event.is_set():
          break
        frames = reader.sample()
        with self.lock:
          self.values = decode(frames) if frames else None
          if self.values is None:
            self.gauge.forget()  # the next thing it shows can be a full tank
          else:
            self.gauge.add(self.values['fuelGallons'])
          self.last_sample, self.failed = self.clock(), False
      except Exception:
        with self.lock:
          self.values, self.failed = None, True
        self.stop_event.wait(SAMPLE_INTERVAL_S)
      with self.lock:
        if self.clock() - self.last_request >= CLIENT_IDLE_S:
          self.viewer.clear()
          self.values, self.last_sample, resumed = None, 0.0, True
          self.gauge.forget()
          if self.rows is not None:
            self.rows.clear()
    if reader is not None:
      reader.close()

  def close(self):
    with self.lock:
      self.closed = True
      self.stop_event.set()
      self.viewer.set()
      worker = self.worker
    if worker is not None:
      worker.join(timeout=0.25)
