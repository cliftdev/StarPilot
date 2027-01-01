"""What happened where in one drive, for the page Long trips: height, grades, the hottest moments and the stops, by miles from the start.

Fed by truck_facts. Of the comma's GPS only the height is read. No position is read or kept.

The grade comes from openpilot's own pitch (carControl.orientationNED, already in the direction of travel). It shows too much uphill, and not always the
same: 0.6% in the middle of 90 recorded drives, 1 to 2.7% in some, with a trailer and without one. How much is seen from GPS: over miles its height is
right, however much it wanders by the foot. So every place gets the lean of the 8 miles to each side of it, and without 3 miles of GPS height around it
has no grade. Checked over half a mile against other drives of the same road, on 28 drives that had no part in choosing this: 99% of the grades are within
1%, nine out of ten within 0.5%, and neither the older nor the newest drives lean. Pieces of three miles did as well. On a mountain road nine out of ten
are within 0.7%. With a fixed 0.6% only 84% of the newest drives' grades were within 1%. Where the pitch and GPS differ far more than GPS wanders there
is no grade. The steepest place is picked partly because it's too steep: 96% of those were within 1%. So a grade is a whole percent.

The height is GPS over miles and the pitch in between: the pitch alone is hundreds of feet off after a few dozen miles, and GPS wanders by 50 feet, at
worst 150. A height with a bad fix, after a tunnel or at the start, must not draw a cliff. So GPS moves the line by the middle of two miles around, and
never by more than one foot in a hundred of the way. Farther than three miles from any fix the height is unknown.
"""

from bisect import bisect_left, bisect_right
import math
from statistics import median


