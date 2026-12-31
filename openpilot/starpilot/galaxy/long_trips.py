"""The page Long trips: several drives as one, found without a tap. Only for looking.

What a long trip is, tried on 93 recorded drives of seven weeks. None of them is one: the longest day had 66 miles, the longest drive 26, and the most
without a stop of more than two hours was 46. So the limits stay clear of ordinary days, and only made-up trips have shown that they find one:
- a stretch is drives with stops of at most two hours in between: fuel, a meal
- a stretch of 50 miles or more is a long one. A commute isn't, so it isn't part of a trip that begins after work
- a day of 100 miles or more counts too, however long its stops were. It is the whole day then, unless its long stretches make 100 miles by themselves
- long stretches and such days with less than four days from one to the next are one trip, with everything in between: the night in a hotel, the days
  there, the way back
- it is a long trip when these make 100 miles together
- it lasts 16 days at most: two weeks off with the weekends before and after. Somebody who drives 50 miles every few days for longer isn't on a trip. In
  such a row the 16 days with the most miles are the trip, then the same with what is left. So 50 miles for an errand shortly before or after two weeks
  away never cut the journey: in 2,500 made-up ones a cut at the longest stop did that to 4 of 100
The comma knows no places, so it can't tell a hotel from home: two long trips within four days look like one. A stay of four days or more makes two.
"""

from datetime import datetime
from itertools import pairwise
from zoneinfo import ZoneInfo

from openpilot.starpilot.galaxy.drive_report import parse_report
from openpilot.starpilot.galaxy.trip_log import MIN_DRIVE_MILES, parse_json
from openpilot.starpilot.galaxy.truck_course import FEET, gentle


STRETCH_STOP_S = 2 * 3600
STRETCH_MILES, TRIP_MILES = 50, 100
APART_S, LONGEST_S = 4 * 86400, 16 * 86400
MAX_MISSING_MPH = 80  # miles without a recording count for a day if they can be driven in the time between, or one of the clocks was wrong
DAYS, MIN_DAY_MILES, MAX_TRIPS = 5, 20, 50
SAME_STAND_S = 180.0  # the comma can begin a new recording while the truck runs. The minutes it stood before are the same then
EDGE_MILES = .15  # a wait in Park before the first or after the last mile belongs to the stop next to it
FILL_NEAR_MILES = .4
FILL_GALLONS = 5.0
LINE_POINTS = 240
MIN_CLIMB_MILES = 1.0  # less is a bridge
MIN_GRADE = .5  # percent: less is flat
LEVEL, MISSING_MILES = .005, .3
HEAT = (('coolant', 'coolantF', 'coolantMaxF'), ('oil', 'oilF', 'oilMaxF'), ('transmission', 'transmissionF', 'transmissionMaxF'))


# ---- Which drives

def ended(trip) -> float:
  return trip['when'] + (trip['seconds'] or 0)


def stand(before: dict, after: dict) -> float:
  """Seconds from the end of one drive to the start of the next: by the comma's clock, or by the truck's when that isn't known."""
  apart = after['when'] - ended(before)
  if before['time'] is not None and after['time'] is not None and apart >= 0:
    return apart
  return (after['facts']['parkedMinutes'] or 0) * 60


def miles_between(first: dict, last: dict, drives: list[dict]) -> float:
  """By the odometer, so miles without a recording count too."""
  if first['counterStart'] is not None and last['counterEnd'] is not None and last['counterEnd'] >= first['counterStart']:
    return (last['counterEnd'] - first['counterStart']) / 10
  return sum(trip['miles'] for trip in drives)


def _day_miles(drives: list[dict]) -> float:
  """Of the drives of one day. A drive with a wrong clock can be among them, and the odometer would count weeks."""
  for before, after in pairwise(drives):
    if None not in (before['counterEnd'], after['counterStart']):
      missing = (after['counterStart'] - before['counterEnd']) / 10
      if not 0 <= missing <= max(.3, (after['when'] - ended(before)) / 3600 * MAX_MISSING_MPH):
        return sum(trip['miles'] for trip in drives)
  return miles_between(drives[0], drives[-1], drives)


