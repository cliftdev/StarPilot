"""The page Cold starts: how the engine was before a drive and what it took to get warm, worked out from what the trip log has already.
Only for looking: nothing here ever alerts.

What the drives can say was checked on 93 recorded ones of seven weeks, 36 of them with a cold engine, with a second decoder over the full logs:
- The start itself is in none of them. The comma gets its power with the key and records 20 to 40 seconds later. In all 76 drives whose first log is
  still there the engine runs at its first message. So there is nothing about cranking, the light to wait for or how the oil pressure builds up.
- The temperature at the start is the coolant's. After ten hours the oil is within 2 F of it in the middle of 26 starts, 11 at worst. The outside sensor
  shows the air around the parked truck, 5 F below the engine and 19 F above the road. So the road's temperature comes from the drive.
- Warm is 160 F in the coolant. How long that takes has nothing to do with the temperature at the start (3.9 to 15.6 minutes, 1% of it explained), but
  with how much of it the truck stands (82%). The fuel it takes follows the engine's temperature at the start and the road's: 90% explained, 0.008
  gallons of scatter. Without the road's it seemed to grow by a tenth in December. With it nothing changes over the weeks: 0.000 a week, give or take
  0.002. So the fuel is what can be compared, as if every start had been as cold.
- The oil takes 10.2 minutes to 160 F (30 starts) and the transmission 12.9 to 140 F, both in the middle. The recorder writes these since the first drive after
  this page came, with nothing where a hole in the log or missing first minutes would make them wrong. See truck_facts.
- The battery's lowest value before charging is seen while the grid heater runs: the air behind it warms by 14 to 106 F a minute then (31 of 32 starts)
  and stops warming the moment the truck charges (38 of 38). So it is a battery under a heavy load, not one at rest. It follows the hours parked and
  the temperature within 0.1 V. Often the heater isn't needed or is done before the first message, then there is no value. The comma's own voltmeter
  shows 1.1 V less, always.
"""

from datetime import date, timedelta
from statistics import median

from openpilot.starpilot.galaxy.truck_facts import WARM_AT


WARM_F = 160  # where truck_facts divides a drive's fuel into cold and hot
LONGEST_STAND = 4080  # the truck counts no more minutes than that
CHARGES_V = 12.2  # above this charging has begun already: the values end at 12.0 and go on at 12.4
# Tenths of a mile since the drive before: then the recording began on the way, and what it saw first isn't the start. One goes by before the comma records.
# After five miles an engine is warm, 2.9 was the most. So a cold one after a longer gap is a real start: a whole drive is missing before it.
ON_THE_WAY = range(2, 51)
# Fuel until warm: so many gallons less for each degree of the engine at the start and of the road, give or take .0003 and .0004. Engine 55 to 108 F,
# road 28 to 65 F. Shown as if every start had been at the same temperatures.
PER_ENGINE_F, PER_ROAD_F = .0016, .0010
SAME_ENGINE_F, SAME_ROAD_F = 60, 45
LISTED = 100
LAST, MIN_BEFORE, NEAR_F = 10, 10, 5  # the last ten against all before them, where the engine and the road were about as cold before
OTHER_GALLONS = .02  # a tenth of it


def parse_warming(value) -> dict:
  """What truck_facts says about the oil and the transmission: (degrees at the start, seconds until warm, ever warm) of each, None for what isn't there."""
  def one(name):
    item = value.get(name) if isinstance(value, dict) else None
    if not isinstance(item, list) or len(item) != 3 or type(item[2]) is not int or item[2] not in (0, 1):
      return None
    start, seconds = (number if type(number) is int and low <= number <= high else None for number, low, high in ((item[0], -60, 330), (item[1], 0, 86400)))
    return start, seconds, item[2] == 1
  return {name: one(name) for name in ('oil', 'transmission')}


