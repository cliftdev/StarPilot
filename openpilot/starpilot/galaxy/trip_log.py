"""The Ram's trip log for Galaxy: one small line per drive that outlives the recording, and the sums of weeks and months.

The comma has no power while the key is off and deletes old recordings when its disk is full. So each drive is read once
and its summary is appended to a file of its own: while it is being driven if the file READ_WHILE_DRIVING exists, else in
Park or whenever the comma has power with the truck off. A process of its own does the reading, see trip_reader.
Here is only what starts and holds it, and what the pages get. The report, the trip log and the Truck page's last drives
all come from this one reading.
"""

from bisect import bisect_left
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
import json
import math
import os
from pathlib import Path
import threading
import time
from zoneinfo import ZoneInfo

from openpilot.common.swaglog import cloudlog
from openpilot.starpilot.galaxy.drive_history import DriveHistory, MAX_ROOT_ENTRIES, MAX_STATS_SEGMENTS_PER_ROUTE
from openpilot.starpilot.galaxy.drive_report import calm, enough, parse_report, reference
from openpilot.starpilot.galaxy.trip_reader import ReaderProcess, Road
from openpilot.starpilot.galaxy.trip_summary import COUNTER_ZERO, HIGHEST, LOWEST, MAX_MARKS, SUMMARY_KEYS, SUMS, TRIP_VERSION
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT
from openpilot.starpilot.galaxy.truck_slowed import slowed
from openpilot.starpilot.galaxy.truck_weight import or_none
from openpilot.starpilot.galaxy.way_form import parse_way
from openpilot.starpilot.storage import galaxy_storage_root


MAX_STORE_BYTES = 16_000_000  # about 5,000 drives
# The switch, a file next to the trip log. Without it nothing is read while the truck moves. It stays off until the cost has been measured
# on the comma itself; "python -m openpilot.starpilot.galaxy.trip_reader --measure DRIVE" does that.
READ_WHILE_DRIVING = 'read-while-driving'
READER_FOLDER = 'trip-reading'
LOOK_INTERVAL_S, TURN_INTERVAL_S = 5.0, .2  # with nothing to do, and else
SCAN_INTERVAL_S = 60.0
ASK_INTERVAL_S = 2.0  # for the drive's name, the vehicle and whether the truck is off
PATIENCE_S = 300.0  # so long the clips wait for the reader in Park, in case it can't get through
LAST_DRIVES = 5
PERMIT_SECONDS = .25
PERIODS, MIN_PERIODS = 10, 5
MAX_DRIVES = 200
MIN_DRIVE_MILES = .2  # moving the truck in the driveway is no drive; its fuel still counts
MIN_MPG_MILES = 1.0
SPEED_BY = ('you', 'cruise', 'openpilot')
TREND_DRIVES, TREND_MILES = 10, 3.0
COMPARED_DRIVES, LOOK_BACK_DRIVES = 5, 60
SAME_SECONDS = 2.0  # two looks at the same logs can differ by a moment at the end
# Before version 5 the counter was 0x3ac, which starts over at 150,000 miles. None of its lines from before that are below 5,000 miles.
ODOMETER_VERSION, STARTED_OVER_BELOW, STARTS_OVER_AT = 5, 50_000, 100_000
JUMP_MILES, JUMP_MILES_A_DAY = 1000, 500  # more than this between two drives is another instrument cluster and nobody's driving
TEXTS = ('report', 'truck')  # kept as text: a few kilobytes per drive that only some pages need, see parse_report and truck_pages.parse_facts
# What truck_facts says since without another TRIP_VERSION, because no drive had to be read again for it. A line can lack it and be of the newest version.
LATER = ('warming', 'hills', 'engine', 'atSpeed', 'weight', 'slowed', 'shakes', 'shifts')
STATISTICS = ('distanceMeters', 'durationSeconds', 'steeringPercent', 'cruisePercent', 'takeovers')


def parse_json(line: bytes) -> dict | None:
  try:
    value = json.loads(line)
  except (ValueError, RecursionError):
    return None
  return value if isinstance(value, dict) else None