def _parts(trips: list[dict], stop_s: float, stretch: float, together: float) -> list[tuple[int, int]]:
  """What makes a trip: the long stretches, and the long days that have too few of them. First and last drive, never one within another."""
  borders = [0, *(index + 1 for index, (before, after) in enumerate(pairwise(trips)) if stand(before, after) > stop_s), len(trips)]
  long = [(first, end - 1, miles) for first, end in pairwise(borders) if (miles := miles_between(trips[first], trips[end - 1], trips[first:end])) >= stretch]
  days: dict = {}
  for index, trip in enumerate(trips):
    if trip['time'] is not None:  # another drive's day is only a guess
      days.setdefault(trip['day'], []).append(index)
  found = [(first, last) for first, last, _ in long]
  for own in days.values():
    first, last = own[0], own[-1]
    if (_day_miles(trips[first:last + 1]) >= together and
        sum(miles for begin, end, miles in long if begin <= last and end >= first) < together):
      found.append((first, last))
  result: list[tuple[int, int]] = []
  for first, last in sorted(found):
    if result and first <= result[-1][1]:
      result[-1] = result[-1][0], max(last, result[-1][1])
    else:
      result.append((first, last))
  return result


def find(trips: list[dict], stop_s=STRETCH_STOP_S, stretch=STRETCH_MILES, together=TRIP_MILES, apart_s=APART_S, longest_s=LONGEST_S) -> list[tuple[int, int]]:
  """The first and the last drive of each long trip, oldest first."""
  if not trips:
    return []
  parts = _parts(trips, stop_s, stretch, together)
  apart = [trips[after[0]]['when'] - ended(trips[before[1]]) for before, after in pairwise(parts)]
  borders = [0, *(index + 1 for index, seconds in enumerate(apart) if seconds >= apart_s), len(parts)]
  miles = [miles_between(trips[first], trips[last], trips[first:last + 1]) for first, last in parts]
  choices = []
  for start, end in pairwise(borders):
    for first in range(start, end):
      total = 0.0
      for index in range(first, end):
        if index > first and ended(trips[parts[index][1]]) - trips[parts[first][0]]['when'] > longest_s:
          break
        total += miles[index]
        choices.append((-total, first, -index))
  taken: set[int] = set()
  result = []
  for total, first, last in sorted(choices):  # the most miles first, then the oldest, then the longest
    own = range(first, 1 - last)
    if -total >= together and taken.isdisjoint(own):
      taken.update(own)
      result.append((parts[first][0], parts[-last][1]))
  return sorted(result)


def longest_days(trips: list[dict], used: set[int]) -> list[tuple[int, int]]:
  """The days with the most miles, so the page has something to show before the first long trip. A day with one is left out: it would be there twice."""
  days: dict = {}
  for index, trip in enumerate(trips):
    days.setdefault(trip['day'], []).append(index)
  ranked = sorted(((miles_between(trips[own[0]], trips[own[-1]], [trips[index] for index in own]), own[0], own[-1])
                   for own in days.values() if used.isdisjoint(own)), reverse=True)
  return [(first, last) for miles, first, last in ranked[:DAYS] if miles >= MIN_DAY_MILES]


# ---- What one of them says

def parse_course(text: str | None) -> dict | None:
  """truck_course's result of one drive. Drives read before it existed have none."""
  course = (parse_json(text.encode()) or {}).get('course') if text else None
  number = lambda value, low=-2000, high=1e6: type(value) in (int, float) and low <= value <= high  # noqa: E731
  numbers = lambda value, count: isinstance(value, list) and len(value) == count and all(number(item) for item in value)  # noqa: E731
  if not isinstance(course, dict) or not number(course.get('step'), .1, 100):
    return None
  points, peaks, stops = course.get('points'), course.get('peaks'), course.get('stops')
  if not (isinstance(points, list) and isinstance(peaks, dict) and isinstance(stops, list) and len(points) <= 500 and len(stops) <= 100 and
          all(isinstance(point, list) and len(point) == 5 and number(point[0]) and all(item is None or number(item) for item in point) for point in points) and
          all(numbers(stop, 3) for stop in stops)):
    return None
  pair = lambda key, count: course[key] if numbers(course.get(key), count) else None  # noqa: E731
  return {'step': course['step'], 'startFeet': course['startFeet'] if number(course.get('startFeet')) else None, 'points': points, 'stops': stops,
          'peaks': {name: value for name, value in peaks.items() if numbers(value, 2)},
          **{key: pair(key, 2) for key in ('up', 'down')}, **{key: pair(key, 3) for key in ('climb', 'descent')}}