def starts(trips: list[dict], cold_f: float) -> list[dict]:
  """Every start with a cold engine, the oldest first."""
  found, before = [], None
  for trip in trips:
    facts = trip['facts']
    parked = facts['parkedMinutes']
    # The truck repeats the minutes it stood when the comma begins a new recording without a stop. That is no start.
    again = before is not None and parked is not None and parked == before['facts']['parkedMinutes'] and \
      trip['when'] - before['when'] - (before['seconds'] or 0) < parked * 30
    moved = before is not None and trip['counterStart'] is not None and before['counterEnd'] is not None and \
      round(trip['counterStart'] - before['counterEnd']) in ON_THE_WAY
    before = trip
    engine = trip['coolantStartF']
    parts = facts['warming']
    seen = [part[0] for part in parts.values() if part is not None]
    late = bool(seen) and all(degrees is None for degrees in seen)  # the recorder says that the first minutes are missing
    if again or moved or late or engine is None or engine >= cold_f:
      continue
    seconds, miles, gallons = facts['cold'] if facts['cold'] is not None and facts['hot'] is not None else (None, None, None)
    volts, whole = facts['batteryStartV'], facts['whole'] or {}
    road, hottest = whole.get('outsideF'), whole.get('coolantMaxF')
    warm = {'engine': None if hottest is None else hottest >= WARM_F} | {name: part and part[2] for name, part in parts.items()}
    row = {'id': trip['id'], 'day': trip['day'], 'time': trip['time'], 'engineF': engine, 'roadF': None if road is None else round(road),
           'parkedMinutes': parked, 'seconds': seconds, 'miles': miles, 'gallons': gallons or None,
           'volts': volts if volts is not None and volts <= CHARGES_V else None, 'oilF': parts['oil'] and parts['oil'][0],
           **{f'{name}Seconds': part and part[1] for name, part in parts.items()},
           # How long it was driven without getting warm: that can still be said
           'driven': None if trip['seconds'] is None else round(trip['seconds']), 'notWarm': [name for name, known in warm.items() if known is False]}
    same = as_if(row)
    found.append(row | {'same': None if same is None else round(same, 4)})
  return found


def as_if(row: dict) -> float | None:
  """The fuel this start would have taken at the same temperatures as all others."""
  if row['gallons'] is None or row['roadF'] is None:
    return None
  return row['gallons'] + PER_ENGINE_F * (row['engineF'] - SAME_ENGINE_F) + PER_ROAD_F * (row['roadF'] - SAME_ROAD_F)


def change(rows: list[dict]) -> float | None:
  """How many gallons more the last ten starts took than those before them, as if all had been as cold. None: too early to say, or never as cold before."""
  known = [row for row in rows if row['same'] is not None]
  last, before = known[-LAST:], known[:-LAST]
  if len(before) < MIN_BEFORE:
    return None
  seen = [(key, min(row[key] for row in before) - NEAR_F, max(row[key] for row in before) + NEAR_F) for key in ('engineF', 'roadF')]
  inside = [row['same'] for row in last if all(low <= row[key] <= high for key, low, high in seen)]
  return median(inside) - median(row['same'] for row in before) if len(inside) > LAST / 2 else None


def overview(trips: list[dict], weeks: list[date], cold_f: float) -> dict:
  """Everything on the page. weeks: the Mondays it shows."""
  rows, middle = starts(trips, cold_f), lambda values, digits: round(median(values), digits) if values else None
  values = lambda key, own=rows: [row[key] for row in own if row[key] is not None]  # noqa: E731
  shown = lambda row: row and row | {'day': row['day'].isoformat()}  # noqa: E731
  one = lambda pick, key: shown(pick((row for row in rows if row[key] is not None), key=lambda row: row[key], default=None))  # noqa: E731
  by_week = []
  for monday in weeks:
    if own := [row for row in rows if monday <= row['day'] < monday + timedelta(weeks=1)]:
      by_week.append({'week': monday.isoformat(), 'starts': len(own), 'coldest': min(row['engineF'] for row in own),
                      'seconds': middle(values('seconds', own), 0), 'volts': min(values('volts', own), default=None)})
  different, usual, road = change(rows), middle(values('same'), 4), middle([row['roadF'] for row in rows if row['same'] is not None], 0)
  return {
    'limits': {'cold': cold_f, 'warm': WARM_F, **WARM_AT, 'stand': LONGEST_STAND, 'engine': SAME_ENGINE_F, 'road': SAME_ROAD_F},
    'count': len(rows), 'last': shown(rows[-1]) if rows else None, 'starts': [shown(row) for row in reversed(rows[-LISTED:])], 'weeks': by_week,
    'usual': {'seconds': middle(values('seconds'), 0), 'gallons': middle(values('gallons'), 3), 'same': usual,
              **{key: middle(values(key), 0) for key in ('oilSeconds', 'transmissionSeconds')}},
    # The fuel by the engine's temperature, on a road as cold as in the middle of all starts
    'line': None if usual is None else [[engine, round(usual - PER_ENGINE_F * (engine - SAME_ENGINE_F) - PER_ROAD_F * (road - SAME_ROAD_F), 4)]
                                        for engine in (min(values('engineF')), max(values('engineF')))],
    'change': None if different is None else round(different, 3),
    'verdict': None if different is None else 'same' if abs(different) < OTHER_GALLONS else 'more' if different > 0 else 'less',
    'coldest': one(min, 'engineF'), 'longest': one(max, 'seconds'), 'lowest': one(min, 'volts'), 'measured': len(values('volts')),
  }
