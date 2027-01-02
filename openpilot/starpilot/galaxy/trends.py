"""The page Trends: what can wear on this truck, seen over months and years, with the work from the Service log on the same line of time.
Only for looking: nothing here ever alerts. Nothing is compared with numbers from elsewhere.

Truck health shows today, Engine the last ten drives against the first ones. Here is the slow part, and only values that can show one: each comes from
moments that are alike, and what is known to move it besides wear is taken out. What 93 drives of seven weeks say about them (week: by how much the
middle of a week scatters with nothing changed):
- Oil pressure at 1,600 to 1,800 rpm: falls by .022 for each degree of the oil and rises by .7 for 100 rpm, both measured inside of twelve drives
  (8,300 half seconds). Whoever drives 75 to 85 mph instead of 65 to 75 is at the upper end of these rpm, .8 higher. With both taken out a week
  scatters by .1%, without by .3. Old oil can be thinner by about 1% than fresh oil, so less than that isn't told. Its unit isn't proven, so the page
  shows it in percent of the first drives.
- Coolant: .09 degrees for each degree outside (a week .6 F). Drives with tow/haul were 2.9 F warmer, so they don't count.
- Fuel to warm up: see cold_starts (1%). Faster drives took a little more, .0005 gal for each mph of their average, and that is taken out.
- mpg at a steady 65 to 85: .43% for each foot that a mile climbs, over the whole drive. That is also what the weight of the truck makes, worked out by
  hand. Shown as if the road were level, a drive scatters by 7% instead of 12 and a week by 2.4%. The rest is wind.
- Battery: the lowest value before it charges, with the heater on, falls with the hours it stood: 12.5 V - .3 x ln(hours), within .1 V from 6 to 68
  hours. So it is shown as if the truck always had stood for a day. The truck counts no more than 68 hours, after that it isn't known.
- Turbo speed .2%, charge cooler 1%, injection 33 psi, converter .3 rpm, line pressure .1%, exhaust filter when empty 4%: see truck_engine. The turbo
  was .3 to .5% faster or slower with much fast driving or tow/haul, so less than that isn't told.
- Shift time 1.2%: see truck_shifts.
- The shakes of wheels and driveshaft 9%, with their speed taken out: see truck_shakes. Roughness of the road, temperature and tire pressure explain
  nothing of what is left. Weeks beside each other are alike: the wheels' first four were 10% above the middle and the next four 9% below it, the driveshaft
  the other way round, and nobody knows why. So nine weeks don't say how far they wander in years, and they have a rule of their own, see WANDERS. It was
  tried on made-up histories of three years that wander as slowly and as far as these weeks allow. In one of ten a change was told with nothing changed, and
  a third more was told in seven of ten within a year. How it is in earnest shows when there are years of drives.
Left out, because nothing slow would show: temperatures of the oil and the transmission (5 to 9 F from drive to drive, by how it is driven), fuel while
idling (19%), charging (the truck sets it by the battery and the cold), the DEF pump (held at 72.5 psi until it can't), DEF for a gallon of fuel (whole
percents). Compressor, vanes, fresh air and exhaust pressure say the same as the turbo's speed, less clearly: they stay on Engine.

The weather moves several of these. The page works out by itself how far each value follows the temperature outside and takes that out once it is
certain. What the weather could still do is added to the change that is needed, here and before and after a repair. That only knows a straight line:
what begins at some temperature, like a fan, can be told as a change until a year with all its seasons is there.
What was wrong before the first weeks, or grew in them by less than what shows, belongs to what everything is compared with and can't be seen.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from datetime import date, timedelta
import math
import re
from statistics import median

from openpilot.starpilot.galaxy.cold_starts import LONGEST_STAND, starts
from openpilot.starpilot.galaxy.engine import empty
from openpilot.starpilot.galaxy.filter_live import filter_cleanings
from openpilot.starpilot.galaxy.trailers import _same
from openpilot.starpilot.galaxy.truck_shakes import ENOUGH, LEAST


# For each line: the least change worth a word, by how much the middle of a week scatters (both in its unit, see above), and digits.
LINES = {'oil': (.8, .12, 2), 'coolant': (1.0, .6, 1), 'warmup': (.005, .003, 3), 'economy': (.3, .5, 1),
         'turbo': (.5, .16, 2), 'cooler': (1.0, .9, 1), 'rail': (40, 35, 0), 'filter': (.03, .027, 3), 'cleanings': (20, 30, 0),
         'line': (1.0, .2, 1), 'converter': (1.5, .3, 1), 'shifting': (.01, .006, 3),
         'battery': (.1, .07, 2), 'wheels': (.3, .5, 2), 'shaft': (10, 16, 1)}
# These wander by themselves for weeks, however many drives there are, and nobody knows yet how far over the years. So for them a change also has to be this
# part of what it was before, their scatter is measured on longer stretches too, nothing is compared before these are known, and only "more" is told: less is
# never wear. Before and after an entry in the Service log both are, and these few weeks wander less.
WANDERS, WANDERS_AROUND = {'wheels': .35, 'shaft': .35}, .25
STRETCHES, MIN_STEPS, WANDER_DAYS = (4, 8, 13), 4, 39 * 7  # in weeks; of them
# An entry in the Service log with one of these names starts a line anew, as on Engine: a new part isn't compared with the old one. The page names the first.
# Not "Coolant": that is a usual job in the Service log, and new coolant doesn't change how warm the engine gets.
ENTRIES = {'oil': ('Oil pressure',), 'coolant': ('Thermostat',), 'warmup': ('Fuel to warm up',), 'economy': ('Mpg at speed',), 'turbo': ('Turbo speed',),
           'cooler': ('Charge cooler',), 'rail': ('Injection',), 'filter': ('Exhaust filter', 'Exhaust filter, empty'),
           'cleanings': ('Exhaust filter', 'Between cleanings'), 'line': ('Transmission', 'Transmission pressure'),
           'converter': ('Converter', 'Converter slip'), 'battery': ('Battery', 'Battery before charging'), 'shifting': ('Transmission', 'Shift time'),
           'wheels': ('Tires balanced', 'Wheel shake'), 'shaft': ('Driveshaft', 'Driveshaft shake')}
# For some also whatever has such words in it, as people write them. Not when it was only looked at or greased.
SHAFT = r'\bdrive[ -]?shafts?\b|\bu[ -]?joints?\b|\buniversal joints?\b'
WORDS = {'wheels': rf'(?:(?=.*\b(?:tires?|wheels?)\b)|(?!.*(?:{SHAFT}))).*\b(?:re)?balanc(?:e|ed|ing)\b|.*\bnew tires\b|.*\btires replaced\b',
         'shaft': rf'.*(?:{SHAFT})',
         'shifting': r'(?=.*\btrans(?:mission)?\b).*\b(?:fluid|filters?|new|(?:servic|flush|rebuil|replac|repair|overhaul)\w*)\b'}
LOOKED, DONE = r'\b(?:check|inspect|greas|lub)', r'\b(?:new|(?:balanc|servic|flush|rebuil|replac|repair|chang)\w*)\b'
ROTATED = r'\brotat(?:e|ed|ion|ing)\b'  # puts other wheels near the comma. The wheels' line goes on and names the last one
OIL_PER_F, SAME_OIL_F, OIL_FAST, SAME_FAST, FAST_MILES = .022, 190, .8, .5, 1.0
COOLANT_PER_F, SAME_OUTSIDE_F = .09, 45
WARMUP_PER_MPH, SAME_MPH = .0005, 40
STOOD_MINUTES, VOLTS_PER_LOG_HOUR, SAME_STAND_HOURS = 360, .30, 24
MIN_SHIFTS, USUAL_SHIFT_S = 8, .5  # the usual shift of each pair of gears takes .37 to .62 s
ECONOMY_CLASSES, ECONOMY_MILES, PER_FOOT = (4, 5), 3.0, .0043  # of truck_facts.SPEEDS: 65 to 85 mph

# The last drives against the first ones: a third of all the time each, at most three months and a year. So in the long run a year with all its seasons
# stays what everything is compared with.
LAST_DAYS, FIRST_DAYS = 91, 365
MIN_VALUES, MIN_WEEKS, FEW = 5, 2, {'cleanings': 3}  # in each of the two
# The first ones are looked for week after week, as the drives came in: what was told different at that time never becomes a part of them.
LOOK_DAYS = 7
# A change is told when it is so many times what two such windows differ by chance.
CERTAIN = 3.3
SLOPE_CERTAIN, TOGETHER = 4.0, 1.5  # drives of one week are more alike than others, so a slope is less certain than it looks
MIN_FOR_WEATHER, MIN_DEGREES, SEASON_DAYS = 12, 10, 91
# What the page says would show: half more than it takes, because the next drives scatter, too. Tried on these very drives, and made larger until it is told.
ROOM, LARGER, TRIES = 1.5, 1.25, 8
# No value any more: so many drives without one, and twice as many as ever before in a row.
SILENT_DRIVES, LONGER_THAN_EVER = 20, 2
# One dot for a week in the first months, then for a month, then for a quarter.
WEEKLY_DAYS, MONTHLY_DAYS = 16 * 7, 4 * 365
AROUND_DAYS, MARKS = 60, 60
# A single drive that was read weeks before the others would stretch the page over months without any. So it begins where so many follow in four weeks.
FOLLOWING, FOLLOWING_DAYS = 10, 28
ONE_DAY = timedelta(days=1)


# ---- What a drive adds

# What a drive only gets from where it stands in the trip log, or what costs nothing to read once more
PLACED = ('when', 'miles', 'seconds', 'counterStart', 'counterEnd', 'odometer', 'shift', 'coolantStartF')


def slim(trip: dict) -> dict:
  """The little of a drive that is needed here, 3 kB. So it can be kept of years of drives, and none has to be read again for one more."""
  facts, whole = trip['facts'], trip['facts']['whole'] or {}
  kept = {key: facts[key] for key in ('cleaningSeconds', 'cleaningMiles', 'cleaningFrom', 'cleaningUntil', 'filterStart', 'filterEnd', 'coolantF',
                                      'oilF', 'oilCruise', 'batteryStartV', 'parkedMinutes', 'outsideStartF', 'cold', 'hot', 'warming', 'steady',
                                      'oilMiles', 'oilLife', 'oilHours', 'wheels', 'shaft', 'shifting', 'raced')}
  kept |= {'climb': facts['rise'] / trip['miles'] if facts['rise'] is not None and trip['miles'] else None,
           'whole': {key: whole.get(key) for key in ('outsideF', 'coolantMaxF')}, 'engine': facts['engine'] and facts['engine']['systems']}
  return {key: trip[key] for key in ('id', 'day', 'time', 'towMiles', *PLACED)} | {'facts': kept}


def parse_rise(course) -> float | None:
  """How many feet higher the drive ended than it began, out of truck_course's result."""
  points = course.get('points') if isinstance(course, dict) else None
  last = points[-1] if isinstance(points, list) and points else None
  ends = (course.get('startFeet'), last[1]) if isinstance(last, list) and len(last) == 5 else (None,)
  return ends[1] - ends[0] if all(type(feet) in (int, float) and -2000 <= feet <= 30_000 for feet in ends) else None


