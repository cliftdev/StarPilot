"""The form of the way a drive took, for the page Usual routes: how long it is and how it turns. Where it is, nobody reads and nothing keeps.

It comes out of the truck's speed and openpilot's own heading (carControl.orientationNED). That one begins anywhere, so GPS's direction of travel turns it
to north. No position is read. GPS would also come too late for one: its first good fix was there after 174 seconds in the middle of 88 drives, half a
mile down the road and once ten miles. Against the GPS track of 79 recorded drives the worst kept point is 0.06 miles off in the middle, 0.17 at most.

What is kept of a drive is its miles, the time out of Park, and at most 16 points of its form, counted back from its end, in tenths of a mile east and
north of that end. Somebody with that and a map could look for a road of this form, so it stays on the comma all the same.

Two drives went the same way when their forms, laid on top of each other, are nowhere farther apart than a quarter mile. By the GPS tracks 115 pairs of 93
drives did, and their forms were 0.17 miles apart at most. The nearest pair that did not was 0.39 apart, three miles long, where 0.20 are allowed.
"""

from itertools import accumulate
import math


CELL_MILES = .1
MAX_CELLS = 12_000
MOST_POINTS, FIRST_STEP = 16, .25
LEAST_MILES = .2  # the trip log's shortest drive
# A step of the heading in a tenth of a second that no truck makes: openpilot began anew somewhere else. Three of 93 drives have one.
MOST_TURN = .2
MOST_LOST_S = 10  # of the drive's time. With more of it in no log its time and its miles are too small. None of 93 drives has such a hole
NEAR_CELLS = 5  # GPS's direction of half a mile to each side
SAME_MILES, START_MILES = .4, .5  # parked somewhere else, or the comma woke up later
WIDEST, NARROW, WIDER = .25, .05, .05  # so far apart at most, and for short ways .05 miles and 5% of them
TENTHS = 10


class Way:
  """Fed by trip_summary, ten times a second."""

  def __init__(self):
    self.miles = self.seconds = self.heading = 0.0
    self.yaw = self.before = None  # openpilot's heading now, and the one before
    self.lost = 0.0  # seconds in the middle that no log has
    self.late = False  # its first logs are gone, so nobody knows whether it began earlier
    self.cells: list[tuple[float, float, float, float]] = []  # so far ahead and aside by openpilot's heading, and how much GPS turns it, as a sum of arrows
    self.open = [0.0] * 4

  def drive(self, step: float, miles: float, gear: str | None):
    if self.yaw is not None:
      if self.before is not None and abs(turn := math.remainder(self.yaw - self.before, math.tau)) < MOST_TURN:
        self.heading += turn
      self.before = self.yaw
    if gear not in ('P', None):
      self.seconds += step
    self.miles += miles
    moved = -miles if gear == 'R' else miles
    self.open[0] += moved * math.sin(self.heading)
    self.open[1] += moved * math.cos(self.heading)
    if self.miles >= (len(self.cells) + 1) * CELL_MILES and len(self.cells) < MAX_CELLS:
      self.cells.append(tuple(self.open))
      self.open = [0.0] * 4

  def compass(self, degrees: float):
    """GPS's direction of travel, while it is good."""
    turned = math.radians(degrees) - self.heading
    self.open[2] += math.sin(turned)
    self.open[3] += math.cos(turned)

  def _places(self) -> list[tuple[float, float]] | None:
    """Miles east and north of the start at the end of every cell."""
    cells = [*self.cells, tuple(self.open)]
    sums = [[0.0, *accumulate(cell[column] for cell in cells)] for column in (2, 3)]
    known = [index for index, cell in enumerate(cells) if cell[2] or cell[3]]
    if not known:
      return None
    places, place, next_ = [(0.0, 0.0)], (0.0, 0.0), 0
    for index, (aside, ahead, _, _) in enumerate(cells):
      while next_ + 1 < len(known) and abs(known[next_ + 1] - index) <= abs(known[next_] - index):
        next_ += 1
      middle = index if abs(known[next_] - index) <= NEAR_CELLS else known[next_]
      low, high = max(0, middle - NEAR_CELLS), min(len(cells), middle + NEAR_CELLS + 1)
      turned = math.atan2(*(total[high] - total[low] for total in sums))
      sine, cosine = math.sin(turned), math.cos(turned)
      place = place[0] + aside * cosine + ahead * sine, place[1] + ahead * cosine - aside * sine
      places.append(place)
    return places

  def result(self) -> dict | None:
    miles = round(self.miles, 2)
    if miles < LEAST_MILES or len(self.cells) >= MAX_CELLS or self.lost > MOST_LOST_S or (places := self._places()) is None:
      return None
    marks = [*(index * CELL_MILES for index in range(len(places) - 1)), self.miles]
    return _stored(miles, self.seconds, marks, places) | {'late': self.late}


