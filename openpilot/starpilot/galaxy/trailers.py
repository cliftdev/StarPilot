"""Which trailer was behind the truck, and what the drives say about each one. Only for looking: nothing here ever asks or reminds.

The truck knows tow/haul but no trailer. So a tap on the phone says which one is on now, and that counts until it is changed, for every drive
with a mile or more of tow/haul. A single drive can also be given its trailer by hand, and that counts more.

What a trailer is called is the driver's own business. The name is only in this file and in the pages of a phone that is signed in.
Addresses, logs and errors have the number.
"""

from pathlib import Path
import re
from statistics import median
import unicodedata

from openpilot.starpilot.galaxy.trip_log import TripStore, _number, parse_json
from openpilot.starpilot.galaxy.trip_summary import COUNTER_ZERO
from openpilot.starpilot.galaxy.truck_facts import SPEEDS


TRAILER_VERSION = 1
MAX_TRAILERS, MAX_NAME = 20, 24
MAX_AT_ONCE = 50  # drives of one day
DRIVE = re.compile(r'[^:/]{1,180}')

# Where a tap belongs. In Park the odometer stands still, so it tells the end of one drive from the beginning of the next. A tap within the first
# half mile was meant for the whole drive. A thousand miles apart only the time counts: a new instrument cluster shows other miles.
STARTING_MILES, ARRIVED_MILES, FAR_MILES = .5, .2, 1000
BEFORE, DURING, AFTER = range(3)

# Fuel against the truck alone, at the same steady speeds. Hills, wind and load aren't known: one way of a trip took half as much again as usual and the
# way back a third less. So one drive gives no number. Random drives of the truck alone, taken for a trailer, should give zero: about seven of eight
# were within this many percent (around 40 miles two odd drives make it 18, more miles never make the range wider here).
CHANCE = ((10, 15.0), (40, 15.0), (80, 12.0), (160, 9.0))
# A second drive of a mile doesn't make up for a long one that was all uphill: some of the miles have to be outside the longest drive.
MIN_STEADY_MILES, MIN_OTHER_MILES, MIN_CLASS_MILES, MIN_BOTH_MILES = 10.0, 5.0, 3.0, 40.0
CLEANING_S = 60  # cleaning the exhaust filter takes about a fifth more fuel, so such a drive isn't compared
USUAL = ('coolantMaxF', 'oilMaxF', 'transmissionMaxF', 'horsepowerMax')


# ---- The file

def valid_name(value) -> str:
  """1 to 24 characters of any script. What can't be seen or turns the writing around is left out."""
  if type(value) is not str or len(value) > 200:
    raise ValueError(f'Use 1 to {MAX_NAME} characters')
  shown = ''.join(' ' if char.isspace() else char for char in unicodedata.normalize('NFC', value)
                  if char in '\u200c\u200d' or char.isspace() or unicodedata.category(char)[0] != 'C')
  name = ' '.join(shown.split())
  if not 0 < len(name) <= MAX_NAME or not any(unicodedata.category(char)[0] in 'LNPS' for char in name):
    raise ValueError(f'Use 1 to {MAX_NAME} characters')
  return name


def _same(name: str) -> str:
  return unicodedata.normalize('NFKC', name).casefold()


def _trailer(value) -> int | None:
  return value if type(value) is int and 0 < value < 1_000_000 else None


def parse_line(line: bytes) -> dict | None:
  """Three kinds of lines: a trailer, which one is on from now, and the one of a single drive. What this version doesn't know is left out."""
  value = parse_json(line)
  if value is None:
    return None
  kind, trailer = value.get('kind'), _trailer(value.get('trailer'))
  if trailer is None and (kind == 'trailer' or value.get('trailer') is not None):
    return None
  if kind == 'trailer':
    try:
      return {'key': f'trailer {trailer}', 'kind': kind, 'trailer': trailer, 'name': valid_name(value.get('name')), 'gone': value.get('gone') is True}
    except ValueError:
      return None
  if kind == 'now' and _trailer(value.get('number')) is not None and _number(value.get('time'), 0) is not None:
    return {'key': f"now {value['number']}", 'kind': kind, 'number': value['number'], 'trailer': trailer, 'time': value['time'],
            'odometer': _number(value.get('odometer'), 0)}
  if kind == 'drive' and type(value.get('drive')) is str and DRIVE.fullmatch(value['drive']):
    return {'key': f"drive {value['drive']}", 'kind': kind, 'drive': value['drive'], 'trailer': trailer}
  return None