def _part(value, low: float, high: float) -> float | None:
  return value if type(value) in (int, float) and low <= value <= high else None


def parse_shakes(value) -> dict:
  """Both sizes out of truck_shakes' result, None for what didn't stand out. If the wheels don't, what was listened to wasn't the wheels' turns, and the
  driveshaft is none either."""
  found = dict.fromkeys(LEAST)
  if isinstance(value, dict) and (_part(value.get('stretches'), 0, 1e6) or 0) >= ENOUGH:
    for name, least in LEAST.items():
      item = value.get(name)
      if not isinstance(item, list) or len(item) != 2 or _part(item[0], 0, 1e4) is None or _part(item[1], least, 1e6) is None:
        break
      found[name] = item[0]
  return found


def parse_shifts(value) -> dict:
  """Out of truck_shifts' result: seconds of an upshift, as if the truck always shifted alike, and in how many of all upshifts the engine raced."""
  value = value if isinstance(value, dict) else {}
  percent, raced, ups = _part(value.get('wait'), 20, 1000), value.get('raced'), value.get('ups')
  return {'shifting': percent / 100 * USUAL_SHIFT_S if percent is not None and (_part(value.get('shifts'), 0, 1e6) or 0) >= MIN_SHIFTS else None,
          'raced': [raced, ups] if type(raced) is type(ups) is int and 0 <= raced <= ups <= 1e6 else None}


