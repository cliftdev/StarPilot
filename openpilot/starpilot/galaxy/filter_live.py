"""Whether the exhaust filter is cleaning itself right now, for how many minutes so far, and how often it did. Only for looking, never a warning.

Two messages of the truck say it, checked on 97 recorded drives, 26 hours with 107 minutes of cleaning in 11 drives:
- 0x212 byte 0 is 0x50 while the engine cleans the filter, else 0. A gauge plugged into the truck got the same from the engine computer
  itself: the two differ for 2 seconds in all, after a change, and a cleaning without the flag or the other way round was never there.
- 0x30a byte 1 has 0x40 from the start of a cleaning until it is finished, also in Park and after the truck was off, else 0x10.
So "paused" is known, not guessed: 0x40 without 0x50. Whenever the truck was put in Park it paused at once, six times out of six. After nine
stops with the key off it went on by itself within two minutes of driving, and the filter's load had never gone up.

How long it will still take can't be said. Two cleanings were recorded whole, 44 and 63 minutes, both over several short drives. The
filter's load falls from 4 to 0 meanwhile, but at 0 it still went on, once for 1 minute and once for 7 or more.
"""

from collections.abc import Callable, Iterable
import math
import os
from pathlib import Path
import re
import threading
import time

from openpilot.starpilot.galaxy.truck_live import CLIENT_IDLE_S, MAX_EVENTS, CanReader, TruckLive, newest_frames


FILTER, ENGINE_MODE = (0, 0x212), (0, 0x30a)  # bus and address
CLEANING, PAUSED, NONE = 'cleaning', 'paused', 'none'
MAX_LOAD = 20

MAX_PIECES = 32  # of a log, 64 kB each: both messages are in the first second
MAX_LOGS = 180
COUNT_EVERY_S, IDLE_S, REST_S = 10.0, 15.0, .1
LOG = re.compile(r'(.+)--(\d{1,5})')

CLEANING_S = 60  # less of it in a drive doesn't count
CLEANING_GAP = 2  # drives without it in between still belong to the same cleaning, and those that only stood don't matter
MOVED_MILES, END_MILES = .1, .15


def filter_cleanings(trips: Iterable[dict]) -> list[dict]:
  """What counts as one cleaning of the exhaust filter, everywhere: the drives it took, one after the other. The oldest first.

  trips: drives in the order they happened, as truck_pages.drives() gives them. began and ended are places on their counter, tenths of a mile.
  open: the last drive ended with it on, and none since then that moved went without. Then the truck goes on with it by itself, and ended is None.
  """
  found: list[list[dict]] = []
  gap, moved = CLEANING_GAP + 1, False
  for trip in trips:
    facts = trip['facts']
    if (facts['cleaningSeconds'] or 0) >= CLEANING_S:
      if gap > CLEANING_GAP:
        found.append([])
      found[-1].append(trip)
      gap, moved = 0, False
    elif facts['filterEnd'] is not None and (trip['miles'] or 0) >= MOVED_MILES:
      gap, moved = gap + 1, True

  def place(trip, key):
    return None if trip['counterStart'] is None or trip['facts'][key] is None else trip['counterStart'] + 10 * trip['facts'][key]

  result = []
  for own in found:
    last = own[-1]
    until = last['facts']['cleaningUntil']
    open_ = own is found[-1] and not moved and until is not None and last['miles'] is not None and until >= last['miles'] - END_MILES
    result.append({'first': own[0]['day'], 'last': last['day'], 'seconds': round(sum(trip['facts']['cleaningSeconds'] for trip in own)),
                   'miles': round(sum(trip['facts']['cleaningMiles'] or 0 for trip in own)), 'drives': len(own), 'open': open_,
                   'began': place(own[0], 'cleaningFrom'), 'ended': None if open_ else place(last, 'cleaningUntil')})
  return result


def state_of(frames) -> str | None:
  """What the two frames say, None for anything that was never seen."""
  now, open_ = frames.get(FILTER), frames.get(ENGINE_MODE)
  if not now or not open_ or len(open_) < 2 or now[0] not in (0, 0x50) or open_[1] >> 4 not in (1, 6, 0xc):
    return None
  return CLEANING if now[0] else PAUSED if open_[1] & 0x40 else NONE


def load_of(frames) -> int | None:
  now = frames.get(FILTER)
  return now[1] if now and len(now) > 1 and now[1] <= MAX_LOAD else None


class _Reader(CanReader):
  """Looks for the filter's message as well, but only while somebody asks. The other one is among those truck_live reads anyway."""

  def __init__(self, truck):
    super().__init__()
    self.truck = truck

  def sample(self):
    if asked := self.truck.filter_wanted():
      self.seen = (self.seen + self.messaging.drain_sock_raw(self.sock))[-MAX_EVENTS:]
      self.latest.update(newest_frames(self.seen, self.messaging.log_from_bytes, {FILTER: 6}))
    frames = super().sample()
    self.truck.filter = (load_of(frames), state_of(frames)) if asked else (None, None)
    return frames


class FilterTruckLive(TruckLive):
  """truck_live with the exhaust filter for the Dashboard's page Truck. In a file of its own: the trip log reads drives again after a change in truck_live."""

  def __init__(self, vehicle, **more):
    super().__init__(vehicle, reader_factory=lambda: _Reader(self), **more)
    self.filter: tuple[int | None, str | None] = None, None
    self.filter_asked = -math.inf

  def filter_wanted(self) -> bool:
    return self.clock() - self.filter_asked < CLIENT_IDLE_S

  def exhaust_filter(self) -> tuple[int | None, str | None]:
    """Load in the truck's steps and state, for somebody who has the values. Asking makes the reader look for it, so the first answer is a second late."""
    self.filter_asked = self.clock()
    return self.filter


