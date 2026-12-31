"""What happened where in one drive, for the page Long trips: height, grades, the hottest moments and the stops, by miles from the start.

Fed by truck_facts. Of the comma's GPS only the height is read. No position is read or kept.

The grade comes from openpilot's own pitch (carControl.orientationNED, already in the direction of travel). On 93 recorded drives it shows about 0.6%
too much uphill, so that is taken off. Checked over half a mile, on 19 drives of the same road, both ways, and on a mountain road up and down again:
a drive is within 1% of the middle of all of them, nine times out of ten, and the steepest places were 6 to 7% both times. So a grade is a whole percent.
GPS has no part in it.

The height is GPS over miles and the pitch in between: the pitch alone is hundreds of feet off after a few dozen miles, and GPS wanders by 50 feet, at
worst 150. A height with a bad fix, after a tunnel or at the start, must not draw a cliff. So GPS moves the line by the middle of two miles around, and
never by more than one foot in a hundred of the way. Farther than five miles from any fix the height is unknown.
"""

from bisect import bisect_left, bisect_right
import math
from statistics import median


CELL_MILES = .1
MAX_CELLS = 12_000
POINTS, FEWEST_CELLS = 160, 3  # of a drive at most, and .3 miles at least from one to the next: a long drive gets longer steps
JUMP_FEET = 150.0  # a height that jumps by more than this, and more than GENTLE since the one before, is wrong
NEAR_CELLS = 10  # a mile to each side: the middle of these decides how far GPS is from the pitch
FAR_CELLS = 50  # from the next height
GENTLE = .01  # so much of the way the line may move because of GPS
GRADE_CELLS = 5  # half a mile
TOO_STEEP = .0063  # what the pitch shows too much
STEEP = 3.0  # percent over half a mile: a climb
FLAT_CELLS = 10  # and so much between two of them is a flat spot in one, if it is as steep as that altogether
MIN_HEIGHTS = 5  # of a drive's cells
STOP_S = 120.0  # in Park with the engine on
MAX_STOPS = 40
FEET = 5280
PEAKS = ('coolantF', 'oilF', 'transmissionF')
MAX_PITCH = .25  # rad: no road


