"""Reads the Ram's drives for the trip log in a process of its own, also the one being driven, minute by minute.

The comma loses its power with the key, so a report that is made afterwards would never be seen in the truck. This process
follows the log the recorder is writing. When the truck is put in Park only the last seconds are left to work out.

It must never disturb the driving:
- It has a process of its own, or it would hold up Galaxy's pages whenever something more important takes its core.
- It runs when nothing else wants the core (SCHED_IDLE), only on cores 0 to 2, and takes at most a quarter of one. Cores 3 to 7
  belong to the panda, the camera, the model and the control loops.
- Galaxy stops it (SIGSTOP) while an alert shows, while the comma is warm or busy and for two minutes after a start, see Road.
- When memory runs out it goes first. It subscribes to nothing, tells openpilot nothing and isn't known to openpilot's manager.
  If it dies, a report is missing and nothing else. It dies with Galaxy, and a lock keeps a second one away.

After each finished log, and at once in Park, everything it knows about the drive is saved in one small file. The next start
goes on from there with whatever can still be read. No minute is read twice.
"""

from collections.abc import Callable
import fcntl
import hashlib
import io
import json
import math
import os
from pathlib import Path
import pickle
import re
import resource
import select
import signal
import subprocess
import sys
import tempfile
import time

import zstandard

from openpilot.starpilot.galaxy import (drive_report, log_follow, trip_summary, truck_course, truck_engine, truck_extras, truck_facts, truck_hills, truck_live,
                                        truck_shakes, truck_shifts, truck_slowed, truck_weight, way_form)
from openpilot.starpilot.galaxy.log_follow import LogFollower
from openpilot.starpilot.galaxy.trip_reader_start import CORES, give_way, settle_down
from openpilot.starpilot.galaxy.trip_summary import RETAIN, OtherVehicle, TripSummary


SHARE = .25  # of one core, while driving
WAIT_S, WAIT_PARKED_S = .25, .1  # until it looks again whether the recorder has written something
START = 'openpilot.starpilot.galaxy.trip_reader_start'
ROUTE = re.compile(r'[0-9A-Za-z_|.-]{1,160}')
MAX_STATE_BYTES = 1 << 26
BEHIND_S = 3.0  # not farther behind the recorder than this: up to date
SOON_MPH, SOON_S, SOON_MILES = 10.0, 20.0, .2  # the truck may be about to park, so the phone gets the report in advance

# What a saved state is made of. It only fits the program that wrote it, so every one of these files is part of its name.
SAVED = {trip_summary: ('TripSummary', 'DriveStatistics', '_Switch'), truck_live: ('Pedals',), drive_report: ('DriveReport', '_Series', '_Found'),
         truck_facts: [kind.__name__ for kind in truck_facts.CLASSES], truck_course: ('Course',), truck_hills: ('Hills',), truck_engine: ('Engine',),
         truck_extras: ('Extras',), truck_slowed: ('Slowed',), truck_weight: ('Weight',), truck_shakes: ('Shakes',), truck_shifts: ('Shifts',),
         way_form: ('Way',)}


def program(read=Path.read_bytes) -> bytes:
  return hashlib.sha256(b''.join(read(Path(file)) for file in (*(module.__file__ for module in (*SAVED, log_follow)), __file__))).digest()


PROGRAM = program()
KNOWN = {('collections', 'deque'), ('array', '_array_reconstructor'), ('array', 'array'),
         *(('builtins', name) for name in ('bytearray', 'set', 'frozenset')),
         *((module.__name__, name) for module, names in SAVED.items() for name in names)}


class _Unpickler(pickle.Unpickler):
  def find_class(self, module, name):
    if (module, name) not in KNOWN:
      raise pickle.UnpicklingError(f'{module}.{name} is not part of a saved drive')
    return super().find_class(module, name)


def state_path(folder: Path, route: str) -> Path:
  return folder / f'{route}.state'


