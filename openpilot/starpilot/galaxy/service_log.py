"""The service log: which work was done on the truck, on what day and at how many miles. Only for looking: nothing here ever asks or reminds.

One tap on the phone says "done today". Day and time are the phone's, because the comma's clock can be wrong until GPS sets it. The miles are
what the truck shows at that moment. If it is off, or for work done earlier, they come from the drives of that day, and the page says "about".

The truck's own oil count is there without a tap. It has miles, engine hours and percent, and all three start over together when somebody resets it.
In 97 recorded drives (95,430 messages) they went backwards once, at a real reset, and the odometer minus the oil's miles stayed within 0.6 miles.
A reset doesn't prove that the oil was changed. So the page calls it a reset.

Each job can have an interval of the owner's own. It only puts a second number beside the miles: "3,847 of 5,000". Past it, the first number is larger.

What is written here is the driver's own business, like the names of trailers: it is only in this file and on the page, never in a log or an error.
"""

from datetime import UTC, date, datetime
from pathlib import Path
from statistics import median
from types import SimpleNamespace
import unicodedata

from openpilot.starpilot.galaxy.trailers import _odometer, _same
from openpilot.starpilot.galaxy.trip_log import TripStore, _number, parse_json
from openpilot.starpilot.galaxy.truck_live import MAX_ODOMETER_MILES


SERVICE_VERSION = 1
MAX_ENTRIES, MAX_NAME, MAX_NOTE, MAX_COST = 500, 40, 160, 100_000
FIRST_DAY, LAST_DAY = date(2018, 1, 1), date(2099, 12, 31)  # a phone that says something else doesn't know what day it is

# How often: Ram's own 2020 Ram 2500/3500 Owner's Manual (20_DJD2_OM_EN_USC, third edition), "Scheduled Servicing - Diesel Engine" and
# "Maintenance Plan - Cummins Diesel Engine", pages 283 to 287. "Towing" there is "police, fleet, or frequent trailer towing".
# The transmission's numbers are for the 68RFE, which comes with the 370 hp engine; the manual has others for the Aisin.
# For the axles it has no other interval.
JOBS = (
  ('oil', 'Engine oil and filter', 'every 15,000 miles, 12 months or 500 hours, or sooner if the truck says so'),
  ('fuel-filters', 'Fuel filters', 'both every 15,000 miles or 12 months'),
  ('crankcase-filter', 'Crankcase vent filter', 'every 75,000 miles or 60 months'),
  ('transmission', 'Transmission fluid and filters', 'every 120,000 miles or 96 months, with frequent towing 60,000 or 48 (68RFE)'),
  ('axles', 'Axle fluids', 'every 20,000 miles with frequent towing or off-road, else only if one leaks'),
  ('transfer-case', 'Transfer case fluid', 'every 60,000 miles or 48 months, with frequent towing 30,000 or 24'),
  ('power-steering', 'Power steering fluid', 'every 97,500 miles or 78 months'),
  ('coolant', 'Coolant', 'every 150,000 miles or 120 months'),
  ('air-filter', 'Air filter', 'a look every 15,000 miles or 12 months, a new one after 30,000 or 24 at the latest'),
  ('cabin-filter', 'Cabin air filter', 'every 22,500 miles or 18 months'),
  ('tires', 'Tires rotated', 'every 7,500 miles or 6 months'),
)
NAMES = {job: name for job, name, _ in JOBS}
# The owner's own intervals, in miles and months, as long as nobody has changed them on the page.
FIRST_INTERVALS = {'oil': (5000, None), 'fuel-filters': (10_000, None)}
INTERVAL_MILES, INTERVAL_MONTHS = (100, 300_000), (1, 240)

# The oil's miles are whole kilometers. Two zero points this close are the same one.
SAME_RESET_MILES = 5
# An oil change that was tapped and a reset this close together belong to the same work.
SAME_WORK_MILES = 100