def joined(best: dict, other: dict) -> dict:
  """One line out of two looks at the same drive, both as parse_record gives them. The best one counts, the other one adds its marks and a report.

  Only a look of the same length also fills in what the best one doesn't know: the fuel of half a drive would pass for that of the whole.
  """
  marks = {mark['monoNs']: mark for mark in (*other['marks'], *best['marks'])}
  same = abs((best['seconds'] or 0) - (other['seconds'] or 0)) <= SAME_SECONDS
  return {key: other[key] if value is None and (same or key == 'report') else value for key, value in best.items()} | {
    'marks': [marks[stamp] for stamp in sorted(marks)]}


def added(mine: str | None, theirs: str | None) -> str | None:
  """What the truck says as it stands here, and only the later values out of the other line where they are missing."""
  facts, more = (json.loads(text) if text else None for text in (mine, theirs))
  if facts is None or more is None:
    return mine
  new = {key: more[key] for key in LATER if facts.get(key) is None and more.get(key) is not None}
  return json.dumps(facts | new, separators=(',', ':')) if new else mine


def written(record: dict) -> dict:
  """A line of the log from what parse_record made of one."""
  return record | {key: json.loads(record[key]) if record[key] else None for key in TEXTS}


class TripStore:
  """An append-only file, one JSON line per drive; the newest line of a drive counts.

  A power cut can only damage the line being written, and that drive still has its recording. Lines are never changed or
  removed, so a damaged one costs one drive and never the history. Every line has its version.
  """
  KEY = 'routeId'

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
      if (record := self.parse(line)) is not None:
        self.records[record[self.KEY]] = self.follow(self.records.get(record[self.KEY]), record)

  @staticmethod
  def parse(line: bytes) -> dict | None:
    return parse_record(line)

  @staticmethod
  def follow(before: dict | None, record: dict) -> dict:
    """The newest line counts. But an older version of this program leaves out what it doesn't know when it writes a drive once more: the last drive is
    read again at every start, because its last log was still open in Park, and after the way back an older version does that."""
    if before is not None and (before['seconds'] or 0) >= .9 * (record['seconds'] or 0):
      if record['truck'] is None:
        return record | {'truck': before['truck']}
      if (record['seconds'] or 0) >= .9 * (before['seconds'] or 0) and (truck := added(record['truck'], before['truck'])) != record['truck']:
        return record | {'truck': truck}
    return record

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
    self.records[record[self.KEY]] = self.follow(self.records.get(record[self.KEY]), self.parse(line) or record)


class WayStore(TripStore):
  """The forms of the ways, see way_form, in a file of their own beside the trip log that only the page Usual routes asks for.
  An older version of this program doesn't know it. Its drives have none."""
  KEY = 'drive'
  VERSION = 1

  @staticmethod
  def parse(line: bytes) -> dict | None:
    value = parse_json(line)
    way = parse_way(value)
    return way | {'drive': value['drive']} if way is not None and type(value.get('drive')) is str and 0 < len(value['drive']) <= 180 else None

  follow = staticmethod(lambda before, record: record)

  def keep(self, drive: str, way, write: bool = True) -> bool:
    """Like the trip log, never a shorter look for a longer one. False: nothing new."""
    record = self.parse(json.dumps({'drive': drive} | way).encode()) if isinstance(way, dict) else None
    known = self.records.get(drive)
    if record is None or known is not None and (record == known or record['miles'] < known['miles']):
      return False
    if write:
      self.append(record | {'version': self.VERSION})
    return True


def _number(value, minimum=-1e9):
  return value if type(value) in (int, float) and minimum <= value <= 1e10 else None  # not for NaN, and no error for a damaged huge number


def parse_record(line: bytes) -> dict | None:
  """Only what this version knows, whatever version wrote the line: anything missing or impossible is unknown, not zero."""
  value = parse_json(line)
  if value is None or type(value.get('routeId')) is not str or not 0 < len(value['routeId']) <= 180:
    return None
  record = {key: _number(value.get(key), 0 if key in SUMS else -1e9) for key in SUMMARY_KEYS}
  version = int(_number(value.get('version'), 0) or 0)
  if version < ODOMETER_VERSION:
    for key in ('counterStart', 'counterEnd'):
      if record[key] is not None and 0 <= record[key] < STARTED_OVER_BELOW:
        record[key] += STARTS_OVER_AT
  tires = value.get('tiresPsi')
  record['tiresPsi'] = tires if isinstance(tires, list) and len(tires) == 4 and all(_number(item, 0) is not None for item in tires) else None
  marks = value.get('marks')
  record['marks'] = [mark for item in marks[:MAX_MARKS] if (mark := _parse_mark(item)) is not None] if isinstance(marks, list) else []
  for key in TEXTS:
    record[key] = json.dumps(value[key], separators=(',', ':')) if isinstance(value.get(key), dict) else None
  record['parked'] = value['parked'] if type(value.get('parked')) is bool else None
  statistics = value.get('statistics')
  record['statistics'] = ({key: _number(statistics.get(key), 0) for key in STATISTICS} if isinstance(statistics, dict) and
                          all(_number(statistics.get(key), 0) is not None for key in STATISTICS[:2]) else None)
  return record | {'routeId': value['routeId'], 'startTime': _number(value.get('startTime'), 0),
                   'version': version, 'segments': int(_number(value.get('segments'), 0) or 0)}