class DriveReader:
  """One drive, from its first log to the last one there is."""

  def __init__(self, root: Path, route: str, folder: Path | None = None):
    """folder: where its state is saved, None for nowhere."""
    if not ROUTE.fullmatch(route):
      raise ValueError('Invalid drive')
    self.root, self.route, self.path = root, route, folder and state_path(folder, route)
    self.trip = TripSummary()
    self.number, self.count, self.files = -1, None, 0  # the newest log, how much of it is known (None: all), logs finished
    self.log: LogFollower | None = None
    self._load()

  def _load(self):
    try:
      raw = self.path.read_bytes() if self.path is not None and self.path.stat().st_size <= MAX_STATE_BYTES else b''
      if raw[:32] != PROGRAM or hashlib.sha256(raw[64:]).digest() != raw[32:64]:
        return
      route, *state = _Unpickler(io.BytesIO(zstandard.ZstdDecompressor().decompress(raw[64:], MAX_STATE_BYTES * 4))).load()
      if route == self.route:
        self.number, self.count, self.files, self.trip = state
    except (OSError, pickle.UnpicklingError, zstandard.ZstdError, ValueError, TypeError, EOFError, AttributeError, KeyError, IndexError):
      pass  # then from the beginning

  def save(self):
    """All or nothing, whenever the power goes. Without it nothing is wrong, only read again."""
    if self.path is None:
      return
    state = self.route, self.number, None if self.log is None else self.log.count, self.files, self.trip
    packed = zstandard.ZstdCompressor(level=1).compress(pickle.dumps(state, protocol=5))
    new = self.path.with_suffix('.new')
    try:
      with open(new, 'wb', opener=lambda path, flags: os.open(path, flags | os.O_NOFOLLOW, 0o600)) as file:
        file.write(PROGRAM + hashlib.sha256(packed).digest() + packed)
        file.flush()
        os.fsync(file.fileno())
      os.replace(new, self.path)
      folder = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
      try:
        os.fsync(folder)
      finally:
        os.close(folder)
    except OSError:
      try:
        new.unlink(missing_ok=True)  # a full disk needs the space
      except OSError:
        pass

  def _file(self, number) -> Path:
    return self.root / f'{self.route}--{number}' / 'rlog.zst'

  def _after(self, number) -> int | None:
    """The next log. The first ones of a drive can be gone already."""
    if self._file(number + 1).exists():
      return number + 1
    start = f'{self.route}--'
    with os.scandir(self.root) as entries:
      numbers = sorted(int(entry.name[len(start):]) for entry in entries if entry.name.startswith(start) and entry.name[len(start):].isdecimal())
    return next((found for found in numbers if found > number and self._file(found).exists()), None)

  def _open(self) -> bool:
    while True:
      if self.count is None:
        if (number := self._after(self.number)) is None:
          return False
        self.number, self.count = number, 0
        self.trip.segment = number
      try:
        self.log = LogFollower(self._file(self.number), RETAIN, self.count)
        return True
      except OSError:
        self.files, self.count = self.files + 1, None  # deleted since

  def finish(self):
    """This log has nothing more to give."""
    if self.log is not None:
      self.log.close()
      self.log, self.count = None, None
      self.files += 1
      if not self.trip.vehicle:
        raise OtherVehicle  # The car's name is in every log. Without it nothing here can be trusted.

  def step(self) -> bool:
    """Reads a little more. False: there is nothing more now. After the last log of a finished drive that is its end."""
    if self.log is None and not self._open():
      return False
    try:
      messages = self.log.read()
      for kind, raw in messages or ():
        self.trip.take(kind, raw)
    except (OtherVehicle, MemoryError):
      raise
    except Exception:
      self.log.ended, messages = True, []  # damaged on the disk: nothing after this place can be trusted, but the other logs can
    if messages is None and self._after(self.number) is None:
      return False  # the recorder is still writing it
    self.trip.settle()
    if self.log.ended or messages is None:
      self.finish()
      self.save()
    return True

  def result(self) -> dict | None:
    return self.trip.result() if self.trip.first is not None else None

  def close(self):
    if self.log is not None:
      self.log.close()


def read_drive(root: Path, route: str, folder: Path | None = None, marks=()) -> dict | None:
  """A whole drive in one go. None if it holds nothing for this page."""
  reader = DriveReader(root, route, folder)
  reader.trip.press(marks)
  try:
    while reader.step():
      pass
    reader.finish()
    return reader.result()
  except OtherVehicle:
    return None
  finally:
    reader.close()


