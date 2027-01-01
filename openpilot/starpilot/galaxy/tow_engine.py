"""The engine's values with tow/haul on and off, side by side for the Towing log. Only for looking: nothing here ever alerts.

Averages of whole drives would compare a trailer on a country road with an empty truck on the freeway. So truck_engine keeps the values only while the speed
is steady, the road about level and the engine warm, for each ten mph. What is known about the grade is in truck_course.

The truck only says tow/haul, never whether there is a trailer. Off are only drives without it: in a drive that had it on for a while the trailer can
still be there with tow/haul off.

In 93 recorded drives it was on for 46 miles in 7 of them, and 14 minutes of that were alike enough. At 65 to 75 mph, 3 minutes in 4 drives, the engine
made 109 instead of 71 hp, with 8.1 instead of 4.6 psi of boost. The three drives with most of it were between 7.7 and 8.5, the others scatter by .7.
"""

from openpilot.starpilot.galaxy.truck_engine import AT_SPEED, CLASSES, LEAST_LOOKS


LOOK_S = .5
ENOUGH_S = 20  # with it on and off, before two numbers stand beside each other
LIMITS = {'boost': (-5, 80), 'turbo': (0, 200), 'exhaust': (-5, 200), 'exhaustF': (-60, 2000), 'rail': (0, 50_000), 'vanes': (0, 100), 'line': (0, 400),
          'rpm': (0, 6000), 'horsepower': (-600, 600), 'gallonsPerHour': (0, 60)}


def parse_at_speed(value) -> list[dict] | None:
  """truck_engine's at_speed as it stands in the trip log. None: read before there was such a thing. A line that can't be is left out."""
  if not isinstance(value, list):
    return None
  found = []
  for item in value[:2 * len(CLASSES)]:
    if isinstance(item, list) and len(item) == 3 + len(AT_SPEED) and all(type(number) is int for number in item[:3]) and \
       0 <= item[0] < len(CLASSES) - 1 and item[1] in (0, 1) and LEAST_LOOKS <= item[2] <= 1_000_000:
      means = {name: number if type(number) in (int, float) and LIMITS[name][0] <= number <= LIMITS[name][1] else None
               for name, number in zip(AT_SPEED, item[3:], strict=True)}
      found.append({'speed': item[0], 'tow': item[1] == 1, 'looks': item[2], **means})
  return found


def _side(rows: list[dict]) -> dict:
  """The mean over all the time there is, and how much that is."""
  means = {}
  for name, digits in AT_SPEED.items():
    known = [(row[name], row['looks']) for row in rows if row[name] is not None]
    means[name] = round(sum(value * looks for value, looks in known) / sum(looks for _, looks in known), digits or None) if known else None
  return {'seconds': round(sum(row['looks'] for row in rows) * LOOK_S), 'drives': len(rows), **means}


def side_by_side(trips: list[dict]) -> dict:
  """For each class of speed the values with tow/haul on and off. trips: truck_pages' drives, whose tow is None without a mile of tow/haul."""
  known = [trip for trip in trips if trip['facts']['atSpeed'] is not None]
  speeds = []
  for index, (low, high) in enumerate(zip(CLASSES, CLASSES[1:], strict=False)):
    on, off = ([row for trip in known if tow == bool(trip['towMiles']) for row in trip['facts']['atSpeed'] if row['speed'] == index and row['tow'] == tow]
               for tow in (True, False))
    speeds.append({'from': low, 'to': high, 'on': _side(on), 'off': _side(off)})
  return {'speeds': speeds, 'enough': ENOUGH_S}
