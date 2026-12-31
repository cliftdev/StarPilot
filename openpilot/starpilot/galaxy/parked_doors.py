"""Doors and locks of the Ram 2500 HD while it is parked, and when the comma would have locked it. Read only: nothing here can send.

The owner sometimes forgets to lock the truck. Before the comma may ever do that by itself, this shows on the phone what the
doors and locks did after the key went off, and writes down the moment at which the rule below would have locked. So the rule
can be judged on weeks of real parking: did it come too early, with somebody still around or inside, or too late?

It needs a comma that keeps its power with the key off. Without that nothing is ever written.

The rule: a door was opened since the key went off, now all are closed and the truck is unlocked, and for five minutes nothing
moved: no door, no lock, no switch, no key, and the truck's bus didn't wake up either (a key that comes near or a touched handle
wakes it). Once, until a door or lock moves again. What isn't known counts as a reason not to lock. The hood, a key left inside
and somebody sitting inside aren't known on this truck yet.

One thread of Galaxy with one place in the `can` queue, kept for good, see truck_live. It reads only while the key is off.
"""

from collections.abc import Callable
import json
import math
import os
from pathlib import Path
import signal
import threading
import time

from openpilot.starpilot.galaxy.trip_log import TripStore, parse_json
from openpilot.starpilot.galaxy.truck_live import BODY, DOORS, FINGERPRINT, MAX_EVENTS, TRUCK_BUS, VEHICLE_CHECK_S, boot_ns, newest_frames


PARKED_VERSION = 1
REMOTE, ALARM, SWITCH = 0x1c0, 0x1c8, 0x355
SOURCES = {(TRUCK_BUS, REMOTE): 6, (TRUCK_BUS, ALARM): 4, (TRUCK_BUS, SWITCH): 8, (TRUCK_BUS, BODY): 8}
TAILGATE = 'tailgate'  # from a public list, never seen moving on this truck. Open means: don't lock
OPENINGS = {name: 1 << index + 1 for index, name in enumerate(DOORS)} | {TAILGATE: 0x40}

LOCK_AFTER_S = 300.0
CAUSE_S = 2.0      # a lock moves at most 0.1 s after the key, handle or switch that made it
SILENT_S = 5.0     # the truck's slowest regular message comes once a second
DEAF_S = 5.0       # pandad's messages come 100 times a second, also while the truck is silent
UNATTENDED_S = 3600.0  # so long without a move, and nobody sits inside waiting
LOOK_S, DRIVING_LOOK_S = .5, 2.0
PANDA_AGE_S = 1.0  # its state comes ten times a second
SETTLE_S = 10.0    # changes are written together, this long after the last one
ALIVE_S = 3600.0   # and once an hour, so a comma that lost its power leaves the last time at which all was well
BRIEF_S = 30.0     # openpilot starting with the key on, or the key off for a moment
MAX_NOTES, MAX_BUS_NOTES, MAX_WOULD = 300, 100, 50  # of one parking
KEPT = 60          # parkings the phone gets
STORED, TRIM_BYTES = 100, 500_000  # a larger file is written anew with the last ones

# Byte 0 of the remote message. 0x23, 0x43 and 0x44 were seen on this truck just before it unlocked, the others are from a public list.
REMOTES = {0x21: 'key', 0x23: 'key', 0x24: 'key', 0x43: 'handle', 0x44: 'handle', 0x81: 'app', 0x83: 'app'}
SWITCH_IDLE = 0x0c
CAUSES = ('key', 'handle', 'app', 'switch', 'remote', 'itself')
MOVES = ('open', 'close', 'lock', 'unlock')
AFTER = (*MOVES, 'remote', 'switch', 'gap', 'key')
BUS_NOTES = ('asleep', 'awake', 'quiet', 'gap')
KINDS = (*MOVES, 'remote', 'switch', 'alarm', *BUS_NOTES)
BUS = ('awake', 'quiet', 'asleep')  # quiet: other units still talk, but not the one that knows the doors


