"""The page Engine: how turbo, air, exhaust, injection, filter and transmission did, worked out from what truck_engine kept of each drive.
Only for looking: nothing here ever alerts. Everything is compared with this truck's own earlier drives, never with numbers from elsewhere.

What they are compared with is the first sixty drives that had the value, and then it stays so. A range that moved along with the drives took a
fault that stays for usual after two weeks. While a line is called different nothing is added to that range, so it holds from the 25th drive on
(the filter: the 20th). What was wrong before that belongs to the range and can't be seen.
Only an entry in the Service log with the line's name starts it anew, for a repair or a new part. The pages know the newest 1,500 drives, about two
years: after that the first sixty of those count.

What 93 drives of seven weeks say, each number checked with a second calculation over the full logs:
- Nothing changed in seven weeks. Drives in any other order called some line different in 1.6% of 2,000 tries, two more years of them in .05% of
  the looks. In the real order the compressor was called less for 8 drives after its first 25, and the turbo for one.
- Faults put into the gauge's answers of the newest 45 drives are told after 5 to 17 drives and stay told: boost leaks from 1 psi at 20, a rail 500 psi
  behind at 27,000, a converter that slips 20 rpm, line pressure 2% lower, a DEF pump at 70 instead of 72.5 psi or dead, a charge cooler that lets 5%
  through, an exhaust filter 20% tighter. Not told: 1% of line pressure, 3% of the cooler. A tenth less over 500 drives is told after 110 to 210 of them.
- The filter's pressure climbs from .57 to .80 psi in about 300 miles and falls back with each cleaning. Any week could seem better or worse than
  the one before, only by where in that it lies. So only drives count that the truck itself calls empty, step 0 from start to end.
  After three cleanings in a row it was .58, .57 and .51.
- The exhaust's pressure follows the weather, by .0052 for each degree outside (63 drives, the clearest of all). It is shown as if it always were 45 F.
  Fresh air may follow it too (.05 to .08 points for a degree, the truth may be none), but it got colder from week to week, so that can't be told from
  a slow change. So nothing is taken out there, it just takes more to be called different. A line that differs while it is warmer or colder outside
  than before says so, and the headline too, but only where the weather can make all of it.
"""

from datetime import date
from statistics import median

from openpilot.starpilot.galaxy.filter_live import filter_cleanings
from openpilot.starpilot.galaxy.trailers import _same


# How many half seconds a drive needs, the least change worth a word, and what can be true at all.
SYSTEMS = {'turbo': (15, .5, 50, 200), 'compressor': (15, 1.5, 10, 120), 'vanes': (15, 1.0, 0, 100), 'air': (15, 3.0, 20, 200), 'cooler': (15, 1.5, 0, 120),
           'exhaust': (20, .08, 0, 10), 'filter': (20, .05, 0, 10), 'fluid': (60, 2.0, 0, 200), 'rail': (10, 100, -10_000, 20_000), 'line': (15, 2.0, 20, 400),
           'converter': (30, 5, 0, 3000)}
DIGITS = {'turbo': 1, 'exhaust': 2, 'filter': 2, 'rail': 0, 'line': 0, 'vanes': 0, 'air': 0, 'cooler': 0, 'compressor': 0, 'fluid': 1, 'converter': 0}
NAMES = {'turbo': 'Turbo speed', 'compressor': 'Compressor', 'vanes': 'Turbo vanes', 'air': 'Fresh air', 'cooler': 'Charge cooler',
         'exhaust': 'Exhaust pressure',
         'filter': 'Exhaust filter', 'fluid': 'DEF pump', 'rail': 'Injection', 'line': 'Transmission', 'converter': 'Converter'}