class Work:
  """What the process does, one small step at a time: first the drive being driven, then older ones."""

  def __init__(self, root: Path, folder: Path, tell: Callable[[dict], None], boottime=lambda: time.clock_gettime(time.CLOCK_BOOTTIME)):
    self.root, self.folder, self.tell, self.boottime = root, folder, tell, boottime
    self.live: str | None = None
    self.old: list[str] = []
    self.marks: dict[str, list[int]] = {}
    self.reader: DriveReader | None = None  # of the live drive
    self.older: DriveReader | None = None
    self.parked, self.told_at = False, -math.inf
    self.useless: set[str] = set()

  def order(self, live, old, marks):
    if live != self.live and self.reader is not None:
      self.reader.save()
      self.reader.close()
      self.reader = None
    self.live, self.old, self.marks = live, old, marks
    if self.older is not None and self.older.route not in old:
      self.older.close()
      self.older = None

  def _say(self, kind, reader, summary):
    self.tell({'kind': kind, 'route': reader.route, 'files': reader.files, 'summary': summary,
               'way': reader.trip.form() if summary and kind != 'soon' else None})

  def step(self) -> bool:
    """False: nothing to do right now."""
    if self.live is not None and self.live not in self.useless:
      if self.reader is None:
        self.reader, self.parked = DriveReader(self.root, self.live, self.folder), False
      self.reader.trip.press(self.marks.get(self.live, ()))
      try:
        worked = self.reader.step()
      except OtherVehicle:
        self.useless.add(self.live)
        worked = False
      if self._announce(self.reader) or worked:
        return True
    for route in self.old:
      if route not in self.useless:
        self._read_old(route)
        return True
    return False

  def _announce(self, reader) -> bool:
    trip = reader.trip
    if trip.gear != 'P':
      self.parked = False
    if trip.last is None or not trip.vehicle or self.boottime() - trip.last / 1e9 > BEHIND_S:
      return False
    if trip.gear == 'P' and not self.parked:
      self.parked = True
      self._say('park', reader, reader.result())
      reader.save()  # the key goes off any moment
    elif (trip.gear != 'P' and trip.mph is not None and trip.mph < SOON_MPH and trip.sums['miles'] >= SOON_MILES and
          self.boottime() - self.told_at >= SOON_S):
      self._say('soon', reader, reader.result())
    else:
      return False
    self.told_at = self.boottime()
    return True

  def _read_old(self, route):
    if self.older is None or self.older.route != route:
      if self.older is not None:
        self.older.close()
      self.tell({'kind': 'reading', 'route': route})
      self.older = DriveReader(self.root, route, self.folder)
      self.older.trip.press(self.marks.get(route, ()))
    try:
      if self.older.step():
        return
      self.older.finish()
      summary = self.older.result()
    except OtherVehicle:
      summary = None
    self._say('done', self.older, summary)
    self.useless.add(route)  # done with it, whatever Galaxy says next
    self.older.close()
    self.older = None


def rest(worked: bool, parked: bool, used: float) -> float:
  """Seconds until the next step, after one that took so much processor time."""
  if not worked:
    return WAIT_PARKED_S if parked else WAIT_S
  return 0.0 if parked else used * (1 / SHARE - 1)


