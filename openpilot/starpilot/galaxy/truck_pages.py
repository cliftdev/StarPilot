"""What the pages Truck health, Towing log and Fuel say, worked out from the trip log. Only for looking: nothing here ever alerts.

The numbers are worked out once after each new drive and then kept, so a request of the phone costs next to nothing.
Every limit below was tried on 93 recorded drives of seven weeks. They come from one truck and one winter.
"""

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
import math
from pathlib import Path
from statistics import median
import threading
import time
from zoneinfo import ZoneInfo

from openpilot.starpilot.galaxy.checklist import Checklist
from openpilot.starpilot.galaxy.cold_starts import overview as cold_overview, parse_warming
from openpilot.starpilot.galaxy.engine import overview as engine_overview, parse_engine
from openpilot.starpilot.galaxy.filter_live import NONE, filter_cleanings
from openpilot.starpilot.galaxy.fuel_range import COUNTED, averages, counted_per_gallon, left
from openpilot.starpilot.galaxy.hills import overview as hills_overview, parse_hills
from openpilot.starpilot.galaxy.long_trips import overview
from openpilot.starpilot.galaxy.pump_gallons import PumpGallons, compared, correction
from openpilot.starpilot.galaxy.service_log import ServiceLog, service, work_done, valid_cost, valid_day, valid_interval, valid_miles, valid_note, valid_time
from openpilot.starpilot.galaxy.tow_engine import parse_at_speed, side_by_side
from openpilot.starpilot.galaxy.trends import PLACED, overview as trends_overview, parse_rise, parse_shakes, parse_shifts, slim
from openpilot.starpilot.galaxy.trip_log import MIN_DRIVE_MILES, MIN_MPG_MILES, TripLog, TripStore, _dated, _months_back, _number, parse_json
from openpilot.starpilot.galaxy.trailers import (MIN_BOTH_MILES, MIN_OTHER_MILES, MIN_STEADY_MILES, Trailers, against_alone, side, steady as steady_of,
                                                 valid_name)
from openpilot.starpilot.galaxy.truck_facts import GEARS, SPEEDS
from openpilot.starpilot.galaxy.truck_weight import last_tow, or_none, parse_weight, with_last
from openpilot.starpilot.galaxy.truck_year import overview as year_overview
from openpilot.starpilot.galaxy.usual_routes import RouteNames, overview as routes_overview


MAX_DRIVES = 1500  # the newest ones, about two years
WEEKS, PERIODS = 10, 10
TIRE_WEEKS = 26
LISTED, LISTED_TOWED = 100, 500

# Tires. A start counts when the truck stood for ten hours: then the pressure follows the temperature by 1.3 to 1.6 psi per 10 F, the gas law says 1.4.
COLD_MINUTES, COLD_COOLANT_F = 600, 110
AIR_PRESSURE_PSI, FREEZING_POINT, SAME_F = 12.2, 460, 60  # at 5,000 feet; Rankine; everything is shown as if it were 60 F
# At once: so much below the middle of the three starts before. The lowest of 90 real mornings was 1.5 below.
LOW_PSI = 4.0
# A slow leak: the middle of the last three against the middle of the first five. The sensor shows whole psi and a cold morning scatters by half of one,
# so with fewer starts or less pressure a tire that holds its air would soon be called leaking. All four may only go together with the weather by less.
MIN_STARTS, EARLY, LATE = 8, 5, 3
LEAK_PSI, ALL_PSI = 2.5, 3.0
# Air that was added or let out: a step that stays. A leak goes on falling. After a step the count begins anew. A step of a few starts ago can still be
# either: then the page only says what it was before and what it is now. Losing less than BACK_UP_PSI in HOLDS_STARTS, about six weeks, is holding still.
# A tire that fell is lower until it is back within that much of where it was, and never "steady" before.
STEP_PSI, SMALL_STEP_PSI, STEP_STARTS, FLAT_STARTS, SCATTER_PSI, SUDDEN = 3.0, 2.5, 3, 6, 1.7, .75
HOLDS_STARTS, BACK_UP_PSI, NEAR_STARTS = 20, 1.25, 11
MISSED_STARTS, OLD_DAYS = 5, 21  # after so many cold starts without a value, or so many days, nobody knows the pressure any more
# Temperatures and the rest: the last ten drives against all before them.
LAST, MIN_COMPARED = 10, 20
# The coolant follows the weather, by 0.6 F for 10 F outside. So the last ten are only compared with drives when it was as warm outside.
HOTTER_F, SAME_OUTSIDE_F = 5.0, 15.0
PRESSURE = .05
CHARGING_VOLTS = .5
DEF_FILLED, DEF_USED = 10, 5
# The truck counts the oil's life down over so many miles. If it ever runs faster than that, the miles left come from the percentage.
OIL_MILES, OIL_ROUNDED = 15_000, 1.5
MIN_CLEANINGS = 3  # before the page says how often
CLEANINGS = 5  # listed
# After a cleaning the filter's load needed 139 miles to its first step and 226 to its third, and the next cleaning began 294 miles after the end of
# the last. So a whole cleaning that hides in fewer unread miles than this shows in the load.
UNREAD_MILES = 150
# Towing: less than a mile is somebody touching the button. That counts as off, on every page.
MIN_TOW_MILES = 1.0
FILL_GALLONS = 5.0
MIN_CLASS_MILES = 3.0
# On the drives so far the weather made no difference that stands out from the rest. So a band needs this much before it is shown, and two of them.
OUTSIDE_BANDS, MIN_BAND_MILES, MIN_BAND_DRIVES = (None, 32, 45, 60, 80, None), 100.0, 10
STEADY_CLASSES = (3, 4)  # 55 to 75 mph
LENGTHS, MIN_LENGTH_DRIVES = (0, 5, 10, 20, None), 5
MIN_BEST_MILES = 5.0
MIN_WARM_UPS = 3
PRICE_LOW, PRICE_HIGH = .5, 20.0
LOOK_S = 10.0  # how often the Dashboard's miles left look for a new drive


def _limited(value, low, high):
  value = _number(value, low)
  return value if value is not None and value <= high else None


# Whatever is missing or can't be is unknown.
PART = {'seconds': (0, 1e6), 'miles': (0, 5000), 'gallons': (0, 500), 'idleSeconds': (0, 1e6), 'brakingSeconds': (0, 1e6), 'hardSeconds': (0, 1e6),
        'coolantF': (-60, 330), 'outsideF': (-60, 160), 'coolantMaxF': (-60, 330), 'oilMaxF': (-60, 330), 'transmissionMaxF': (-60, 330),
        'boostMaxPsi': (0, 60), 'torqueMaxLbFt': (0, 1200), 'horsepowerMax': (0, 600), 'rpmMax': (0, 6000), 'speedMaxMph': (0, 130)}
FACTS = {'coolantF': (100, 330), 'warmSeconds': (0, 1e6), 'oilF': (100, 330), 'transmissionF': (0, 330), 'batteryV': (6, 18), 'batteryStartV': (6, 18),
         'oilIdle': (1, 253), 'oilCruise': (1, 253), 'outsideStartF': (-60, 160), 'parkedMinutes': (0, 1e6), 'defStart': (0, 100), 'defEnd': (0, 100),
         'filterStart': (0, 20), 'filterEnd': (0, 20), 'cleaningSeconds': (0, 1e6), 'cleaningMiles': (0, 5000),
         'cleaningFrom': (0, 5000), 'cleaningUntil': (0, 5000), 'oilLife': (0, 100), 'oilHours': (0, 65535),
         'oilMiles': (0, 60000), 'gaugeStart': (0, 60), 'gaugeEnd': (0, 60)}


def _numbers(value, limits) -> dict:
  return {key: _limited(value.get(key), *range_) for key, range_ in limits.items()}


def _list(value, length, valid) -> list | None:
  if not isinstance(value, list) or len(value) != length:
    return None
  items = [valid(item) for item in value]
  return None if any(item is None for item in items) else items


def _part(value: dict) -> dict:
  return _numbers(value, PART) | {'gears': _list(value.get('gears'), GEARS, lambda item: _limited(item, 0, 1e6))}


def parse_facts(text: str | None) -> dict | None:
  """truck_facts' result of one drive, as it stands in the trip log."""
  value = parse_json(text.encode()) if text else None
  return None if value is None else _facts(value)