class TrailerStore(TripStore):
  """The trip log's kind of file: lines are only added, the newest one counts, a power cut costs at most the last."""
  KEY = 'key'
  parse = staticmethod(parse_line)
  follow = staticmethod(lambda before, record: record)


class Trailers:
  """Changing something adds a line. The caller lets one phone in after the other, so the last one wins."""

  def __init__(self, path: Path):
    self.store = TrailerStore(path)

  def _kind(self, kind) -> list[dict]:
    return [record for record in self.store.records.values() if record['kind'] == kind]

  def names(self) -> dict[int, str]:
    """The trailers there are, in the order they were added."""
    return {record['trailer']: record['name'] for record in sorted(self._kind('trailer'), key=lambda record: record['trailer']) if not record['gone']}

  def now(self) -> int | None:
    choices = self._kind('now')
    trailer = max(choices, key=lambda choice: choice['number'])['trailer'] if choices else None
    return trailer if trailer in self.names() else None

  def behind(self, trips: list[dict]) -> dict[str, int | None]:
    """The trailer of each drive. One that was removed is none."""
    names, choices = self.names(), sorted(self._kind('now'), key=lambda choice: choice['number'])
    own = {record['drive']: record['trailer'] for record in self._kind('drive')}
    found = {trip['id']: own[trip['id']] if trip['id'] in own else chosen(trip, choices) for trip in trips}
    return {drive: trailer if trailer in names else None for drive, trailer in found.items()}

  def _append(self, record):
    self.store.append(record | {'version': TRAILER_VERSION})

  def _known(self, trailer, *, gone=False) -> dict:
    record = self.store.records.get(f'trailer {trailer}') if _trailer(trailer) is not None else None
    if record is None or record['gone'] is not gone:
      raise ValueError('This trailer was already removed' if not gone else 'Nothing to bring back')
    return record

  def _free(self, name, but=None):
    if _same(name) == 'none':
      raise ValueError('None already means no trailer')
    if any(_same(other) == _same(name) for trailer, other in self.names().items() if trailer != but):
      raise ValueError('There is already a trailer with this name')

  def add(self, name) -> int:
    name = valid_name(name)
    self._free(name)
    if len(self.names()) >= MAX_TRAILERS:
      raise ValueError(f'There is room for {MAX_TRAILERS} trailers')
    trailer = max((record['trailer'] for record in self._kind('trailer')), default=0) + 1  # a number is never used again
    self._append({'key': f'trailer {trailer}', 'kind': 'trailer', 'trailer': trailer, 'name': name, 'gone': False})
    return trailer

  def rename(self, trailer, name):
    known, name = self._known(trailer), valid_name(name)
    self._free(name, but=trailer)
    if name != known['name']:
      self._append(known | {'name': name})

  def remove(self, trailer):
    self._append(self._known(trailer) | {'gone': True})

  def restore(self, trailer):
    known = self._known(trailer, gone=True)
    self._free(known['name'])
    if len(self.names()) >= MAX_TRAILERS:
      raise ValueError(f'There is room for {MAX_TRAILERS} trailers')
    self._append(known | {'gone': False})

  def choose(self, trailer, time: float, odometer: float | None):
    """Behind the truck from now on. time isn't before the newest drive's end, whatever the comma's clock says."""
    if trailer is not None:
      self._known(trailer)
    choices = sorted(self._kind('now'), key=lambda choice: choice['number'])
    if trailer == (choices[-1]['trailer'] if choices else None):
      return
    number = choices[-1]['number'] + 1 if choices else 1
    self._append({'key': f'now {number}', 'kind': 'now', 'number': number, 'trailer': trailer, 'time': round(time), 'odometer': odometer})

  def give(self, drives, trailer, known: set[str]):
    """A trailer for drives that are over, or none."""
    if trailer is not None:
      self._known(trailer)
    if type(drives) is not list or not 0 < len(drives) <= MAX_AT_ONCE or any(type(drive) is not str or drive not in known for drive in drives):
      raise ValueError("These drives aren't in the towing log")
    for drive in dict.fromkeys(drives):
      self._append({'key': f'drive {drive}', 'kind': 'drive', 'drive': drive, 'trailer': trailer})