# ---- What may be written

def _text(value, longest: int, wrong: str) -> str:
  """What can't be seen or turns the writing around is left out, and lines become one."""
  if type(value) is not str:
    raise ValueError(wrong)
  shown = ''.join(' ' if char.isspace() else char for char in unicodedata.normalize('NFC', value)
                  if char in '\u200c\u200d' or char.isspace() or unicodedata.category(char)[0] != 'C')
  text = ' '.join(shown.split())
  if len(text) > longest:
    raise ValueError(wrong)
  return text


def valid_name(value) -> str:
  wrong = f'Use 1 to {MAX_NAME} characters for the work'
  name = _text(value, MAX_NAME, wrong)
  if not any(unicodedata.category(char)[0] in 'LNPS' for char in name):
    raise ValueError(wrong)
  return name


def valid_note(value) -> str:
  return _text(value, MAX_NOTE, f'Use up to {MAX_NOTE} characters for the note')


def valid_day(value, latest: date = LAST_DAY) -> str:
  try:
    day = date.fromisoformat(value) if type(value) is str else None
  except ValueError:
    day = None
  if day is None or day.isoformat() != value or not FIRST_DAY <= day <= LAST_DAY:
    raise ValueError("This date can't be right")
  if day > latest:
    raise ValueError("This day hasn't come yet")
  return day.isoformat()


def valid_time(value, day: str) -> float:
  """The moment of a tap, by the phone. Anywhere on earth that is less than 14 hours before the day begins in UTC, and less than 12 after it has ended."""
  seconds, start = _number(value, 0), datetime.combine(date.fromisoformat(day), datetime.min.time(), UTC).timestamp()
  if seconds is None or not -14 * 3600 <= seconds - start <= 36 * 3600:
    raise ValueError("This date can't be right")
  return seconds


def _amount(value, highest, digits, wrong) -> float | None:
  if value is None:
    return None
  if _number(value, 0) is None or value > highest:
    raise ValueError(wrong)
  return round(value, digits)


def valid_cost(value) -> float | None:
  return _amount(value, MAX_COST, 2, f'Use a cost from $0 to ${MAX_COST:,}')


def valid_miles(value, now: float | None = None) -> float | None:
  miles = _amount(value, MAX_ODOMETER_MILES, 1, "These miles can't be right")
  if miles is not None and now is not None and miles > now + 1:
    raise ValueError(f'The truck only has {now:,.0f} miles')
  return miles


def valid_interval(miles, months) -> dict:
  """Whole miles, whole months, both or neither."""
  for value, (lowest, highest), what in ((miles, INTERVAL_MILES, 'miles'), (months, INTERVAL_MONTHS, 'months')):
    if value is not None and (type(value) is not int or not lowest <= value <= highest):
      raise ValueError(f'Use {lowest:,} to {highest:,} {what}')
  return {'miles': miles, 'months': months}


# ---- The file

def _job(name: str) -> str | None:
  """The job above that has this name."""
  return next((job for job, text in NAMES.items() if _same(text) == _same(name)), None)


def _entry(value) -> int | None:
  return value if type(value) is int and 0 < value < 1_000_000 else None


def _which(work) -> str:
  return work['job'] or 'own ' + _same(work['name'])


def parse_line(line: bytes) -> dict | None:
  """One entry with everything in it, or the interval of one job. What this version doesn't know is left out, and a job it doesn't know keeps its name.
  A version without intervals leaves their lines out, too. Its entries for a job that came later find that job again by the name."""
  value = parse_json(line)
  if value is None or value.get('kind') not in ('entry', 'interval'):
    return None
  try:
    job = value.get('job') if value.get('job') in list(NAMES) else _job(valid_name(value.get('name')))
    work = {'job': job, 'name': NAMES[job] if job else valid_name(value.get('name'))}
    if value['kind'] == 'interval':
      return {'key': f'interval {_which(work)}', 'kind': 'interval'} | work | valid_interval(value.get('miles'), value.get('months'))
    if (entry := _entry(value.get('entry'))) is None:
      return None
    return {'key': f'entry {entry}', 'kind': 'entry', 'entry': entry} | work | {
            'day': valid_day(value.get('day')), 'odometer': _amount(value.get('odometer'), MAX_ODOMETER_MILES, 1, ''),
            'time': _number(value.get('time'), 0), 'note': valid_note(value.get('note', '')), 'cost': valid_cost(value.get('cost')),
            'gone': value.get('gone') is True}
  except ValueError:
    return None