def _economy(facts) -> float | None:
  miles, gallons = (sum(facts['steady'][index][part] for index in ECONOMY_CLASSES) if facts['steady'] is not None else 0 for part in (0, 1))
  climb = facts['climb']
  known = climb is not None and miles >= ECONOMY_MILES and gallons and not facts['cleaningSeconds']
  return miles / gallons * (1 + PER_FOOT * climb) if known else None


def _oil(facts) -> float | None:
  """As if the oil were always as warm, and half of the miles always at 75 to 85 mph."""
  slow, fast = (facts['steady'][index][0] for index in ECONOMY_CLASSES) if facts['steady'] is not None else (0, 0)
  return None if facts['oilCruise'] is None or facts['oilF'] is None or slow + fast < FAST_MILES else \
    facts['oilCruise'] + OIL_PER_F * (facts['oilF'] - SAME_OIL_F) - OIL_FAST * (fast / (slow + fast) - SAME_FAST)


def _stood(facts) -> float | None:
  volts, minutes = facts['batteryStartV'], facts['parkedMinutes']
  # Over 12.2 V it charges already, see cold_starts
  return None if volts is None or volts > 12.2 or minutes is None or not STOOD_MINUTES <= minutes < LONGEST_STAND else \
    volts + VOLTS_PER_LOG_HOUR * math.log(minutes / 60 / SAME_STAND_HOURS)


