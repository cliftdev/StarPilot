"""The page Hills: the steepest and longest climbs and descents of all drives, worked out from what truck_hills has put into the trip log.
Only for looking: nothing here ever alerts, and nothing says where a hill is.

One hill driven often must not fill the list. So hills of about the same size and shape count as one, and its newest drive stands for it. On 90 recorded
drives that put exactly those together that other drives prove to be one road: one hill three times up (feet within 4%, miles within 11%, the shape within
13% of the climb) and three times down. Nothing else came that near: two climbs of 129 and 127 feet were 26% apart in their shape. Two different hills can
still look like one, so the page says "about the same size" and never "the same place".

Tow/haul is the only thing the truck says about a trailer. Hills with it on have a list of their own.
"""

from bisect import bisect_left
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from openpilot.starpilot.galaxy.truck_course import CELL_MILES, GRADE_CELLS
from openpilot.starpilot.galaxy.truck_hills import GEARS, LEAST_FEET, SLOWED, STEPS


SAME_FEET, SAME_MILES, SAME_SHAPE = .10, .15, .20
KEYS = ('feet', 'miles', 'steepest')  # what the page can go by
LISTED, AGAIN = 20, 10  # by each of these, and drives of one hill
MOST_HILLS = 20  # in one line of the trip log: more is damage


def _number(value, low, high):
  return value if type(value) in (int, float) and low <= value <= high else None


def _list(value, length, low, high) -> list | None:
  """So many numbers, each of which may be unknown."""
  if not isinstance(value, list) or len(value) != length or any(item is not None and _number(item, low, high) is None for item in value):
    return None
  return value


def _hill(value) -> dict | None:
  """One hill as truck_hills wrote it, None if anything that it can't do without is missing."""
  if not isinstance(value, dict):
    return None
  hill = {key: _number(value.get(key), low, high) for key, low, high in (
    ('feet', -20_000, 20_000), ('miles', .1, 500), ('steepest', 0, 40), ('at', 0, 1e6), ('seconds', 1, 1e6), ('standing', 0, 1e6), ('rpm', 0, 6000))}
  line = value.get('line')
  steps = len(line[0]) if isinstance(line, list) and len(line) == 3 and isinstance(line[0], list) else 0
  if None in (hill[key] for key in ('feet', 'miles', 'steepest', 'at', 'seconds')) or abs(hill['feet']) < LEAST_FEET or not 1 <= steps <= STEPS:
    return None
  hill['line'] = [_list(own, steps, low, high) for own, low, high in zip(line, (-20_000, 0, -60), (20_000, 130, 330), strict=True)]
  if None in hill['line'] or None in hill['line'][0]:
    return None
  return hill | {'tow': value.get('tow') == 1, 'mph': _list(value.get('mph'), 2, 0, 130) or [None, None], 'gears': _list(value.get('gears'), GEARS, 0, 1e6),
                 'slowed': _list(value.get('slowed'), len(SLOWED), 0, 1e6) or [None] * len(SLOWED),
                 **{name: _list(value.get(name), 2, -60, 330) or [None, None] for name in ('coolantF', 'oilF', 'transmissionF')}}


def parse_hills(value) -> dict | None:
  """What truck_hills says about one drive. Drives read before it existed have none."""
  if not isinstance(value, dict) or not isinstance(value.get('hills'), list) or len(value['hills']) > MOST_HILLS:
    return None
  miles, tow = (_number(value.get(key), 0, 5000) for key in ('miles', 'towMiles'))
  hills = [hill for item in value['hills'] if (hill := _hill(item)) is not None]
  return None if miles is None or tow is None else {'miles': miles, 'towMiles': tow, 'hills': hills}


def _ends(hill) -> list[float]:
  """Where each piece of its line ends, in miles: whole tenths, so they aren't all as long."""
  cells, steps = round(hill['miles'] / CELL_MILES), len(hill['line'][0])
  return [round(round((index + 1) * cells / steps) * CELL_MILES, 1) for index in range(steps)]