def run(root: Path, folder: Path):
  """The process itself, see trip_reader_start. It gets lines of JSON from Galaxy and answers with the same."""
  folder.mkdir(mode=0o700, parents=True, exist_ok=True)
  lock = os.open(folder / 'lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
  try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
  except BlockingIOError:
    return
  answers = os.fdopen(os.dup(1), 'wb', buffering=0)
  os.dup2(2, 1)  # whatever a library prints is no answer
  work = Work(root, folder, lambda answer: answers.write(json.dumps(answer, separators=(',', ':')).encode() + b'\n'))
  pending, parked, wait = b'', False, 0.0
  while True:
    if select.select([0], [], [], wait)[0]:
      if not (more := os.read(0, 1 << 16)):
        return
      *lines, pending = (pending + more).split(b'\n')
      for order in map(json.loads, lines[-1:]):
        if parked != order['parked']:
          give_way(parked := order['parked'])
        work.order(order['live'], order['old'], order['marks'])
    before = time.process_time()
    worked = work.step()
    used = time.process_time() - before
    wait = rest(worked, parked, used)


class ReaderProcess:
  """Galaxy's side of it: starts it, gives it work, holds it, and is never held up or harmed by it."""
  TRIES = 5

  def __init__(self, root: Path, folder: Path, monotonic=time.monotonic):
    self.root, self.folder, self.monotonic = root, folder, monotonic
    self.child: subprocess.Popen | None = None
    self.pending, self.sent, self.held, self.ready = b'', None, False, False
    self.failures, self.retry_at = 0, -math.inf
    self.at = None  # the older drive it is reading
    self.lost: dict[str, int] = {}  # drives it died with
    self.live: str | None = None  # the newest drive it was asked to follow

  def _start(self):
    environment = os.environ | {'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1'}
    self.child = subprocess.Popen([sys.executable, '-m', START, str(os.getpid()), str(self.root), str(self.folder)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, env=environment)
    for pipe in (self.child.stdin, self.child.stdout):
      os.set_blocking(pipe.fileno(), False)
    self.pending, self.sent, self.held, self.ready, self.at = b'', None, False, False, None

  def _signal(self, number):
    try:
      self.child.send_signal(number)
    except OSError:
      pass

  def _gone(self):
    """It died, or could not be started."""
    if self.at is not None:
      self.lost[self.at] = self.lost.get(self.at, 0) + 1
    self.failures += 1
    self.retry_at = self.monotonic() + min(300, 5 * 2 ** self.failures)
    self.close()

  def turn(self, pace: str, live: str | None, old: list[str], marks: dict[str, list[int]]) -> list[dict]:
    """Called a few times a second. pace: 'stop', 'slowly' or 'parked'. Its answers since the last time."""
    if self.child is not None and self.child.poll() is not None:
      self._gone()
    if live is not None and live != self.live:  # A new drive has all its tries: with the comma on between two drives Galaxy isn't started again.
      self.live, self.failures, self.retry_at = live, 0, -math.inf
      self.lost.clear()
    if pace == 'stop' and self.child is not None and not self.held:
      if not self.ready:
        self._read()
      if not self.ready:
        self.close()  # held before it is tied to Galaxy, it could stay behind
        return []
      self._signal(signal.SIGSTOP)
      self.held = True
    if pace == 'stop':
      return []
    old = [route for route in old if self.lost.get(route, 0) < 2]
    if self.child is None:
      if live is None and not old or self.failures >= self.TRIES or self.monotonic() < self.retry_at:
        return []
      try:
        self._start()
      except (OSError, ValueError, subprocess.SubprocessError):
        self._gone()
        return []
    if self.held:
      self._signal(signal.SIGCONT)
      self.held = False
    order = {'parked': pace == 'parked', 'live': live, 'old': old, 'marks': marks}
    try:
      if order != self.sent:
        line = json.dumps(order, separators=(',', ':')).encode() + b'\n'
        if self.child.stdin.write(line) != len(line):
          raise BrokenPipeError
        self.sent = order
    except BlockingIOError:
      pass
    except OSError:
      self._gone()
      return []
    self._read()
    *lines, self.pending = self.pending.split(b'\n')
    answers = [json.loads(line) for line in lines]
    for answer in answers:
      self.at = answer['route'] if answer['kind'] == 'reading' else None if answer['kind'] == 'done' else self.at
    return [answer for answer in answers if answer['kind'] not in ('ready', 'reading')]

  def _read(self):
    try:
      while more := self.child.stdout.read(1 << 16):
        self.pending += more
        self.ready = True
    except OSError:
      pass

  def unfinished(self) -> set[str]:
    """Drives that were begun and still have a recording, also if the recorder's lock on their last log is still there."""
    routes = {path.name.removesuffix('.state') for path in self.folder.glob('*.state')}
    gone = {route for route in routes if next(self.root.glob(f'{route}--*'), None) is None}
    for route in gone:
      self.forget(route)
    return routes - gone

  def forget(self, route: str):
    """The drive is in the trip log now."""
    for path in (state_path(self.folder, route), state_path(self.folder, route).with_suffix('.new')):
      try:
        path.unlink(missing_ok=True)
      except OSError:
        pass

  def close(self):
    if self.child is not None:
      self._signal(signal.SIGKILL)
      for pipe in (self.child.stdin, self.child.stdout):
        pipe.close()
      try:
        self.child.wait(timeout=2)
      except subprocess.TimeoutExpired:
        pass
      self.child = None


class Road:
  """Whether it may read now, from what openpilot tells everybody anyway: three messages, a few times a second.

  Each message queue has 64 places for readers and never gives one back, see truck_live. A Galaxy that keeps crashing takes new ones
  with every start. So one that began in the middle of a drive takes none here and reads nothing until that drive is over.
  """
  SERVICES = {'deviceState': 3.0, 'carState': 1.0, 'selfdriveState': 1.0}  # how old each may be
  LOADING_S = 120.0
  BUSY_PERCENT = 88.0  # cores 0 to 2 on average
  WARM_C = 80.0  # 176 F. The hottest sensor in 39 recorded drives was 73, and openpilot itself reacts far above.
  QUIET_S = 2.0  # so long nothing may have been in the way

  def __init__(self, boottime=lambda: time.clock_gettime(time.CLOCK_BOOTTIME), receive=None):
    self.boottime, self.receive = boottime, receive
    self.latest: dict[str, tuple[float, object]] = {}
    self.born, self.blocked_at = boottime(), -math.inf
    self.sockets: dict[str, object] = {}

  def _receive(self, name):
    from openpilot.cereal import messaging
    if name not in self.sockets:  # once for as long as Galaxy runs, always in the same thread
      signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR2})
      self.sockets[name] = messaging.sub_sock(name, conflate=True)
    raw = self.sockets[name].receive(non_blocking=True)
    return None if raw is None else messaging.log_from_bytes(raw)

  def _message(self, name):
    received, event = self.latest.get(name, (-math.inf, None))
    return getattr(event, name) if event is not None and self.boottime() - received <= self.SERVICES[name] else None

  def look(self):
    for name in self.SERVICES:
      if name != 'deviceState' and not (self.driving() and self.born < self._started() + self.LOADING_S):
        return
      if (event := (self.receive or self._receive)(name)) is not None:
        self.latest[name] = event.logMonoTime / 1e9, event

  def _started(self) -> float:
    return self._message('deviceState').startedMonoTime / 1e9

  def driving(self) -> bool:
    """The comma is on the road and records, whatever the gear."""
    device = self._message('deviceState')
    return device is not None and bool(device.started)

  def pace(self, off: bool, while_driving: bool) -> str:
    """off: the truck is off and the comma has power. while_driving: the switch."""
    now, device = self.boottime(), self._message('deviceState')
    if now < self.LOADING_S:
      return 'stop'
    if off:
      return 'parked'
    car, state = self._message('carState'), self._message('selfdriveState')
    if device is None or car is None or state is None or not device.started or now - self._started() < self.LOADING_S or \
       device.thermalStatus.raw or max([device.maxTempC, *device.cpuTempC]) >= self.WARM_C:
      return 'stop'
    if str(car.gearShifter) == 'park' and abs(car.vEgo) < .3:
      return 'parked'
    cores = list(device.cpuUsagePercent)[:len(CORES)]
    if state.alertSize.raw or not cores or sum(cores) / len(cores) >= self.BUSY_PERCENT:
      self.blocked_at = now
    return 'slowly' if while_driving and now - self.blocked_at >= self.QUIET_S else 'stop'