def values(trips: list[dict], cold_f: float) -> dict[str, list[tuple]]:
  """Day, value, temperature outside and miles of every drive that says something about a line, the oldest first. trips: slim ones."""
  found: dict[str, list[tuple]] = {name: [] for name in LINES}
  warm = {start['id']: start['same'] for start in starts(trips, cold_f) if start['same'] is not None}
  for trip in trips:
    facts = trip['facts']
    engine, outside = facts['engine'] or {}, facts['whole']['outsideF']
    coolant = None if trip['towMiles'] else facts['coolantF']
    own = {'oil': _oil(facts), 'coolant': None if coolant is None or outside is None else coolant - COOLANT_PER_F * (outside - SAME_OUTSIDE_F),
           'warmup': None if trip['id'] not in warm or not trip['seconds'] else
                     warm[trip['id']] - WARMUP_PER_MPH * (trip['miles'] / trip['seconds'] * 3600 - SAME_MPH),
           'economy': _economy(facts), 'battery': _stood(facts), **{name: facts[name] for name in ('wheels', 'shaft', 'shifting')},
           'filter': engine.get('filter') if empty(trip) else None, **{name: engine.get(name) for name in ('turbo', 'cooler', 'rail', 'line', 'converter')}}
    for name, value in own.items():
      if value is not None:
        found[name].append((trip['day'], value, facts['outsideStartF'] if outside is None or name == 'battery' else outside, trip['odometer']))
  # How far it came from the end of one cleaning to the begin of the next. With a cleaning that nobody saw in between this would be too much.
  cleanings = filter_cleanings(trips)
  for before, after in zip(cleanings, cleanings[1:], strict=False):
    if before['ended'] is not None and after['began'] is not None and after['began'] > before['ended']:
      found['cleanings'].append((after['first'], (after['began'] - before['ended']) / 10, None, _odometer_on(trips, after['first'])))
  return found


def _odometer_on(trips, day) -> int | None:
  return next((trip['odometer'] for trip in reversed(trips) if trip['day'] <= day and trip['odometer'] is not None), None)


# ---- Weather, and whether something changed

