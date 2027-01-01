"""The climbs and descents of one drive, for the page Hills: how large they are and what the truck did on them.

Fed by truck_facts. No position is read or kept, and nothing says where a hill is: only how large it is and when it was driven.

A hill is found with the pitch of truck_course, its lean taken out, and only where that has a grade. Then GPS has to see it too. Each of them alone makes
hills that aren't there, and whoever looks for the largest finds exactly those: the pitch made 127 feet out of 33. Tried on 90 recorded drives with 821
miles, 753 of them with a grade:
- A climb is the stretch that gains the most over one foot in a hundred. It ends where it has lost 30 feet or 15% of its gain against that. With 20 feet
  one hill was one in two drives and two in the third.
- Its feet are the pitch's, moved by as much as GPS's height differs between both ends. Both have to make it 120 feet or more. Without a height of GPS near
  both ends nobody can say, and it is none. Of nine hills under 220 feet that the pitch alone found GPS didn't see three, and one it couldn't see.
- The truth were the GPS heights of all other drives that passed both ends, where there were three or more: 81 hills from 50 feet on, most of them on the
  roads driven each day. Nine out of ten had their feet within 22, three out of four within 15, and 6 too much in the middle. The worst was 75 off: there the
  drive's own GPS was wrong like its pitch. The steepest half mile was within 0.8% for nine out of ten, 2.4% at worst. By the pitch alone nine out of ten
  were within 37 feet.
- From 120 feet on there are 15. Eight of them are on roads that other drives took, all within 30 feet.
What slowed the truck comes from its own messages. The brakes are in the message of the speed: the pedal (never there without the brake switch in another
message) and the pressure, which the cruise also makes without a foot. The engine burns nothing while the truck pushes it.
"""

from array import array
import math
from statistics import median

from openpilot.starpilot.galaxy.truck_course import CELL_MILES, FEET, GRADE_CELLS, Course


LEAST_FEET = 120
FLAT, BACK_FEET, BACK_SHARE = .01, 30.0, .15
ENDS = 1, 2, 5, 10  # cells to each side of an end: where GPS's height is looked for, the nearest first
MOST = 3  # climbs of a drive, and descents: those with the most feet, the longest and the steepest always
STEPS = 12  # of the line along a hill
PEDAL, PRESSURE = 5, 10  # out of 4095
STANDING_MPH = .5
NO_FUEL = .3 / 3600 / 3.785411784  # gallons a second, as in truck_facts
TEMPERATURES = ('coolantF', 'oilF', 'transmissionF')
GEARS = 6
SLOWED = ('foot', 'cruiseBrakes', 'exhaust', 'noFuel', 'cruise')
# What is kept of every cell
SECONDS, STANDING, LOWEST, HIGHEST, RPM = range(5)
GEAR, SLOW, LAST, HOTTEST = 5, 5 + GEARS, 5 + GEARS + len(SLOWED), 5 + GEARS + len(SLOWED) + len(TEMPERATURES)
SIZE = HOTTEST + len(TEMPERATURES)