def look(path: Path) -> str | None:
  """The state at the beginning of a log. None: nothing of the truck there (yet), or not to be read."""
  import numpy as np
  from openpilot.starpilot.galaxy.log_follow import LogFollower, can_frames
  wanted, frames = {FILTER, ENGINE_MODE}, {}
  addresses = np.isin(np.arange(0x800), [address for _, address in wanted])
  try:
    log = LogFollower(path, ('can',))
  except OSError:
    return None
  try:
    for _ in range(MAX_PIECES):
      if (messages := log.read()) is None:
        break
      for _, raw in messages:
        frames.update(can_frames(raw, addresses, wanted)[1])
        if len(frames) == len(wanted):
          return state_of(frames)
  except Exception:
    pass  # damaged
  finally:
    log.close()
  return None


def _number(route: str) -> int | None:
  """Drives are counted by the comma: 000001a5--..."""
  try:
    return int(route.split('--', 1)[0], 16)
  except ValueError:
    return None


def logs_of(root: Path) -> dict[str, list[int]]:
  found: dict[str, list[int]] = {}
  with os.scandir(root) as entries:
    for entry in entries:
      if name := LOG.fullmatch(entry.name):
        found.setdefault(name[1], []).append(int(name[2]))
  return {route: sorted(numbers) for route, numbers in found.items()}


def count(logs: dict[str, list[int]], current: str | None, state: Callable[[str, int], str | None]) -> tuple[int, bool]:
  """Minutes of the cleaning that is open now, and whether that is all of it.

  Backwards to the last log that began without one. A log is a minute, and how it began is all that is looked at: every log that began with
  the engine cleaning is a minute, the first one of a drive half of one, because nothing is known before it. Asked once a minute
  through both recorded cleanings that is 0.4 minutes too many on average and at most 3.4 wrong.
  """
  halves, all_of_it, seen, after = 0, True, 0, None
  for route in sorted((route for route in logs if current is None or route <= current), reverse=True):
    numbers, known = logs[route], False
    if after is not None and _number(route) != after - 1:
      all_of_it = False  # a drive in between isn't here any more
    for index in reversed(range(len(numbers))):
      if seen >= MAX_LOGS:
        return halves // 2, False
      seen += 1
      found = state(route, numbers[index])
      if found == NONE:
        return halves // 2, all_of_it
      if found is None:
        # The last log of a drive can be empty, and the newest one has only just begun. Without the one before it nothing of the truck is in this drive.
        all_of_it &= index == len(numbers) - 1
        if not known and index < len(numbers) - 1:
          break
        continue
      known = True
      halves += (2 if numbers[index] else 1) * (found == CLEANING)
      if index and numbers[index - 1] != numbers[index] - 1 or not index and numbers[0]:
        all_of_it = False
    after = _number(route)
    if after is None:
      return halves // 2, False
  return halves // 2, False


class CleaningTime:
  """Counts in a thread of its own, and only while a cleaning is open and somebody looks at the Dashboard's page Truck.

  It opens the logs the comma has written anyway, each one once and only its first second: one log a minute while driving. No message is
  subscribed to for this, nothing is written, and it works without the trip log, which may not have read the last drives yet.
  """

  def __init__(self, root: Path, route: Callable[[], str | None], look=look, monotonic=time.monotonic):
    self.root, self.route, self.look, self.monotonic = root, route, look, monotonic
    self.lock, self.closed = threading.Lock(), threading.Event()
    self.worker: threading.Thread | None = None
    self.asked_at = 0.0
    self.known: dict[tuple[str, int], str] = {}
    self.result: tuple[int, bool] | None = None

  def ask(self, state: str | None) -> tuple[int, bool] | None:
    """Minutes so far and whether that is all of it, as counted last. None: no cleaning, or not counted yet."""
    with self.lock:
      if state not in (CLEANING, PAUSED):
        if state == NONE:
          self.result = None  # the next one begins anew
        return None
      self.asked_at = self.monotonic()
      if self.worker is None and not self.closed.is_set():
        self.worker = threading.Thread(target=self._run, name='galaxy-filter', daemon=True)
        self.worker.start()
      return self.result

  def _state(self, route, number) -> str | None:
    if (found := self.known.get((route, number))) is None:
      if (found := self.look(self.root / f'{route}--{number}' / 'rlog.zst')) is not None:
        self.known[route, number] = found
      self.closed.wait(REST_S)
    return found

  def count(self):
    logs = logs_of(self.root)
    self.known = {(route, number): state for (route, number), state in self.known.items() if route in logs}
    result = count(logs, self.route(), self._state)
    with self.lock:
      if self.monotonic() - self.asked_at < IDLE_S:
        self.result = result

  def _run(self):
    while True:
      try:
        self.count()
      except Exception:
        with self.lock:
          self.result = None
      self.closed.wait(COUNT_EVERY_S)
      with self.lock:
        if self.closed.is_set() or self.monotonic() - self.asked_at >= IDLE_S:
          self.worker = self.result = None
          return

  def close(self):
    self.closed.set()