class Course:
  def __init__(self):
    self.miles = self.at = self.climbed = 0.0  # climbed: by the pitch alone, feet
    self.pitch = None
    self.cells: list[tuple] = []  # seconds, height, how much higher it really is, coolant, transmission, tow/haul
    self.open = [0.0, 0, None, None, 0.0]  # sum and count of heights, coolant, transmission, seconds with tow/haul
    self.opened = 0.0
    self.missing = 0.0  # miles without a pitch
    self.peaks: dict[str, tuple[float, float]] = {}
    self.stops: list[list[float]] = []
    self.parked = None  # since when, and where

  def pose(self, pitch):
    self.pitch = pitch if pitch and abs(pitch) < MAX_PITCH else None  # exactly zero: not known yet

  def height(self, feet):
    self.open[0] += feet - self.climbed
    self.open[1] += 1

  def fast(self, step, miles, gear, tow):
    self.at += step
    self.miles += miles
    if self.pitch is None:
      self.missing += miles
    else:
      self.climbed += (math.sin(self.pitch) - TOO_STEEP) * miles * FEET
    self.open[4] += step * tow
    if gear == 'P':
      self.parked = self.parked or (self.at, self.miles)
    elif gear is not None:
      self._drive_on()
    if self.miles >= (len(self.cells) + 1) * CELL_MILES and len(self.cells) < MAX_CELLS:
      self.cells.append(self._cell())
      self.open, self.opened = [0.0, 0, None, None, 0.0], self.at

  def slow(self, values):
    """Once a second: coolantF, oilF and transmissionF."""
    for name in PEAKS:
      value = values.get(name)
      if value is not None and value > self.peaks.get(name, (-math.inf,))[0]:
        self.peaks[name] = value, self.miles
    for index, name in ((2, 'coolantF'), (3, 'transmissionF')):
      if (value := values.get(name)) is not None:
        self.open[index] = value if self.open[index] is None else max(value, self.open[index])

  def _cell(self):
    total, count, coolant, transmission, tow = self.open
    return self.at, self.climbed, total / count if count else None, coolant, transmission, tow > (self.at - self.opened) / 2

  def _stop(self) -> list[list[float]]:
    return [[self.parked[1], self.parked[0], self.at - self.parked[0]]] if self.parked is not None and self.at - self.parked[0] >= STOP_S else []

  def _drive_on(self):
    if self.parked is not None:
      if len(self.stops) < MAX_STOPS:
        self.stops += self._stop()
      self.parked = None

  @staticmethod
  def _trusted(cells) -> list[int]:
    """The cells whose GPS height can be right. Where it jumps, one side is wrong: the longest stretch without a jump is believed, and others that fit."""
    fits = lambda one, other: abs(cells[other][2] - cells[one][2]) <= JUMP_FEET + GENTLE * (other - one) * CELL_MILES * FEET  # noqa: E731
    runs: list[list[int]] = []
    for index, cell in enumerate(cells):
      if cell[2] is not None:
        if runs and fits(runs[-1][-1], index):
          runs[-1].append(index)
        else:
          runs.append([index])
    if not runs:
      return []
    longest_run = max(range(len(runs)), key=lambda number: len(runs[number]))
    result = runs[longest_run]
    for run in reversed(runs[:longest_run]):
      result = run + result if fits(run[-1], result[0]) else result
    for run in runs[longest_run + 1:]:
      result = result + run if fits(result[-1], run[0]) else result
    return result

  def heights(self) -> list[float | None]:
    """Of the start and of the end of every cell, in feet above the sea."""
    cells = [*self.cells, self._cell()]
    known = self._trusted(cells)
    if len(known) < MIN_HEIGHTS:
      return [None] * (len(cells) + 1)
    middle = lambda index, side: median(cells[other][2] for other in known[bisect_left(known, index - side):bisect_right(known, index + side)])  # noqa: E731
    # As far to both sides, or a slow drift would bend the ends.
    middles = [middle(index, min(NEAR_CELLS, max(2, min(index - known[0], known[-1] - index)))) for index in known]
    offsets = gentle([index * CELL_MILES * FEET for index in known], middles, GENTLE)
    result: list[float | None] = []
    for index in range(-1, len(cells)):
      after = bisect_left(known, index)
      before = max(0, after - 1)
      after = min(after, len(known) - 1)
      if min(abs(known[before] - index), abs(known[after] - index)) > FAR_CELLS:
        result.append(None)
        continue
      share = (index - known[before]) / (known[after] - known[before]) if after > before and index > known[before] else 0.0
      result.append((cells[index][1] if index >= 0 else 0.0) + offsets[before] + (offsets[after] - offsets[before]) * min(1.0, share))
    return result

  def result(self) -> dict:
    heights, last = self.heights(), len(self.cells)
    way = [0.0, *(cell[1] for cell in self.cells)]
    grades = [] if self.missing > .1 * self.miles else [(after - before) / (GRADE_CELLS * CELL_MILES * FEET) * 100
                                                        for before, after in zip(way, way[GRADE_CELLS:], strict=False)]
    every = max(FEWEST_CELLS, math.ceil(last / POINTS))
    whole = lambda feet: None if feet is None else round(feet)  # noqa: E731
    points = []
    for start in range(0, last, every):
      part = self.cells[start:start + every]
      highest = lambda column, part=part: max((cell[column] for cell in part if cell[column] is not None), default=None)  # noqa: E731
      points.append([round(part[-1][0], 1), whole(heights[start + len(part)]), highest(3), highest(4),
                     int(sum(cell[5] for cell in part) * 2 > len(part))])
    steepest = lambda pick: [round(grade, 1), round(grades.index(grade) * CELL_MILES, 1)] if grades and (grade := pick(grades)) else None  # noqa: E731
    return {'step': round(every * CELL_MILES, 1), 'startFeet': whole(heights[0]), 'points': points,
            'peaks': {name: [round(value), round(at, 1)] for name, (value, at) in self.peaks.items()},
            'up': steepest(max), 'down': steepest(min),
            'climb': longest(way, grades, 1), 'descent': longest(way, grades, -1),
            'stops': [[round(at, 1), round(since), round(seconds)] for at, since, seconds in self.stops + self._stop()]}


def gentle(places: list[float], values: list[float], slope: float) -> list[float]:
  """The same values, but never changing by more than slope times the way: halfway between the lowest and the highest such line around them."""
  low, high = list(values), list(values)
  steps = [(index, index - 1) for index in range(1, len(values))] + [(index, index + 1) for index in reversed(range(len(values) - 1))]
  for index, other in steps:
    most = abs(places[index] - places[other]) * slope
    low[index], high[index] = min(low[index], low[other] + most), max(high[index], high[other] - most)
  return [(lowest + highest) / 2 for lowest, highest in zip(low, high, strict=True)]


def longest(heights, grades, sign) -> list[float] | None:
  """The longest climb, or descent with -1: miles, percent, where it begins. A flat spot on a mountain doesn't end it."""
  parts: list[tuple[int, int]] = []
  percent = lambda begin, end: (heights[end] - heights[begin]) / ((end - begin) * CELL_MILES * FEET) * 100 * sign  # noqa: E731
  for index, grade in enumerate(grades):
    if grade * sign >= STEEP:
      begin, end = index, index + GRADE_CELLS
      if parts and (begin <= parts[-1][1] + FLAT_CELLS and percent(parts[-1][0], end) >= STEEP):
        begin = parts.pop()[0]
      parts.append((begin, end))
  if not parts:
    return None
  begin, end = max(parts, key=lambda part: part[1] - part[0])
  return [round((end - begin) * CELL_MILES, 1), round(percent(begin, end) * sign, 1), round(begin * CELL_MILES, 1)]