class Parking:
  """From the key going off until it comes on. Fed with what the truck says, in seconds since then."""

  def __init__(self, identifier: str, began: int = 0, whole=True):
    self.identifier, self.began = identifier, began  # began: ns on the clock of pandad's stamps
    self.whole = whole  # the key was seen going off, so nobody got out before
    self.locked: bool | None = None
    self.open: frozenset[str] | None = None
    self.notes: list[list] = []
    self.more = 0
    self.would: list[dict] = []  # when it would have locked, what the truck's bus did then, and what came after it
    self.now = self.moved = 0.0
    self.changed = 0.0  # since when locks and doors are as they are now
    self.rest: dict | None = None  # the longest time in which no door and no lock moved, with nobody inside as far as known
    self.used = False   # a door was opened since the key went off
    self.done = False   # it would have locked, and no door or lock moved since
    self.bus = 'awake'
    self.heard: float | None = None  # the last message about the doors
    self.talked: float | None = None  # the last message of any unit
    self.cause: tuple[float, str] | None = None
    self.last = {REMOTE: 0, SWITCH: SWITCH_IDLE, ALARM: None}
    self.end: str | None = None

  @classmethod
  def resume(cls, record: dict, at: float) -> 'Parking':
    """The same parking after a restart of Galaxy. Nobody knows what happened in between."""
    self = cls(record['id'], record['began'], record['whole'])
    for key in ('used', 'done', 'more', 'rest'):
      setattr(self, key, record[key])
    self.notes, self.would = [list(note) for note in record['notes']], [dict(item) for item in record['would']]
    self._missed(max(at, record['seconds']))
    return self

  def _note(self, at: float, kind: str, detail: str = '', moved=True):
    if moved:
      self.moved = max(self.moved, at)
    if kind in AFTER:
      for item in self.would:
        # A press on the key or a switch is somebody there. If it moved the lock, that says more.
        if item['after'] is None or item['after'] in ('remote', 'switch') and kind in ('lock', 'unlock') and at - item['then'] <= CAUSE_S:
          item |= {'after': kind, 'then': round(at, 1), 'by': detail}
    if kind in MOVES:
      self.done = False
    # The bus may wake up every few minutes for days. That must not take the places of the doors.
    quiet = kind in BUS_NOTES
    if sum((note[1] in BUS_NOTES) == quiet for note in self.notes) < (MAX_BUS_NOTES if quiet else MAX_NOTES):
      self.notes.append([round(at, 1), kind, detail])
    else:
      self.more += 1

  def _longest(self, until: float) -> dict | None:
    """The longest rest so far, with the one that goes on until then."""
    if self.locked is None or self.open is None or until - self.changed < (LOCK_AFTER_S if self.used else UNATTENDED_S):
      return self.rest
    if self.rest is not None and self.rest['seconds'] >= until - self.changed:
      return self.rest
    return {'at': round(self.changed, 1), 'seconds': round(until - self.changed, 1), 'locked': self.locked, 'open': sorted(self.open)}

  def talk(self, at: float):
    """Some unit of the truck sent something."""
    self.now = max(self.now, at)
    self.talked = at if self.talked is None else max(self.talked, at)
    if self.bus == 'asleep':
      self.bus = 'awake'
      self.heard = at if self.heard is not None else None  # the doors' unit gets its time to join in
      self._note(at, 'awake')

  def hear(self, at: float, address: int, data: bytes):
    """One of the four messages."""
    self.talk(at)
    if address == BODY:
      self.heard, self.bus = at, 'awake'
      self._body(at, not data[0] & 0x40, frozenset(name for name, bit in OPENINGS.items() if data[2] & bit))
    elif address in (REMOTE, SWITCH):
      code = data[0] if address == REMOTE else data[5]
      if code != self.last[address]:
        self.last[address] = code
        if address == REMOTE and code:
          self.cause = at, REMOTES.get(code, 'remote')
          self._note(at, 'remote', f'{code:02x}')
        elif address == SWITCH and code != SWITCH_IDLE:
          self.cause = at, 'switch'
          self._note(at, 'switch', f'{code:02x}')
    elif address == ALARM and data[0] != self.last[ALARM]:
      if self.last[ALARM] is not None:
        self._note(at, 'alarm', f'{data[0]:02x}')
      self.last[ALARM] = data[0]

  def _body(self, at: float, locked: bool, doors: frozenset[str]):
    if (locked, doors) != (self.locked, self.open):
      self.rest = self._longest(at)
      if self.open is not None:
        for name in OPENINGS:
          if (name in doors) != (name in self.open):
            self._note(at, 'open' if name in doors else 'close', name)
      else:
        self.moved = max(self.moved, at)  # nobody knows what happened before
      if self.locked is not None and locked != self.locked:
        by = self.cause[1] if self.cause is not None and 0 <= at - self.cause[0] <= CAUSE_S else 'itself'
        self._note(at, 'lock' if locked else 'unlock', by)
      self.changed = at
    self.used = self.used or bool(doors)
    self.locked, self.open = locked, doors

  def _missed(self, at: float):
    self.rest = self._longest(self.now)
    self.now = max(self.now, at)
    self._note(at, 'gap')
    self.locked = self.open = self.heard = self.talked = None
    self.bus = 'awake'

  def deaf(self, at: float):
    """The comma itself couldn't listen, so anything may have happened."""
    if self.locked is not None:
      self._missed(at)
    self.now = max(self.now, at)

  def pass_time(self, at: float):
    self.now = max(self.now, at)
    if self.bus != 'asleep' and self.talked is not None and at - self.talked >= SILENT_S:
      self.bus = 'asleep'
      self._note(self.talked, 'asleep', moved=False)
    elif self.bus == 'awake' and self.heard is not None and at - self.heard >= SILENT_S:
      self.bus = 'quiet'
      self._note(self.heard, 'quiet', moved=False)
    if self.locks_in() == 0:
      self.done = True
      if len(self.would) < MAX_WOULD:
        self.would.append({'at': round(at, 1), 'bus': self.bus, 'after': None, 'then': None, 'by': ''})

  def locks_in(self) -> float | None:
    """Seconds until the comma would lock, None when it wouldn't."""
    if self.end is not None or self.done or not self.used or self.locked is not False or self.open is None or self.open:
      return None
    return max(0.0, self.moved + LOCK_AFTER_S - self.now)

  def finish(self, at: float):
    """The key is on."""
    self.now = max(self.now, at)
    self.end = 'key'
    for item in self.would:
      if item['after'] is None:  # no door was opened since: somebody was inside all the time, or it was started from afar
        item |= {'after': 'key', 'then': round(self.now, 1)}

  def record(self, start: float | None) -> dict:
    return {'id': self.identifier, 'version': PARKED_VERSION, 'start': start, 'began': self.began, 'whole': self.whole, 'seconds': round(self.now, 1),
            'used': self.used, 'done': self.done, 'rest': self._longest(self.now), 'notes': self.notes, 'more': self.more, 'would': self.would, 'end': self.end}