def _facts(value: dict) -> dict:
  pair = lambda item: _list(item, 2, lambda number: _limited(number, 0, 5000))  # noqa: E731
  fill = value.get('fill')
  fill = {key: _limited(fill.get(key), 0, 5000) for key in ('gallons', 'miles', 'used')} if isinstance(fill, dict) else None
  tires, filled, whole, tow = value.get('tiresStart'), value.get('tiresFilled'), value.get('whole'), value.get('tow')
  return _numbers(value, FACTS) | {
    'whole': _part(whole) if isinstance(whole, dict) else None, 'tow': _part(tow) if isinstance(tow, dict) else None,
    'tiresStart': [_limited(psi, 5, 120) for psi in tires] if isinstance(tires, list) and len(tires) == 4 else [None] * 4,
    'tiresFilled': [item is True for item in filled] if isinstance(filled, list) and len(filled) == 4 else [False] * 4,
    'steady': _list(value.get('steady'), len(SPEEDS) - 1, pair), 'steadyTow': _list(value.get('steadyTow'), len(SPEEDS) - 1, pair),
    'cold': _list(value.get('cold'), 3, lambda number: _limited(number, 0, 1e6)), 'hot': _list(value.get('hot'), 3, lambda number: _limited(number, 0, 1e6)),
    'warming': parse_warming(value.get('warming')), 'hills': parse_hills(value.get('hills')),
    'engine': parse_engine(value.get('engine')), 'atSpeed': parse_at_speed(value.get('atSpeed')),
    'rise': parse_rise(value.get('course')), 'weight': parse_weight(value.get('weight')),
    **parse_shakes(value.get('shakes')), **parse_shifts(value.get('shifts')),
    'fill': fill if fill is not None and None not in fill.values() and fill['gallons'] >= FILL_GALLONS else None,
  }


NOTHING = _facts({})
KEPT = ('when', 'truck', 'report', 'marks',
        'shift', 'miles', 'gallons', 'seconds', 'idleSeconds', 'idleGallons', 'cruiseSeconds', 'coolantStartF', 'counterStart', 'counterEnd',
        'odometer', 'boostMaxPsi', 'horsepowerMax', 'torqueMaxLbFt', 'outsideMinF', 'outsideMaxF')


def _placed(records: Iterable[dict]) -> list[dict]:
  """The trip log goes by the odometer, so a drive with a clock that was behind stands between others there. Here the days have to follow each other.
  A drive that knows neither its time nor the odometer can't be put anywhere."""
  return sorted((trip for trip in _dated(records) if trip['startTime'] is not None or trip['counterStart'] is not None), key=lambda trip: trip['when'])


def _when(trip, moment) -> dict:
  return {'day': moment.date(), 'time': moment.strftime('%H:%M') if trip['startTime'] is not None else None}


def _read(trip, moment) -> dict:
  facts = parse_facts(trip['truck']) or NOTHING
  tow = facts['tow'] if facts['tow'] is not None and (facts['tow']['miles'] or 0) >= MIN_TOW_MILES else None
  towed = tow['miles'] if tow is not None else trip['towMiles'] if (trip['towMiles'] or 0) >= MIN_TOW_MILES else 0.0
  return {'id': trip['routeId'], **_when(trip, moment), 'facts': facts, 'tow': tow, 'towMiles': towed, **{key: trip[key] for key in KEPT}}


def drives(records: Iterable[dict], zone: ZoneInfo, year: int | None = None) -> list[dict]:
  """The newest drives, or all of one year, in the order they happened, with their facts and their day by the phone's calendar."""
  result = []
  for trip in _placed(records)[-MAX_DRIVES if year is None else 0:]:
    moment = datetime.fromtimestamp(trip['when'], zone)
    if year not in (None, moment.year):
      continue
    result.append(_read(trip, moment))
  return result


def _sum(items, key) -> float:
  return sum(item[key] for item in items if item[key] is not None)


def _mpg(miles, gallons, at_least=MIN_MPG_MILES) -> float | None:
  return round(miles / gallons, 1) if gallons and miles >= at_least and miles / gallons < 100 else None


def _monday(day: date) -> date:
  return day - timedelta(days=day.weekday())