def _stored(miles: float, seconds: float, marks: list[float], places: list[tuple[float, float]]) -> dict:
  """marks: at how many miles each place is, from the start."""
  step = step_of(miles)
  end = places[-1]
  tenths = lambda place: [round((place[axis] - end[axis]) * TENTHS) for axis in (0, 1)]  # noqa: E731
  return {'miles': round(miles, 2), 'seconds': round(seconds), 'step': step, 'start': tenths(places[0]),
          'points': [tenths(_between(marks, places, marks[-1] - count * step)) for count in range(1, int(miles / step) + 1)]}


def _between(marks, places, at: float) -> tuple[float, float]:
  low, high = 0, len(marks) - 1
  while high - low > 1:
    middle = (low + high) // 2
    low, high = (middle, high) if marks[middle] <= at else (low, middle)
  share = min(1.0, max(0.0, (at - marks[low]) / (marks[high] - marks[low]))) if marks[high] > marks[low] else 0.0
  return tuple(places[low][axis] + (places[high][axis] - places[low][axis]) * share for axis in (0, 1))


def step_of(miles: float) -> float:
  """Miles from one point to the next: always twice another one's, so long and short ways have points at the same places."""
  step = FIRST_STEP
  while miles / step > MOST_POINTS:
    step *= 2
  return step


def parse_way(value) -> dict | None:
  """What a line says about a drive's way. Anything missing or impossible: nothing is known of it."""
  def pair(item):
    return isinstance(item, list) and len(item) == 2 and all(type(number) is int and abs(number) <= 50_000 for number in item)
  if not isinstance(value, dict):
    return None
  miles, seconds, points = value.get('miles'), value.get('seconds'), value.get('points')
  if not (type(miles) in (int, float) and LEAST_MILES <= miles <= 5000 and type(seconds) in (int, float) and 0 <= seconds <= 1e6 and
          isinstance(points, list) and len(points) <= MOST_POINTS and all(pair(point) for point in points) and pair(value.get('start')) and
          value.get('step') == step_of(miles) and len(points) == int(miles / step_of(miles))):
    return None
  return {'miles': miles, 'seconds': seconds, 'step': value['step'], 'start': value['start'], 'points': points, 'late': value.get('late') is not False}


def apart(one: dict, other: dict) -> float | None:
  """How far two forms are apart where they are farthest, in miles, with one laid on top of the other. None: they can't be the same way."""
  if abs(one['miles'] - other['miles']) > SAME_MILES:
    return None
  # The ends lie on each other but for the shift, and that is WIDEST at most. So starts farther apart than this can't fit, and most are: no need to look.
  if math.hypot(*(one['start'][axis] - other['start'][axis] for axis in (0, 1))) > (START_MILES + WIDEST) * TENTHS + .01:
    return None
  step = max(one['step'], other['step'])
  first, second = (way['points'][(every := round(step / way['step'])) - 1::every] for way in (one, other))
  moved = [(0, 0), *((here[0] - there[0], here[1] - there[1]) for here, there in zip(first, second, strict=False))]
  east, north = (sum(move[axis] for move in moved) / len(moved) for axis in (0, 1))
  start = math.hypot(*(one['start'][axis] - other['start'][axis] - (east, north)[axis] for axis in (0, 1)))
  farthest = max(math.hypot(move[0] - east, move[1] - north) for move in moved) / TENTHS
  allowed = min(WIDEST, NARROW + WIDER * min(one['miles'], other['miles']))
  return farthest if farthest <= allowed and start <= START_MILES * TENTHS else None


def joined(ways: list[dict]) -> dict:
  """Drives right after one another as one, out of the points that are kept."""
  marks, places, before, shift = [0.0], [(0.0, 0.0)], 0.0, (0.0, 0.0)
  for way in ways:
    own = [(way['miles'] - (count + 1) * way['step'], point) for count, point in enumerate(way['points'])]
    for at, place in [*reversed(own), (way['miles'], (0, 0))]:
      if at > .01:
        marks.append(before + at)
        places.append(tuple(shift[axis] + (place[axis] - way['start'][axis]) / TENTHS for axis in (0, 1)))
    before, shift = before + way['miles'], places[-1]
  return _stored(before, sum(way['seconds'] for way in ways), marks, places)


def goes_back(one: dict, other: dict) -> bool:
  """Whether the second one ends where the first began, if it begins where the first ends."""
  return math.hypot(*(one['start'][axis] + other['start'][axis] for axis in (0, 1))) <= START_MILES * TENTHS


POINTS = ('north', 'northeast', 'east', 'southeast', 'south', 'southwest', 'west', 'northwest')


def toward(way: dict) -> str | None:
  """Which way it goes as the crow flies. None for one that ends about where it began."""
  east, north = (-tenths / TENTHS for tenths in way['start'])
  return POINTS[round(math.degrees(math.atan2(east, north)) / 45) % 8] if math.hypot(east, north) > START_MILES else None
