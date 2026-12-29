"""The Ram's trip log for Galaxy: one small line per drive that outlives the recording, and the sums of weeks and months.

The comma has no power while the key is off and deletes old recordings when its disk is full. So each drive is read once
after the fact, while the truck is off and the comma has power, and its summary is appended to a file of its own.
Nothing runs during a drive: until the comma says it is offroad, one parameter is looked at every ten seconds.
"""

from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
import json
import math
import os
from pathlib import Path
from statistics import median
import threading
import time
from zoneinfo import ZoneInfo

from openpilot.starpilot.flm.log_decode import LogDecodeCancelled
from openpilot.starpilot.galaxy.drive_history import DriveHistory, MAX_ROOT_ENTRIES, MAX_STATS_SEGMENTS_PER_ROUTE
from openpilot.starpilot.galaxy.trip_summary import HIGHEST, LOWEST, SUMMARY_KEYS, SUMS, TRIP_VERSION, read_trip
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT
from openpilot.starpilot.storage import galaxy_storage_root


MAX_STORE_BYTES = 16_000_000  # about 25,000 drives
LOOK_INTERVAL_S = 10.0
SCAN_INTERVAL_S = 60.0
PERMIT_SECONDS = .25
PERIODS, MIN_PERIODS = 10, 5
MAX_DRIVES = 200
MIN_DRIVE_MILES = .2  # moving the truck in the driveway is no drive; its fuel still counts
MIN_MPG_MILES = 1.0
COLD_COOLANT_F = 110  # below it the truck stood for hours, so its tires were cold too


class TripStore:
  """An append-only file, one JSON line per drive; the newest line of a drive counts.

  A power cut can only damage the line being written, and that drive still has its recording. Lines are never changed or
  removed, so a damaged one costs one drive and never the history. Every line has its version.
  """

  def __init__(self, path: Path):
    self.path = path
    self.records: dict[str, dict] = {}
    try:
      with path.open('rb') as stream:
        if (size := os.fstat(stream.fileno()).st_size) > MAX_STORE_BYTES:
          stream.seek(size - MAX_STORE_BYTES)
        raw = stream.read(MAX_STORE_BYTES)
    except OSError:
      raw = b''  # No drive yet, or a damaged folder: that must never keep Galaxy from starting.
    for line in raw.split(b'\n'):
      if (record := parse_record(line)) is not None:
        self.records[record['routeId']] = record

  def append(self, record: dict):
    line = json.dumps(record, separators=(',', ':'), allow_nan=False).encode() + b'\n'
    self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    created = not self.path.exists()
    fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'r+b', buffering=0) as stream:
      size = os.fstat(stream.fileno()).st_size
      if size and os.pread(stream.fileno(), 1, size - 1) != b'\n':
        line = b'\n' + line  # Whatever was cut off stays on a line of its own.
      if stream.write(line) != len(line):
        raise OSError('Trip was not written completely')
      os.fsync(stream.fileno())
    if created:
      folder = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
      try:
        os.fsync(folder)
      finally:
        os.close(folder)
    self.records[record['routeId']] = parse_record(line) or record


def _number(value, minimum=-1e9):
  return value if type(value) in (int, float) and minimum <= value <= 1e10 else None  # not for NaN, and no error for a damaged huge number


def parse_record(line: bytes) -> dict | None:
  """Only what this version knows, whatever version wrote the line: anything missing or impossible is unknown, not zero."""
  try:
    value = json.loads(line)
  except (ValueError, RecursionError):
    return None
  if not isinstance(value, dict) or type(value.get('routeId')) is not str or not 0 < len(value['routeId']) <= 180:
    return None
  record = {key: _number(value.get(key), 0 if key in SUMS else -1e9) for key in SUMMARY_KEYS}
  tires = value.get('tiresPsi')
  record['tiresPsi'] = tires if isinstance(tires, list) and len(tires) == 4 and all(_number(item, 0) is not None for item in tires) else None
  return record | {'routeId': value['routeId'], 'startTime': _number(value.get('startTime'), 0),
                   'version': int(_number(value.get('version'), 0) or 0), 'segments': int(_number(value.get('segments'), 0) or 0)}


def _total(trips: Iterable[dict], key: str):
  known = [trip[key] for trip in trips if trip[key] is not None]
  return round(sum(known), 3) if known else None


def _ratio(trips: list[dict], above: str, below: str):
  """Only drives that know both sides count."""
  both = [trip for trip in trips if trip[above] is not None and trip[below]]
  return sum(trip[above] for trip in both) / sum(trip[below] for trip in both) if both else None


def mpg(trips: list[dict]) -> float | None:
  return round(value, 1) if (_total(trips, 'miles') or 0) >= MIN_MPG_MILES and (value := _ratio(trips, 'miles', 'gallons')) else None