CELL_MILES = .1
MAX_CELLS = 12_000
POINTS, FEWEST_CELLS = 160, 3  # of a drive at most, and .3 miles at least from one to the next: a long drive gets longer steps
JUMP_FEET = 150.0  # a height that jumps by more than this, and more than GENTLE since the one before, is wrong
NEAR_CELLS = 10  # a mile to each side: the middle of these decides how far GPS is from the pitch
FAR_CELLS = 30  # from the next height
GENTLE = .01  # so much of the way the line may move because of GPS
GRADE_CELLS = 5  # half a mile
TOO_STEEP = .0063  # what the pitch shows too much in the middle of all drives. Only for a height without enough GPS
LEAN_CELLS, LEAN_STEP, LEAN_BLOCK = 80, 20, 5  # its own lean: from so far to each side, worked out every two miles, out of the middles of half miles
MIN_LEAN_CELLS, FEWEST_LEAN_CELLS = 30, 10  # with a height among them: for a grade, and for the height alone
STEEP = 3.0  # percent over half a mile: a climb
FLAT_CELLS = 10  # and so much between two of them is a flat spot in one, if it is as steep as that altogether
MIN_HEIGHTS = 5  # of a drive's cells
MAX_AGAINST = 2.5  # percent between the pitch and GPS over half a mile. More, and there is no grade in it: a hard start once looked like 4% uphill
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

  @staticmethod
  def _leans(cells, known, at_least) -> list[float | None]:
    """How much of the way the pitch climbs too much, for every cell: the middle of the slopes between any two half miles around. None: not enough GPS."""
    blocks: dict[int, list[int]] = {}
    for index in known:
      blocks.setdefault(index // LEAN_BLOCK, []).append(index)
    middles = [(sum(own) / len(own) * CELL_MILES * FEET, median(cells[index][2] for index in own), len(own), own[0]) for own in blocks.values()]
    centers = [*range(0, len(cells) - 1, LEAN_STEP), len(cells) - 1]
    found = []
    for center in centers:
      around = [block for block in middles if abs(block[3] - center) <= LEAN_CELLS]
      slopes = []
      if sum(block[2] for block in around) >= at_least:
        far = max((around[-1][0] - around[0][0]) / 4, 1000.0)
        slopes = [(after[1] - before[1]) / (after[0] - before[0]) for index, before in enumerate(around) for after in around[index + 1:]
                  if after[0] - before[0] >= far]
      found.append(-median(slopes) if slopes else None)
    result: list[float | None] = []
    for index in range(len(cells)):
      number = min(index // LEAN_STEP, len(centers) - 1)
      before, after = found[number], found[min(number + 1, len(centers) - 1)]
      if before is None or after is None:
        result.append(after if before is None else before)
      else:
        way = centers[min(number + 1, len(centers) - 1)] - centers[number]
        result.append(before + (after - before) * (index - centers[number]) / way if way else before)
    return result

  def _way(self) -> tuple[list[float], list[float | None], list[bool]]:
    """At the start and at the end of every cell: how much it went up since the start by the pitch, without its lean, and the height. And whether the half
    mile from the start of a cell has a grade: the lean is known, and GPS doesn't say something else."""
    cells = [*self.cells, self._cell()]
    sizes = [CELL_MILES * FEET] * len(self.cells) + [max(0.0, self.miles - len(self.cells) * CELL_MILES) * FEET]
    way, straight, known = [], cells, self._trusted(cells)
    for _ in range(2):  # with the lean gone it's clearer where GPS jumps
      leans = self._leans(cells, known, FEWEST_LEAN_CELLS)
      lean, taken = next((lean for lean in leans if lean is not None), 0.0), 0.0
      way, straight = [0.0], []
      for index, cell in enumerate(cells):
        lean = lean if leans[index] is None else leans[index]
        straight.append((*cell[:2], None if cell[2] is None else cell[2] + taken + lean * sizes[index] / 2))
        taken += lean * sizes[index]
        way.append(cell[1] - taken)
      known = self._trusted(straight)
    sure = [lean is not None for lean in self._leans(cells, known, MIN_LEAN_CELLS)]
    wrong = [abs(against) > MAX_AGAINST for against in self._against(straight, known)]
    good = [all(sure[index:index + GRADE_CELLS]) and not any(wrong[max(0, index - GRADE_CELLS + 1):index + GRADE_CELLS]) for index in range(len(cells))]
    return way, self._heights(way, straight, known), good

  @staticmethod
  def _against(cells, known) -> list[float]:
    """For every half mile that begins at a cell: by how many percent the pitch climbs more than GPS from its start to its end. Zero where GPS can't tell."""
    result = []
    for index in range(len(cells)):
      start, end = ([cells[other][2] for other in known[bisect_left(known, first):bisect_left(known, first + GRADE_CELLS)]]
                    for first in (index - GRADE_CELLS // 2, index + GRADE_CELLS - GRADE_CELLS // 2))
      result.append((median(start) - median(end)) / (GRADE_CELLS * CELL_MILES * FEET) * 100 if min(len(start), len(end)) >= 3 else 0.0)
    return result

  @staticmethod
  def _heights(way, cells, known) -> list[float | None]:
    if len(known) < MIN_HEIGHTS:
      return [None] * len(way)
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
      result.append(way[index + 1] + offsets[before] + (offsets[after] - offsets[before]) * min(1.0, share))
    return result

  def heights(self) -> list[float | None]:
    """Of the start and of the end of every cell, in feet above the sea."""
    return self._way()[1]

  def result(self, found=None) -> dict:
    way, heights, good = found or self._way()
    last = len(self.cells)
    way = way[:last + 1]
    grades = [None] * max(0, last + 1 - GRADE_CELLS) if self.missing > .1 * self.miles else [
      (after - before) / (GRADE_CELLS * CELL_MILES * FEET) * 100 if good[index] else None
      for index, (before, after) in enumerate(zip(way, way[GRADE_CELLS:], strict=False))]
    every = max(FEWEST_CELLS, math.ceil(last / POINTS))
    whole = lambda feet: None if feet is None else round(feet)  # noqa: E731
    points = []
    for start in range(0, last, every):
      part = self.cells[start:start + every]
      highest = lambda column, part=part: max((cell[column] for cell in part if cell[column] is not None), default=None)  # noqa: E731
      points.append([round(part[-1][0], 1), whole(heights[start + len(part)]), highest(3), highest(4),
                     int(sum(cell[5] for cell in part) * 2 > len(part))])
    certain = [grade for grade in grades if grade is not None]
    steepest = lambda pick: [round(grade, 1), round(grades.index(grade) * CELL_MILES, 1)] if certain and (grade := pick(certain)) is not None else None  # noqa: E731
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
    if grade is not None and grade * sign >= STEEP:
      begin, end = index, index + GRADE_CELLS
      if parts and (begin <= parts[-1][1] + FLAT_CELLS and percent(parts[-1][0], end) >= STEEP):
        begin = parts.pop()[0]
      parts.append((begin, end))
  if not parts:
    return None
  begin, end = max(parts, key=lambda part: part[1] - part[0])
  return [round((end - begin) * CELL_MILES, 1), round(percent(begin, end) * sign, 1), round(begin * CELL_MILES, 1)]
