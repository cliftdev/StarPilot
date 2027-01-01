"""The page Engine: how turbo, air, exhaust, injection, filter and transmission did, worked out from what truck_engine kept of each drive.
Only for looking: nothing here ever alerts. Everything is compared with this truck's own earlier drives, never with numbers from elsewhere.

What 93 drives of seven weeks say, each number checked with a second calculation over the full logs:
- Nothing changed in seven weeks. Replayed drive after drive, the rule below called something different in 2 of 416 tries.
- What it would notice in the last ten drives: the turbo 0.6% faster, line pressure 0.7% lower, vanes 2% and the charge cooler 3% worse, the compressor
  4% worse, 6% more fresh air, 7% more exhaust pressure, the clean filter 13% tighter, the rail 80 psi further under what is asked.
- The filter's pressure climbs from .57 to .80 psi in about 300 miles and falls back with each cleaning. Any week could seem better or worse than
  the one before, only by where in that it lies. So only drives count that the truck itself calls empty, step 0 from start to end.
  After three cleanings in a row it was .58, .57 and .51.
- The exhaust's pressure follows the weather, by .0052 for each degree outside (63 drives, the clearest of all). It is shown as if it always were 45 F.
"""

from statistics import median

from openpilot.starpilot.galaxy.filter_live import filter_cleanings


# How many half seconds a drive needs, the least change worth a word, and what can be true at all.
SYSTEMS = {'turbo': (15, .5, 50, 200), 'compressor': (15, 1.5, 10, 120), 'vanes': (15, 1.0, 0, 100), 'air': (15, 2.0, 20, 200), 'cooler': (15, 1.5, 0, 120),
           'exhaust': (20, .08, 0, 10), 'filter': (20, .05, 0, 10), 'fluid': (60, 2.0, 0, 200), 'rail': (60, 50, -10_000, 20_000), 'line': (15, 2.0, 20, 400)}
DIGITS = {'turbo': 1, 'exhaust': 2, 'filter': 2, 'rail': 0, 'line': 0, 'vanes': 0, 'air': 0, 'cooler': 0, 'compressor': 0, 'fluid': 1}
LAST, MIN_BEFORE = 10, 10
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


def change(values: list[float], least: float) -> tuple[str | None, float | None]:
  """Whether the middle of the last ten drives lies outside of what was usual before them, and how far from the middle of those. None: too early to say."""
  before = values[:-LAST]
  if len(before) < MIN_BEFORE:
    return None, None
  now, different = median(values[-LAST:]), median(values[-LAST:]) - median(before)
  low, high = (percentile(before, share) for share in USUAL)
  return ('same' if low <= now <= high or abs(different) < least else 'more' if different > 0 else 'less'), different


def system(name: str, trips: list[dict]) -> dict:
  """One line of the page. trips: those with the gauge, the oldest first."""
  known = [(trip, value) for trip in trips if (value := value_of(trip, name)) is not None]
  alike = [(trip, value) for trip, value in known if name != 'filter' or empty(trip)]  # the only ones that are compared
  digits = DIGITS[name]
  newest = known[-1] if known else None
  before = [value for trip, value in alike if newest is None or trip is not newest[0]]
  verdict, different = change([value for _, value in alike], SYSTEMS[name][1])
  usual = [round(percentile(before, share), digits or None) for share in USUAL] if len(before) >= MIN_BEFORE else None
  same = {trip['id'] for trip, _ in alike}
  return {'id': name, 'value': newest and round(newest[1], digits or None), 'day': newest and newest[0]['day'].isoformat(), 'drive': newest and newest[0]['id'],
          'usual': usual, 'drives': len(alike), 'verdict': verdict, 'change': None if different is None else round(different, digits + 1),
          'points': [[trip['day'].isoformat(), round(value, digits + 1), trip['id'] in same] for trip, value in known[-LISTED:]]}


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


def overview(trips: list[dict]) -> dict:
  """Everything on the page. trips: all drives, the oldest first."""
  heard = [trip for trip in trips if trip['facts']['engine'] is not None and trip['facts']['engine']['seconds']]
  read = [trip for trip in trips if trip['facts']['engine'] is not None]
  one = lambda trip: {'id': trip['id'], 'day': trip['day'].isoformat(), 'time': trip['time']}  # noqa: E731
  last = heard[-1] if heard else None
  engine = last and last['facts']['engine']
  pulls = sorted((trip for trip in heard if (pull := trip['facts']['engine']['pull']) is not None and pull['horsepower'] is not None),
                 key=lambda trip: -trip['facts']['engine']['pull']['horsepower'])
  peak = lambda trip, key: trip['facts']['engine']['peaks'][key]  # noqa: E731
  best = {key: max((trip for trip in heard if peak(trip, key) is not None), key=lambda trip, key=key: peak(trip, key), default=None) for key in PEAKS}
  locked = [sum(trip['facts']['engine']['locked'][index] for trip in heard) for index in (0, 1)]
  return {
    'plugged': bool(read) and read[-1] is last, 'drives': len(heard), 'since': heard[0]['day'].isoformat() if heard else None,
    'seconds': round(sum(trip['facts']['engine']['seconds'] for trip in heard)),
    'last': last and one(last) | {'pull': engine['pull'], 'cruise': engine['cruise'], 'peaks': engine['peaks'], 'step': last['facts']['filterEnd']},
    'systems': [system(name, heard) for name in SYSTEMS] if heard else [], 'cycles': cycles(trips),
    'cleanings': [item['last'].isoformat() for item in filter_cleanings(trips) if not item['open']],
    'locked': round(locked[0] * 100 / locked[1], 1) if locked[1] else None,
    'pulls': [one(trip) | {key: trip['facts']['engine']['pull'][key] for key in ('horsepower', 'boost', 'turbo', 'rpm', 'airFuel')} for trip in pulls[:PULLS]],
    'best': [{'id': key, 'value': peak(trip, key), 'day': trip['day'].isoformat()} for key, trip in best.items() if trip is not None],
    'limits': {'last': LAST, 'before': MIN_BEFORE, 'outside': SAME_OUTSIDE_F},
  }
