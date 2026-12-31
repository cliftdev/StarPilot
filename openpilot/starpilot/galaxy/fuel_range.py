"""How many miles are left in the tank: the tank gauge times what this truck really gets, alone and with a trailer. Only a number, never a warning.

Checked on 93 recorded drives, 833 miles with 46 of them in tow/haul, and three fill-ups:
- The gauge has steps of half a liter and swings by up to 1.8 gallons in curves and at stops, within 0.2 most of the time. Neither load nor a cold
  night moves it. So it goes by the middle of a minute.
- It falls faster than the engine counts: 0.90, 1.02 and 0.92 counted gallons for one of the gauge. Nobody has read a pump yet, so which of the two is
  right isn't known. It doesn't matter here: the mpg goes by the engine's gallons, so the tank has to as well.
- Full it shows 28 to 29.5 gallons, and after a fill-up it stands still for a while: 3.3 and 3.2 gallons were burned while it fell by 1.3 and 2.4. From
  one drive to the next the three tanks give 0.87, 1.03 and 0.87, but only below 27 gallons 0.87, 0.85 and 0.82, which agrees better. The lowest ever
  recorded is 2.5, so what the last gallons are worth isn't known.
- Of the averages tried for the next 20, 50 and 100 miles the last few hundred miles were the best. The last 10 or 20 miles are far worse.
  Without a trailer that is no better than the truck's own range, which goes by about its last 150 to 200 miles.
- With tow/haul on the truck's mpg was about a quarter too high over all 46 miles: a trailer comes and goes faster than its average. That is what the
  second average here is for. It rests on two days, both of 12.0 mpg.
"""

from collections import deque
from statistics import median


GAUGE_S = 60  # readings, one a second
RECENT_MILES = 500.0
MIN_MILES, MIN_TOWED_MILES, MIN_TOWED_DRIVES = 50.0, 20.0, 2
FULL_GALLONS = 29.0
LOWEST_SEEN_GALLONS = 2.5
RECENT_TANKS, MIN_TANKS_GALLONS = 5, 20.0
COUNTED, COUNTED_LIMITS = .94, (.85, 1.1)  # gallons the engine counts for one of the gauge, until enough of a tank was recorded
# "Usually" on the page: how far the miles lay off, at least this many. Counted in four ways over three tanks, each with the factor of the other two, 85 to 94
# of 100 tries lay within a fifth. They aren't independent: in one of the tanks it was only 6 of 10.
# The number leans 5 to 8% high there. That isn't taken out, because three tanks can't tell: they differ by more, from 2 to 15%. Without the gauge's top
# it leans 2 to 5% low instead, and with the gallons hidden there the usual miss got larger in two of the four ways. To be looked at with more tanks.
# With tow/haul only two days are recorded, so its part is a guess on the wide side: 20 miles of it took up to 24% more or less than the miles before.
SPREAD, LEAST_SPREAD_MILES = {'alone': .2, 'tow': .25}, 20.0


class Gauge:
  """The middle of the last minute, or of what there is of it."""

  def __init__(self):
    self.readings: deque[float] = deque(maxlen=GAUGE_S)

  def add(self, gallons):
    if gallons is not None:
      self.readings.append(gallons)

  def level(self) -> float | None:
    return median(self.readings) if self.readings else None

  def forget(self):
    self.readings.clear()


def counted_per_gallon(trips: list[dict]) -> float:
  """How many gallons the engine counts while the gauge falls by one, over the last tanks. Drives with a fill-up are left out."""
  tanks, burned, first, last = [], 0.0, None, None

  def close():
    if first is not None and first > last:
      tanks.append((burned, first - last))

  for trip in trips:
    start, end = trip['facts']['gaugeStart'], trip['facts']['gaugeEnd']
    if None in (start, end, trip['gallons']) or trip['facts']['fill'] is not None:
      close()
      burned, first = 0.0, None
      continue
    if first is not None and start - last >= 5:
      close()
      burned, first = 0.0, None
    first = start if first is None else first
    burned, last = burned + trip['gallons'], end
  close()
  tanks = tanks[-RECENT_TANKS:]
  fell = sum(gauge for _, gauge in tanks)
  if fell < MIN_TANKS_GALLONS:
    return COUNTED
  return min(COUNTED_LIMITS[1], max(COUNTED_LIMITS[0], sum(counted for counted, _ in tanks) / fell))