def _weeks(trips, today: date, most=WEEKS) -> list[date]:
  """The Mondays of the last weeks, not before the first drive. Goes on to today, so an old page doesn't look new."""
  first, last = _monday(trips[0]['day']), _monday(max(today, trips[-1]['day']))
  return [last - timedelta(weeks=back) for back in reversed(range(min(most, (last - first).days // 7 + 1)))]


def _change(values: list[float]) -> float | None:
  """The middle of the last ten against the middle of all before."""
  return median(values[-LAST:]) - median(values[:-LAST]) if len(values) >= MIN_COMPARED else None


# ---- Truck health

def cold_starts(trips: list[dict]) -> list[dict]:
  """The pressure of each tire before a drive, as if it were always 60 F. Only after ten hours of standing, and with a cold engine:
  the truck repeats the minutes it stood when the comma starts a new recording without a stop."""
  found = []
  for index, trip in enumerate(trips):
    facts = trip['facts']
    if (facts['parkedMinutes'] or 0) >= COLD_MINUTES and trip['coolantStartF'] is not None and trip['coolantStartF'] < COLD_COOLANT_F:
      degrees = facts['outsideStartF']
      psi = [None if psi is None or degrees is None else psi - (psi + AIR_PRESSURE_PSI) * (degrees - SAME_F) / (FREEZING_POINT + SAME_F)
             for psi in facts['tiresStart']]
      found.append({'index': index, 'day': trip['day'], 'psi': psi})
  return found


def _let_out(values: list[float], at: int) -> bool:
  """Whether the pressure fell in one step here: by more than it moved before it and after it. Decided by the eight starts after it at the latest."""
  since = values[at:at + MIN_STARTS]
  few = STEP_STARTS if len(since) < MIN_STARTS else EARLY  # with more of them one odd morning counts less
  before, after, earlier = values[max(0, at - few):at], since[:few], values[max(0, at - MIN_STARTS):at]
  fall = median(before) - median(after)
  moving = max(0.0, median(earlier[:few]) - median(before)) + max(0.0, median(after) - median(since[-few:]))
  if len(since) < STEP_STARTS or fall - moving < SMALL_STEP_PSI or moving >= fall / 3 or not before[-1] > median(after) + fall / 2 >= after[0]:
    return False
  return len(since) >= FLAT_STARTS or min(before) - max(after) >= SMALL_STEP_PSI and max(after) - min(after) <= SCATTER_PSI


def _lately(values: list[float]) -> tuple[float, float, int]:
  """The biggest fall within the last starts that the newest one still shows, the pressure before it, and how many starts have shown it."""
  best = 0.0, 0.0, 0
  for at in range(max(1, len(values) - FLAT_STARTS + 1), len(values)):
    before = median(values[max(0, at - STEP_STARTS):at])
    fall = before - median(values[at:])
    if before - max(values[at], values[-1]) >= fall / 2:
      best = max(best, (fall, before, len(values) - at))
  return best


def _falling(values: list[float]) -> bool:
  """Whether it still loses air. With the last twenty starts, about six weeks, a slow leak looks the same as air that was let out and stays."""
  return median(values[-HOLDS_STARTS:][:EARLY]) - median(values[-EARLY:]) >= BACK_UP_PSI


def _steps(values: list[float], settled: int = STEP_STARTS) -> list[int]:
  """Where air was let out, with at least so many starts after it."""
  return [at for at in range(STEP_STARTS, len(values) - settled + 1) if _let_out(values, at)]


def _changes(trips, starts, tire) -> list[dict]:
  """Every time somebody added air or let some out, by drive. Air is also seen during a drive. With the comma off there is only the step.
  Letting out only counts once it is certain: until then nothing is forgotten that was known before."""
  mine = [start for start in starts if start['psi'][tire] is not None]
  values, filled = [start['psi'][tire] for start in mine], [trip['facts']['tiresFilled'][tire] for trip in trips]
  found = [{'index': index + 1, 'day': trips[index]['day'], 'added': True} for index, own in enumerate(filled) if own]
  step = 0
  for at in range(STEP_STARTS, len(mine) - 1):
    if at >= step + STEP_STARTS and min(values[at:at + STEP_STARTS]) - median(values[at - STEP_STARTS:at]) >= STEP_PSI:
      step = at
      if not any(filled[mine[at - 1]['index']:mine[at]['index']]):
        found.append({'index': mine[at]['index'], 'day': mine[at]['day'], 'added': True})
  found += [{'index': mine[at]['index'], 'day': mine[at]['day'], 'added': False, 'before': median(values[at - STEP_STARTS:at])}
            for at in _steps(values, MIN_STARTS)]
  return sorted(found, key=lambda change: change['index'])


def _drops(starts, changes, tire) -> dict[int, tuple[float, float | None]]:
  """For each cold start from the eighth after a change on: how far the middle of the last three is from that of the first five,
  and the same for the steadiest of the other tires. With the middle one of them, three leaking tires would hide each other."""
  psi = lambda part, other: [start['psi'][other] for start in part if start['psi'][other] is not None]  # noqa: E731
  borders = [0, *(change['index'] for change in changes[tire]), math.inf]
  result = {}
  for low, high in zip(borders, borders[1:], strict=False):
    since = [start for start in starts if start['psi'][tire] is not None and low <= start['index'] < high]
    early = since[:EARLY]
    first = {other: median(psi(early, other)) for other in range(4) if psi(early, other)}
    for count in range(MIN_STARTS, len(since) + 1):
      late = since[count - LATE:count]
      drops = {other: median(psi(late, other)) - before for other, before in first.items() if psi(late, other) and
               (other == tire or not any(early[0]['index'] < change['index'] <= late[-1]['index'] for change in changes[other]))}
      result[late[-1]['index']] = drops[tire], max((drop for other, drop in drops.items() if other != tire), default=None)
  return result


def _all_lower(starts, changes) -> set[int]:
  """The cold starts at which every tire is below its first ones since it got air by more than the weather explains. Air let out counts, too."""
  found = []
  for tire in range(4):
    lower, borders = set(), [0, *(change['index'] for change in changes[tire] if change['added']), math.inf]
    for low, high in zip(borders, borders[1:], strict=False):
      since = [(start['index'], start['psi'][tire]) for start in starts if start['psi'][tire] is not None and low <= start['index'] < high]
      full = median(psi for _, psi in since[:EARLY]) if since else 0.0
      lower |= {since[count - 1][0] for count in range(MIN_STARTS, len(since) + 1) if median(psi for _, psi in since[count - LATE:count]) - full <= -ALL_PSI}
    found.append(lower)
  return set.intersection(*found)


def _lost(near, drop, rest, everywhere) -> tuple[float, int] | None:
  """The pressure before a fall, if one shows in the last few starts or against the first ones, and how many starts it can be seen for."""
  late, (fall, before, seen) = median(near[-LATE:]), _lately(near)
  if drop is not None and (drop <= -LOW_PSI or drop <= -LEAK_PSI and rest is not None and drop - rest <= -LEAK_PSI or everywhere):
    return late - drop, seen if fall >= SUDDEN * -drop else 1
  if fall >= LOW_PSI:
    return before, 1
  if (steps := _steps(near)) and (before := median(near[steps[-1] - STEP_STARTS:steps[-1]])) - late >= BACK_UP_PSI:
    return before, len(near) - steps[-1]
  return None


def _tire(starts, changes, drops, all_lower) -> dict:
  """What the cold starts say about one tire. This goes through all of them since air was added, each with only the ones before it, and remembers a fall
  until the pressure is back up: who looks only at the last weeks calls a slow leak steady again and again."""
  added = max((change['index'] for change in changes if change['added']), default=0)
  let_out = {change['index']: change for change in changes if not change['added']}
  values: list[float] = []  # since the last change
  days: list[date] = []
  full: list[float] = []  # the first ones since air was added
  drop = fell = lost = None  # the pressure before a fall. fell: since air was added, with the day it could be seen first. lost: since the last change
  for start in starts:
    if start['index'] < added:
      continue
    if start['index'] in let_out and values:  # right after air was added there is nothing before it to compare with
      values, days, lost, fell = [], [], None, fell or (max(let_out[start['index']]['before'], median(full)), start['day'])
    values.append(start['own'])
    days.append(start['day'])
    full = [*full, start['own']][:EARLY]
    drop, rest = drops.get(start['index'], (None, None))
    # Air is back when four of the last five show it: some mornings are all on the high side, and the first one after a step can still be halfway.
    back = sorted(values[-EARLY:])[1] if len(values) >= EARLY else -math.inf
    if lost is not None and back > lost - BACK_UP_PSI:
      lost = None
    if fell is not None and back > fell[0] - BACK_UP_PSI:
      fell = None
    if lost is None and (found := _lost(values[-NEAR_STARTS:], drop, rest, fell is None and start['index'] in all_lower)) is not None:
      lost, seen = found
      fell = fell or (max(lost, median(full)), days[-seen])
  result = {'values': values, 'since': days[0] if days else None, 'drop': drop}
  if fell is None:
    return result | {'state': 'early' if result['drop'] is None else 'steady'}
  late, near = median(values[-LATE:]), values[-NEAR_STARTS:]
  if lost is not None:
    # After a step that is over only what came after it counts: that can be a nail, too.
    steps = _steps(near)
    after = near[steps[-1]:] if steps else values
    fall, before, _ = _lately(after)
    if fall >= SUDDEN * max((median(after[:STEP_STARTS]) if steps else lost) - late, LEAK_PSI):
      return result | {'state': 'low', 'before': before}
    if not steps and _falling(values):
      return result | {'state': 'leak', 'drop': late - lost}
  return result | {'state': 'lowered', 'drop': min(late - fell[0], -BACK_UP_PSI), 'since': fell[1]}


def tires(trips: list[dict], first_day: date, today: date) -> dict:
  starts = cold_starts(trips)
  changes = [_changes(trips, starts, tire) for tire in range(4)]
  all_lower = _all_lower(starts, changes)
  rows = []
  for tire in range(4):
    mine = [start | {'own': start['psi'][tire]} for start in starts if start['psi'][tire] is not None]
    found, change = _tire(mine, changes[tire], _drops(starts, changes, tire), all_lower), changes[tire][-1] if changes[tire] else None
    if not mine or sum(start['index'] > mine[-1]['index'] for start in starts) >= MISSED_STARTS or (today - mine[-1]['day']).days > OLD_DAYS:
      found['state'] = 'unknown'
    rows.append({'psi': round(mine[-1]['psi'][tire]) if mine else None, 'last': mine[-1]['day'].isoformat() if mine else None,
                 'state': found['state'], 'starts': len(found['values']), 'before': round(found['before']) if found['state'] == 'low' else None,
                 'drop': None if found['drop'] is None else round(found['drop'], 1), 'since': found['since'] and found['since'].isoformat(),
                 'changed': change and change['day'].isoformat(), 'added': change and change['added'],
                 'points': [[(start['day'] - first_day).days, round(start['psi'][tire], 1)] for start in mine if start['day'] >= first_day]})
  return {'needed': MIN_STARTS, 'rows': rows}


def _weekly(trips, weeks, usual, weight, highest) -> list[dict]:
  result = []
  for monday in weeks:
    inside = [trip for trip in trips if monday <= trip['day'] < monday + timedelta(weeks=1)]
    known = [(usual(trip), weight(trip)) for trip in inside if usual(trip) is not None and weight(trip)]
    result.append({'usual': round(sum(value * part for value, part in known) / sum(part for _, part in known), 1) if known else None,
                   'highest': max((highest(trip) for trip in inside if highest(trip) is not None), default=None)})
  return result


def _temperature(trips, weeks, key, whole_key) -> dict:
  highest = lambda trip: (trip['facts']['whole'] or {}).get(whole_key)  # noqa: E731
  known = [trip['facts'] for trip in trips if trip['facts'][key] is not None]
  values, latest = [facts[key] for facts in known], known[-LAST:]
  outside = lambda facts: (facts['whole'] or {}).get('outsideF')  # noqa: E731
  degrees = median([outside(facts) for facts in latest if outside(facts) is not None] or [math.nan])
  like = [facts[key] for facts in known[:-LAST] if outside(facts) is not None and abs(outside(facts) - degrees) <= SAME_OUTSIDE_F]
  change = median(facts[key] for facts in latest) - median(like) if len(like) >= MIN_COMPARED - LAST else None
  top = max((trip for trip in trips if highest(trip) is not None), key=lambda trip: (highest(trip), trip['day']), default=None)
  return {'usual': round(median(values[-LAST:])) if values else None, 'drives': len(values), 'change': None if change is None else round(change, 1),
          'highest': top and highest(top), 'highestDay': top and top['day'].isoformat(),
          'highestTow': bool(top and top['tow'] and top['tow'][whole_key] == highest(top)),
          'weeks': _weekly(trips, weeks, lambda trip: trip['facts'][key], lambda trip: (trip['facts']['whole'] or {}).get('seconds') or 0, highest)}


def _oil(trips) -> dict | None:
  known = [trip for trip in trips if trip['facts']['oilLife'] is not None and trip['facts']['oilMiles'] is not None]
  if not known:
    return None
  newest = known[-1]
  life, miles = newest['facts']['oilLife'], newest['facts']['oilMiles']
  changed = next((after['day'] for before, after in reversed(list(zip(known, known[1:], strict=False)))
                  if after['facts']['oilMiles'] < before['facts']['oilMiles'] - 5), None)
  pressure = {}
  for key in ('oilIdle', 'oilCruise'):
    values = [trip['facts'][key] for trip in trips if trip['facts'][key] is not None]
    change = _change(values)
    pressure[key] = None if change is None else round(change / median(values[:-LAST]), 3)
  measured = [change for change in pressure.values() if change is not None]
  left = OIL_MILES - miles if abs(100 - 100 * miles / OIL_MILES - life) <= OIL_ROUNDED else \
    miles * (life - .5) / (100.5 - life) if life <= 95 and miles >= 500 else None  # the truck rounds up
  return {'life': life, 'miles': round(miles), 'hours': newest['facts']['oilHours'], 'changed': changed and changed.isoformat(),
          'left': None if left is None else max(0, round(left, -2)),
          'pressure': None if not measured else 'lower' if min(measured) <= -PRESSURE else 'higher' if max(measured) >= PRESSURE else 'same',
          'pressureChange': max((abs(change) for change in measured), default=None)}


def _battery(trips, weeks) -> dict:
  charging = [trip['facts']['batteryV'] for trip in trips if trip['facts']['batteryV'] is not None]
  # Not the battery alone: the engine already runs then, and it was lower after a long stand. So it is only shown.
  started = [trip for trip in trips if trip['facts']['batteryStartV'] is not None and (trip['facts']['parkedMinutes'] or 0) >= COLD_MINUTES and
             trip['coolantStartF'] is not None and trip['coolantStartF'] < COLD_COOLANT_F]
  lows = [trip['facts']['batteryStartV'] for trip in started]
  change = _change(charging)
  lowest = min(started, key=lambda trip: trip['facts']['batteryStartV'], default=None)
  word = None if change is None else 'lower' if change <= -CHARGING_VOLTS else 'same'
  by_week = []
  for monday in weeks:
    inside = [trip for trip in trips if monday <= trip['day'] < monday + timedelta(weeks=1)]
    volts = [trip['facts']['batteryV'] for trip in inside if trip['facts']['batteryV'] is not None]
    by_week.append({'charging': round(median(volts), 1) if volts else None,
                    'start': min((trip['facts']['batteryStartV'] for trip in inside if trip in started), default=None)})
  return {'charging': round(median(charging[-LAST:]), 1) if charging else None, 'verdict': word, 'start': lows[-1] if lows else None,
          'lowest': lowest and lowest['facts']['batteryStartV'], 'lowestDay': lowest and lowest['day'].isoformat(), 'starts': len(lows), 'weeks': by_week}


def _fluid(trips, weeks) -> dict | None:
  """DEF. The level takes minutes to show a fill-up, so what counts is the highest one after it."""
  known = [trip for trip in trips if trip['facts']['defEnd'] is not None]
  if not known:
    return None
  filled = None
  for before, after in zip([None, *known], known, strict=False):
    start = after['facts']['defStart'] if before is None else before['facts']['defEnd']
    if start is not None and after['facts']['defEnd'] - start >= DEF_FILLED:
      filled = after
  since = known[known.index(filled):] if filled is not None else known
  top = max(since, key=lambda trip: (trip['facts']['defEnd'], trip['day'], trip['counterEnd'] or 0))
  newest, miles = known[-1], None
  used = top['facts']['defEnd'] - newest['facts']['defEnd']
  if used >= DEF_USED and top['counterEnd'] is not None and newest['counterEnd'] is not None:
    miles = round((newest['counterEnd'] - top['counterEnd']) / 10)
  last = {monday: trip['facts']['defEnd'] for monday in weeks for trip in known if monday <= trip['day'] < monday + timedelta(weeks=1)}
  return {'percent': newest['facts']['defEnd'], 'filled': filled and filled['day'].isoformat(), 'used': None if miles is None else used,
          'usedMiles': miles, 'weeks': [last.get(monday) for monday in weeks]}


def _at(trip, key) -> float | None:
  """Where on the counter something happened during a drive."""
  return None if trip['counterStart'] is None or trip['facts'][key] is None else trip['counterStart'] + 10 * trip['facts'][key]


def _filter(trips) -> dict | None:
  known = [trip for trip in trips if trip['facts']['filterEnd'] is not None]
  if not known:
    return None
  cleanings, now = filter_cleanings(trips), known[-1]['counterEnd']
  began = [item['began'] for item in cleanings[-MIN_CLEANINGS:] if item['began'] is not None]
  end = cleanings[-1]['ended'] if cleanings else None
  shown = [{'first': item['first'].isoformat(), 'last': item['last'].isoformat(), **{key: item[key] for key in ('seconds', 'miles', 'drives', 'open')}}
           for item in reversed(cleanings[-CLEANINGS:])]
  return {'step': known[-1]['facts']['filterEnd'], 'cleanings': shown,
          'every': round((began[-1] - began[0]) / 10 / (len(began) - 1)) if len(began) == MIN_CLEANINGS else None,
          'ago': round((now - end) / 10) if now is not None and end is not None and now >= end else None}


def filter_now(load: int | None, state: str | None, counted: tuple[int, bool] | None, odometer: float | None, last: dict | None,
               driven: float | None) -> dict | None:
  """For the Dashboard. counted: minutes of the cleaning that is open, and whether that is all of it. last: _filter() of the drives so far,
  driven: the odometer after them. Miles since the last cleaning only while no other one can hide in drives that weren't read yet."""
  if load is None or state is None:
    return None
  since, usual = None, [round(item['seconds'] / 60) for item in last['cleanings'] if not item['open']][:2] if last else []
  if last is not None and state == NONE and last['ago'] is not None and odometer is not None and driven is not None and \
     0 <= odometer - driven <= UNREAD_MILES and load >= last['step'] - 1:
    since = round(last['ago'] + odometer - driven)
  minutes, all_of_it = counted if counted is not None and state != NONE else (None, True)
  return {'load': load, 'state': state, 'minutes': minutes, 'least': not all_of_it, 'usual': usual, 'since': since}


def health(trips: list[dict], today: date) -> dict:
  weeks, tire_weeks = _weeks(trips, today), _weeks(trips, today, TIRE_WEEKS)
  peaks = {}
  for key in ('horsepowerMax', 'torqueMaxLbFt', 'boostMaxPsi', 'rpmMax'):
    value = lambda trip, key=key: (trip['facts']['whole'] or {}).get(key) if key == 'rpmMax' else trip[key]  # noqa: E731
    top = max((trip for trip in trips if value(trip) is not None), key=lambda trip: (value(trip), trip['day']), default=None)
    peaks[key] = top and {'value': value(top), 'day': top['day'].isoformat()}
  seconds, geared = _sum(trips, 'seconds'), [trip['facts']['whole']['gears'] for trip in trips if trip['facts']['whole'] and trip['facts']['whole']['gears']]
  timed = [trip for trip in trips if trip['idleSeconds'] is not None and trip['seconds']]
  cruised = [trip for trip in trips if trip['cruiseSeconds'] is not None and trip['seconds']]
  return {'weeks': [monday.isoformat() for monday in weeks], 'tireWeeks': [monday.isoformat() for monday in tire_weeks],
          'tires': tires(trips, tire_weeks[0], max(today, trips[-1]['day'])),
          'coolant': _temperature(trips, weeks, 'coolantF', 'coolantMaxF') | {'hotter': HOTTER_F},
          'oilTemperature': _temperature(trips, weeks, 'oilF', 'oilMaxF'),
          'transmission': _temperature(trips, weeks, 'transmissionF', 'transmissionMaxF'), 'oil': _oil(trips), 'battery': _battery(trips, weeks),
          'fluid': _fluid(trips, weeks), 'filter': _filter(trips), 'peaks': peaks,
          'all': {'drives': sum(trip['miles'] >= MIN_DRIVE_MILES for trip in trips), 'miles': round(_sum(trips, 'miles')), 'seconds': round(seconds),
                  'odometer': next((trip['odometer'] for trip in reversed(trips) if trip['odometer'] is not None), None),
                  'idlePercent': round(100 * _sum(timed, 'idleSeconds') / _sum(timed, 'seconds')) if timed else None,
                  'cruisePercent': round(100 * _sum(cruised, 'cruiseSeconds') / _sum(cruised, 'seconds')) if cruised else None,
                  'gears': [round(sum(gear)) for gear in zip(*geared, strict=True)] if geared else None}}


# ---- Prices

class PriceStore(TripStore):
  """What a gallon costs from a day on. Lines are only added; the newest one of a day counts."""
  KEY = 'day'

  @staticmethod
  def parse(line: bytes) -> dict | None:
    value = parse_json(line)
    if value is None or type(value.get('day')) is not str or (price := _limited(value.get('price'), PRICE_LOW, PRICE_HIGH)) is None:
      return None
    try:
      return {'day': date.fromisoformat(value['day']).isoformat(), 'price': price}
    except ValueError:
      return None

  @staticmethod
  def follow(before, record):
    return record


def price_on(prices: list[tuple[date, float]], day: date) -> float | None:
  """prices by day. A new one counts from its day on. The first one also counts for the drives before it: nothing better is known."""
  known = [price for since, price in prices if since <= day]
  return known[-1] if known else prices[0][1] if prices else None


def _cost(trip, prices, gallons) -> float | None:
  price = price_on(prices, trip['day'])
  return None if price is None or gallons is None else gallons * price


def _money(trips, prices, gallons=lambda trip: trip['gallons']) -> float | None:
  costs = [cost for trip in trips if (cost := _cost(trip, prices, gallons(trip))) is not None]
  return round(sum(costs), 2) if costs else None


# ---- Towing log

def _split(trips) -> tuple[float, float, float, float]:
  """Miles and gallons with tow/haul off and on, of the drives that know both."""
  off_miles = off_gallons = on_miles = on_gallons = 0.0
  for trip in trips:
    if trip['gallons'] is None or trip['towMiles'] and (trip['tow'] is None or trip['tow']['gallons'] is None):
      continue
    miles, gallons = (trip['tow']['miles'], trip['tow']['gallons']) if trip['tow'] is not None else (0.0, 0.0)
    on_miles, on_gallons = on_miles + miles, on_gallons + gallons
    off_miles, off_gallons = off_miles + max(0.0, trip['miles'] - miles), off_gallons + max(0.0, trip['gallons'] - gallons)
  return off_miles, off_gallons, on_miles, on_gallons


def with_tow_haul(trips: list[dict]) -> list[dict]:
  return [trip for trip in trips if trip['towMiles'] >= MIN_TOW_MILES]


def towing(trips: list[dict], prices) -> dict:
  towed = with_tow_haul(trips)
  known = [trip['tow'] for trip in towed if trip['tow'] is not None]
  off_miles, off_gallons, on_miles, on_gallons = _split(trips)
  highest = lambda key: max((part[key] for part in known if part[key] is not None), default=None)  # noqa: E731
  rows = []
  for trip in reversed(towed[-LISTED:]):
    tow = trip['tow'] or _part({})
    cost = _cost(trip, prices, tow['gallons'])
    rows.append({'id': trip['id'], 'day': trip['day'].isoformat(), 'time': trip['time'], 'miles': round(trip['towMiles'], 1),
                 'driveMiles': round(trip['miles'], 1),
                 'mpg': _mpg(tow['miles'] or 0, tow['gallons']), 'cost': None if cost is None else round(cost, 2),
                 'averageMph': round(tow['miles'] / tow['seconds'] * 3600) if tow['miles'] and tow['seconds'] else None,
                 **{key: tow[key] for key in ('seconds', 'gallons', 'idleSeconds', 'brakingSeconds', 'hardSeconds', 'gears', 'coolantF', 'outsideF',
                                              'coolantMaxF', 'oilMaxF', 'transmissionMaxF', 'boostMaxPsi', 'torqueMaxLbFt', 'horsepowerMax',
                                              'speedMaxMph')}})
  return {'drives': rows, 'count': len(towed), 'miles': round(sum(trip['towMiles'] for trip in towed), 1), 'mpg': _mpg(on_miles, on_gallons),
          'without': _mpg(off_miles, off_gallons),
          'seconds': round(_sum(known, 'seconds')) if known else None, 'gallons': round(_sum(known, 'gallons'), 1) if known else None,
          'cost': _money(towed, prices, lambda trip: trip['tow'] and trip['tow']['gallons']),
          'brakingSeconds': round(_sum(known, 'brakingSeconds')) if known else None,
          **{key: highest(key) for key in ('coolantMaxF', 'oilMaxF', 'transmissionMaxF', 'boostMaxPsi', 'horsepowerMax', 'torqueMaxLbFt')}}


# ---- Trailers

def _by_speed(own, alone) -> list[dict]:
  steady = lambda part: _mpg(part[0], part[1], MIN_CLASS_MILES)  # noqa: E731
  return [{'from': low, 'to': high, 'miles': round(own[index][0], 1), 'mpg': steady(own[index]), 'alone': steady(alone[index])}
          for index, (low, high) in enumerate(zip(SPEEDS, SPEEDS[1:], strict=False))]


def _per_mile(trips, prices, part) -> dict:
  """Miles, fuel and money. Cents a mile only go by the drives that know their fuel."""
  both = [(trip, part(trip)) for trip in trips if part(trip) is not None and part(trip)['gallons'] is not None and part(trip)['miles']]
  miles, gallons = sum(own['miles'] for _, own in both), sum(own['gallons'] for _, own in both)
  cost = _money([trip for trip, _ in both], prices, lambda trip: part(trip)['gallons'])
  return {'mpg': _mpg(miles, gallons), 'gallons': round(gallons, 1) if both else None, 'cost': cost,
          'cents': round(100 * cost / miles) if cost is not None and miles else None}


def _weight(trips, own, without, behind) -> dict | None:
  return with_last(own, without, last_tow(trips, own, behind))


def trailers(trips: list[dict], prices, names: dict[int, str], behind: dict[str, int | None]) -> dict:
  """Each trailer by itself and next to the truck alone. behind says which one a drive had."""
  towed = with_tow_haul(trips)
  plain = [trip for trip in trips if not trip['towMiles'] and trip['miles'] >= MIN_TOW_MILES and trip['facts']['whole'] is not None]
  alone, without = steady_of(trips, 'steady'), [trip for trip in trips if not trip['towMiles']]
  rows, listed = [], []
  for trip in reversed(towed[-LISTED_TOWED:]):
    if behind[trip['id']] is not None:
      tow = trip['tow'] or _part({})
      cost = _cost(trip, prices, tow['gallons'])
      listed.append({'id': trip['id'], 'trailer': behind[trip['id']], 'day': trip['day'].isoformat(), 'time': trip['time'], 'miles': round(trip['towMiles'], 1),
                     'mpg': _mpg(tow['miles'] or 0, tow['gallons']), 'cost': None if cost is None else round(cost, 2)})
  for trailer, name in names.items():
    own = [trip for trip in towed if behind[trip['id']] == trailer]
    sums = towing(own, prices)
    rows.append({'id': trailer, 'name': name, **{key: sums[key] for key in ('count', 'miles', 'seconds', 'brakingSeconds', 'coolantMaxF', 'oilMaxF',
                                                                          'transmissionMaxF', 'boostMaxPsi', 'horsepowerMax', 'torqueMaxLbFt')},
                 **_per_mile(own, prices, lambda trip: trip['tow']), 'first': own[0]['day'].isoformat() if own else None,
                 'last': own[-1]['day'].isoformat() if own else None, **side([trip['tow'] for trip in own if trip['tow'] is not None]),
                 **against_alone(own, alone), 'speeds': _by_speed(steady_of(own, 'steadyTow'), alone), 'weight': or_none(_weight, trips, own, without, behind)})
  return {'trailers': rows, 'drives': listed, 'needed': {'miles': MIN_STEADY_MILES, 'others': MIN_OTHER_MILES, 'both': MIN_BOTH_MILES},
          'alone': {'count': len(plain), 'miles': round(_sum(plain, 'miles'), 1), **_per_mile(plain, prices, lambda trip: trip),
                    **side([trip['facts']['whole'] for trip in plain])}}


# ---- Fuel

def _period(inside, prices, start, end) -> dict:
  both = [trip for trip in inside if trip['gallons'] is not None]
  return {'start': start.isoformat(), 'end': (end - timedelta(days=1)).isoformat(), 'miles': round(_sum(inside, 'miles'), 1),
          'gallons': round(_sum(both, 'gallons'), 2) if both else None, 'mpg': _mpg(_sum(both, 'miles'), _sum(both, 'gallons')), 'cost': _money(inside, prices),
          'towMiles': round(sum(trip['towMiles'] for trip in inside), 1)}


def _periods(trips, prices, today) -> dict:
  last = max(today, trips[-1]['day'])
  weeks = _weeks(trips, today, PERIODS)
  first = trips[0]['day']
  months = [month for back in reversed(range(PERIODS)) if (month := _months_back(last, back)) >= date(first.year, first.month, 1)]
  result = {}
  for name, starts, end in (('weeks', weeks, weeks[-1] + timedelta(weeks=1)), ('months', months, _months_back(last, -1))):
    result[name] = [_period([trip for trip in trips if start <= trip['day'] < after], prices, start, after)
                    for start, after in zip(starts, [*starts[1:], end], strict=True)]
  return result


def _fills(trips) -> list[dict]:
  """Every fill-up, the oldest first: the drive it was seen in and its place, the counter in tenths of a mile, the gallons this drive had used by then,
  by how much the gauge rose, and where it stood then."""
  fills = []
  before = None
  for index, trip in enumerate(trips):
    facts, seen = trip['facts'], None
    if facts['fill'] is not None and trip['counterStart'] is not None:
      seen = trip['counterStart'] + facts['fill']['miles'] * 10, facts['fill']['used'], facts['fill']['gallons']
      # Only the end of the drive is known: what was used since comes back on top.
      after = None if None in (facts['gaugeEnd'], trip['gallons']) else facts['gaugeEnd'] + (trip['gallons'] - facts['fill']['used']) / COUNTED
    elif None not in (before, facts['gaugeStart'], trip['counterStart']) and facts['gaugeStart'] - before >= FILL_GALLONS:
      seen, after = (trip['counterStart'], 0.0, round(facts['gaugeStart'] - before, 1)), facts['gaugeStart']
    if seen is not None:
      fills.append({'index': index, 'drive': trip['id'], 'counter': seen[0], 'used': seen[1], 'added': seen[2], 'after': after})
    before = facts['gaugeEnd'] if facts['gaugeEnd'] is not None else before
  return fills


def _tanks(trips, prices, pump) -> list[dict]:
  """From one fill-up to the next, newest first; the first entry is the tank being used. pump: what was typed in for a drive's fill-up."""
  fills = _fills(trips)
  if not fills:
    return []
  end = max((trip['counterEnd'] for trip in trips if trip['counterEnd'] is not None), default=None)
  result, share, before = [], counted_per_gallon(trips), None  # before: the engine's count from the fill-up before to this one, and the gauge then
  for number, fill in enumerate(fills):
    index, counter, used = fill['index'], fill['counter'], fill['used']
    following = fills[number + 1] if number + 1 < len(fills) else None
    inside = trips[index:following['index'] + 1 if following else None]
    until = following['counter'] if following else end
    miles = None if until is None else (until - counter) / 10
    first, last = trips[index], inside[-1]
    recorded = _sum(inside, 'miles') - (first['facts']['fill'] or {'miles': 0.0})['miles']
    if following:
      recorded -= last['miles'] - (following['counter'] - last['counterStart']) / 10
    gallons = _sum(inside, 'gallons') - used - (max(0.0, (last['gallons'] or 0.0) - following['used']) if following else 0.0)
    # The fuel of a few miles without a recording is taken as that of the others; with more of them missing it stays unknown.
    complete = miles is not None and miles > 0 and recorded / miles >= .9 and all(trip['gallons'] is not None for trip in inside)
    burned = gallons * miles / recorded if complete else None
    counted = None if before is None or None in (*before, fill['after']) else before[0] + (fill['after'] - before[1]) * share
    before = burned, fill['after']
    result.append({'day': first['day'].isoformat(), 'drive': fill['drive'], 'added': fill['added'], 'pump': pump(fill['drive']),
                   'counted': None if counted is None else round(counted, 1), 'compared': compared(pump(fill['drive']), counted),
                   'miles': None if miles is None else round(miles), 'gallons': None if burned is None else round(burned, 1),
                   'mpg': None if burned is None else _mpg(miles, burned, 20), 'current': following is None,
                   'cost': None if (price := price_on(prices, first['day'])) is None or burned is None else round(burned * price, 2)})
  return result[::-1][:12]


def fuel(trips: list[dict], prices, today: date, pump=lambda drive: None) -> dict:
  both = [trip for trip in trips if trip['gallons'] is not None]
  miles, gallons = _sum(both, 'miles'), _sum(both, 'gallons')
  off_miles, off_gallons, on_miles, on_gallons = _split(trips)

  steady = {'off': [[0.0, 0.0] for _ in SPEEDS[1:]], 'on': [[0.0, 0.0] for _ in SPEEDS[1:]]}
  bands = [[0.0, 0.0, 0] for _ in OUTSIDE_BANDS[1:]]
  for trip in trips:
    facts = trip['facts']
    for key, name in (('steady', 'off'), ('steadyTow', 'on' if trip['tow'] is not None else 'off')):
      for index, (driven, burned) in enumerate(facts[key] or ()):
        steady[name][index][0] += driven
        steady[name][index][1] += burned
    outside = (facts['whole'] or {}).get('outsideF')
    if outside is not None and facts['steady'] is not None and (facts['cleaningSeconds'] or 0) < 60:  # cleaning the exhaust filter burns more
      band = next(index for index, high in enumerate(OUTSIDE_BANDS[1:]) if high is None or outside < high)
      for index in STEADY_CLASSES:
        bands[band][0] += facts['steady'][index][0]
        bands[band][1] += facts['steady'][index][1]
      bands[band][2] += sum(facts['steady'][index][0] for index in STEADY_CLASSES) >= .5

  plain = [trip for trip in both if trip['tow'] is None and not trip['towMiles']]
  lengths = []
  for low, high in zip(LENGTHS, LENGTHS[1:], strict=False):
    inside = [trip for trip in plain if trip['miles'] >= max(low or 0, MIN_DRIVE_MILES) and (high is None or trip['miles'] < high)]
    lengths.append({'from': low, 'to': high, 'drives': len(inside),
                    'mpg': _mpg(_sum(inside, 'miles'), _sum(inside, 'gallons'), MIN_CLASS_MILES) if len(inside) >= MIN_LENGTH_DRIVES else None})

  # What a cold engine burns beyond what the same miles take with a warm one.
  started = [trip for trip in plain if trip['facts']['cold'] is not None and trip['facts']['hot'] is not None and
             trip['coolantStartF'] is not None and trip['coolantStartF'] < COLD_COOLANT_F]
  hot_miles, hot_gallons = (sum(trip['facts']['hot'][index] for trip in plain if trip['facts']['hot'] is not None) for index in (1, 2))
  warm_up = None
  if len(started) >= MIN_WARM_UPS and hot_gallons and hot_miles >= 20:
    cold_miles, cold_gallons = (sum(trip['facts']['cold'][index] for trip in started) for index in (1, 2))
    extra = {trip['id']: max(0.0, trip['facts']['cold'][2] - trip['facts']['cold'][1] * hot_gallons / hot_miles) for trip in started}
    warm_up = {'starts': len(started), 'gallons': round(sum(extra.values()), 2), 'each': round(sum(extra.values()) / len(started), 2),
               'cost': _money(started, prices, lambda trip: extra[trip['id']]), 'seconds': round(median(trip['facts']['cold'][0] for trip in started)),
               'miles': round(median(trip['facts']['cold'][1] for trip in started), 1), 'mpg': _mpg(cold_miles, cold_gallons),
               'warmMpg': _mpg(hot_miles, hot_gallons)}

  tanks = _tanks(trips, prices, pump)
  row = lambda trip: {'id': trip['id'], 'day': trip['day'].isoformat(), 'time': trip['time'], 'miles': round(trip['miles'], 1),  # noqa: E731
                      'mpg': _mpg(trip['miles'], trip['gallons']), 'gallons': None if trip['gallons'] is None else round(trip['gallons'], 2),
                      'cost': None if (cost := _cost(trip, prices, trip['gallons'])) is None else round(cost, 2), 'tow': bool(trip['towMiles'])}
  ranked = sorted((trip for trip in both if trip['miles'] >= MIN_BEST_MILES and trip['gallons']), key=lambda trip: trip['miles'] / trip['gallons'])
  listed = [trip for trip in trips if trip['miles'] >= MIN_DRIVE_MILES]
  idle = [trip for trip in trips if trip['idleSeconds'] is not None]
  idle_gallons = _sum(idle, 'idleGallons') if any(trip['idleGallons'] is not None for trip in idle) else None
  since = max((day for day, _ in prices if day <= max(today, trips[-1]['day'])), default=prices[0][0] if prices else None)
  return {
    'price': {'now': price_on(prices, since), 'since': since.isoformat(), 'first': prices[0][0].isoformat()} if since is not None else None,
    'miles': round(miles, 1), 'gallons': round(gallons, 2) if both else None, 'mpg': _mpg(miles, gallons), 'cost': _money(trips, prices),
    'off': {'miles': round(off_miles, 1), 'mpg': _mpg(off_miles, off_gallons)}, 'on': {'miles': round(on_miles, 1), 'mpg': _mpg(on_miles, on_gallons)},
    **_periods(trips, prices, today), 'tanks': tanks, 'pump': correction(tanks, _mpg(miles, gallons)),
    'speeds': [{'from': low, 'to': high, **{name: {'miles': round(parts[index][0], 1), 'mpg': _mpg(parts[index][0], parts[index][1], MIN_CLASS_MILES)}
                                            for name, parts in steady.items()}}
               for index, (low, high) in enumerate(zip(SPEEDS, SPEEDS[1:], strict=False))],
    'outside': [{'from': low, 'to': high, 'miles': round(part[0]), 'mpg': _mpg(part[0], part[1], MIN_BAND_MILES)}
                for low, high, part in zip(OUTSIDE_BANDS, OUTSIDE_BANDS[1:], bands, strict=False) if part[0] >= MIN_BAND_MILES and part[2] >= MIN_BAND_DRIVES],
    'lengths': lengths, 'warmUp': warm_up,
    'idle': {'seconds': round(_sum(idle, 'idleSeconds')), 'gallons': None if idle_gallons is None else round(idle_gallons, 2),
             'percent': round(100 * idle_gallons / gallons) if gallons and idle_gallons is not None else None,
             'cost': _money(idle, prices, lambda trip: trip['idleGallons'])} if idle else None,
    'best': row(ranked[-1]) if len(ranked) >= 3 else None, 'worst': row(ranked[0]) if len(ranked) >= 3 else None,
    'drives': [row(trip) for trip in reversed(listed[-LISTED:])], 'count': len(listed),
  }


# ---- For the server

ONLY_HERE = {'onlyOnTheComma': True}  # the copy of these pages elsewhere leaves out every answer that says so


class TruckPages:
  NAMES = ('health', 'towing', 'fuel', 'trailers', 'service', 'longtrips', 'checklist', 'coldstarts', 'year', 'hills', 'engine', 'trends', 'routes')
  CHANGES = {'add': {'name'}, 'rename': {'trailer', 'name'}, 'remove': {'trailer'}, 'restore': {'trailer'}, 'now': {'trailer'}, 'drives': {'trailer', 'drives'}}
  SERVICE_CHANGES = {'done': {'job', 'name', 'day', 'time'}, 'add': {'job', 'name', 'day', 'odometer', 'note', 'cost', 'today'},
                     'edit': {'entry', 'name', 'day', 'odometer', 'note', 'cost', 'today', 'before'}, 'remove': {'entry'}, 'restore': {'entry'},
                     'interval': {'job', 'name', 'miles', 'months'}}

  def __init__(self, trips: TripLog, store: Path, clock=time.time):  # noqa: TID251 today's date
    self.trips, self.prices, self.trailers, self.clock = trips, PriceStore(store), Trailers(store.with_name('trailers.jsonl')), clock
    self.services = ServiceLog(store.with_name('service-log.jsonl'))
    self.pump = PumpGallons(store.with_name('pump-gallons.jsonl'))
    self.checklist = Checklist(store.with_name('checklist.jsonl'))
    self.route_names = RouteNames(store.with_name('route-names.jsonl'))
    self.lock = threading.Lock()
    self.kept: int | None = None
    self.by_zone: dict[str, list[dict]] = {}
    self.made: dict[tuple[str, str, date], dict] = {}
    self.averages: dict | None = None  # for the miles left
    self.filter: tuple[dict | None, float | None] | None = None  # the same for the exhaust filter, and the odometer after the last drive
    self.looked = -math.inf
    self.trends_lock = threading.Lock()  # always taken before the other one
    self.slims: dict[str, tuple[str | None, dict]] = {}

  def _prices(self) -> list[tuple[date, float]]:
    return sorted((date.fromisoformat(record['day']), record['price']) for record in self.prices.records.values())

  def page(self, name: str, timezone: str = 'UTC', trip: str | None = None, year: str | None = None) -> dict:
    """trip: the first drive of a long trip. year: for Your year. Raises ValueError for an unknown time zone or no year, KeyError for an unknown page,
    LookupError for an unknown trip or a year without drives."""
    if name not in self.NAMES or trip is not None and name != 'longtrips' or year is not None and name != 'year':
      raise KeyError(name)
    if year is not None and not (len(year) == 4 and year.isascii() and year.isdigit()):
      raise ValueError('Invalid year')
    zone = self.trips._zone(timezone)
    today = datetime.fromtimestamp(self.clock(), UTC).astimezone(zone).date()
    if name == 'trends':
      return self._trends(zone, timezone, today)
    with self.lock:  # one phone after the other: the second one finds the numbers made
      records, state = self._records()
      key = ' '.join(part for part in (name, trip, year) if part is not None), timezone, today
      if key not in self.made:
        if len(self.made) >= 24:  # another day, or phones from other time zones
          self.by_zone, self.made = {}, {}
        if timezone not in self.by_zone:
          self.by_zone[timezone] = drives(records, zone)
        trips = self.by_zone[timezone]
        body = None
        if name == 'service':
          body = service(trips, self.services)  # work can be written down before the first drive is read
        elif name == 'checklist':
          body = self.checklist.page(self.trailers.names(), self.trailers.now())
        elif trips:
          body = (health(trips, today) if name == 'health' else self._fuel(trips, today) if name == 'fuel' else
                  self._year(records, year, zone, today) if name == 'year' else self._routes(trips) if name == 'routes' else
                  self._towing(trips) if name == 'towing' else self._long_trips(trips, trip, zone) if name == 'longtrips' else
                  cold_overview(trips, _weeks(trips, today), COLD_COOLANT_F) if name == 'coldstarts' else
                  self._hills(trips, zone) if name == 'hills' else
                  engine_overview(trips, self.services.entries()) if name == 'engine' else self._trailers(trips))
        self.made[key] = {'since': trips[0]['day'].isoformat() if trips else None, 'until': trips[-1]['day'].isoformat() if trips else None, name: body}
      return state | self.made[key] | (ONLY_HERE if name == 'routes' else {})

  def _records(self) -> tuple[list[dict], dict]:
    """All drives. What was worked out from them goes when there is a new one."""
    kept, records, state = self.trips.drives()
    if kept != self.kept:
      self.by_zone, self.made, self.averages, self.filter, self.kept = {}, {}, None, None, kept
    self.looked = time.monotonic()
    return records, state

  def _averages(self, trips) -> dict:
    if self.averages is None:
      self.averages = averages(trips, self.trailers.behind(with_tow_haul(trips)), self.trailers.names(), self.trailers.now())
    return self.averages

  def miles_left(self, gallons: float | None, tow_haul: bool | None) -> dict | None:
    """For the Dashboard, twice a second while driving: whether there is a new drive is only looked up every few seconds."""
    with self.lock:
      if self.averages is None or time.monotonic() - self.looked >= LOOK_S:
        records, _ = self._records()
        if self.averages is None:
          self._averages(next(iter(self.by_zone.values()), None) or drives(records, ZoneInfo('UTC')))
      return left(gallons, self.averages, tow_haul)

  def filter_now(self, load, state, counted, odometer: float | None) -> dict | None:
    """For the Dashboard's page Truck, like the miles left."""
    with self.lock:
      if self.filter is None or time.monotonic() - self.looked >= LOOK_S:
        records, _ = self._records()
        if self.filter is None:
          trips = next(iter(self.by_zone.values()), None) or drives(records, ZoneInfo('UTC'))
          self.filter = _filter(trips), next((trip['odometer'] for trip in reversed(trips) if trip['odometer'] is not None), None)
      return filter_now(load, state, counted, odometer, *self.filter)

  def _fuel(self, trips, today) -> dict:
    """With the miles left after the newest drive that knows its tank."""
    last = next((trip for trip in reversed(trips) if trip['facts']['gaugeEnd'] is not None), None)
    found = left(last['facts']['gaugeEnd'], self._averages(trips)) if last is not None else None
    return fuel(trips, self._prices(), today, self.pump.of) | {'range': None if found is None else found | {'day': last['day'].isoformat()}}

  def _trailers(self, trips) -> dict:
    return trailers(trips, self._prices(), self.trailers.names(), self.trailers.behind(with_tow_haul(trips)))

  def _long_trips(self, trips, chosen, zone) -> dict:
    names, behind, prices = self.trailers.names(), self.trailers.behind(with_tow_haul(trips)), self._prices()
    return overview(trips, chosen, zone, mpg=_mpg, money=lambda drives: _money(drives, prices), split=_split,
                    trailer=lambda trip: names.get(behind.get(trip['id'])))

  def _hills(self, trips, zone) -> dict:
    names, behind = self.trailers.names(), self.trailers.behind(with_tow_haul(trips))
    return hills_overview(trips, zone, lambda trip: names.get(behind.get(trip['id'])))

  def _trends(self, zone, timezone, today) -> dict:
    """All drives there are, not only the newest. With years of them that takes seconds, so it is worked out without the lock: no other page waits."""
    key = 'trends', timezone, today
    with self.trends_lock:  # one phone after the other, also here
      with self.lock:
        records, state = self._records()
        kept, log = self.kept, self.services.still()
        found = self.made.get(key)
      if found is None:
        trips = self._slims(records, zone)
        found = {'since': trips[0]['day'].isoformat() if trips else None, 'until': trips[-1]['day'].isoformat() if trips else None,
                 'trends': trends_overview(trips, work_done(trips, log), COLD_COOLANT_F, today)}
        with self.lock:
          if kept == self.kept and log.store.records == self.services.store.records:  # else this is an old one already
            self.made = {old: value for old, value in self.made.items() if old[0] != 'trends' or old[2] == today} | {key: found}
    return state | found

  def _slims(self, records, zone) -> list[dict]:
    """The little that Trends needs of every drive, the oldest first. Reading a drive takes the time, so that is done once, until it is written again."""
    found, trips = {}, []
    for trip in _placed(records):
      name, text = trip['routeId'], trip['truck']
      known, moment = self.slims.get(name), datetime.fromtimestamp(trip['when'], zone)
      if known is None or known[0] is not text:  # the same text as long as nobody has written the drive again
        known = text, slim(_read(trip, moment))
      found[name] = known
      trips.append(known[1] | _when(trip, moment) | {key: trip[key] for key in PLACED})
    self.slims = found
    return trips

  def _year(self, records, chosen, zone, today) -> dict | None:
    prices = self._prices()
    return year_overview(records, None if chosen is None else int(chosen), zone, today, drives, mpg=_mpg, money=lambda trips: _money(trips, prices),
                         fills=_fills)

  def _routes(self, trips) -> dict:
    return routes_overview(trips, self.trips.forms(), self.route_names.newest_first(), _mpg)

  def route(self, payload) -> dict:
    """The owner's own name of a route, or none. before: what the phone showed. Errors never have a name in them."""
    if type(payload) is not dict or set(payload) != {'route', 'name', 'before'}:
      raise ValueError('Invalid change')
    name = None if payload['name'] is None else valid_name(payload['name'])
    with self.lock:
      records, _ = self._records()
      body = self._routes(next(iter(self.by_zone.values()), None) or drives(records, ZoneInfo('UTC')))
      route = next((route for card in body['cards'] for route in card if any(trip['id'] == payload['route'] for trip in route['trips'])), None)
      if route is None:
        raise ValueError("This route isn't on the page any more")
      if name != route['name']:  # else sent once more
        if payload['before'] != route['name']:
          raise ValueError('This has changed since you opened it')
        self.route_names.give(payload['route'], name)
      self.made = {key: value for key, value in self.made.items() if key[0] != 'routes'}
    return {'saved': True} | ONLY_HERE

  def _towing(self, trips) -> dict:
    result, own = towing(trips, self._prices()), self._trailers(trips)
    behind = {drive['id']: drive['trailer'] for drive in own['drives']}
    return result | {'drives': [drive | {'trailer': behind.get(drive['id'])} for drive in result['drives']], 'now': self.trailers.now(),
                     'engine': side_by_side(trips), 'weight': or_none(self._last_weight, trips, behind),
                     'trailers': [{key: trailer[key] for key in ('id', 'name', 'count', 'miles', 'mpg', 'last')} for trailer in own['trailers']]}

  def _last_weight(self, trips, behind) -> dict | None:
    last = last_tow(trips, with_tow_haul(trips), behind)
    weight = with_last(last, [trip for trip in trips if not trip['towMiles']], last)
    return weight and weight | {'day': last[-1]['day'].isoformat(), 'behind': behind.get(last[-1]['id'])}

  def trailer(self, payload, odometer: float | None = None) -> dict:
    """One change around the trailers. odometer is what the truck shows right now, if it is on. Errors never have a name in them."""
    action = payload.get('action') if type(payload) is dict else None
    if type(action) is not str or action not in self.CHANGES or set(payload) != self.CHANGES[action] | {'action'}:
      raise ValueError('Invalid change')
    with self.lock:
      result = {'saved': True}
      if action == 'add':
        result['trailer'] = self.trailers.add(payload['name'])
      elif action == 'rename':
        self.trailers.rename(payload['trailer'], payload['name'])
      elif action in ('remove', 'restore'):
        getattr(self.trailers, action)(payload['trailer'])
      else:
        _, records, _ = self.trips.drives()
        if action == 'drives':
          self.trailers.give(payload['drives'], payload['trailer'], {record['routeId'] for record in records})
        else:
          # The comma's clock can be weeks behind until GPS sets it.
          newest = max((trip['when'] + (trip['seconds'] or 0) for trip in _dated(records)), default=0)
          self.trailers.choose(payload['trailer'], max(self.clock(), newest), odometer)
      self.made = {key: value for key, value in self.made.items() if key[0].split()[0] not in ('towing', 'trailers', 'longtrips', 'fuel', 'checklist', 'hills')}
      self.averages = None
    return result

  def service(self, payload, odometer: float | None = None) -> dict:
    """One change in the service log. odometer as for a trailer. Errors never have a name or a note in them."""
    action = payload.get('action') if type(payload) is dict else None
    if type(action) is not str or action not in self.SERVICE_CHANGES or set(payload) != self.SERVICE_CHANGES[action] | {'action'}:
      raise ValueError('Invalid change')
    with self.lock:
      if action in ('remove', 'restore'):
        entry = getattr(self.services, action)(payload['entry'])
      elif action == 'interval':
        entry = self.services.set_interval(self.services.work(payload['job'], payload['name']), valid_interval(payload['miles'], payload['months']))
      elif action == 'done':
        entry = self.services.done(self.services.work(payload['job'], payload['name']), valid_day(payload['day']), odometer,
                                   valid_time(payload['time'], payload['day']))
      else:
        content = (valid_day(payload['day'], date.fromisoformat(valid_day(payload['today']))), valid_miles(payload['odometer'], odometer),
                   valid_note(payload['note']), valid_cost(payload['cost']))
        if action == 'add':
          entry = self.services.add(self.services.work(payload['job'], payload['name']), *content)
        else:
          entry = self.services.edit(payload['entry'], payload['name'], *content, payload['before'])
      self.made = {key: value for key, value in self.made.items() if key[0] not in ('service', 'engine', 'trends')}  # a repair starts a line of Engine anew
    return {'saved': True, 'entry': entry}

  def check(self, payload) -> dict:
    """One change of the trailer checklist, or the taps a phone has kept."""
    with self.lock:
      result = self.checklist.change(payload, self.trailers.names())
      self.made = {key: value for key, value in self.made.items() if key[0] != 'checklist'}
    return result

  def pumped(self, payload) -> dict:
    """What the pump showed at one fill-up, or null to take it back."""
    if type(payload) is not dict or set(payload) != {'drive', 'gallons', 'before'}:
      raise ValueError('Invalid change')
    with self.lock:
      records, _ = self._records()
      trips = next(iter(self.by_zone.values()), None) or drives(records, ZoneInfo('UTC'))
      self.pump.change(payload['drive'], payload['gallons'], payload['before'], lambda: {fill['drive'] for fill in _fills(trips)})
      self.made = {key: value for key, value in self.made.items() if key[0] != 'fuel'}
    return {'saved': True}

  def price(self, payload) -> dict:
    """A new price counts from today on. The comma's clock can be behind until GPS sets it, but today isn't before the newest drive.
    It also replaces prices of later days: those were typed in while the clock was ahead, or in a time zone where it was tomorrow."""
    if type(payload) is not dict or set(payload) != {'price', 'timezone'}:
      raise ValueError('Invalid price')
    zone = self.trips._zone(payload['timezone'])
    price = _limited(payload['price'], PRICE_LOW, PRICE_HIGH)
    if price is None or not math.isfinite(price):
      raise ValueError(f'Use a price from ${PRICE_LOW:.2f} to ${PRICE_HIGH:.0f}')
    today = datetime.fromtimestamp(self.clock(), UTC).astimezone(zone).date()
    with self.lock:
      _, records, _ = self.trips.drives()
      newest = max((trip['when'] for trip in _dated(records)), default=None)
      if newest is not None:
        today = max(today, datetime.fromtimestamp(newest, zone).date())
      for day in [today, *(day for day, _ in self._prices() if day > today)]:
        self.prices.append({'day': day.isoformat(), 'price': round(price, 3)})
      self.made = {key: value for key, value in self.made.items() if key[0] == 'health'}
    return {'saved': True, 'since': today.isoformat()}