LAST, MIN_BEFORE, FIRST = 10, 15, 60
FEW = {'filter': 10}  # only one drive in four has it empty. By chance it is then called different in 1.7% of the looks, with fifteen in 1.4%.
# Of the drives with the gauge and so many miles nearly all have every value: without one there were at most 4 in a row. An empty filter: 23.
LONGER_MILES, SILENT, NEVER_EMPTY = 8, 8, 40
OTHER_WEATHER_F = 5  # so much outside of what the first drives had
# What a degree more outside can do to a value at the very most, down and up: what 93 drives at 28 to 65 F say, three times their error wide.
WEATHER = {'turbo': (-.016, .027), 'compressor': (-.076, .118), 'vanes': (-.023, .070), 'air': (-.010, .179), 'cooler': (-.061, .122),
           'exhaust': (-.0036, .0028), 'filter': (-.0028, .0048), 'fluid': (-.0024, .0024), 'rail': (-6.0, 4.6), 'line': (-.024, .044),
           'converter': (-.068, .092)}
USUAL = .05, .95
EXHAUST_PER_F, SAME_OUTSIDE_F = .0052, 45
MOMENT = {'rpm': (0, 6000), 'mph': (0, 130), 'boost': (-5, 80), 'turbo': (0, 200), 'vanes': (0, 100), 'exhaust': (-5, 200), 'asked': (0, 50_000),
          'rail': (0, 50_000),
          'exhaustF': (-60, 2000), 'timing': (-40, 60), 'airFuel': (0, 1000)}
PEAKS = ('boost', 'turbo', 'exhaust', 'rail', 'exhaustF')
CRUISE_LOOKS = 60
LISTED, CYCLES, PULLS = 200, 5, 5


def _within(value, low, high):
  return value if type(value) in (int, float) and low <= value <= high else None


def _moment(value, more=()) -> dict | None:
  return {key: _within(value.get(key), *limits) for key, limits in (*MOMENT.items(), *more)} if isinstance(value, dict) else None


def parse_engine(value) -> dict | None:
  """truck_engine's result as it stands in the trip log. None: read before there was such a thing. Whatever can't be is unknown."""
  if not isinstance(value, dict) or (seconds := _within(value.get('seconds'), 0, 1e6)) is None:
    return None
  systems, peaks, locked, pull = value.get('systems'), value.get('peaks'), value.get('locked'), value.get('pull')
  known = {}
  for name, (looks, _, low, high) in SYSTEMS.items():
    item = systems.get(name) if isinstance(systems, dict) else None
    if isinstance(item, list) and len(item) == 2 and type(item[1]) is int and item[1] >= looks and (number := _within(item[0], low, high)) is not None:
      known[name] = number
  shown = _moment(pull, [('horsepower', (0, 600))])
  cruise = value.get('cruise')
  enough = isinstance(cruise, dict) and (_within(cruise.get('looks'), 0, 1e7) or 0) >= CRUISE_LOOKS
  return {'seconds': seconds, 'systems': known, 'pull': shown and shown | {'cleaning': pull.get('cleaning') is True},
          'cruise': _moment(cruise) if enough else None,
          'peaks': {key: _within(peaks.get(key), *MOMENT[key]) for key in PEAKS} if isinstance(peaks, dict) else dict.fromkeys(PEAKS),
          'locked': locked if isinstance(locked, list) and len(locked) == 2 and all(type(item) is int and item >= 0 for item in locked) else [0, 0]}


def percentile(values: list[float], share: float) -> float:
  ordered = sorted(values)
  place = (len(ordered) - 1) * share
  low = int(place)
  return ordered[low] + (ordered[min(low + 1, len(ordered) - 1)] - ordered[low]) * (place - low)


def empty(trip: dict) -> bool:
  """The truck says that its filter is empty, all the way, and it didn't clean it."""
  facts = trip['facts']
  return facts['filterStart'] == 0 and facts['filterEnd'] == 0 and not facts['cleaningSeconds']


def value_of(trip: dict, name: str) -> float | None:
  value = trip['facts']['engine']['systems'].get(name)
  if value is None or name != 'exhaust':
    return value
  outside = (trip['facts']['whole'] or {}).get('outsideF')
  return None if outside is None else value - EXHAUST_PER_F * (outside - SAME_OUTSIDE_F)