def _recent(parts) -> tuple[float, float, int]:
  """Miles, gallons and drives of the newest few hundred miles. parts: miles and gallons of each drive, the oldest first."""
  miles = gallons = 0.0
  drives = 0
  for driven, burned in reversed(parts):
    if miles >= RECENT_MILES:
      break
    miles, gallons, drives = miles + driven, gallons + burned, drives + 1
  return miles, gallons, drives


def _towed(trips) -> list[tuple[float, float]]:
  return [(trip['tow']['miles'], trip['tow']['gallons']) for trip in trips if trip['tow'] is not None and trip['tow']['miles'] and trip['tow']['gallons']]


def _average(parts, at_least, drives=1) -> dict | None:
  miles, gallons, count = _recent(parts)
  return {'mpg': miles / gallons, 'miles': round(miles), 'drives': count} if miles >= at_least and count >= drives and gallons > 0 else None


def averages(trips: list[dict], behind: dict[str, int | None], names: dict[int, str], now: int | None) -> dict:
  """What the drives so far say, for left(). trips: truck_pages.drives, behind: the trailer of each drive, now: the one that is on."""
  alone = []
  for trip in trips:
    if trip['gallons'] is None or trip['towMiles'] and (trip['tow'] is None or trip['tow']['gallons'] is None):
      continue
    tow = trip['tow'] or {'miles': 0.0, 'gallons': 0.0}
    alone.append((max(0.0, trip['miles'] - tow['miles']), max(0.0, trip['gallons'] - tow['gallons'])))
  tow, trailer = _average(_towed(trips), MIN_TOWED_MILES, MIN_TOWED_DRIVES), None
  if now is not None:
    own = _average(_towed(trip for trip in trips if behind.get(trip['id']) == now), MIN_TOWED_MILES, MIN_TOWED_DRIVES)
    trailer = {'name': names[now], 'own': own is not None, 'average': own or tow}
  return {'counted': counted_per_gallon(trips), 'alone': _average(alone, MIN_MILES), 'tow': tow, 'trailer': trailer}


def _rounded(miles: float) -> int:
  step = 10 if miles >= 100 else 5
  return max(0, round(miles / step) * step)


def _case(kind, average, gallons, counted, name=None, own=False) -> dict | None:
  if average is None:
    return None
  mpg = average['mpg'] * counted
  miles = gallons * mpg
  off = max(LEAST_SPREAD_MILES, miles * SPREAD['alone' if kind == 'alone' else 'tow'])
  return {'with': kind, 'name': name, 'own': own, 'miles': _rounded(miles), 'low': _rounded(miles - off), 'high': _rounded(miles + off),
          'quarter': _rounded((gallons - FULL_GALLONS / 4) * mpg) if gallons > FULL_GALLONS / 4 else None,
          'mpg': round(average['mpg'], 1), 'milesSeen': average['miles'], 'drives': average['drives']}


def left(gallons: float | None, found: dict | None, tow_haul: bool | None = None) -> dict | None:
  """The miles left as the truck is now, and beside it the other case. A tap on the phone says that a trailer is on; without one tow/haul counts."""
  if gallons is None or found is None:
    return None
  alone, trailer = _case('alone', found['alone'], gallons, found['counted']), found['trailer']
  tow = _case('tow', found['tow'], gallons, found['counted'])
  if trailer is not None:
    # The truck alone never stands in for a trailer that hasn't been driven yet: that number would be far too high.
    now, other = _case('trailer', trailer['average'], gallons, found['counted'], trailer['name'], trailer['own']), alone
    unknown = {'with': 'trailer', 'name': trailer['name']}
  elif tow_haul:
    now, other, unknown = tow, alone, {'with': 'tow', 'name': None}
  else:
    now, other, unknown = alone, tow, {'with': 'alone', 'name': None}
  if now is None and other is None:
    return None
  return {'gallons': round(gallons, 1), 'now': now, 'other': other, 'unknown': unknown if now is None else None, 'lowest': LOWEST_SEEN_GALLONS}