class ServiceStore(TripStore):
  """The trip log's kind of file: lines are only added, the newest one of an entry or an interval counts, a power cut costs at most the last."""
  KEY = 'key'
  parse = staticmethod(parse_line)
  follow = staticmethod(lambda before, record: record)


class ServiceLog:
  """A job is in here once a day at most. So a second tap, or one more after a lost connection, finds the first one and changes nothing.
  The caller lets one phone in after the other."""

  def __init__(self, path: Path):
    self.store = ServiceStore(path)

  def still(self) -> 'ServiceLog':
    """As it is now, for somebody who reads it while other phones go on writing."""
    own = object.__new__(ServiceLog)
    own.store = SimpleNamespace(records=dict(self.store.records))
    return own

  def every_entry(self) -> list[dict]:
    """In the order they were added, with those that were removed."""
    return sorted((record for record in self.store.records.values() if record['kind'] == 'entry'), key=lambda record: record['entry'])

  def entries(self) -> list[dict]:
    """What counts."""
    return [record for record in self.every_entry() if not record['gone']]

  def _append(self, record):
    self.store.append(record | {'version': SERVICE_VERSION})

  def _known(self, entry) -> dict:
    record = self.store.records.get(f'entry {entry}') if _entry(entry) is not None else None
    if record is None:
      raise ValueError("This entry isn't in the service log")
    return record

  @staticmethod
  def work(job, name) -> dict:
    """One of the jobs above, or work of the driver's own with its name."""
    if job is not None:
      if type(job) is not str or job not in NAMES or name is not None:
        raise ValueError('Unknown work')
      return {'job': job, 'name': NAMES[job]}
    name = valid_name(name)
    return {'job': job, 'name': NAMES[job]} if (job := _job(name)) else {'job': None, 'name': name}

  def _that_day(self, work, day, but=None) -> dict | None:
    return next((record for record in self._of(work) if record['day'] == day and record['entry'] != but), None)

  def _of(self, work) -> list[dict]:
    return [record for record in self.entries() if _which(record) == _which(work)]

  def _add(self, content) -> int:
    if len(self.entries()) >= MAX_ENTRIES:
      raise ValueError(f'There is room for {MAX_ENTRIES} entries')
    entry = max((record['entry'] for record in self.every_entry()), default=0) + 1  # a number is never used again
    self._append({'key': f'entry {entry}', 'kind': 'entry', 'entry': entry} | content | {'gone': False})
    return entry

  def done(self, work, day, odometer: float | None, time: float) -> int:
    """Done today. Without the miles the time says after which drive it was."""
    if (before := self._that_day(work, day)) is not None:
      return before['entry']
    return self._add(work | {'day': day, 'odometer': odometer, 'time': None if odometer is not None else round(time), 'note': '', 'cost': None})

  def add(self, work, day, odometer, note, cost) -> int:
    content = work | {'day': day, 'odometer': odometer, 'time': None, 'note': note, 'cost': cost}
    if (before := self._that_day(work, day)) is not None:
      if all(before[key] == value for key, value in content.items()):  # sent once more
        return before['entry']
      raise ValueError('This work is already there for that day')
    return self._add(content)

  def edit(self, entry, name, day, odometer, note, cost, before) -> int:
    """before: what the form on the phone started from. Another phone can have changed the entry since."""
    known = self._known(entry)
    if known['gone']:
      raise ValueError('This entry was removed')
    work = {'job': known['job'], 'name': known['name']} if known['job'] else self.work(None, name)
    if known['job'] and name is not None:
      raise ValueError('Unknown work')
    # The time of the tap only says something about the day it was made.
    time = known['time'] if odometer is None and day == known['day'] else None
    changed = known | work | {'day': day, 'odometer': odometer, 'time': time, 'note': note, 'cost': cost}
    if changed == known:  # sent once more
      return entry
    if before != {'name': None if known['job'] else known['name']} | {key: known[key] for key in ('day', 'odometer', 'note', 'cost')}:
      raise ValueError('This entry has changed since you opened it')
    if self._that_day(work, day, but=entry) is not None:
      raise ValueError('This work is already there for that day')
    self._append(changed)
    # Work with a new name takes its interval along, unless there is still some with the old name, or the new one has its own.
    if not self._of(known) and any((interval := self.interval(known)).values()) and not any(self.interval(work).values()):
      self._set(work, interval)
      self._set(known, valid_interval(None, None))
    return entry

  def remove(self, entry) -> int:
    if not (known := self._known(entry))['gone']:
      self._append(known | {'gone': True})
    return entry

  def restore(self, entry) -> int:
    if (known := self._known(entry))['gone']:
      if self._that_day(known, known['day']) is not None:
        raise ValueError('This work is already there for that day')
      if len(self.entries()) >= MAX_ENTRIES:
        raise ValueError(f'There is room for {MAX_ENTRIES} entries')
      self._append(known | {'gone': False})
    return entry

  def interval(self, work) -> dict:
    if (record := self.store.records.get(f'interval {_which(work)}')) is not None:
      return {'miles': record['miles'], 'months': record['months']}
    return valid_interval(*FIRST_INTERVALS.get(work['job'], (None, None)))

  def _set(self, work, interval):
    self._append({'key': f'interval {_which(work)}', 'kind': 'interval', 'job': work['job'], 'name': work['name']} | interval)

  def set_interval(self, work, interval):
    """Without miles and months it is removed, also one that was there from the start."""
    if not work['job'] and not self._of(work):
      raise ValueError("This work isn't in the service log")
    if interval != self.interval(work):  # a second tap writes nothing
      self._set(work, interval)