def judge(values: list[float], least: float, before: int = MIN_BEFORE) -> dict:
  """Whether the middle of the last ten drives lies outside of what was usual in the first ones, drive after drive. verdict None: too early to say.
  usual: which values it is compared with. since: the first value that was different."""
  usual, span = [], []
  verdict = low = high = middle = since = different = None
  for end in range(LAST, len(values) + 1):
    if end > LAST and len(usual) < FIRST and verdict in (None, 'same'):
      usual.append(end - LAST - 1)
      if len(usual) >= before:
        span = [values[index] for index in usual]
        low, high, middle = percentile(span, USUAL[0]), percentile(span, USUAL[1]), median(span)
    if not span:
      continue
    now = median(values[end - LAST:end])
    different = now - middle
    found = 'same' if low <= now <= high or abs(different) < least else 'more' if different > 0 else 'less'
    if found not in ('same', verdict):
      since = next(index for index in range(end - LAST, end) if (values[index] > high if found == 'more' else values[index] < low))
    verdict = found
  return {'verdict': verdict, 'change': different, 'usual': usual if span else [], 'low': low, 'high': high,
          'since': since if verdict in ('more', 'less') else None}


def _weather(name: str, different: float, usual: list[dict], last: list[dict]) -> dict | None:
  """How warm it was outside in the drives a line is compared with, whether the last ten had other weather, and whether that can make all of the difference."""
  before, now = ([(trip['facts']['whole'] or {}).get('outsideF') for trip in trips] for trips in (usual, last))
  before, now = ([value for value in values if value is not None] for values in (before, now))
  if not before or not now:
    return None
  low, high, middle = min(before), max(before), median(now)
  degrees = middle - median(before)
  least, most = sorted(slope * degrees for slope in WEATHER[name])
  enough = least <= different <= most
  other = enough or not low - OTHER_WEATHER_F <= middle <= high + OTHER_WEATHER_F
  return {'low': round(low), 'high': round(high), 'now': round(middle), 'other': ('warmer' if degrees > 0 else 'colder') if other else None, 'enough': enough}


def _silent(trips: list[dict], last: dict, most: int) -> int | None:
  """How many longer drives in a row have no value, if that is more than it ever happens by itself."""
  after = next(index for index, trip in enumerate(trips) if trip is last) + 1
  count = sum((trip['miles'] or 0) >= LONGER_MILES for trip in trips[after:])
  return count if count >= most else None


def system(name: str, trips: list[dict], anew: date | None = None) -> dict:
  """One line of the page. trips: those with the gauge, the oldest first. anew: a day after which it is compared only with what came later."""
  known = [(trip, value) for trip in trips if (value := value_of(trip, name)) is not None]
  # the only ones that are compared
  alike = [(trip, value) for trip, value in known if (name != 'filter' or empty(trip)) and (anew is None or trip['day'] > anew)]
  digits = DIGITS[name]
  newest = known[-1] if known else None
  before = FEW.get(name, MIN_BEFORE)
  found = judge([value for _, value in alike], SYSTEMS[name][1], before)
  usual, different, since = [alike[index][0] for index in found['usual']], found['change'], found['since']
  silent = known and _silent(trips, newest[0], SILENT)
  never_empty = None if silent or not alike else _silent(trips, alike[-1][0], NEVER_EMPTY)
  same = {trip['id'] for trip, _ in alike}
  return {'id': name, 'value': newest and round(newest[1], digits or None), 'day': newest and newest[0]['day'].isoformat(), 'drive': newest and newest[0]['id'],
          'usual': [round(found[key], digits or None) for key in ('low', 'high')] if usual else None, 'drives': len(alike), 'takes': LAST + before,
          'verdict': found['verdict'],
          'change': None if different is None else round(different, digits + 1), 'since': None if since is None else alike[since][0]['day'].isoformat(),
          'first': {'drives': len(usual), 'from': usual[0]['day'].isoformat(), 'until': usual[-1]['day'].isoformat()} if usual else None,
          'weather': _weather(name, different, usual, [trip for trip, _ in alike[-LAST:]]) if usual else None, 'anew': anew and anew.isoformat(),
          'silent': silent or None,
          'neverEmpty': never_empty and {'drives': never_empty, 'since': alike[-1][0]['day'].isoformat()},
          'points': [[trip['day'].isoformat(), round(value, digits + 1), trip['id'] in same] for trip, value in known[-LISTED:]]}