FIELDS = ('id', 'version', 'start', 'began', 'whole', 'seconds', 'used', 'done', 'rest', 'notes', 'more', 'would', 'end')


def _seconds(value) -> bool:
  return type(value) in (int, float) and math.isfinite(value) and 0 <= value < 1e8


def _openings(value) -> bool:
  return type(value) is list and all(type(name) is str and name in OPENINGS for name in value)


def _note_ok(note) -> bool:
  return type(note) is list and len(note) == 3 and _seconds(note[0]) and note[1] in KINDS and type(note[2]) is str and len(note[2]) <= 20


def _would_ok(item) -> bool:
  return (type(item) is dict and set(item) == {'at', 'bus', 'after', 'then', 'by'} and _seconds(item['at']) and item['bus'] in BUS and
          item['after'] in (None, *AFTER) and (item['then'] is None) == (item['after'] is None) and
          (item['then'] is None or _seconds(item['then'])) and type(item['by']) is str and len(item['by']) <= 20)


def _rest_ok(rest) -> bool:
  return rest is None or (type(rest) is dict and set(rest) == {'at', 'seconds', 'locked', 'open'} and _seconds(rest['at']) and _seconds(rest['seconds']) and
                          type(rest['locked']) is bool and _openings(rest['open']))


def parse_parking(line: bytes) -> dict | None:
  """Only what this version knows. A damaged line costs itself, nothing else."""
  value = parse_json(line)
  try:
    start = value['start']
    good = (value['version'] == PARKED_VERSION and type(value['id']) is str and 1 <= len(value['id']) <= 80 and
            type(value['began']) is int and 0 <= value['began'] < 1 << 63 and (start is None or type(start) in (int, float) and 0 < start < 1e10) and
            _seconds(value['seconds']) and type(value['whole']) is type(value['used']) is type(value['done']) is bool and _rest_ok(value['rest']) and
            type(value['more']) is int and 0 <= value['more'] < 1 << 53 and value['end'] in (None, 'key') and
            type(value['notes']) is list and len(value['notes']) <= MAX_NOTES + MAX_BUS_NOTES and all(map(_note_ok, value['notes'])) and
            type(value['would']) is list and len(value['would']) <= MAX_WOULD and all(map(_would_ok, value['would'])))
  except (TypeError, KeyError, ValueError, OverflowError):
    return None
  return {key: value[key] for key in FIELDS} if good else None