def _legs(drives: list[dict]) -> list[list[dict]]:
  """Drives without a stop between them are one leg. Moving the truck by a few feet is no leg: it belongs to the stop."""
  legs: list[list[dict]] = []
  for index, trip in enumerate(drives):
    before = drives[index - 1] if index else None
    if before is not None and stand(before, trip) < SAME_STAND_S and trip['facts']['parkedMinutes'] == before['facts']['parkedMinutes'] and legs:
      legs[-1].append(trip)
    else:
      legs.append([trip])
  return [leg for leg in legs if sum(trip['miles'] for trip in leg) >= MIN_DRIVE_MILES]


def _sum(items, key, digits=1):
  known = [item[key] for item in items if item[key] is not None]
  return round(sum(known), digits) if known else None


def _economy(drives, mpg, money) -> dict:
  both = [trip for trip in drives if trip['gallons'] is not None]
  return {'gallons': _sum(both, 'gallons', 2), 'mpg': mpg(sum(trip['miles'] for trip in both), sum(trip['gallons'] for trip in both)), 'cost': money(drives)}


def _hottest(drives, places) -> dict:
  """The highest of each, with the mile, or with the miles of the drive when only that is known."""
  result = {}
  for name, peak, whole in HEAT:
    best = None
    for trip in drives:
      value, place = (trip['facts']['whole'] or {}).get(whole), places[trip['id']]
      if value is not None and (best is None or value > best['value']):
        at = place['course'] and place['course']['peaks'].get(peak)
        best = {'value': round(value), 'mile': round(place['mile'] + at[1], 1) if at else None, 'from': round(place['mile'], 1),
                'to': round(place['mile'] + trip['miles'], 1)}
    result[name] = best
  return result


def _road(drives, places) -> dict:
  """The grades, of the drives that know them."""
  known = [(places[trip['id']]['mile'], places[trip['id']]['course']) for trip in drives if places[trip['id']]['course'] is not None]
  best = lambda key, rank: max(((rank(course[key]), [*course[key][:-1], round(mile + course[key][-1], 1)]) for mile, course in known if course[key]),  # noqa: E731
                               key=lambda item: item[0], default=(None, None))[1]
  steep = lambda value, sign: value if value is not None and value[0] * sign >= MIN_GRADE else None  # noqa: E731 the steepest place down of a climb goes up
  return {'up': steep(best('up', lambda value: value[0]), 1), 'down': steep(best('down', lambda value: -value[0]), -1),
          **{key: value if (value := best(key, lambda value: value[0])) is not None and value[0] >= MIN_CLIMB_MILES else None for key in ('climb', 'descent')}}


def _level(points: list[list], starts: dict[int, tuple[float | None, bool]]) -> None:
  """The truck doesn't change its height while it stands, but GPS does, by 50 feet or 150. So the drives are put together without a step at the stops:
  the height changes as it did within each drive, and the rest is spread over the miles around, by one foot in two hundred of the way at most.
  starts: by the first point of a drive, the height it began at, and whether it began where the one before ended."""
  runs: list[list[tuple[int, float]]] = [[]]
  climbed, before = 0.0, None
  for index, point in enumerate(points):
    if index in starts:
      before, joined = starts[index]
      if not joined:
        runs.append([])
    if point[1] is None:
      before = None
      continue
    if before is None:
      runs.append([])  # nobody knows how much it went up or down in between
    else:
      climbed += point[1] - before
    runs[-1].append((index, climbed))
    before = point[1]
  for run in runs:
    offsets = gentle([points[index][0] * FEET for index, _ in run], [points[index][1] - height for index, height in run], LEVEL)
    for (index, height), offset in zip(run, offsets, strict=True):
      points[index][1] = round(height + offset)


