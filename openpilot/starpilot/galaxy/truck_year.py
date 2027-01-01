"""The page Your year: one calendar year with the truck in a few big numbers. Only for looking.

The odometer knows every mile, the comma only those of the drives it recorded. So the page says both, and which days the truck was driven without a
recording. Everything but the odometer's miles belongs to the recorded drives. On the first 95 of them, checked a second way straight from the logs:
- The miles, the peaks and the coldest and warmest day come out of the bus messages alike, the miles steered within 0.1.
- The longest stretch steered comes from the report's strip, which knows seconds and not miles. Its share of the miles steered was within 0.15 miles
  on 44 of 45 drives, and exact on the longest.
- Climbing depends on what counts as a hill. Here it is one of 20 feet or more. Then 15 of 21 drives of one road are within a tenth of their middle,
  and that is 330 feet up one way and 336 down the other. The sum is good to a thousand feet or two, so the page rounds it to thousands.
Left out on purpose: the top speed, hard braking, and how often anybody stepped in.
"""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from openpilot.starpilot.galaxy.drive_report import parse_report
from openpilot.starpilot.galaxy.filter_live import filter_cleanings
from openpilot.starpilot.galaxy.long_trips import _day_miles, parse_course
from openpilot.starpilot.galaxy.trip_log import MIN_DRIVE_MILES, _dated


MIN_DAYS, MIN_MILES = 5, 100  # before a year has numbers
GAP_MILES = 25  # driven between two drives without a recording: such days are marked, and the miles are named
WEEKDAY_DAYS = 14  # driven days before one weekday can be the one with the most miles
MIN_BEST_MILES, MIN_RANKED = 5.0, 3  # as on the page Fuel
HILL_FEET, MIN_CLIMB_MILES = 20.0, 50.0
MORNING = '04:00'  # a drive after midnight is a late one, not an early one
AROUND = 30  # drives to look at in the years before and after, for a cleaning over New Year
MIN_HEIGHT_CHANGE, MIN_CLEANING_S = 500, 300  # so much of it explains a drive's economy


def climbed(heights: list[float], hill: float = HILL_FEET) -> float:
  """Feet up in all hills of at least this height. A rise ends when the road has gone down by as much."""
  total, low, high, rising = 0.0, heights[0], heights[0], False
  for feet in heights[1:]:
    if rising:
      if feet > high:
        total, high = total + feet - high, feet
      elif high - feet >= hill:
        rising, low = False, feet
    else:
      low = min(low, feet)
      if feet - low >= hill:
        rising, high = True, feet
        total += feet - low
  return total