def _parse_mark(value) -> dict | None:
  if not isinstance(value, dict) or type(value.get('monoNs')) is not int or not 0 <= value['monoNs'] < 1 << 63 or _number(value.get('atSeconds')) is None:
    return None
  who = {}
  for key in ('driving', 'before'):
    state = value.get(key)
    who[key] = state if isinstance(state, list) and len(state) == 2 and type(state[0]) is bool and state[1] in SPEED_BY else None
  return {'monoNs': value['monoNs'], 'atSeconds': value['atSeconds'], 'source': 'screen' if value.get('source') == 'screen' else 'phone', **who,
          **{key: _number(value.get(key), 0) for key in ('segment', 'second', 'speedMph', 'beforeSeconds')}}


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
  return result | {'mpg': mpg(trips), 'steeringPercent': _percent(trips, 'steeringSeconds'), 'cruisePercent': _percent(trips, 'cruiseSeconds')}


def _jumps(before: dict, after: dict) -> bool:
  """Whether the odometer of two drives with a time can't be the same one."""
  days = max(0.0, after['startTime'] - before['startTime']) / 86400
  return abs(after['counterStart'] - before['counterEnd']) / 10 > JUMP_MILES + JUMP_MILES_A_DAY * days


def _in_order(trips: list[dict]) -> list[tuple[int, dict]]:
  """Drives in the order they happened, each with a number that changes when the instrument cluster was replaced.

  With the same cluster the odometer decides: the comma's clock can be weeks behind until GPS sets it, and a short drive has no time at all.
  From one cluster to the next only the time can. A drive without an odometer comes after the one before it by time, without both it comes first.
  """
  cluster, last, places = 0, None, {}
  for trip in sorted((trip for trip in trips if trip['startTime'] is not None), key=lambda trip: (trip['startTime'], trip['routeId'])):
    if None not in (trip['counterStart'], trip['counterEnd']):
      cluster += last is not None and _jumps(last, trip)
      last = trip
      places[trip['routeId']] = cluster, trip['counterStart']
    else:
      places[trip['routeId']] = cluster, last['counterEnd'] if last is not None else -math.inf
  known = sorted((trip['counterStart'], places[trip['routeId']][0]) for trip in trips
                 if trip['routeId'] in places and trip['counterStart'] is not None and trip['counterEnd'] is not None)
  for trip in trips:
    if trip['startTime'] is None:
      if (counter := trip['counterStart']) is None:
        places[trip['routeId']] = 0, -math.inf
      else:
        at = bisect_left(known, (counter,))
        places[trip['routeId']] = min(known[max(0, at - 1):at + 1], key=lambda item: abs(item[0] - counter), default=(0, 0))[1], counter
  order = sorted(trips, key=lambda trip: (*places[trip['routeId']], trip['startTime'] or 0, trip['routeId']))
  return [(places[trip['routeId']][0], trip) for trip in order]