def _line(drives, places) -> tuple[list[list], int | None, int | None]:
  """Along the whole trip: mile, feet, miles per hour, coolant, transmission, tow/haul. And the lowest and the highest place."""
  points: list[list] = []
  starts, end = {}, 0.0
  for trip in drives:
    mile, course = places[trip['id']]['mile'], places[trip['id']]['course']
    if course is not None:
      before = 0
      starts[len(points)] = course['startFeet'], mile - end <= MISSING_MILES
      for index, (at, feet, coolant, transmission, tow) in enumerate(course['points']):
        points.append([mile + min((index + 1) * course['step'], trip['miles']), feet, round(course['step'] / (at - before) * 3600) if at > before else None,
                       coolant, transmission, tow])
        before = at
      end = mile + trip['miles']
  _level(points, starts)
  heights = [point[1] for point in points if point[1] is not None]
  every = -(-len(points) // LINE_POINTS) or 1
  highest = lambda part, column: max((point[column] for point in part if point[column] is not None), default=None)  # noqa: E731
  line = []
  for start in range(0, len(points), every):
    part = points[start:start + every]
    speeds = [point[2] for point in part if point[2] is not None]
    line.append([round(part[-1][0], 1), part[-1][1], round(len(speeds) / sum(1 / max(speed, 1) for speed in speeds)) if speeds else None, highest(part, 3),
                 highest(part, 4), int(sum(point[5] or 0 for point in part) * 2 > len(part))])
  return line, min(heights, default=None), max(heights, default=None)


def _stops(legs, places, zone) -> tuple[list[dict], list[list[dict]]]:
  """Between the legs, and on the way with the engine on (in Park, two minutes or more). With what was filled up there."""
  moment = lambda when: datetime.fromtimestamp(when, zone).strftime('%H:%M')  # noqa: E731
  waits = lambda trip: (places[trip['id']]['course'] or {'stops': []})['stops']  # noqa: E731
  early = lambda trip: sum(seconds for at, _, seconds in waits(trip) if at <= EDGE_MILES)  # noqa: E731
  late = lambda trip: sum(seconds for at, _, seconds in waits(trip) if at > EDGE_MILES and at >= trip['miles'] - EDGE_MILES)  # noqa: E731
  between = []
  for before, after in pairwise(legs):
    last, first = before[-1], after[0]
    known = last['time'] is not None and first['time'] is not None
    added = None
    if None not in (last['facts']['gaugeEnd'], first['facts']['gaugeStart']) and first['facts']['gaugeStart'] - last['facts']['gaugeEnd'] >= FILL_GALLONS:
      added = round(first['facts']['gaugeStart'] - last['facts']['gaugeEnd'], 1)
    seconds = (first['when'] - ended(last) if known else stand(last, first)) + late(last) + early(first)
    between.append({'mile': round(places[first['id']]['mile'], 1), 'seconds': round(seconds), 'time': moment(ended(last) - late(last)) if known else None,
                    'filled': added, 'running': False})
  on_the_way = []
  for leg in legs:
    own = []
    for trip in leg:
      place, fill = places[trip['id']]['mile'], trip['facts']['fill']
      for at, since, seconds in waits(trip):
        if EDGE_MILES < at < trip['miles'] - EDGE_MILES:
          own.append({'mile': round(place + at, 1), 'seconds': seconds, 'time': moment(trip['when'] + since) if trip['time'] else None, 'filled': None,
                      'running': True})
      if fill is not None:
        away = lambda stop, at=place + fill['miles']: abs(stop['mile'] - at)  # noqa: E731
        near = min((stop for stop in own if away(stop) <= FILL_NEAR_MILES), key=away, default=None)
        if near is None:
          own.append(near := {'mile': round(place + fill['miles'], 1), 'seconds': None, 'time': None, 'filled': None, 'running': True})
        near['filled'] = fill['gallons']
    on_the_way.append(sorted(own, key=lambda stop: stop['mile']))
  return between, on_the_way


def _marks(drives, places, zone) -> list[dict]:
  result = []
  for trip in drives:
    course, mile = places[trip['id']]['course'], places[trip['id']]['mile']
    for mark in trip['marks']:
      at = None
      if course is not None and course['points']:
        before = [0, 0.0]
        for index, point in enumerate(course['points']):
          here = [point[0], min((index + 1) * course['step'], trip['miles'])]
          if point[0] >= mark['atSeconds']:
            share = (mark['atSeconds'] - before[0]) / max(1, point[0] - before[0])
            at = before[1] + (here[1] - before[1]) * share
            break
          before = here
        at = trip['miles'] if at is None else at
      result.append({'drive': trip['id'], 'mile': None if at is None else round(mile + at, 1),
                     'time': datetime.fromtimestamp(trip['when'] + mark['atSeconds'], zone).strftime('%H:%M') if trip['time'] is not None else None})
  return result


def _driver(drives) -> dict | None:
  """How many of the miles openpilot steered, and how many it or the truck's cruise had the pedals. Only of the drives that know it."""
  known = [(trip['miles'], report['miles']) for trip in drives if (report := parse_report(trip['report'])) is not None and report['miles']]
  miles = sum(own for own, _ in known)
  share = lambda *keys: round(min(100, 100 * sum(parts.get(key) or 0 for _, parts in known for key in keys) / miles))  # noqa: E731
  return {'miles': round(miles, 1), 'steering': share('steering'), 'openpilot': share('openpilot'), 'cruise': share('cruise')} if miles >= 1 else None


def row(drives: list[dict], mpg, money) -> dict:
  """One line of the list."""
  return {'id': drives[0]['id'], 'first': drives[0]['day'].isoformat(), 'last': drives[-1]['day'].isoformat(),
          'miles': round(miles_between(drives[0], drives[-1], drives), 1), 'legs': len(_legs(drives)), 'towMiles': _sum(drives, 'towMiles'),
          **_economy(drives, mpg, money)}


def detail(drives: list[dict], zone: ZoneInfo, mpg, money, split, trailer=lambda trip: None) -> dict:
  """Everything about one trip. mpg, money and split are truck_pages', so every page counts alike."""
  start = drives[0]
  places, mile = {}, 0.0
  for trip in drives:
    if None not in (trip['counterStart'], start['counterStart']) and trip['counterStart'] >= start['counterStart']:
      mile = (trip['counterStart'] - start['counterStart']) / 10
    places[trip['id']] = {'mile': mile, 'course': parse_course(trip['truck'])}
    mile += trip['miles']
  legs = _legs(drives)
  between, on_the_way = _stops(legs, places, zone)
  miles, recorded = miles_between(drives[0], drives[-1], drives), sum(trip['miles'] for trip in drives)
  rows = []
  for number, leg in enumerate(legs):
    towed = sum(trip['towMiles'] for trip in leg)
    first, last = places[leg[0]['id']]['mile'], places[leg[-1]['id']]['mile'] + leg[-1]['miles']
    rows.append({'day': leg[0]['day'].isoformat(), 'time': leg[0]['time'], 'mile': round(first, 1), 'miles': round(last - first, 1),
                 'seconds': round(sum(trip['seconds'] or 0 for trip in leg)), 'idleSeconds': _sum(leg, 'idleSeconds', 0), 'towMiles': round(towed, 1),
                 'trailer': next((name for trip in leg if (name := trailer(trip))), None), **_economy(leg, mpg, money),
                 **{name: max((trip['facts']['whole'][key] for trip in leg if (trip['facts']['whole'] or {}).get(key) is not None), default=None)
                    for name, _, key in HEAT},
                 'stops': on_the_way[number], 'stop': between[number] if number < len(between) else None})
  moving = sum((trip['seconds'] or 0) - (trip['idleSeconds'] or 0) for trip in drives)
  timed = start['time'] is not None and drives[-1]['time'] is not None
  off_miles, off_gallons, on_miles, on_gallons = split(drives)
  line, low, high = _line(drives, places)
  return row(drives, mpg, money) | {
    'start': start['time'], 'end': datetime.fromtimestamp(ended(drives[-1]), zone).strftime('%H:%M') if drives[-1]['time'] is not None else None,
    'missingMiles': round(max(0.0, miles - recorded), 1), 'movingSeconds': round(moving),
    'standingSeconds': round(max(0.0, ended(drives[-1]) - start['when'] - moving)) if timed else None, 'idleSeconds': _sum(drives, 'idleSeconds', 0),
    'filled': round(sum(stop['filled'] for stop in [*between, *(stop for own in on_the_way for stop in own)] if stop['filled']), 1),
    'tow': {'miles': round(on_miles, 1), 'mpg': mpg(on_miles, on_gallons), 'without': mpg(off_miles, off_gallons)} if on_miles else None,
    'hottest': _hottest(drives, places), 'road': _road(drives, places) | {'lowFeet': low, 'highFeet': high},
    'driver': _driver(drives), 'marks': _marks(drives, places, zone),
    'rows': rows, 'line': line}


def overview(trips: list[dict], chosen: str | None, zone: ZoneInfo, **tools) -> dict:
  """The list and one of them in full: the chosen one, else the newest trip, else the longest day. LookupError for one that isn't in the list."""
  found = find(trips)
  days = longest_days(trips, {index for first, last in found for index in range(first, last + 1)})
  listed = [trips[first:last + 1] for first, last in found[::-1][:MAX_TRIPS]], [trips[first:last + 1] for first, last in days]
  everything = [*listed[0], *listed[1]]
  own = next((drives for drives in everything if drives[0]['id'] == chosen), None) if chosen is not None else next(iter(everything), None)
  if chosen is not None and own is None:
    raise LookupError('Unknown trip')
  mpg, money = tools['mpg'], tools['money']
  return {'needed': {'miles': TRIP_MILES, 'stretch': STRETCH_MILES}, 'trips': [row(drives, mpg, money) for drives in listed[0]],
          'days': [row(drives, mpg, money) for drives in listed[1]], 'shown': own and detail(own, zone, **tools)}