class ParkingStore(TripStore):
  """The trip log's kind of file, but it doesn't grow for ever: only the last parkings are ever looked at."""
  KEY = 'id'
  parse = staticmethod(parse_parking)
  follow = staticmethod(lambda before, record: record)

  def __init__(self, path: Path):
    super().__init__(path)
    self.trim()

  def newest(self) -> list[dict]:
    """In the order in which they were first written, the newest first: that needs no time of day."""
    return list(reversed(self.records.values()))

  def trim(self):
    try:
      if self.path.stat().st_size <= TRIM_BYTES:
        return
      kept, size = [], 0
      for record in self.newest()[:STORED]:
        line = json.dumps(record, separators=(',', ':'), allow_nan=False).encode() + b'\n'
        size += len(line)
        if kept and size > TRIM_BYTES // 2:
          break
        kept.append((record, line))
      kept.reverse()
      new = self.path.with_suffix('.new')
      with open(new, 'wb', opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW, 0o600)) as stream:
        stream.writelines(line for _, line in kept)
        stream.flush()
        os.fsync(stream.fileno())
      os.replace(new, self.path)
      self.records = {record['id']: record for record, _ in kept}
    except OSError:
      pass  # a full disk: the next one tries it again


def shown(record: dict) -> dict:
  """One parking for the page."""
  rest = record['rest']
  # No door was opened between the rest and the key: for a while somebody may have sat inside. After a long one it was a remote start.
  inside = rest is not None and record['end'] == 'key' and rest['at'] + rest['seconds'] >= record['seconds'] - 1 and rest['seconds'] < UNATTENDED_S
  return {key: record[key] for key in ('id', 'start', 'whole', 'seconds', 'used', 'rest', 'notes', 'more', 'end')} | {
    'would': [{'at': item['at'], 'after': item['after'], 'by': item['by'],
               'minutes': round(((record['seconds'] if item['then'] is None else item['then']) - item['at']) / 60, 1)} for item in record['would']],
    'inside': inside, 'leftUnlocked': rest is not None and not inside and not rest['locked'] and not rest['open']}


def key_off(messages, clock_ns=boot_ns) -> bool | None:
  """Whether the key is off, from the panda's own ignition line. None: nobody says.

  Not IsOffroad: that is also set with the engine running, when the comma was put offroad by hand or is too hot.
  """
  sm = messages.snapshot() if messages is not None else None
  if sm is None or not (sm.seen['pandaStates'] and sm.alive['pandaStates'] and sm.valid['pandaStates']):
    return None
  pandas = sm['pandaStates']
  if not 0 <= clock_ns() - int(sm.logMonoTime['pandaStates']) <= PANDA_AGE_S * 1e9:
    return None
  if not len(pandas) or any(str(panda.pandaType) == 'unknown' for panda in pandas):
    return None
  return not any(panda.ignitionLine or panda.ignitionCan for panda in pandas)