# ---- What the drives say

def oil_resets(trips: list[dict]) -> list[dict]:
  """Every time the truck's own oil count started over: at how many miles, and between which days. The first one was before the first drive here,
  the odometer minus the oil's miles says where. A reading that later turns out wrong takes its reset back."""
  found: list[dict] = []
  before = None
  for trip in trips:
    facts, end = trip['facts'], _odometer(trip, 'counterEnd')
    if end is None or facts['oilMiles'] is None or facts['oilLife'] is None or facts['oilMiles'] > end + SAME_RESET_MILES:
      continue
    at = end - facts['oilMiles']
    while len(found) > 1 and at < found[-1]['at'] - SAME_RESET_MILES:
      found.pop()
    if not found or at < found[-1]['at'] - SAME_RESET_MILES:
      found = [{'at': at, 'seen': [], 'from': None, 'until': trip['day']}]
    elif at > found[-1]['at'] + SAME_RESET_MILES:
      # All three have to start over together, and not before the last drive that still had the old count.
      old = before['facts']
      hours = old['oilHours'] is None or facts['oilHours'] is None or facts['oilHours'] <= old['oilHours']
      if not (hours and facts['oilMiles'] < old['oilMiles'] and facts['oilLife'] >= old['oilLife'] and
              at >= _odometer(before, 'counterEnd') - SAME_RESET_MILES):
        continue
      found.append({'at': at, 'seen': [], 'from': before['day'], 'until': trip['day']})
    found[-1]['seen'].append(at)
    before = trip
  return [{'at': max(0.0, median(reset['seen'])), 'from': reset['from'], 'until': reset['until']} for reset in found]