def weather(points: list[tuple]) -> tuple[float, float]:
  """How far a value follows a degree outside, and how much more or less than that it can be at most. The first is zero until it is certain.
  Only inside of each three months, and next to a steady change: so neither wear nor a fault that came in spring is taken for the summer."""
  known = [(day.toordinal(), outside, value) for day, value, outside, _ in points if outside is not None]
  if len(known) < MIN_FOR_WEATHER or max(item[1] for item in known) - min(item[1] for item in known) < MIN_DEGREES:
    return 0.0, math.inf
  seasons: dict[int, list[tuple]] = {}
  for item in known:
    seasons.setdefault((item[0] - known[0][0]) // SEASON_DAYS, []).append(item)
  tt = xx = yy = tx = ty = xy = 0.0
  for own in seasons.values():
    at, degrees, level = (sum(column) / len(own) for column in zip(*own, strict=True))
    for t, x, y in own:
      t, x, y = t - at, x - degrees, y - level
      tt, xx, yy, tx, ty, xy = tt + t * t, xx + x * x, yy + y * y, tx + t * x, ty + t * y, xy + x * y
  apart, free = tt * xx - tx * tx, len(known) - len(seasons) - 2
  if free < 1 or apart <= 1e-6 * tt * xx:  # it got colder exactly as time went by: nobody can tell the two apart
    return 0.0, math.inf
  slope, change = (xy * tt - ty * tx) / apart, (ty * xx - xy * tx) / apart
  rest = max(0.0, yy - slope * xy - change * ty)
  error = math.sqrt(rest / free * tt / apart) * TOGETHER
  return (slope, CERTAIN * error) if abs(slope) > SLOPE_CERTAIN * error else (0.0, abs(slope) + 2 * error)


def as_if(points: list[tuple]) -> tuple[list[tuple], float, float]:
  """The values as if it always were as warm outside. A drive that doesn't know how warm it was can't be made alike. And what weather() says."""
  slope, unsure = weather(points)
  return [(day, value - slope * (outside - SAME_OUTSIDE_F), outside, miles)
          for day, value, outside, miles in points if outside is not None] if slope else points, slope, unsure


def _weeks(points) -> int:
  return len({point[0].toordinal() // 7 for point in points})


def _by_week(points) -> dict[int, list[float]]:
  found: dict[int, list[float]] = {}
  for day, value, *_ in points:
    found.setdefault(day.toordinal() // 7, []).append(value)
  return found


def week_scatter(points) -> float:
  """By how much the middle of a week differs from that of the next one. A slow change or one step doesn't make it more."""
  weeks = [own for _, own in sorted(_by_week(points).items())]
  middles = [median(own) for own in weeks if len(own) >= 2]
  if len(middles) <= 5:  # one value a week at most, like the cleanings
    middles = [median(own) for own in weeks]
  steps = [abs(after - before) for before, after in zip(middles, middles[1:], strict=False)]
  return median(steps) * 1.4826 / math.sqrt(2) if len(steps) >= 5 else 0.0


def stretch_scatter(*parts: list[tuple]) -> float:
  """What week_scatter would be if weeks beside each other were no more alike than others: out of how much the middles of longer stretches differ from the next
  one. Without the largest step, that may be a real change. parts: from before and after a repair, between them there is no step."""
  found = 0.0
  for weeks in STRETCHES:
    steps: list[float] = []
    for points in parts:
      groups: dict[int, list[float]] = {}
      for day, value, *_ in points:
        groups.setdefault((day - points[0][0]).days // (7 * weeks), []).append(value)
      middles = [median(own) for _, own in sorted(groups.items()) if len(own) >= 3]
      steps += [abs(after - before) for before, after in zip(middles, middles[1:], strict=False)]
    steps = sorted(steps)[:-1]
    if len(steps) >= MIN_STEPS:
      found = max(found, math.sqrt(sum(step * step for step in steps) / len(steps) / 2 * weeks))
  return found


def chance(one, other, week) -> float:
  """What the middles of two stretches can differ by with nothing changed."""
  return CERTAIN * week * math.sqrt(1 / _weeks(one) + 1 / _weeks(other))


def windows(begin: date, now: date) -> tuple[date, date]:
  """Up to which day the first drives go, and from which day on the last ones. now: the truck's last drive, whether it had a value or not."""
  third = (now - begin).days // 3
  return begin + timedelta(days=min(FIRST_DAYS, third)), now - timedelta(days=min(LAST_DAYS, third))


def differ(one: list[tuple], other: list[tuple], least: float, week: float, unsure: float, wanders: float = 0.0) -> dict:
  """Two stretches of drives: their middles, and how much it takes until neither chance nor the weather can make the difference. wanders: see WANDERS."""
  outside = [[point[2] for point in own if point[2] is not None] for own in (one, other)]
  warmer = median(outside[1]) - median(outside[0]) if all(outside) else 0.0
  by_chance, by_weather = chance(one, other, week), abs(warmer) * unsure if warmer else 0.0
  before, now = median(point[1] for point in one), median(point[1] for point in other)
  takes = max(least, by_chance + by_weather, wanders * before)
  return {'before': before, 'now': now, 'change': now - before, 'takes': takes, 'warmer': warmer, 'weather': by_weather > by_chance,
          'verdict': 'same' if abs(now - before) < takes else 'more' if now > before else 'less'}


def enough(own: list[tuple], needed: int = MIN_VALUES) -> bool:
  return len(own) >= needed and _weeks(own) >= MIN_WEEKS


def sides(points: list[tuple], now: date, least: float, week: float, unsure: float, needed: int = MIN_VALUES,
          wanders: float = 0.0) -> tuple[list[tuple], list[tuple]]:
  """The first drives and the last ones. What was told different when it was new is none of the first ones, however long ago that is. Else a fault of the
  first months would be most of them after a year or two, and "no change" again. points: with the weather taken out."""
  if not points:
    return [], []
  days, begin, counts, changed = [point[0] for point in points], points[0][0], [True] * len(points), ('more',) if wanders else ('more', 'less')

  def two(at: date):
    until, since = windows(begin, at)
    last = slice(bisect_left(days, since), bisect_right(days, at))
    return [point for point, own in zip(points[:bisect_right(days, until)], counts, strict=False) if own], last

  # Later looks can't change any more which drives are the first ones.
  for number in range(1, (min((now - begin).days, FIRST_DAYS + LAST_DAYS + LOOK_DAYS) - 1) // LOOK_DAYS + 1):
    first, last = two(begin + timedelta(days=number * LOOK_DAYS))
    if enough(first, needed) and enough(points[last], needed) and differ(first, points[last], least, week, unsure, wanders)['verdict'] in changed:
      counts[last] = [False] * (last.stop - last.start)
  first, last = two(now)
  return first, points[last]


def lasting(points: list[tuple], first: list[tuple], last: list[tuple], least: float, scatter: float, size: float, wanders: float = 0.0,
            earlier: list[tuple] = (), now: date | None = None) -> float | None:
  """How large a change has to be that the page would tell, if it had been there in all of the last drives: tried with these drives, up and down.
  points: as they are, with the weather in them. wanders: see WANDERS, and earlier: the drives before an entry in the Service log that count for it."""
  since, before, after = last[0][0], {point[0] for point in first}, last[-1][0]

  def told(by: float) -> bool:
    same, _, unsure = as_if([(day, value + by, *more) if day >= since else (day, value, *more) for day, value, *more in points])
    one, other = [point for point in same if point[0] in before], [point for point in same if since <= point[0] <= after]
    week = max(scatter, week_scatter(same), stretch_scatter(earlier, same) if wanders else 0.0)
    if wanders:  # the change itself makes this scatter larger, and with it other drives can be the first ones
      one, other = sides(same, now, least, week, unsure, wanders=wanders)
    return bool(one and other) and differ(one, other, least, week, unsure, wanders)['verdict'] == ('more' if by > 0 else 'less')

  for _ in range(TRIES):
    if told(size) and told(-size):
      return size
    size *= LARGER
  return None


def silent(points: list[tuple], driven: list[date], since: date) -> bool:
  """Whether a value doesn't come any more. driven: the day of each drive, also of those without it. since: from when on the last drives count."""
  places = [bisect_right(driven, point[0]) for point in points]
  longest = max(after - before for before, after in zip([0, *places], places, strict=False))
  return points[-1][0] < since or len(driven) - places[-1] > max(SILENT_DRIVES, LONGER_THAN_EVER * longest)


def silent_since(day: date, points: list[tuple], driven: list[date]) -> bool:
  """The same after an entry in the Service log: only the drives since then count, or since the last value after it. Before there are any, a value can't
  be missed. points: one of them is at least as old as the entry."""
  before = [point for point in points if point[0] <= day]
  places = [bisect_right(driven, point[0]) for point in before]
  longest = max(after - earlier for earlier, after in zip([0, *places], places, strict=False))
  return len(driven) - bisect_right(driven, max(day, points[-1][0])) > max(SILENT_DRIVES, LONGER_THAN_EVER * longest)


# ---- For the page

def step_of(points: Iterable[date]) -> str:
  days = list(points)
  span = (days[-1] - days[0]).days if days else 0
  return 'week' if span <= WEEKLY_DAYS else 'month' if span <= MONTHLY_DAYS else 'quarter'


def _begin(day: date, step: str) -> date:
  return day - timedelta(days=day.weekday()) if step == 'week' else day.replace(day=1, month=day.month if step == 'month' else (day.month - 1) // 3 * 3 + 1)


def dots(points, step, digits) -> list[list]:
  """The middle of each week, month or quarter: the day and the miles in the middle of its drives, the value, and how many drives."""
  groups: dict[date, list[tuple]] = {}
  for point in points:
    groups.setdefault(_begin(point[0], step), []).append(point)
  result = []
  for _, own in sorted(groups.items()):
    miles = [point[3] for point in own if point[3] is not None]
    result.append([date.fromordinal(round(median(point[0].toordinal() for point in own))).isoformat(), round(median(miles)) if miles else None,
                   round(median(point[1] for point in own), digits), len(own)])
  return result


def around(points, day: date, least: float, week: float, unsure: float, wanders: float = 0.0) -> list | None:
  """Before and after some work on the truck: the middles of up to sixty days on both sides, and whether chance and the weather can't make the difference."""
  days = [point[0] for point in points]
  place = bisect_left(days, day)  # the day itself counts as after
  before = [point for point in points[:place] if (day - point[0]).days <= AROUND_DAYS]
  after = [point for point in points[place:] if (point[0] - day).days <= AROUND_DAYS]
  if not enough(before) or not enough(after):
    return None
  found = differ(before, after, least, week, unsure, wanders)
  return [found['before'], found['now'], found['verdict'] != 'same']


def usual(points, found: dict | None, week: float, step: str) -> list[float]:
  """Between what one dot lies by chance with nothing changed since the first months, in 99 of 100."""
  middle = found['before'] if found is not None else median(point[1] for point in points)
  each = 2.6 * week / math.sqrt({'week': 1, 'month': 4, 'quarter': 13}[step])
  return [middle - each, middle + each]


def begun_anew(name: str, work: list[dict]) -> dict | None:
  """The newest work on the truck that is called like the line, or has its words."""
  own, words = {_same(entry) for entry in ENTRIES[name]}, WORDS.get(name)

  def counts(called: str) -> bool:
    return called in own or words is not None and bool(re.match(words, called)) and not (re.search(LOOKED, called) and not re.search(DONE, called))
  return max((mark for mark in work if counts(_same(mark['name']))), key=lambda mark: mark['day'], default=None)


def rotated(work: list[dict]) -> str | None:
  """The day the tires were rotated last."""
  newest = max((mark['day'] for mark in work if re.search(ROTATED, _same(mark['name']))), default=None)
  return newest and newest.isoformat()


def line(name: str, points: list[tuple], step: str, work: list[dict], driven: list[date], marks: list[dict]) -> dict:
  """driven: the day of each drive, the last one is today for this page. work: all there is, marks: what the page shows of it."""
  (least, scatter, digits), wanders = LINES[name], WANDERS.get(name, 0.0)
  needed, now = FEW.get(name, MIN_VALUES), driven[-1]
  same, slope, unsure = as_if(points)
  anew = begun_anew(name, work)
  if anew is not None and not (points and points[0][0] <= anew['day']):  # nothing was compared before it
    anew = None
  alike = [point for point in same if anew is None or point[0] > anew['day']]
  # Right before a repair it often was the fault, and not how it wanders
  earlier = [] if anew is None or not wanders else [point for point in same if (anew['day'] - point[0]).days > 7 * STRETCHES[-1]]
  near = max(scatter, week_scatter(alike))
  week = max(near, stretch_scatter(earlier, alike)) if wanders else near
  first, last = sides(alike, now, least, week, unsure, needed, wanders)
  quiet = bool(points) and (silent(points, driven, windows(driven[0], now)[1]) if anew is None else silent_since(anew['day'], points, driven))
  known = points[0][0] + timedelta(days=WANDER_DAYS) if wanders and points else now  # how far it wanders
  state = 'silent' if quiet else 'early' if now < known or not enough(first, needed) else 'few' if not enough(last, needed) else 'compared'
  found = differ(first, last, least, week, unsure, wanders) if state == 'compared' else None
  if found and wanders and found['verdict'] == 'less':
    found['verdict'] = 'same'
  number = lambda value: None if value is None else round(value, digits + 1)  # noqa: E731
  span = lambda own: {'from': own[0][0].isoformat(), 'until': own[-1][0].isoformat(), 'drives': len(own)}  # noqa: E731
  shows = found and (lasting([point for point in points if anew is None or point[0] > anew['day']], first, last, least, scatter, ROOM * found['takes'],
                             wanders, earlier, now)
                     if found['takes'] < math.inf else None)
  return {'id': name, 'drives': len(alike), 'step': step, 'state': state, 'dots': dots(same, step, digits + 1),
          'newest': points[-1][0].isoformat() if points else None,
          'anew': anew and {'day': anew['day'].isoformat(), 'name': anew['name'], 'miles': anew['miles']}, 'known': known.isoformat() if now < known else None,
          'usual': [*map(number, usual(alike or same, found, week, step))] if points else None,
          'perDegree': slope or None,
          'compared': found and {key: number(found[key]) for key in ('before', 'now', 'change')} |
          {'takes': number(found['takes']) if found['takes'] < math.inf else None, 'shows': number(shows), 'verdict': found['verdict'],
           'weather': found['weather'], 'warmer': round(found['warmer']), 'first': span(first), 'last': span(last)},
          'around': [None if (item := around(same, mark['day'], least, near, unsure, WANDERS_AROUND if wanders else 0.0)) is None else
                     [*map(number, item[:2]), item[2]] for mark in marks]}


def racing(trips: list[dict]) -> dict | None:
  """How often the engine raced between two gears, in how many upshifts, and on which day the last time."""
  known = [(trip['day'], *trip['facts']['raced']) for trip in trips if trip['facts']['raced'] is not None]
  newest = max((day for day, times, _ in known if times), default=None)
  return {'times': sum(item[1] for item in known), 'shifts': sum(item[2] for item in known), 'newest': newest and newest.isoformat()} if known else None


def begun(trips: list[dict]) -> int:
  """The first drive that others follow. The very first one if there are none like that yet."""
  return next((index for index, (trip, later) in enumerate(zip(trips, trips[FOLLOWING:], strict=False))
               if (later['day'] - trip['day']).days <= FOLLOWING_DAYS), 0)


def in_order(trips: list[dict], today: date | None = None) -> list[dict]:
  """Without the drives whose clock was wrong: their day doesn't fit to the miles. As few as possible are left out, so it is the one drive that was
  years ahead and not all others. Nothing follows the newest one yet, or one without miles, so these only can't be later than tomorrow."""
  known = sorted((trip for trip in trips if trip['counterStart'] is not None), key=lambda trip: (trip['counterStart'], trip['when']))
  ends: list[float] = []  # of the chains of one, two, three drives.. that fit, the one that ends the earliest
  last: list[int] = []
  before: list[int | None] = []
  for index, trip in enumerate(known):
    place = bisect_right(ends, trip['when'])
    before.append(last[place - 1] if place else None)
    ends[place:place + 1], last[place:place + 1] = [trip['when']], [index]
  fits, index, begin = set(), last[-1] if last else None, -math.inf
  while index is not None:
    fits.add(known[index]['id'])
    begin, index = known[index]['when'], before[index]
  own = [trip for trip in trips if (trip['id'] in fits if trip['counterStart'] is not None else trip['when'] >= begin)]
  ahead = [] if today is None else [trip for trip in own if trip['day'] > today + ONE_DAY]
  # With most of them ahead it is the clock of now that is behind.
  return [trip for trip in own if trip['day'] <= today + ONE_DAY] if 0 < 2 * len(ahead) < len(own) else own


def overview(trips: list[dict], work: list[dict], cold_f: float, today: date | None = None) -> dict | None:
  """Everything on the page. trips: all drives there are as slim() leaves them, the oldest first. work: of the Service log, with day, name and miles."""
  trips = in_order(trips, today)
  if not trips:
    return None
  trips = trips[begun(trips):]
  driven = [trip['day'] for trip in trips]
  marks = sorted((mark for mark in work if driven[0] <= mark['day'] <= driven[-1]), key=lambda mark: mark['day'])[-MARKS:]
  step, found = step_of(driven), values(trips, cold_f)
  known = [trip['odometer'] for trip in trips if trip['odometer'] is not None]
  return {'from': driven[0].isoformat(), 'until': driven[-1].isoformat(), 'miles': [min(known), max(known)] if known else None, 'drives': len(trips),
          'step': step, 'work': [mark | {'day': mark['day'].isoformat()} for mark in marks],
          'lines': [line(name, found[name], step, work, driven, marks) for name in LINES], 'racing': racing(trips), 'rotated': rotated(work),
          'limits': {'outside': SAME_OUTSIDE_F, 'oil': SAME_OIL_F, 'stand': SAME_STAND_HOURS, 'around': AROUND_DAYS}}