class CanEars:
  """Every one of the four messages, in order. Not only the newest: a press on the key lasts a fraction of a second."""

  def __init__(self):
    from openpilot.cereal import messaging
    self.messaging = messaging
    self.sock = messaging.sub_sock('can', conflate=False)

  def listen(self) -> tuple[int | None, int | None, list[tuple[int, int, bytes]]]:
    """The time of the newest message of the stream, of the newest one with anything from the truck in it, and [(time, address, payload)]."""
    newest, talked, heard = None, None, []
    for message in self.messaging.drain_sock_raw(self.sock)[-MAX_EVENTS:]:
      event = self.messaging.log_from_bytes(message)
      newest = int(event.logMonoTime)
      if any(frame.src == TRUCK_BUS for frame in event.can):
        talked = newest
        heard += [(stamp, key[1], data) for key, (stamp, data) in newest_frames((message,), self.messaging.log_from_bytes, SOURCES).items()]
    # In the order in which they were sent: what made a lock move comes before the lock.
    return newest, talked, sorted(heard, key=lambda item: item[0])

  def close(self):
    self.sock = None


def _boot_id() -> str:
  return Path('/proc/sys/kernel/random/boot_id').read_text().strip()[:8]


def _wall() -> float | None:
  from openpilot.common.time_helpers import system_time_valid
  return time.time() if system_time_valid() else None  # noqa: TID251 the time of day for the list