def _miles(record, trips) -> tuple[float | None, bool]:
  """The miles of an entry, and whether they are only about right: then they are those after the last drive before the tap, or of that day."""
  if record['odometer'] is not None:
    return record['odometer'], False
  known = [trip for trip in trips if trip['counterEnd'] is not None]
  until = date.fromisoformat(record['day'])
  earlier = [trip for trip in known if (trip['when'] <= record['time'] if record['time'] is not None else trip['day'] <= until)]
  return (round(_odometer(earlier[-1], 'counterEnd'), 1), True) if earlier else (None, False)


def _belongs(reset, item) -> bool:
  if item['odometer'] is not None and not item['about']:
    return abs(item['odometer'] - reset['at']) <= SAME_WORK_MILES
  return reset['from'] is not None and reset['from'] <= date.fromisoformat(item['day']) <= reset['until']


def service(trips: list[dict], log: ServiceLog) -> dict:
  """trips: truck_pages' drives, by the phone's calendar. The page also works without any."""
  shown, own = [], {}
  for record in log.every_entry():
    if record['job'] is None:  # the first entry gives work of the driver's own its place, also if that one was removed
      own.setdefault(_same(record['name']), f"own {record['entry']}")
  names = {}
  for record in log.entries():
    miles, about = _miles(record, trips)
    job = record['job'] or own[_same(record['name'])]
    if record['job'] is None:
      names[job] = record['name']
    shown.append({'id': record['entry'], 'job': job, 'name': None if record['job'] else record['name'], 'day': record['day'], 'from': record['day'],
                  'odometer': miles, 'about': about, 'note': record['note'], 'cost': record['cost'], 'reset': False})
  for reset in oil_resets(trips):
    mine = [item for item in shown if item['id'] is not None and item['job'] == 'oil' and _belongs(reset, item)]
    for item in mine:
      item['reset'] = True
    if not mine:
      shown.append({'id': None, 'job': 'oil', 'name': None, 'day': reset['until'].isoformat(), 'from': reset['from'] and reset['from'].isoformat(),
                    'odometer': round(reset['at'], 1), 'about': False, 'note': '', 'cost': None, 'reset': True})
  newest = next((trip for trip in reversed(trips) if trip['counterEnd'] is not None), None)
  counted = next((trip['facts'] for trip in reversed(trips) if trip['facts']['oilMiles'] is not None and trip['facts']['oilLife'] is not None), None)
  jobs = [(job, {'job': job, 'name': name}, manual) for job, name, manual in JOBS] + [(job, {'job': None, 'name': name}, None) for job, name in names.items()]
  return {
    'odometer': newest and round(_odometer(newest, 'counterEnd'), 1), 'asOf': newest and newest['day'].isoformat(),
    'jobs': [{'id': job, 'name': work['name'], 'manual': manual, 'interval': interval if any((interval := log.interval(work)).values()) else None}
             for job, work, manual in jobs],
    'entries': sorted(shown, key=lambda item: (item['day'], item['odometer'] or 0, item['id'] or 0), reverse=True),
    'oil': counted and {'miles': round(counted['oilMiles']), 'hours': counted['oilHours'], 'life': counted['oilLife']},
  }


def work_done(trips: list[dict], log: ServiceLog) -> list[dict]:
  """Everything in the log with its day, its name and its miles, and the truck's own oil resets that nobody wrote down. For Trends."""
  page = service(trips, log)
  names = {job['id']: job['name'] for job in page['jobs']}
  # A reset before the first drive can have been on any day.
  return [{'day': date.fromisoformat(item['day']), 'name': names[item['job']] if item['id'] is not None else 'Oil life reset', 'miles': item['odometer']}
          for item in reversed(page['entries']) if item['from'] is not None]
