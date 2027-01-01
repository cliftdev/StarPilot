"""The page Usual routes: the ways driven again and again, and how long they took and what they burned. Only for looking, and only on the comma.

Two drives are the same way when their forms fit, see way_form: nothing here knows a place. On 93 recorded drives that gave four ways driven three times or
more, 30 trips, and by the GPS tracks each of them is one: the same roads, and ends within 0.06 miles of each other. The limits of it:
- Two straight roads of the same length and direction in two places look alike. Among 194 pairs of drives of the same miles with other ends none did.
- Streets closer together than some 0.2 miles are one way.
- A drive that GPS never saw, whose first minutes are gone or that has a hole in the middle isn't in it, nor one that an older version of this program
  read. The page says how many.

A trip is one time with the key on, as in the trip log. With stops of ten minutes at most in between several of them count as one, but only when together
they are a way that is a usual route without them. Gluing everything together took three of six trips away from one route there, because most short stops are
the end of a usual route themselves, and never doing it missed one trip. A stop put anywhere into 580 copies of those trips: 92% are still found, and none
goes to another route.

Time is that out of Park, so warming up and a wait in Park don't count. MPG is that of the whole drive, as on every other page.
"""

from bisect import bisect_left, insort
from collections import Counter
from pathlib import Path
from statistics import median

from openpilot.starpilot.galaxy.long_trips import stand
from openpilot.starpilot.galaxy.trailers import DRIVE, valid_name
from openpilot.starpilot.galaxy.trip_log import TripStore, parse_json
from openpilot.starpilot.galaxy.way_form import SAME_MILES, apart, goes_back, joined, toward


LEAST_MILES = 2.0  # shorter ways are too much alike
MIN_TRIPS = 3  # for a route, and for every number on the page
STOP_S, MOST_PARTS = 600, 3
SAME_ODOMETER, UNMOVED = 3, 1  # tenths of a mile between two drives: nowhere else in between, and not at all
MOSTLY = .75
# When somebody sets off, by the clock: (first hour, name)
PARTS = ((4, 'mornings'), (12, 'afternoons'), (17, 'evenings'))
CLEANING_S = 300  # so much of cleaning the exhaust filter explains a drive's mpg
LISTED = 60
NAME_VERSION = 1


# ---- The owner's own names

def parse_name(line: bytes) -> dict | None:
  value = parse_json(line)
  if value is None or value.get('kind') != 'name' or type(value.get('drive')) is not str or not DRIVE.fullmatch(value['drive']) or \
     type(value.get('number')) is not int or value['number'] < 1:
    return None
  try:
    name = None if value.get('name') is None else valid_name(value['name'])
  except ValueError:
    return None
  return {'drive': value['drive'], 'kind': 'name', 'number': value['number'], 'name': name}


class NameStore(TripStore):
  """The trip log's kind of file, in one of its own: lines are only added, the newest one counts."""
  KEY = 'drive'
  parse = staticmethod(parse_name)
  follow = staticmethod(lambda before, record: record)


class RouteNames:
  """A name belongs to a drive and so to every route it is part of: the routes are found anew each time and have no number of their own."""

  def __init__(self, path: Path):
    self.store = NameStore(path)

  def newest_first(self) -> list[dict]:
    return sorted(self.store.records.values(), key=lambda record: -record['number'])

  def give(self, drive: str, name: str | None):
    number = max((record['number'] for record in self.store.records.values()), default=0) + 1
    self.store.append({'drive': drive, 'kind': 'name', 'number': number, 'name': name, 'version': NAME_VERSION})


# ---- Which drives belong together

class _Examples:
  """Ways to compare others with. Only those of about the same miles can fit, so they are kept in the order of their miles: after years there are hundreds."""

  def __init__(self, ways: list[dict]):
    self.ways: list[dict] = []
    self.miles: list[tuple[float, int]] = []
    for way in ways:
      self.add(way)

  def add(self, way: dict):
    insort(self.miles, (way['miles'], len(self.ways)))
    self.ways.append(way)

  def nearest(self, way: dict) -> int | None:
    found = []
    for miles, index in self.miles[bisect_left(self.miles, (way['miles'] - SAME_MILES - .01, 0)):]:  # a bit wider: way_form.apart decides
      if miles > way['miles'] + SAME_MILES + .01:
        break
      if (far := apart(self.ways[index], way)) is not None:
        found.append((far, index))
    return min(found)[1] if found else None


def _sorted(ways: list[dict], ready: list[dict]) -> list[list[int]]:
  """Each way to the nearest example. One that fits none becomes an example itself."""
  examples, groups = _Examples(ready), [[] for _ in ready]
  for index, way in enumerate(ways):
    if (place := examples.nearest(way)) is None:
      examples.add(way)
      groups.append([index])
    else:
      groups[place].append(index)
  return [group for group in groups if group]