class ParkedDoors:
  def __init__(self, vehicle: Callable[[], str | None], off: Callable[[], bool | None], store: Path, *,
               ears=CanEars, clock_ns=boot_ns, wall=_wall, boot=_boot_id):
    """vehicle returns the fingerprint of the running or last known vehicle, off whether the key is off and None when nobody says."""
    self.vehicle, self.off, self.ears, self.clock_ns, self.wall, self.boot = vehicle, off, ears, clock_ns, wall, boot
    self.store = ParkingStore(store)
    self.lock = threading.Lock()
    self.closed = threading.Event()
    self.worker: threading.Thread | None = None
    self.ear = None
    self.parking: Parking | None = None
    self.stream = 0  # ns, the newest message of the stream
    self.key: bool | None = None  # whether it is off, after two looks that say the same
    self.look: bool | None = None
    self.said = 0  # ns, when somebody last said anything about the key
    self.written: tuple | None = None
    self.written_at = 0.0
    self.supported: bool | None = None
    self.asked: int | None = None
    self.fresh = True  # since the start of Galaxy no key was seen on, so an unfinished parking may still be this one
    self.failed = False

  def _ram(self) -> bool:
    now = self.clock_ns()
    if self.asked is None or now - self.asked >= (VEHICLE_CHECK_S if self.supported else DRIVING_LOOK_S) * 1e9:
      self.asked, vehicle = now, self.vehicle()
      if vehicle is not None:  # a failed look changes nothing
        self.supported = vehicle == FINGERPRINT
    return self.supported is True

  def _is_off(self) -> bool:
    """Two looks in a row must say the same, both ways. When nobody says anything, it stays as it was."""
    look = self.off()
    if look is not None:
      self.said = self.clock_ns()
      if look == self.look:
        self.key = look
      self.look = look
    return self.key is True

  def _begin(self, now: int):
    if self.ear is None:
      self.ear = self.ears()
    self.ear.listen()  # what piled up during the drive
    parking, last = None, next(iter(self.store.newest()), None)
    if self.fresh and last is not None and last['end'] is None and last['id'].startswith(self.boot() + '-') and now >= last['began']:
      parking = Parking.resume(last, (now - last['began']) / 1e9)  # only Galaxy was started again
    whole = not self.fresh
    self.stream, self.written, self.written_at, self.fresh = now, None, 0.0, False
    with self.lock:
      self.parking = parking if parking is not None else Parking(f'{self.boot()}-{now // 1_000_000_000}', now, whole)

  def _finish(self, parking: Parking):
    try:
      parking.finish((self.clock_ns() - parking.began) / 1e9)
      self._write(parking, True)
      with self.lock:
        self.store.trim()
    finally:  # with a full disk this one is lost, and not every one after it
      with self.lock:
        self.parking = None

  def _write(self, parking: Parking, at_once=False):
    moves = [note[0] for note in parking.notes if note[1] not in BUS_NOTES]
    if not moves and (parking.locked is None and parking.rest is None or parking.now < BRIEF_S):
      return  # the truck never said anything, the comma lies on a desk. Or it was no parking
    state = parking.locked, parking.open, len(moves), len(parking.would), parking.end
    if state == self.written and parking.now - self.written_at < ALIVE_S:
      return
    if state != self.written and not at_once and parking.now - max(parking.changed, moves[-1] if moves else 0.0) < SETTLE_S:
      return
    wall = self.wall()
    with self.lock:
      self.store.append(parking.record(None if wall is None else round(wall - (self.clock_ns() - parking.began) / 1e9)))
    self.written, self.written_at = state, parking.now

  def turn(self) -> float:
    """One look. Returns how long to wait until the next."""
    off, parking = self._is_off(), self.parking
    if not off or not self._ram():
      if parking is not None:
        self._finish(parking)
      self.fresh = self.fresh and self.key is not False
      return LOOK_S if self.look else DRIVING_LOOK_S
    if parking is None:
      self._begin(self.clock_ns())
      return LOOK_S
    newest, talked, heard = self.ear.listen()
    now = self.clock_ns()
    if now - self.said >= DEAF_S * 1e9:
      newest, talked, heard = None, None, []  # who knows if the key is still off
      self.stream = min(self.stream, self.said)
    with self.lock:
      if newest is not None:
        self.stream = max(self.stream, newest)
      for stamp, address, data in heard:
        if stamp >= parking.began:
          parking.hear((stamp - parking.began) / 1e9, address, data)
      if talked is not None and talked >= parking.began:
        parking.talk((talked - parking.began) / 1e9)
      at = (now - parking.began) / 1e9
      if now - self.stream >= DEAF_S * 1e9:
        parking.deaf(at)
      else:
        parking.pass_time(at)
    self._write(parking)
    return LOOK_S

  def start(self):
    with self.lock:
      if self.worker is None and not self.closed.is_set():
        self.worker = threading.Thread(target=self._run, name='galaxy-parked-doors', daemon=True)
        self.worker.start()

  def _run(self):
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR2})  # see truck_live
    wait = DRIVING_LOOK_S
    while not self.closed.wait(wait):
      try:
        wait, self.failed = self.turn(), False
      except Exception:
        wait, self.failed = DRIVING_LOOK_S, True  # a full disk, an unreadable message: later it tries again

  def snapshot(self) -> dict:
    """state: watching, on (the key), waiting, other-vehicle or unavailable. now: the parking that is going on."""
    with self.lock:
      parking, now = self.parking, None
      if parking is not None and parking.locked is not None:
        left = parking.locks_in()
        now = {'locked': parking.locked, 'open': sorted(parking.open or ()), 'seconds': round(parking.now), 'forSeconds': round(parking.now - parking.changed),
               'used': parking.used, 'whole': parking.whole, 'wouldLockIn': None if left is None else round(left), 'would': parking.done}
      others = [record for record in self.store.newest() if parking is None or record['id'] != parking.identifier]
      state = ('unavailable' if self.failed else 'watching' if parking is not None else 'other-vehicle' if self.supported is False else
               'on' if self.key is False else 'waiting')
    return {'schemaVersion': 1, 'state': state, 'now': now, 'lockAfterSeconds': LOCK_AFTER_S, 'parkings': [shown(record) for record in others[:KEPT]]}

  def close(self):
    self.closed.set()
    if self.worker is not None and self.worker is not threading.current_thread():
      self.worker.join(timeout=5)
    if self.ear is not None:
      self.ear.close()