def _dated(records: Iterable[dict]) -> list[dict]:
  """Drives in the order they happened, with the miles nobody recorded.

  The comma knows the time only after a while. A short drive that ended before that takes the time of the drive after it.
  counterStart and counterEnd go on without a jump when the instrument cluster was replaced, odometer is what the truck shows.
  """
  trips, before, after, shift, last = [], None, None, 0, 0
  for cluster, trip in _in_order([dict(record) for record in records if record['miles'] is not None]):
    trips.append(trip)
    start, end = trip['counterStart'], trip['counterEnd']
    trip['shift'], trip['unrecordedMiles'], trip['odometer'] = 0, 0.0, None if end is None else int((end + COUNTER_ZERO) // 10)
    if start is not None and end is not None:
      if before is not None and cluster != last:
        shift = before - start
      trip['counterStart'], trip['counterEnd'], trip['shift'], last = start + shift, end + shift, shift, cluster
      if before is not None and start + shift >= before:
        trip['unrecordedMiles'] += (start + shift - before) / 10
      if end >= start:
        trip['unrecordedMiles'] += (end - start) / 10 - trip['miles']
      before = end + shift
  for trip in reversed(trips):
    trip['when'] = after = trip['startTime'] or after
  return [trip for trip in trips if trip['when'] is not None]


def _months_back(day: date, count: int) -> date:
  months = day.year * 12 + day.month - 1 - count
  return date(months // 12, months % 12 + 1, 1)


def _marks(trips: list[dict], notes: dict[str, dict]) -> list[dict]:
  """Every marked moment, newest first: those found in the drives, and presses whose drive hasn't been read or is gone."""
  marks, found = [], set()
  for trip in trips:
    for mark in trip['marks']:
      found.add(identifier := f"{trip['routeId']}:{mark['monoNs']}")
      marks.append(mark | {'id': identifier, 'when': trip['when'] + mark['atSeconds'], 'timed': trip['startTime'] is not None})
  for identifier, note in notes.items():
    if identifier not in found and note['source'] == 'phone' and note['wallTime'] is not None:
      # The comma's clock can be weeks behind until GPS sets it, but a press can't be older than its own drive or one with a lower number.
      floor = max((trip['when'] for trip in trips if trip['routeId'] <= note['routeId']), default=0)
      timed = note['wallTime'] >= floor
      marks.append(dict.fromkeys(('speedMph', 'driving', 'before', 'beforeSeconds')) |
                   {'id': identifier, 'source': 'phone', 'when': note['wallTime'] if timed else floor, 'timed': timed})
  return sorted((mark | {'word': notes[mark['id']]['word'] if mark['id'] in notes else ''} for mark in marks), key=lambda mark: mark['when'], reverse=True)


def _drive(trip: dict, zone: ZoneInfo) -> dict:
  # Day and time are both named here, in one time zone: a page that worked out the time by itself could contradict the day.
  return {'id': trip['routeId'], 'day': datetime.fromtimestamp(trip['when'], zone).date().isoformat(),
          'parked': trip['parked'], 'time': None if trip['startTime'] is None else datetime.fromtimestamp(trip['startTime'], zone).strftime('%H:%M'),
          'unrecordedMiles': round(max(0.0, trip['unrecordedMiles']), 1), **totals([trip])}


def report_view(records: Iterable[dict], zone: ZoneInfo, identifier: str | None = None, notes: dict[str, dict] | None = None) -> dict:
  """One drive for its own page, the newest one without an identifier: its report, its marks, and the drives before it to compare."""
  trips = _dated(records)
  drives = [trip for trip in trips if trip['miles'] >= MIN_DRIVE_MILES]
  newest = max(drives, key=lambda trip: (trip['when'], trip['counterStart'] or 0), default=None)
  chosen = newest if identifier is None else next((trip for trip in trips if trip['routeId'] == identifier), None)
  if chosen is None:
    if identifier is not None:
      raise LookupError('Unknown drive')
    return {'drive': None, 'newest': True, 'report': None, 'calm': None, 'before': [], 'trend': [], 'marks': [], 'slowed': None}
  known: dict[int, dict | None] = {}
  judged: dict[int, dict | None] = {}

  def report(index):
    if index not in known:
      known[index] = parse_report(trips[index]['report'])
    return known[index]

  def word(index):
    if index not in judged:
      own: list[list] = []
      for back in range(index, max(-1, index - LOOK_BACK_DRIVES), -1):
        if (seen := report(back)) is not None:
          own.append(seen['windows']['you'])
          if enough(reference(own)):
            break
      judged[index] = calm(report(index)['windows']['openpilot'], reference(own)) if report(index) is not None else None
    return judged[index]

  place = trips.index(chosen)
  shown = [index for index in range(place + 1) if index == place or trips[index]['miles'] >= TREND_MILES][-TREND_DRIVES:]
  before: list[float] = []
  for index in range(place - 1, max(-1, place - LOOK_BACK_DRIVES), -1):
    if (earlier := word(index)) is not None and earlier['ratio'] is not None:
      before.insert(0, earlier['ratio'])
      if len(before) == COMPARED_DRIVES:
        break
  trend = []
  for index in shown:
    drive, seen = _drive(trips[index], zone), report(index)
    software = seen['software'] if seen is not None else None
    previous = next((found['software'] for back in range(index - 1, max(-1, index - LOOK_BACK_DRIVES), -1)
                     if (found := report(back)) is not None and found['software'] is not None), None)
    trend.append({key: drive[key] for key in ('id', 'day', 'time', 'miles')} |
                 {'steeringMiles': seen['miles']['steering'] if seen is not None else None, 'calm': word(index),
                  'newSoftware': software is not None and previous is not None and software != previous})
  marks = [{'id': f"{chosen['routeId']}:{mark['monoNs']}", 't': int(mark['atSeconds'])} for mark in chosen['marks']]
  marks = [mark | {'word': (notes or {}).get(mark['id'], {}).get('word', '')} for mark in marks]
  result = report(place)
  return {'drive': _drive(chosen, zone), 'newest': chosen is newest, 'calm': word(place), 'before': before, 'trend': trend, 'marks': marks,
          'slowed': or_none(slowed, chosen, trips),
          'report': {key: value for key, value in result.items() if key not in ('windows', 'software')} if result is not None else None}


def view(records: Iterable[dict], zone: ZoneInfo, today: date, notes: dict[str, dict] | None = None) -> dict:
  """The last ten weeks and months since the first drive, oldest first, and the newest drives and marks, all by the viewer's calendar."""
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
  result['drives'] = [_drive(trip, zone) for trip in drives[:MAX_DRIVES]]
  result['marks'] = []
  for mark in _marks(trips, notes or {})[:MAX_MARKS]:
    moment = datetime.fromtimestamp(mark['when'], zone)
    if moment.date() >= oldest:
      result['marks'].append({'day': moment.date().isoformat(), 'time': moment.strftime('%H:%M') if mark['timed'] else None,
                              **{key: mark[key] for key in ('id', 'source', 'speedMph', 'driving', 'before', 'beforeSeconds', 'word')}})
  return result


def last_drives(records: Iterable[dict], ignored: Iterable[str] = ()) -> list[dict]:
  """The Truck page's list, newest first, with the numbers and names that Galaxy's drive statistics have for a drive."""
  hidden = set(ignored)
  trips = [trip for trip in reversed(_dated(records)) if trip['statistics'] is not None and trip['routeId'] not in hidden]
  return [{'routeId': trip['routeId'], 'startTime': trip['when'], **trip['statistics']} for trip in trips[:LAST_DRIVES]]


class TripLog:
  """Has the drives read in the background and answers the pages. Read only for the truck."""

  def __init__(self, vehicle: Callable[[], str | None], permitted: Callable[[], bool], *, root: Path | None = None, store: Path | None = None,
               marks=None, history=None, reader=None, road=None, keeper=None,
               clock=time.time, monotonic=time.monotonic):  # noqa: TID251 today's date; intervals use monotonic
    """vehicle returns the fingerprint of the running or last known vehicle; permitted is true only while the truck is off."""
    self.vehicle, self.permitted, self.clock, self.monotonic = vehicle, permitted, clock, monotonic
    self.history = history if history is not None else DriveHistory(root, max_segments_per_route=MAX_STATS_SEGMENTS_PER_ROUTE,
                                                                    max_segments=MAX_ROOT_ENTRIES, max_routes=MAX_ROOT_ENTRIES)
    self.store = TripStore(store if store is not None else galaxy_storage_root() / 'trip-log.jsonl')
    self.ways = WayStore(self.store.path.with_name('ways.jsonl'))
    self.marks = marks  # what was marked with the phone, see trip_marks.py
    self.keeper = keeper  # puts the clips of marked moments away, see trip_keep.py
    self.parked_at: float | None = None
    self.told = False  # the drive being driven was read up to its last Park
    self.reader = reader if reader is not None else ReaderProcess(Path(self.history.root), self.store.path.parent / READER_FOLDER)
    self.road = road if road is not None else Road()
    self.lock = threading.Lock()
    self.closed = threading.Event()
    self.worker: threading.Thread | None = None
    self.unreadable: set[str] = set()
    self.old: list[str] = []
    self.again: set[str] = set()  # of these, the ones that are in the trip log already
    self.live: str | None = None
    self.asked_at = self.scan_at = -math.inf
    self.off = self.supported = False
    self.reading = False
    self.now: dict | None = None  # the drive being driven, as far as it is known
    self.made = 0
    self.kept = 0  # drives written since the start, so whoever works something out from them knows when to do it again
    self.cached: tuple | None = None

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
    if not logs or route['routeId'] in self.unreadable or route['routeId'] == self.live:
      return False
    return known is None or logs > known['segments'] or known['version'] < TRIP_VERSION and logs == known['segments']

  def turn(self) -> float:
    """One look at everything. Returns how long to wait until the next."""
    now = self.monotonic()
    self.road.look()
    driving = self.road.driving()
    if now >= self.asked_at + ASK_INTERVAL_S or driving and self.off:
      self.asked_at = now
      self.off, self.supported = bool(self.permitted()), bool(self._supported())
      live = self.marks.route() if driving and self.marks is not None else None
      if live != self.live:
        self.live, self.scan_at, self.told = live, -math.inf, False
    pace = self.road.pace(self.off, (self.store.path.parent / READ_WHILE_DRIVING).exists())
    if pace != 'stop' and now >= self.scan_at + SCAN_INTERVAL_S and (self.off or self.scan_at == -math.inf):
      self.scan_at = now
      # The newest drives first: they are the ones somebody looks for. Each one is saved before the next is read.
      routes = [route for route in self.history.snapshot()['routes'] if self._wanted(route)]
      wanted = {route['routeId'] for route in routes} | self.reader.unfinished() - {self.live}
      # Read whole by the version before, and only once more for what is new since then: their marks are known, so the clips don't wait for them.
      self.again = {route['routeId'] for route in routes if (known := self.store.records.get(route['routeId'])) is not None and
                    self._logs(route) == known['segments']}
      with self.lock:
        self.old = sorted(wanted, reverse=True) if self.supported else []
    live = self.live if self.supported else None
    if pace == 'stop' and not driving or live is None and not self.old:
      self.reader.close()  # nothing to do: its memory is somebody else's
    for answer in self.reader.turn(pace, live, self.old, {route: self.marks.times(route) for route in (live, *self.old[:1]) if route} if self.marks else {}):
      self._take(answer)
    with self.lock:
      self.reading = bool(self.old) and pace != 'stop'
    return TURN_INTERVAL_S if self._keep_clips(pace == 'parked', driving, now) or driving or self.old and pace != 'stop' else LOOK_INTERVAL_S

  def _keep_clips(self, parked: bool, driving: bool, now: float) -> bool:
    """In Park, after the drives have been read: that is what somebody waits for, and swipes on the comma are only known then."""
    if self.keeper is None:
      return False
    self.parked_at = None if not parked else self.parked_at if self.parked_at is not None else now
    read = self.again.issuperset(self.old) and (self.told or not driving) or parked and now >= self.parked_at + PATIENCE_S
    try:
      return self.keeper.turn(parked and self.supported and read and (self.live is not None or not driving), self.marked, self.live)
    except Exception:
      cloudlog.exception("a clip can't be kept")
      return False

  def marked(self) -> set[str]:
    """Every marked moment there is."""
    with self.lock:
      found = {f"{route}:{mark['monoNs']}" for route, record in self.store.records.items() for mark in record['marks']}
    return found | set(self.marks.records() if self.marks is not None else ())

  def _take(self, answer: dict):
    kind, route, summary = answer['kind'], answer['route'], answer.get('summary')
    if kind == 'done':
      self._keep_way(route, answer.get('way'))
      self._keep(route, answer['files'], summary or {})
      self.reader.forget(route)
      with self.lock:
        self.old = [other for other in self.old if other != route]
    elif summary is not None:
      if kind == 'park':
        self._keep_way(route, answer.get('way'))
        self._keep(route, answer['files'], summary)
        self.told = True
      with self.lock:
        self.made += 1
        self.now = self.store.parse(json.dumps(summary | {'routeId': route, 'version': TRIP_VERSION, 'segments': answer['files']}).encode())

  def _keep_way(self, route: str, way: dict | None):
    with self.lock:
      try:
        self.ways.keep(route, way)
      except OSError:
        pass  # a full disk: the trip log's own line is what counts, and it says so itself

  def _keep(self, route: str, files: int, summary: dict):
    known = self.store.records.get(route)
    if known is not None and (known['seconds'] or 0) > (summary.get('seconds') or 0):
      # Never trade a longer look at a drive for a shorter one.
      look = parse_record(json.dumps(summary | {'routeId': route}).encode())
      summary = written(joined(known, look) if look is not None else known)
    with self.lock:
      self.store.append(summary | {'routeId': route, 'version': TRIP_VERSION, 'segments': files})
      self.cached = None
      self.kept += 1

  def start(self):
    with self.lock:
      if self.worker is None and not self.closed.is_set():
        self.worker = threading.Thread(target=self._run, name='galaxy-trip-log', daemon=True)
        self.worker.start()

  def _run(self):
    wait = LOOK_INTERVAL_S
    while not self.closed.wait(wait):
      try:
        wait = self.turn()
      except Exception:
        wait = LOOK_INTERVAL_S  # An unreadable folder or a full disk: later it tries again.
        self._hold()
    self.reader.close()
    if self.keeper is not None:
      self.keeper.close()

  def _hold(self):
    """After a mistake nobody knows if the truck still stands: the reader must not go on by its last order."""
    try:
      self.reader.turn('stop', None, [], {})
    except Exception:
      self.reader.close()

  def drives(self) -> tuple[int, list[dict], dict]:
    """For truck_pages: a number that changes with every drive that is added, all drives, and what the pages say about themselves."""
    supported = self._supported()
    with self.lock:
      return self.kept, list(self.store.records.values()), self._state(supported)

  def forms(self) -> dict[str, dict]:
    """The form of every drive's way, for the page Usual routes and nobody else."""
    with self.lock:
      return dict(self.ways.records)

  def newest(self) -> dict | None:
    """For the Dashboard, twice a second: whether there is a new report of the drive being driven. None while the comma doesn't
    know the time yet: the report couldn't say which day it is."""
    with self.lock:
      if self.now is None or self.now['routeId'] != self.live or self.now['report'] is None or self.now['startTime'] is None:
        return None
      return {'drive': self.now['routeId'], 'made': self.made, 'miles': self.now['miles']}

  def last_drives(self, ignored: Iterable[str] = ()) -> dict:
    with self.lock:
      return {'schemaVersion': 1, 'drives': last_drives(self.store.records.values(), ignored)}

  @staticmethod
  def _zone(timezone: str) -> ZoneInfo:
    if type(timezone) is not str or not 1 <= len(timezone) <= 128:
      raise ValueError('Invalid timezone')
    try:
      return ZoneInfo(timezone)
    except (KeyError, ValueError, OSError) as error:
      raise ValueError('Invalid timezone') from error

  def _state(self, supported) -> dict:
    state = 'other-vehicle' if supported is False and not self.store.records else 'reading' if self.reading else 'ready'
    return {'schemaVersion': 1, 'state': state, 'pending': len(self.old)}

  def report(self, timezone: str = 'UTC', drive: str | None = None) -> dict:
    """The page of one drive, of the newest one without a name. Raises LookupError for a drive that isn't here."""
    zone, supported = self._zone(timezone), self._supported()
    notes = self.marks.records() if self.marks is not None else {}
    with self.lock:
      records, state = dict(self.store.records), self._state(supported)
      if self.now is not None and self.now['routeId'] == drive:
        records[drive] = self.now  # not in the file until the truck is parked
    return state | report_view(records.values(), zone, drive, notes)  # takes up to a second, and the reader must not wait for it

  def snapshot(self, timezone: str = 'UTC') -> dict:
    zone, supported = self._zone(timezone), self._supported()
    today = datetime.fromtimestamp(self.clock(), UTC).astimezone(zone).date()
    notes = self.marks.records() if self.marks is not None else {}
    with self.lock:
      if self.cached is None or self.cached[0] != (timezone, today, notes):
        self.cached = (timezone, today, notes), view(self.store.records.values(), zone, today, notes)
      result = self._state(supported) | self.cached[1]
    return result | {'clips': self.keeper.state() if self.keeper is not None else None}

  def marked_on_screen(self, identifier: str) -> bool:
    route, _, mono = identifier.rpartition(':')
    with self.lock:
      return route in self.store.records and any(str(mark['monoNs']) == mono for mark in self.store.records[route]['marks'])

  def close(self):
    self.closed.set()
    if self.worker is not None and self.worker is not threading.current_thread():
      self.worker.join(timeout=10)