def _percent(trips, key):
  return None if (share := _ratio(trips, key, 'seconds')) is None else round(100 * share)


def totals(trips: list[dict]) -> dict:
  result: dict = {key: _total(trips, key) for key in SUMS}
  for keys, pick in ((HIGHEST, max), (LOWEST, min)):
    result |= {key: pick((trip[key] for trip in trips if trip[key] is not None), default=None) for key in keys}
  cold = [trip['tiresPsi'] for trip in trips if trip['tiresPsi'] and trip['coolantStartF'] is not None and trip['coolantStartF'] < COLD_COOLANT_F]
  result['tiresPsi'] = [median(tire) for tire in zip(*cold, strict=True)] if cold else None
  return result | {'mpg': mpg(trips), 'steeringPercent': _percent(trips, 'steeringSeconds'), 'cruisePercent': _percent(trips, 'cruiseSeconds')}


def _dated(records: Iterable[dict]) -> list[dict]:
  """Drives in the order they happened, by the truck's own distance counter, with the miles nobody recorded.

  The comma knows the time only after a while. A short drive that ended before that takes the time of the drive after it.
  """
  trips = [dict(record) for record in records if record['miles'] is not None]
  trips.sort(key=lambda trip: (trip['counterStart'] or 0, trip['startTime'] or 0, trip['routeId']))
  before = after = None
  for trip in trips:
    start, end = trip['counterStart'], trip['counterEnd']
    trip['unrecordedMiles'] = 0.0
    if start is not None and end is not None:
      if before is not None and start >= before:
        trip['unrecordedMiles'] += (start - before) / 10
      if end >= start:
        trip['unrecordedMiles'] += (end - start) / 10 - trip['miles']
      before = end
  for trip in reversed(trips):
    trip['when'] = after = trip['startTime'] or after
  return [trip for trip in trips if trip['when'] is not None]