def longest_stretch(report: dict) -> float:
  """Miles openpilot steered in one go: the strip's longest run, by its share of the miles steered."""
  run = best = total = 0.0
  first, speeds = 0, report['speed']  # every tenth cell has a speed
  for who, _, cells in report['strip']:
    own = sum(speeds[cell // 10] for cell in range(first, first + cells) if cell // 10 < len(speeds)) if who == 2 else 0
    run, total, first = run + own if who == 2 else 0.0, total + own, first + cells
    best = max(best, run)
  return report['miles']['steering'] * best / total if total else 0.0


def _heights(trip) -> list[float]:
  course = trip['course']
  return [] if course is None else [feet for feet in (course['startFeet'], *(point[1] for point in course['points'])) if feet is not None]


def _top(trips, value: Callable, rank=lambda value: value) -> dict | None:
  """The highest, and the day it was. Of several the newest."""
  known = [(rank(own), trip['when'], own, trip['day']) for trip in trips if (own := value(trip)) is not None]
  return {'value': (best := max(known, key=lambda item: item[:2]))[2], 'day': best[3].isoformat()} if known else None


def _days(trips) -> dict[date, float]:
  """The miles of every day the truck was driven, with those the comma missed between two drives of that day."""
  days: dict[date, list[dict]] = {}
  for trip in trips:
    days.setdefault(trip['day'], []).append(trip)
  return {day: miles for day, own in days.items() if (miles := _day_miles(own)) >= MIN_DRIVE_MILES}


def _gaps(dated, zone, year) -> list[dict]:
  """Where the odometer went on without the comma: the days in between, as far as they are in this year, and the miles. Which day had how many is unknown."""
  day = lambda when: datetime.fromtimestamp(when, zone).date()  # noqa: E731
  known = sorted((trip for trip in dated if None not in (trip['startTime'], trip['counterStart'], trip['counterEnd'])), key=lambda trip: trip['when'])
  result = []
  for before, after in pairwise(known):
    miles, last, following = (after['counterStart'] - before['counterEnd']) / 10, day(before['when'] + (before['seconds'] or 0)), day(after['when'])
    if miles >= GAP_MILES:
      first, end = max(last + timedelta(days=1), date(year, 1, 1)), min(following - timedelta(days=1), date(year, 12, 31))
      whole = last.year == following.year == year
      if first <= end or whole:
        result.append({'from': first.isoformat() if first <= end else None, 'to': end.isoformat() if first <= end else None, 'after': last.isoformat(),
                       'before': following.isoformat(), 'miles': round(miles) if whole else None})
  return result


def _economy(trips, mpg) -> tuple[dict | None, dict | None]:
  """The best and the worst drive, with what explains it if the truck said so."""
  ranked = sorted((trip for trip in trips if trip['gallons'] and trip['miles'] >= MIN_BEST_MILES and mpg(trip['miles'], trip['gallons']) is not None),
                  key=lambda trip: trip['miles'] / trip['gallons'])
  if len(ranked) < MIN_RANKED:
    return None, None
  def row(trip, sign):
    heights = _heights(trip)
    change = round(heights[-1] - heights[0]) if len(heights) > 1 else 0
    return {'day': trip['day'].isoformat(), 'miles': round(trip['miles'], 1), 'mpg': mpg(trip['miles'], trip['gallons']),
            'feet': change if change * sign >= MIN_HEIGHT_CHANGE else None, 'tow': sign > 0 and bool(trip['towMiles']),
            'cleaning': sign > 0 and (trip['facts']['cleaningSeconds'] or 0) >= MIN_CLEANING_S}
  return row(ranked[-1], -1), row(ranked[0], 1)


def _height(trips) -> dict | None:
  known = [trip for trip in trips if len(_heights(trip)) > 1]
  miles = sum(trip['miles'] for trip in known)
  return None if miles < MIN_CLIMB_MILES else {
    'high': _top(known, lambda trip: round(max(_heights(trip)))), 'climb': round(sum(climbed(_heights(trip)) for trip in known)), 'miles': round(miles)}


def _openpilot(trips) -> dict | None:
  known = [trip for trip in trips if trip['parsed'] is not None]
  miles, steered = sum(trip['miles'] for trip in known), sum(trip['parsed']['miles']['steering'] for trip in known)
  if steered < 1 or miles < 1:
    return None
  longest = _top(known, lambda trip: round(longest_stretch(trip['parsed']), 1))
  return {'miles': round(steered, 1), 'percent': round(min(100, 100 * steered / miles)), 'longest': longest,
          'cruise': round(sum(trip['parsed']['miles'][key] for trip in known for key in ('cruise', 'openpilot')), 1)}


def _cleanings(trips: list[dict], before: list[dict], after: list[dict], year: int) -> int:
  """Cleanings of the exhaust filter that were finished in this year, by the rule of Truck health. before and after: the last drives of the year
  before and the first of the next, for one that goes on over New Year."""
  return sum(not item['open'] and item['last'].year == year for item in filter_cleanings([*before, *trips, *after]))


def numbers(trips: list[dict], gaps: list[dict], mpg, money, fills, cleanings: int = 0) -> dict:
  """trips: truck_pages.drives of one year. mpg, money and fills are truck_pages', so every page counts alike."""
  for trip in trips:
    trip['course'], trip['parsed'] = parse_course(trip['truck']), parse_report(trip['report'])
  total = lambda key, digits=1, own=trips: round(sum(trip[key] for trip in own if trip[key] is not None), digits)  # noqa: E731
  whole = lambda key: lambda trip: (trip['facts']['whole'] or {}).get(key)  # noqa: E731
  days, counted = _days(trips), [trip for trip in trips if None not in (trip['counterStart'], trip['counterEnd'])]
  first, last = min(counted, key=lambda trip: trip['counterStart'], default=None), max(counted, key=lambda trip: trip['counterEnd'], default=None)
  recorded = total('miles', 3)
  miles = max(recorded, (last['counterEnd'] - first['counterStart']) / 10) if first is not None else recorded
  shown = last['odometer'] if first is not None and first['shift'] == last['shift'] else None  # another instrument cluster shows other miles
  longest = max(days, key=lambda day: (days[day], day))
  weekdays = [0.0] * 7
  for day, own in days.items():
    weekdays[day.isoweekday() % 7] += own
  started = [trip for trip in trips if trip['time'] is not None and trip['miles'] >= MIN_DRIVE_MILES]
  start = lambda trip: (trip['time'] < MORNING, trip['time'])  # noqa: E731 by the clock, but the night belongs to the day before
  moment = lambda trip: {'day': trip['day'].isoformat(), 'time': trip['time']}  # noqa: E731
  timed = [trip for trip in trips if None not in (trip['seconds'], trip['idleSeconds'])]
  both, filled, towed = [trip for trip in trips if trip['gallons'] is not None], fills(trips), [trip for trip in trips if trip['towMiles']]
  best, worst = _economy(both, mpg)
  return {
    'miles': round(miles), 'recorded': round(recorded), 'drives': sum(trip['miles'] >= MIN_DRIVE_MILES for trip in trips),
    'odometer': None if shown is None else {'start': round(shown - miles), 'end': shown},
    'drivingSeconds': round(sum(trip['seconds'] - trip['idleSeconds'] for trip in timed)),
    'idleSeconds': total('idleSeconds', 0), 'idleGallons': total('idleGallons'),
    'calendar': [{'day': day.isoformat(), 'miles': round(own, 1)} for day, own in sorted(days.items())], 'gaps': gaps,
    'longest': {'day': longest.isoformat(), 'miles': round(days[longest], 1),
                'drives': sum(trip['day'] == longest and trip['miles'] >= MIN_DRIVE_MILES for trip in trips)},
    'weekdays': [round(own, 1) for own in weekdays] if len(days) >= WEEKDAY_DAYS else None,
    'early': moment(min(started, key=start)) if started else None, 'late': moment(max(started, key=start)) if started else None,
    'pull': {name: _top(trips, lambda trip, key=key: trip[key])
             for name, key in (('horsepower', 'horsepowerMax'), ('torque', 'torqueMaxLbFt'), ('boost', 'boostMaxPsi'))},
    'fuel': {'gallons': total('gallons') if both else None, 'mpg': mpg(sum(trip['miles'] for trip in both), sum(trip['gallons'] for trip in both)),
             'cost': money(trips), 'fills': len(filled), 'filled': round(sum(fill['added'] for fill in filled)), 'best': best, 'worst': worst},
    'height': _height(trips),
    'heat': {'coolant': _top(trips, whole('coolantMaxF')), 'transmission': _top(trips, whole('transmissionMaxF')),
             'cold': _top(trips, lambda trip: trip['outsideMinF'], lambda value: -value), 'warm': _top(trips, lambda trip: trip['outsideMaxF'])},
    'openpilot': _openpilot(trips),
    'tow': {'miles': total('towMiles', own=towed), 'days': len({trip['day'] for trip in towed})} if towed else None,
    'marks': sum(len(trip['marks']) for trip in trips), 'cleanings': cleanings}


def overview(records, chosen: int | None, zone: ZoneInfo, today: date, drives, **tools) -> dict | None:
  """One year: the chosen one, else the newest that has numbers. LookupError for one that isn't there. drives: the drives of a year, as the pages have them."""
  dated = _dated(records)
  if not dated:
    return None
  found: dict[int, dict] = {}
  for trip in dated:
    day = datetime.fromtimestamp(trip['when'], zone).date()
    own = found.setdefault(day.year, {'days': {}, 'miles': 0.0, 'last': day, 'trips': []})
    own['days'][day] = own['days'].get(day, 0.0) + trip['miles']
    own['miles'], own['last'] = own['miles'] + trip['miles'], max(own['last'], day)
    own['trips'].append(trip)
  now = max(today, *(own['last'] for own in found.values())).year  # the comma's clock can be behind
  found.setdefault(now, {'days': {}, 'miles': 0.0, 'last': None, 'trips': []})
  driven = lambda own: sum(miles >= MIN_DRIVE_MILES for miles in own['days'].values())  # noqa: E731
  ready = {year: driven(own) >= MIN_DAYS and own['miles'] >= MIN_MILES for year, own in found.items()}
  # A year that is over and has too little has nothing to show. A single drive with a wrong clock can make one, too.
  years = [year for year in sorted(found, reverse=True) if ready[year] or year == now]
  if chosen is not None and chosen not in years:
    raise LookupError('Unknown year')
  year = chosen if chosen is not None else next((year for year in years if ready[year]), now)
  own = found[year]
  if ready[year]:
    trips = drives(records, zone, year)
    near = {other: sorted(found[other]['trips'], key=lambda trip: trip['when']) if other in found else [] for other in (year - 1, year + 1)}
    cleanings = _cleanings(trips, drives(near[year - 1][-AROUND:], zone), drives(near[year + 1][:AROUND], zone), year)
    shown = numbers(trips, _gaps(dated, zone, year), cleanings=cleanings, **tools)
  else:
    shown = None
  return {'year': year, 'ongoing': year == now, 'years': [{'year': other, 'ready': ready[other]} for other in years],
          'needed': {'days': MIN_DAYS, 'miles': MIN_MILES},
          'first': min(own['days']).isoformat() if own['days'] else None, 'last': own['last'] and own['last'].isoformat(),
          'days': driven(own), 'recorded': round(own['miles'], 1),
          'numbers': shown}