def begun_anew(entries: list[dict]) -> dict[str, date]:
  """The newest entry in the Service log with the name of a line. The truck's usual jobs have other names, so an oil change starts nothing."""
  found: dict[str, date] = {}
  for entry in entries:
    for name, text in NAMES.items():
      if _same(entry['name']) == _same(text):
        found[name] = max(found.get(name, date.min), date.fromisoformat(entry['day']))
  return found


def cycles(trips: list[dict]) -> list[dict]:
  """What the filter's pressure fell back to after each cleaning: the middle of the drives until it left step 0, the oldest first."""
  ends = {item['last']: item for item in filter_cleanings(trips)}
  found, own, day = [], [], None
  def keep():
    if len(own) >= 3:
      found.append({'day': day and day.isoformat(), 'psi': round(median(own), 2), 'drives': len(own)})
  for trip in trips:
    if (trip['facts']['cleaningSeconds'] or 0) > 0 and trip['day'] in ends:
      keep()
      own, day = [], trip['day']
    elif (facts := trip['facts'])['engine'] is not None and empty(trip) and (value := facts['engine']['systems'].get('filter')) is not None:
      own.append(value)
  keep()
  return found[-CYCLES:]


def overview(trips: list[dict], entries: list[dict] = ()) -> dict:
  """Everything on the page. trips: all drives, the oldest first. entries: of the Service log."""
  anew = begun_anew(entries)
  heard = [trip for trip in trips if trip['facts']['engine'] is not None and trip['facts']['engine']['seconds']]
  read = [trip for trip in trips if trip['facts']['engine'] is not None]
  one = lambda trip: {'id': trip['id'], 'day': trip['day'].isoformat(), 'time': trip['time']}  # noqa: E731
  last = heard[-1] if heard else None
  engine = last and last['facts']['engine']
  pulls = sorted((trip for trip in heard if (pull := trip['facts']['engine']['pull']) is not None and pull['horsepower'] is not None),
                 key=lambda trip: -trip['facts']['engine']['pull']['horsepower'])
  peak = lambda trip, key: trip['facts']['engine']['peaks'][key]  # noqa: E731
  best = {key: max((trip for trip in heard if peak(trip, key) is not None), key=lambda trip, key=key: peak(trip, key), default=None) for key in PEAKS}
  locked = [sum(trip['facts']['engine']['locked'][index] for trip in heard[-LAST:]) for index in (0, 1)]
  return {
    'plugged': bool(read) and read[-1] is last, 'drives': len(heard), 'since': heard[0]['day'].isoformat() if heard else None,
    'seconds': round(sum(trip['facts']['engine']['seconds'] for trip in heard)),
    'last': last and one(last) | {'pull': engine['pull'], 'cruise': engine['cruise'], 'peaks': engine['peaks'], 'step': last['facts']['filterEnd']},
    'systems': [system(name, heard, anew.get(name)) for name in SYSTEMS] if heard else [], 'cycles': cycles(trips),
    'cleanings': [item['last'].isoformat() for item in filter_cleanings(trips) if not item['open']],
    'locked': round(locked[0] * 100 / locked[1], 1) if locked[1] else None,
    'pulls': [one(trip) | {key: trip['facts']['engine']['pull'][key] for key in ('horsepower', 'boost', 'turbo', 'rpm', 'airFuel')} for trip in pulls[:PULLS]],
    'best': [{'id': key, 'value': peak(trip, key), 'day': trip['day'].isoformat()} for key, trip in best.items() if trip is not None],
    'limits': {'last': LAST, 'first': FIRST, 'outside': SAME_OUTSIDE_F, 'miles': LONGER_MILES},
  }