def measure(root: Path, folder: Path, route: str):
  """What it costs on this device: reads a recorded drive as while driving, into a new folder in this one. The numbers are for one core."""
  settle_down()
  reader, started, saves = DriveReader(root, route, folder), time.monotonic(), [0.0]
  save, base, slowest = reader.save, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024, 0.0

  def timed():
    before = time.monotonic()
    save()
    saves.append(time.monotonic() - before)
  reader.save = timed
  while True:
    before = time.process_time()
    worked = reader.step()
    slowest = max(slowest, used := time.process_time() - before)
    if not worked:
      break
    time.sleep(rest(True, False, used))
  reader.finish()
  total, before = time.process_time(), time.monotonic()
  summary = reader.result()
  files, most = max(reader.files, 1), resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
  size = reader.path.stat().st_size // 1024 if reader.path.exists() else 0
  print(f'{files} logs in {time.monotonic() - started:.0f} s, processor time {total / files:.2f} s for each, longest step {slowest * 1000:.0f} ms')
  print(f'saving: {size} kB, at most {max(saves) * 1000:.0f} ms. The report at the end: {time.monotonic() - before:.2f} s, {len(json.dumps(summary))} bytes')
  print(f'memory: {base} MB at the start, at most {most} MB')


if __name__ == '__main__':
  from openpilot.common.hardware.hw import Paths
  from openpilot.starpilot.storage import galaxy_storage_root
  if len(sys.argv) not in (3, 4) or sys.argv[1] != '--measure':
    sys.exit('--measure DRIVE [FOLDER]')
  with tempfile.TemporaryDirectory(prefix='trip-measure-', dir=galaxy_storage_root()) as new:  # the same disk as in earnest
    measure(Path(sys.argv[3] if len(sys.argv) > 3 else Paths.log_root()), Path(new), sys.argv[2])