def _example(ways: list[dict]) -> dict:
  """The one of middle length: an odd trip, parked elsewhere or recorded late, shouldn't decide what belongs to a route."""
  return sorted(ways, key=lambda way: way['miles'])[len(ways) // 2]


def grouped(ways: list[dict]) -> list[list[int]]:
  """The same ways together, by their place in the list. The one driven most comes first."""
  examples = _Examples([])
  for group in sorted(_sorted(ways, []), key=len, reverse=True):
    if examples.nearest(example := _example([ways[index] for index in group])) is None:
      examples.add(example)
  return sorted(_sorted(ways, examples.ways), key=lambda group: (-len(group), group))


def _follows(before: dict, after: dict, tenths: int = SAME_ODOMETER) -> bool:
  return None not in (before['counterEnd'], after['counterStart']) and abs(after['counterStart'] - before['counterEnd']) <= tenths


def _with_stops(trips: list[dict], ways: dict[str, dict]):
  """Drives with only a short stop in between: their places in the list, and the form they have together."""
  for first in range(len(trips)):
    for last in range(first + 1, min(len(trips), first + MOST_PARTS)):
      if not _follows(trips[last - 1], trips[last]) or stand(trips[last - 1], trips[last]) > STOP_S:
        break
      if any(trips[index]['id'] not in ways for index in (first, last)):
        break
      together = joined([ways[trips[index]['id']] for index in range(first, last + 1)])
      if together['miles'] >= LEAST_MILES:
        yield range(first, last + 1), together


# ---- What they say

def _mostly(trips: list[dict]) -> tuple[str | None, str | None, bool]:
  """When it is driven: 'weekdays' or 'weekends', the part of the day, and whether always. None for what isn't so at least three times out of four."""
  timed = [trip for trip in trips if trip['time'] is not None]  # else the day is only a guess
  kind = lambda trip: 'weekends' if trip['day'].weekday() >= 5 else 'weekdays'  # noqa: E731
  for own in (lambda trip: (kind(trip), trip['part']), lambda trip: (kind(trip), None), lambda trip: (None, trip['part'])):
    (days, part), count = Counter(own(trip) for trip in timed).most_common(1)[0] if timed else ((None, None), 0)
    if count >= MOSTLY * len(trips):
      return days, part, count == len(trips)
  return None, None, False


def part_of_day(time: str | None) -> str | None:
  hour = None if time is None else int(time[:2])
  return None if hour is None else next((name for first, name in reversed(PARTS) if hour >= first), PARTS[-1][1])


def _numbers(trips: list[dict]) -> dict:
  """Of the trips with the same side of tow/haul. Each number only out of three trips or more that know it."""
  def of(key, own, digits):
    known = [trip for trip in own if trip[key] is not None]
    return (round(median(trip[key] for trip in known), digits), known) if len(known) >= MIN_TRIPS else (None, [])
  result: dict = {'count': len(trips)}
  for key, digits, pick in (('seconds', 0, min), ('mpg', 1, max)):
    usual, known = of(key, trips, digits)
    best, worst = pick, max if pick is min else min
    newest = known[::-1]
    result |= {key: usual, f'{key}Trips': len(known), f'{key}Best': best(newest, key=lambda trip: trip[key])['id'] if known else None,
               f'{key}Worst': worst(newest, key=lambda trip: trip[key])['id'] if known else None}
  parts = []
  for _, name in PARTS:
    own = [trip for trip in trips if trip['part'] == name]
    if len(own) >= MIN_TRIPS:
      parts.append({'part': name, 'count': len(own), 'seconds': of('seconds', own, 0)[0], 'mpg': of('mpg', own, 1)[0]})
  return result | {'parts': parts if len(parts) > 1 else []}


def _trip(parts: list[dict], seconds: float, mpg) -> dict:
  first, gallons = parts[0], [trip['gallons'] for trip in parts]
  return {'id': first['id'], 'day': first['day'], 'time': first['time'], 'part': part_of_day(first['time']), 'seconds': round(seconds),
          'miles': round(sum(trip['miles'] for trip in parts), 1),
          'mpg': None if None in gallons else mpg(sum(trip['miles'] for trip in parts), sum(gallons)), 'tow': any(trip['towMiles'] for trip in parts),
          'cleaning': sum(trip['facts']['cleaningSeconds'] or 0 for trip in parts) >= CLEANING_S,
          'stops': len(parts) - 1}


def _whole(trips: list[dict], ways: dict[str, dict]) -> dict[str, dict]:
  """Without the drives whose first logs are gone, unless the odometer says that the truck only stood until then."""
  return {trip['id']: way for index, trip in enumerate(trips) if (way := ways.get(trip['id'])) is not None and
          (not way['late'] or index > 0 and _follows(trips[index - 1], trip, UNMOVED))}


def find(trips: list[dict], ways: dict[str, dict], mpg) -> dict:
  """All ways that were driven, the one driven most first: {'example', 'drives' (places in the list), 'trips'}, and how many drives have no form."""
  ways, long = _whole(trips, ways), [trip for trip in trips if trip['miles'] >= LEAST_MILES]
  known = [index for index, trip in enumerate(trips) if trip['id'] in ways and trip['miles'] >= LEAST_MILES]
  forms = [ways[trips[index]['id']] for index in known]
  routes = []
  for group in grouped(forms):
    routes.append({'example': _example([forms[place] for place in group]), 'drives': {known[place]: (known[place],) for place in group}})
  usual, together, end = [route for route in routes if len(route['drives']) >= MIN_TRIPS], {}, -1
  examples = _Examples([route['example'] for route in usual])
  for parts, form in _with_stops(trips, ways):
    if (place := examples.nearest(form)) is not None:
      together[parts[0]] = tuple(parts), usual[place]  # of two that begin alike the longer one
  for first, (parts, route) in sorted(together.items()):
    if first > end:
      for index in parts:
        for other in routes:
          other['drives'].pop(index, None)
      route['drives'][first], end = parts, parts[-1]
  for route in routes:
    route['trips'] = [_trip([trips[index] for index in parts], sum(ways[trips[index]['id']]['seconds'] for index in parts), mpg)
                      for _, parts in sorted(route['drives'].items())]
  return {'routes': [route for route in routes if route['trips']], 'drives': len(long), 'without': len(long) - len(known)}


def _sets_off(route: dict) -> str:
  times = sorted(trip['time'] for trip in route['trips'] if trip['time'] is not None)
  return times[len(times) // 2] if times else '12:00'


def _pairs(routes: list[dict], trips: list[dict]) -> list[list[dict]]:
  """There and back together: the second ends where the first began, and the truck went from one right into the other at least once.
  "There" is the one that sets off earlier in the day."""
  follow = {index for index in range(1, len(trips)) if _follows(trips[index - 1], trips[index])}
  starts, ends = ([{parts[place] for parts in route['drives'].values()} for route in routes] for place in (0, -1))
  right_after = lambda one, other: any(index in follow and index - 1 in ends[one] for index in starts[other])  # noqa: E731
  left, result = list(range(len(routes))), []
  while left:
    one = left.pop(0)
    back = next((other for other in left if goes_back(routes[one]['example'], routes[other]['example']) and
                 (right_after(one, other) or right_after(other, one))), None)
    if back is not None:
      left.remove(back)
    result.append(sorted((routes[place] for place in (one, back) if place is not None), key=_sets_off))
  return sorted(result, key=lambda pair: -sum(len(route['trips']) for route in pair))


def overview(trips: list[dict], ways: dict[str, dict], names: list[dict], mpg) -> dict:
  """Everything on the page. names: the newest first."""
  found = find(trips, ways, mpg)
  sides = lambda route: [[trip for trip in route['trips'] if trip['tow'] is tow] for tow in (False, True)]  # noqa: E731
  usual = [route for route in found['routes'] if any(len(side) >= MIN_TRIPS for side in sides(route))]
  named, examples = {}, _Examples([route['example'] for route in usual])
  for record in names:  # a name goes by its drive's way, also when that drive is no longer among those of the page
    place = next((place for place, route in enumerate(usual) if any(trips[index]['id'] == record['drive'] for index in route['drives'])), None)
    if place is None and record['drive'] in ways:
      place = examples.nearest(ways[record['drive']])
    if place is not None:
      named.setdefault(id(usual[place]), record['name'])
  cards = []
  for pair in _pairs(usual, trips):
    card = []
    for route in pair:
      plain, tow = sides(route)
      days, part, always = _mostly(route['trips'])
      card.append({'id': route['trips'][0]['id'], 'name': named.get(id(route)), 'miles': round(median(trip['miles'] for trip in route['trips']), 1),
                   'toward': toward(route['example']), 'days': days, 'part': part, 'always': always, 'count': len(route['trips']), 'plain': _numbers(plain),
                   'tow': _numbers(tow) if tow else None,
                   'trips': [trip | {'day': trip['day'].isoformat()} for trip in reversed(route['trips'][-LISTED:])]})
    cards.append(card)
  others = [len(route['trips']) for route in found['routes'] if route not in usual]
  on = {index for route in usual for parts in route['drives'].values() for index in parts}  # a trip with a stop is two drives
  return {'needed': MIN_TRIPS, 'least': LEAST_MILES, 'drives': found['drives'], 'without': found['without'], 'cards': cards,
          'on': sum(trips[index]['miles'] >= LEAST_MILES for index in on),
          'twice': sum(count > 1 for count in others), 'once': sum(count == 1 for count in others)}