# ---- Which drive had which

def _odometer(trip, key) -> float | None:
  """What the truck itself showed then, in miles."""
  return None if trip[key] is None else (trip[key] - trip['shift'] + COUNTER_ZERO) / 10


def _place(choice, trip) -> int:
  """Whether somebody tapped before this drive, during it or after it."""
  apart, seconds = choice['time'] - trip['when'], trip['seconds'] or 0
  start, end = _odometer(trip, 'counterStart'), _odometer(trip, 'counterEnd')
  if choice['odometer'] is None or start is None or end is None or abs(choice['odometer'] - start) > FAR_MILES:
    return BEFORE if apart <= 0 else DURING if apart < seconds else AFTER
  return BEFORE if choice['odometer'] <= start + STARTING_MILES else DURING if choice['odometer'] < end - ARRIVED_MILES else AFTER


def chosen(trip, choices) -> int | None:
  """The first trailer that was on during a drive: tapping late still counts, and "None" at the end of the way doesn't take it away."""
  found = []
  for choice in reversed(choices):  # what was tapped later counts, also if the comma's clock was ahead the time before
    place = _place(choice, trip)
    if place != AFTER:
      found.append(choice['trailer'])
    if place == BEFORE:
      break
  return next((trailer for trailer in reversed(found) if trailer is not None), None)


# ---- What the drives say

def within(steady_miles: float) -> float:
  """How many percent the fuel of so many steady miles can be off by chance."""
  for (low, wide), (high, narrow) in zip(CHANCE, CHANCE[1:], strict=False):
    if steady_miles < high:
      return wide + (narrow - wide) * max(0.0, steady_miles - low) / (high - low)
  return CHANCE[-1][1]


def steady(trips: list[dict], key: str) -> list[list[float]]:
  """Miles and gallons at each steady speed, of the drives that can be compared."""
  total = [[0.0, 0.0] for _ in SPEEDS[1:]]
  for trip in trips:
    if (trip['facts']['cleaningSeconds'] or 0) < CLEANING_S:
      for index, (miles, gallons) in enumerate(trip['facts'][key] or ()):
        total[index][0] += miles
        total[index][1] += gallons
  return total


def against_alone(trips: list[dict], alone: list[list[float]]) -> dict:
  """Fuel of a trailer's drives compared with the truck alone at the same steady speeds: percent more, and the range it most likely is in."""
  own = steady(trips, 'steadyTow')
  both = [index for index, (miles, gallons) in enumerate(alone) if miles >= MIN_CLASS_MILES and gallons]
  miles = sum(own[index][0] for index in both)
  need = sum(own[index][0] * alone[index][1] / alone[index][0] for index in both)
  each = [steady([trip], 'steadyTow') for trip in trips]
  others = miles - max((sum(one[index][0] for index in both) for one in each), default=0.0)
  result = {'steadyMiles': round(miles, 1), 'otherMiles': round(others, 1), 'more': None, 'low': None, 'high': None}
  if miles >= MIN_STEADY_MILES and others >= MIN_OTHER_MILES and need:
    ratio, off = sum(own[index][1] for index in both) / need, within(miles) / 100
    result |= {key: round(100 * (ratio * factor - 1)) for key, factor in (('more', 1), ('low', 1 - off), ('high', 1 + off))}
  return result


def _middle(parts, key) -> int | None:
  values = [part[key] for part in parts if part[key] is not None]
  return round(median(values)) if values else None


def side(parts: list[dict]) -> dict:
  """parts: truck_facts' numbers of each drive."""
  timed = [part for part in parts if part['miles'] and part['seconds']]
  braked = [part for part in parts if part['miles'] and part['brakingSeconds'] is not None]
  return {'usual': {key: _middle(parts, key) for key in USUAL},
          'averageMph': round(sum(part['miles'] for part in timed) / sum(part['seconds'] for part in timed) * 3600) if timed else None,
          'brakingPer10': round(sum(part['brakingSeconds'] for part in braked) / sum(part['miles'] for part in braked) * 10) if braked else None}