def _shape(hill) -> list[float]:
  """How much of it is behind the truck after every twelfth of its way."""
  miles, feet = [0.0, *_ends(hill)], [0, *hill['line'][0]]
  result = []
  for part in range(1, STEPS):
    place = miles[-1] * part / STEPS
    index = bisect_left(miles, place, 1, len(miles) - 1)
    way = miles[index] - miles[index - 1]
    result.append((feet[index - 1] + (feet[index] - feet[index - 1]) * ((place - miles[index - 1]) / way if way else 1)) / hill['feet'])
  return result


def same(one: dict, other: dict) -> bool:
  """About the same size and shape, both up or both down (else the feet over each other are negative)."""
  return abs(other['feet'] / one['feet'] - 1) <= SAME_FEET and abs(other['miles'] / one['miles'] - 1) <= SAME_MILES and \
    all(abs(mine - theirs) <= SAME_SHAPE for mine, theirs in zip(_shape(one), _shape(other), strict=True))


def _drive(row: dict) -> dict:
  return {key: row[key] for key in ('id', 'day', 'time', 'tow', 'trailer', 'seconds', 'mph', 'gear')} | {'transmissionF': row['transmissionF'][1]}


def _row(hill: dict, trip: dict, zone: ZoneInfo, trailer: str | None) -> dict:
  began = datetime.fromtimestamp(trip['when'], zone) + timedelta(seconds=hill['at']) if trip['time'] is not None else None
  moving = hill['seconds'] - (hill['standing'] or 0)
  gears = hill['gears'] if hill['gears'] is not None and None not in hill['gears'] and any(hill['gears']) else None
  return {
    'id': trip['id'], 'day': (trip['day'] if began is None else began.date()).isoformat(), 'time': began and began.strftime('%H:%M'),
    'tow': hill['tow'], 'trailer': trailer if hill['tow'] else None,
    **{key: hill[key] for key in ('feet', 'miles', 'steepest', 'seconds', 'standing', 'rpm', 'coolantF', 'oilF', 'transmissionF')},
    'average': round(abs(hill['feet']) / hill['miles'] / 52.8, 1), 'mph': round(hill['miles'] / moving * 3600) if moving > 0 else None, 'speeds': hill['mph'],
    'gear': None if gears is None else gears.index(max(gears)) + 1, 'gears': gears, 'slowed': dict(zip(SLOWED, hill['slowed'], strict=True)),
    'line': [list(point) for point in zip(_ends(hill), *hill['line'], strict=True)],
  }


def overview(trips: list[dict], zone: ZoneInfo, trailer=lambda trip: None) -> dict:
  """Everything on the page. trailer: the name of what was behind the truck in a drive."""
  seen = [(trip, trip['facts']['hills']) for trip in trips if trip['facts']['hills'] is not None]
  groups: list[list[tuple[dict, dict]]] = []
  for trip, found in reversed(seen):
    for hill in reversed(found['hills']):
      row = _row(hill, trip, zone, trailer(trip))
      group = next((group for group in groups if same(group[0][0], hill)), None)
      if group is None:
        groups.append([(hill, row)])
      else:
        group.append((hill, row))
  shown = []
  for up in (True, False):
    for tow in (False, True):
      # The newest drive of each hill with this setting stands for it, and carries what the others were like.
      own = [(row, group) for group in groups if (row := next((row for _, row in group if row['tow'] == tow and (row['feet'] > 0) == up), None)) is not None]
      best = {id(row): (row, group) for key in KEYS for row, group in sorted(own, key=lambda item, key=key: -abs(item[0][key]))[:LISTED]}
      shown += [row | {'times': len(group), 'again': [_drive(other) for _, other in group if other is not row][:AGAIN]} for row, group in best.values()]
  return {
    'limits': {'feet': LEAST_FEET, 'half': GRADE_CELLS * CELL_MILES}, 'count': sum(len(group) for group in groups), 'hills': shown,
    'seen': {'drives': sum(found['miles'] > 0 for _, found in seen), 'miles': round(sum(found['miles'] for _, found in seen), 1),
             'towMiles': round(sum(found['towMiles'] for _, found in seen), 1)},
    'miles': round(sum(trip['miles'] or 0 for trip in trips), 1),
  }
