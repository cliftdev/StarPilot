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

Only values that were checked on recorded drives are decoded here (each against
a second source: the engine computer's own answers, the comma, the truck's
speed, or the same value in another unit). Byte positions are for the Cummins
RAM_HD_5TH_GEN only, so any other vehicle gets no values.
"""

import math
import signal
import threading
import time


FINGERPRINT = 'RAM_HD_5TH_GEN'
SAMPLE_INTERVAL_S = 1.0
CLIENT_IDLE_S = 6.0
VEHICLE_CHECK_S = 30.0
# The slowest messages come once a second. Older values are left out, never held.
VALUE_MAX_AGE_S = 3.5
MAX_EVENTS = 1000

TRUCK_BUS, CAMERA_BUS = 0, 2
ENGINE, SPEED, TRANSMISSION, TEMPERATURES, BATTERY, GEAR = 0x108, 0x11c, 0x170, 0x180, 0x200, 0x2a8
CRUISE, CRUISE_SPEED = 0x1f4, 0x1f5
TIRES, BOOST, RANGE, FUEL, BODY, ECONOMY, OUTSIDE = 0x305, 0x30a, 0x30e, 0x310, 0x334, 0x3aa, 0x3c9
SOURCES = {(TRUCK_BUS, address): 8 for address in (ENGINE, SPEED, TRANSMISSION, TEMPERATURES, BATTERY, GEAR, TIRES, BOOST, RANGE, FUEL, BODY,
                                                  ECONOMY)}
SOURCES |= {(TRUCK_BUS, OUTSIDE): 4, (CAMERA_BUS, CRUISE): 8, (CAMERA_BUS, CRUISE_SPEED): 8}

LITERS_PER_GALLON = 3.785411784
KM_PER_MILE = 1.609344
KPA_PER_PSI = 6.894757
NM_PER_LBFT = 1.3558179
DOORS = ('driver', 'passenger', 'rearLeft', 'rearRight')
VALUE_KEYS = ('speedMph', 'gear', 'engineRpm', 'torqueLbFt', 'horsepower', 'boostPsi', 'coolantF', 'intakeF', 'outsideF', 'batteryVolts',
              'fuelGallons', 'rangeMiles', 'economyMpg', 'tiresPsi', 'towHaul', 'exhaustBrake', 'cruise', 'cruiseSetMph', 'doorsOpen', 'locked')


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
  if distance := frames.get((TRUCK_BUS, RANGE)):
    kilometers = (distance[0] & 0x0f) << 8 | distance[1]
    result['rangeMiles'] = round(kilometers / KM_PER_MILE) if kilometers < 0xffe else None
  if economy := frames.get((TRUCK_BUS, ECONOMY)):
    result['economyMpg'] = _within(_word(economy, 0) / 10, .1, 60, 1)
  if tires := frames.get((TRUCK_BUS, TIRES)):
    pressures = sorted(tires[3:7])
    # Which wheel is which has not been checked, so the page never names one.
    result['tiresPsi'] = pressures if 5 <= pressures[0] and pressures[-1] <= 120 else None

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


def boot_ns():
  """The clock of pandad's stamps. It also runs through a suspend, so a frame from before one is simply old."""
  return time.clock_gettime_ns(getattr(time, 'CLOCK_BOOTTIME', time.CLOCK_MONOTONIC))


def newest_frames(messages, parse, sources=SOURCES):
  """Newest payload and time stamp per wanted frame, from raw `can` messages, oldest first.

  Unpacking a message is the expensive part. Each one is first searched for the address of a frame that is still
  missing, so of a second of traffic only about one message in ten is unpacked.
  """
  found, missing = {}, {key: key[1].to_bytes(4, 'little') for key in sources}
  for message in reversed(messages):
    if not any(address in message for address in missing.values()):
      continue
    event = parse(message)
    stamp = int(event.logMonoTime)
    for frame in reversed(event.can):  # after a hold-up one message can carry the same frame twice; the last is the newest
      key = (frame.src, frame.address)
      if key in missing and len(data := bytes(frame.dat)) >= sources[key]:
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
    self.latest = {}

  def sample(self):
    """Fresh frames only, judged by their own time stamp: a queue left by a stopped publisher or a pause never shows."""
    raw = self.messaging.drain_sock_raw(self.sock)[-MAX_EVENTS:]
    self.latest.update(newest_frames(raw, self.messaging.log_from_bytes))
    now = self.clock_ns()
    self.latest = {key: (stamp, data) for key, (stamp, data) in self.latest.items() if 0 <= now - stamp <= VALUE_MAX_AGE_S * 1e9}
    return {key: data for key, (_, data) in self.latest.items()}

  def close(self):
    self.sock = None


class TruckLive:
  def __init__(self, vehicle, reader_factory=CanReader, clock=time.monotonic):
    """vehicle returns the fingerprint of the running or last known vehicle, or None."""
    self.vehicle, self.reader_factory, self.clock = vehicle, reader_factory, clock
    self.lock = threading.Lock()
    self.stop_event = threading.Event()
    self.viewer = threading.Event()
    self.worker = None  # one for all viewers, see above
    self.last_request = self.last_sample = 0.0
    self.supported = None
    self.vehicle_checked = -math.inf
    self.values = None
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

  def snapshot(self):
    """state: current, waiting (just opened), off (the truck sends nothing), other-vehicle or unavailable."""
    with self.lock:
      if self.closed:
        raise OSError('Truck reader closed')
      supported = self._supported()
      if supported:
        self.last_request = self.clock()
        self.viewer.set()
        if self.worker is None:
          self.worker = threading.Thread(target=self._run, daemon=True, name='galaxy-truck')
          self.worker.start()
      sampled = self.last_sample and self.clock() - self.last_sample <= VALUE_MAX_AGE_S
      if not supported:
        state = 'unavailable' if supported is None else 'other-vehicle'
      elif self.failed:
        state = 'unavailable'
      elif not sampled:
        state = 'waiting'
      else:
        state = 'current' if self.values is not None else 'off'
      return {'schemaVersion': 1, 'state': state, 'values': dict(self.values) if state == 'current' else None}

  def _run(self):
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR2})
    reader, resumed = None, True
    while not self.stop_event.is_set():
      self.viewer.wait()
      try:
        if reader is None:
          reader = self.reader_factory()
        elif resumed:
          reader.sample()  # drops what piled up since the last viewer
        resumed = False
        if self.stop_event.wait(SAMPLE_INTERVAL_S):
          break
        frames = reader.sample()
        with self.lock:
          self.values = decode(frames) if frames else None
          self.last_sample, self.failed = self.clock(), False
      except Exception:
        with self.lock:
          self.values, self.failed = None, True
        self.stop_event.wait(SAMPLE_INTERVAL_S)
      with self.lock:
        if self.clock() - self.last_request >= CLIENT_IDLE_S:
          self.viewer.clear()
          self.values, self.last_sample, resumed = None, 0.0, True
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