class Hills:
  def __init__(self):
    self.cells = array('f')  # SIZE numbers for each of truck_course's cells, nan for what isn't known
    self.temperatures = [math.nan] * len(TEMPERATURES)
    self.pedal = self.pressure = None
    self.open = self._new()

  def _new(self) -> list[float]:
    return [0.0, 0.0, math.nan, math.nan, math.nan, *[0.0] * (GEARS + len(SLOWED)), *self.temperatures, *self.temperatures]

  def brakes(self, data: bytes | None):
    """The message of the speed."""
    self.pedal, self.pressure = (None, None) if data is None else ((data[2] & 15) << 8 | data[3], (data[0] & 15) << 8 | data[1])

  def fast(self, step, speed, gallons, values, exhaust, cells):
    """Ten times a second. exhaust: the exhaust brake really slows. cells: how many truck_course has by now."""
    own = self.open
    own[SECONDS] += step
    if speed is not None:
      own[STANDING] += step * (speed < STANDING_MPH)
      # Written so that the first value replaces nan
      own[LOWEST] = own[LOWEST] if own[LOWEST] <= speed else speed
      own[HIGHEST] = own[HIGHEST] if own[HIGHEST] >= speed else speed
    if (rpm := values['engineRpm']) is not None:
      own[RPM] = own[RPM] if own[RPM] >= rpm else rpm
    cruise, foot = values['cruise'], None if self.pedal is None else self.pedal > PEDAL
    moving = speed is not None and speed >= STANDING_MPH
    own[SLOW] += math.nan if foot is None else step * (foot and moving)
    own[SLOW + 1] += math.nan if foot is None or cruise is None else step * (not foot and cruise == 'active' and self.pressure > PRESSURE)
    own[SLOW + 2] += step * exhaust
    own[SLOW + 3] += math.nan if gallons is None else step * (moving and gallons < NO_FUEL * step)
    own[SLOW + 4] += math.nan if cruise is None else step * (cruise == 'active')
    if cells * SIZE > len(self.cells):
      self.cells.extend(own)
      self.open = self._new()

  def slow(self, seconds, speed, gear, driving, values):
    """Once a second. gear: the one it is really in, driving: whether D is chosen."""
    if speed is not None and speed >= STANDING_MPH and gear is not None and driving:
      self.open[GEAR + gear - 1] += seconds
    for index, name in enumerate(TEMPERATURES):
      if (value := values[name]) is not None:
        self.temperatures[index] = self.open[LAST + index] = value
        self.open[HOTTEST + index] = max(value, self.open[HOTTEST + index]) if self.open[HOTTEST + index] == self.open[HOTTEST + index] else value

  @staticmethod
  def _heights(course, way) -> list[float | None]:
    """How much higher GPS is than the line, in the middle of every cell. Not where its height jumps."""
    leans = [0.0, *(cell[1] - feet for cell, feet in zip(course.cells, way[1:], strict=False))]  # what was taken off the pitch until there
    heights = [None if cell[2] is None else cell[2] + (leans[index] + leans[index + 1]) / 2 for index, cell in enumerate(course.cells)]
    trusted = set(course._trusted([(None, None, height) for height in heights]))
    return [height if index in trusted else None for index, height in enumerate(heights)]

  @staticmethod
  def _drift(heights, first, last) -> float | None:
    """How much more GPS goes up from one end of a hill to the other than the line does. None: it has no height near one of them."""
    for cells in ENDS:
      if 2 * cells <= last - first:  # else both would look at the same places
        foot, top = ([height for height in heights[max(0, end - cells):end + cells] if height is not None] for end in (first, last))
        if foot and top:
          return median(top) - median(foot)
    return None

  def result(self, course: Course, found) -> dict:
    """found: what course._way() says. Without a known grade there is no hill, and miles says how much of the drive could be looked at."""
    way, _, good = found
    last = min(len(course.cells), len(self.cells) // SIZE)
    known = [False] * (last + 1)
    if course.missing <= .1 * course.miles:
      for index in range(last - GRADE_CELLS + 1):
        if good[index]:
          known[index:index + GRADE_CELLS + 1] = [True] * (GRADE_CELLS + 1)
    line = [way[index] if known[index] else None for index in range(last + 1)]
    seen = [known[index] and known[index + 1] for index in range(last)]
    hills, heights = [], self._heights(course, way)
    for sign in (1, -1):
      checked = []
      for first, last in find(line, sign):
        # The line picks its own faults: what it makes too high is more often a hill. So GPS has to see one of that size too.
        if (drift := self._drift(heights, first, last)) is not None and \
           sign * (line[last] - line[first] + drift) >= max(LEAST_FEET, (last - first) * FLAT * CELL_MILES * FEET):
          checked.append(self._hill(course, line, good, sign, first, last, drift))
      hills += largest(checked)
    towed = sum(one and cell[5] for one, cell in zip(seen, course.cells, strict=False))
    return {'miles': round(sum(seen) * CELL_MILES, 1), 'towMiles': round(towed * CELL_MILES, 1),
            'hills': sorted(hills, key=lambda hill: hill['at'])}

  def _hill(self, course, line, good, sign, first, last, drift) -> dict:
    """drift, see _drift, is spread over the whole way, so the steepest half mile gets its share."""
    cells = [self.cells[index * SIZE:(index + 1) * SIZE] for index in range(first, last)]
    column = lambda index: [cell[index] for cell in cells]  # noqa: E731
    total = lambda index: None if math.isnan(value := sum(column(index))) else round(value)  # noqa: E731
    known = lambda values: [value for value in values if value == value]  # noqa: E731
    pick = lambda index, which, own=None: round(which(seen)) if (seen := known(own or column(index))) else None  # noqa: E731
    before = self.cells[(first - 1) * SIZE:first * SIZE] if first else cells[0]
    # The half miles in it. In a hill shorter than that: those with all of it, else any that touches it
    inside, touching = range(min(first, last - GRADE_CELLS), max(first, last - GRADE_CELLS) + 1), range(first - GRADE_CELLS, last + 1)
    grades = next(own for places in (inside, touching) if (own := [(line[index + GRADE_CELLS] - line[index]) * sign for index in places
                                                                   if 0 <= index < len(line) - GRADE_CELLS and good[index]]))
    steepest = max(grades) + sign * drift * min(1.0, GRADE_CELLS / (last - first))
    borders = [first + round(part * (last - first) / min(STEPS, last - first)) for part in range(min(STEPS, last - first) + 1)]
    steps = [cells[low - first:high - first] for low, high in zip(borders, borders[1:], strict=False)]
    seconds = [sum(cell[SECONDS] for cell in step) for step in steps]
    gears = [round(sum(column(GEAR + index))) for index in range(GEARS)]
    return {
      'feet': round(line[last] - line[first] + drift), 'miles': round((last - first) * CELL_MILES, 1),
      'steepest': round(steepest / (GRADE_CELLS * CELL_MILES * FEET) * 100, 1),
      'at': round(course.cells[first - 1][0]) if first else 0, 'seconds': round(sum(column(SECONDS))), 'standing': total(STANDING),
      'mph': [pick(LOWEST, min), pick(HIGHEST, max)], 'rpm': pick(RPM, max), 'gears': gears if any(gears) else None,
      **{name: [pick(0, min, [before[LAST + index] if before[LAST + index] == before[LAST + index] else cells[0][LAST + index]]), pick(HOTTEST + index, max)]
         for index, name in enumerate(TEMPERATURES)},
      'tow': int(sum(course.cells[index][5] for index in range(first, last)) * 2 > last - first),
      'slowed': [total(SLOW + index) for index in range(len(SLOWED))],
      'line': [[round(line[high] - line[first] + drift * (high - first) / (last - first)) for high in borders[1:]],
               [round(len(step) * CELL_MILES / second * 3600) if second else None for step, second in zip(steps, seconds, strict=True)],
               [pick(0, max, [cell[HOTTEST + 2] for cell in step]) for step in steps]],
    }


def find(line: list[float | None], sign: int) -> list[tuple[int, int]]:
  """The climbs, or with -1 the descents: the borders where they begin and end. line: feet at each border, None where there is no grade."""
  found, low, high = [], 0, 0
  gain = lambda index: sign * line[index] - index * FLAT * CELL_MILES * FEET  # noqa: E731

  def close():
    if line[low] is not None and sign * (line[high] - line[low]) >= LEAST_FEET:
      found.append((low, high))

  for index, feet in enumerate(line):
    if feet is None or line[low] is None:
      close()
      low = high = index
    elif gain(index) > gain(high):
      high = index
    elif gain(index) < gain(low) or gain(high) - gain(index) > max(BACK_FEET, BACK_SHARE * (gain(high) - gain(low))):
      close()
      low = high = index
  if line:
    close()
  return found


def largest(hills: list[dict]) -> list[dict]:
  """A day in the mountains has dozens. The one with the most feet, the longest and the steepest stay, and then those with the most feet."""
  by_feet = sorted(hills, key=lambda hill: -abs(hill['feet']))
  kept = []
  orders = (lambda hill: abs(hill['feet']), lambda hill: hill['miles'], lambda hill: hill['steepest'])
  for hill in [*(max(hills, key=key) for key in orders if hills), *by_feet]:
    if len(kept) < MOST and not any(hill is other for other in kept):
      kept.append(hill)
  return kept