def _months_back(day: date, count: int) -> date:
  months = day.year * 12 + day.month - 1 - count
  return date(months // 12, months % 12 + 1, 1)


def view(records: Iterable[dict], zone: ZoneInfo, today: date) -> dict:
  """The last ten weeks and months since the first drive, oldest first, and the newest drives, all by the viewer's calendar."""
  trips = _dated(records)
  for trip in trips:
    trip['day'] = datetime.fromtimestamp(trip['when'], zone).date()
  monday = today - timedelta(days=today.weekday())
  starts = {'weeks': [monday - timedelta(weeks=back) for back in reversed(range(PERIODS))],
            'months': [_months_back(today, back) for back in reversed(range(PERIODS))]}
  ends = {'weeks': monday + timedelta(weeks=1), 'months': _months_back(today, -1)}
  first = min((trip['day'] for trip in trips), default=today)
  result: dict = {}
  for name, days in starts.items():
    result[name] = []
    for number, (start, end) in enumerate(zip(days, [*days[1:], ends[name]], strict=True)):
      if end <= first and number < PERIODS - MIN_PERIODS:
        continue  # Before the log began there is nothing to show.
      inside = [trip for trip in trips if start <= trip['day'] < end]
      result[name].append({'start': start.isoformat(), 'end': (end - timedelta(days=1)).isoformat(),
                           'drives': sum(trip['miles'] >= MIN_DRIVE_MILES for trip in inside), **totals(inside),
                           'unrecordedMiles': round(max(0.0, sum(trip['unrecordedMiles'] for trip in inside)), 1)})
  oldest = min(starts['weeks'][0], starts['months'][0])
  drives = [trip for trip in trips if trip['miles'] >= MIN_DRIVE_MILES and trip['day'] >= oldest]
  drives.sort(key=lambda trip: (trip['when'], trip['counterStart'] or 0), reverse=True)
  result['drivesLeftOut'] = max(0, len(drives) - MAX_DRIVES)
  # Day and time are both named here, in one time zone: a page that worked out the time by itself could contradict the day.
  result['drives'] = [{'id': trip['routeId'], 'day': trip['day'].isoformat(),
                       'time': None if trip['startTime'] is None else datetime.fromtimestamp(trip['startTime'], zone).strftime('%H:%M'),
                       'unrecordedMiles': round(max(0.0, trip['unrecordedMiles']), 1), **totals([trip]), 'tiresPsi': trip['tiresPsi']}
                      for trip in drives[:MAX_DRIVES]]
  return result


class TripLog:
  """Reads finished drives in the background and answers the page. Read only for the truck."""

  def __init__(self, vehicle: Callable[[], str | None], permitted: Callable[[], bool], *, root: Path | None = None, store: Path | None = None,
               history=None, reader=read_trip, clock=time.time, monotonic=time.monotonic):  # noqa: TID251 today's date; intervals use monotonic
    """vehicle returns the fingerprint of the running or last known vehicle; permitted is true only while the truck is off."""
    self.vehicle, self.permitted, self.reader, self.clock, self.monotonic = vehicle, permitted, reader, clock, monotonic
    self.history = history if history is not None else DriveHistory(root, max_segments_per_route=MAX_STATS_SEGMENTS_PER_ROUTE,
                                                                    max_segments=MAX_ROOT_ENTRIES, max_routes=MAX_ROOT_ENTRIES)
    self.store = TripStore(store if store is not None else galaxy_storage_root() / 'trip-log.jsonl')
    self.lock = threading.Lock()
    self.closed = threading.Event()
    self.worker: threading.Thread | None = None
    self.permit = (-math.inf, False)
    self.unreadable: set[str] = set()
    self.pending = 0
    self.reading = False
    self.cached: tuple | None = None

  def _allowed(self) -> bool:
    """Asked hundreds of times a second while a log is read, so an answer is good for a quarter of one."""
    if self.closed.is_set():
      return False
    asked, answer = self.permit
    if not 0 <= (now := self.monotonic()) - asked < PERMIT_SECONDS:
      try:
        answer = bool(self.permitted())
      except Exception:
        answer = False
      self.permit = now, answer
    return answer

  def _supported(self) -> bool | None:
    try:
      vehicle = self.vehicle()
    except (OSError, RuntimeError, AttributeError, KeyError, TypeError, ValueError):
      return None
    return None if vehicle is None else vehicle == FINGERPRINT

  @staticmethod
  def _logs(route: dict) -> int:
    return sum(segment['files'].get('rlog') is True for segment in route['segments'])

  def _wanted(self, route: dict) -> bool:
    """New drives, drives with more of their logs readable than last time, and older summaries whose logs are all still there."""
    known, logs = self.store.records.get(route['routeId']), self._logs(route)
    if not logs or route['routeId'] in self.unreadable:
      return False
    return known is None or logs > known['segments'] or known['version'] < TRIP_VERSION and logs == known['segments']

  def scan(self):
    if not self._allowed() or not self._supported():
      return
    # The newest drives first: they are the ones somebody looks for. Each one is saved before the next is read.
    routes = sorted((route for route in self.history.snapshot()['routes'] if self._wanted(route)), key=lambda route: route['routeId'], reverse=True)
    try:
      for done, route in enumerate(routes):
        with self.lock:
          self.pending, self.reading = len(routes) - done, True
        try:
          summary = self.reader(Path(self.history.root), route, permitted=self._allowed)
        except LogDecodeCancelled:
          return  # The truck was started, or Galaxy stops. This drive is read from its beginning next time.
        except Exception:
          self.unreadable.add(route['routeId'])  # until Galaxy starts again
          continue
        self._keep(route, summary or {})
      with self.lock:
        self.pending = 0
    finally:
      with self.lock:
        self.reading = False

  def _keep(self, route, summary):
    known = self.store.records.get(route['routeId'])
    if known is not None and (known['seconds'] or 0) > (summary.get('seconds') or 0):
      summary = known  # Never trade a longer look at a drive for a shorter one.
    with self.lock:
      self.store.append(summary | {'routeId': route['routeId'], 'version': TRIP_VERSION, 'segments': self._logs(route)})
      self.cached = None

  def start(self):
    with self.lock:
      if self.worker is None and not self.closed.is_set():
        self.worker = threading.Thread(target=self._run, name='galaxy-trip-log', daemon=True)
        self.worker.start()

  def _run(self):
    next_scan = -math.inf
    while not self.closed.wait(LOOK_INTERVAL_S):
      if self._allowed() and self.monotonic() >= next_scan:
        try:
          self.scan()
        except Exception:
          pass  # An unreadable folder or a full disk: the next scan tries again.
        next_scan = self.monotonic() + SCAN_INTERVAL_S

  def snapshot(self, timezone: str = 'UTC') -> dict:
    if type(timezone) is not str or not 1 <= len(timezone) <= 128:
      raise ValueError('Invalid timezone')
    try:
      zone = ZoneInfo(timezone)
    except (KeyError, ValueError, OSError) as error:
      raise ValueError('Invalid timezone') from error
    supported = self._supported()
    today = datetime.fromtimestamp(self.clock(), UTC).astimezone(zone).date()
    with self.lock:
      if self.cached is None or self.cached[0] != (timezone, today):
        self.cached = (timezone, today), view(self.store.records.values(), zone, today)
      state = 'other-vehicle' if supported is False and not self.store.records else 'reading' if self.reading else 'ready'
      return {'schemaVersion': 1, 'state': state, 'pending': self.pending, **self.cached[1]}

  def close(self):
    self.closed.set()
    if self.worker is not None and self.worker is not threading.current_thread():
      self.worker.join(timeout=10)
