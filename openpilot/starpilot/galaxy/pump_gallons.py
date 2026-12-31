"""What the pump showed at a fill-up, typed in on the page Fuel by whoever likes to. Nothing here ever asks for it.

What it corrects: the engine's count of the gallons, and with it the mpg. Each amount is compared with what the engine counted since the fill-up
before. A tank that was only partly filled counts too: what the gauge shows more or less than after the fill-up before is put on top.

It says something from three fill-ups on, by the one in the middle. So a wrong amount among them moves the result only as far as the next one, and an
amount that is far from the engine's count is left out and the page says so.

What it doesn't change: the miles left. They are the gauge's gallons times the miles for each of them, and the engine's count is only the way from one to
the other. If it counts 5% too little, its mpg is 5% too high and its share of the gauge 5% too low, and the miles stay what they are.
"""

from collections.abc import Callable
from pathlib import Path
from statistics import median

from openpilot.starpilot.galaxy.trailers import DRIVE
from openpilot.starpilot.galaxy.trip_log import TripStore, _number, parse_json


PUMP_VERSION = 1
LEAST, MOST = 1.0, 60.0  # there are tanks of 31 and of 50 gallons for this truck, and a pump can run on a little
# What counts. The gauge is within half a gallon or so, so of a small amount the share that is wrong gets too large.
MIN_GALLONS, FITS, MIN_ENTRIES, RECENT = 10.0, (.8, 1.25), 3, 10


def valid_gallons(value) -> float | None:
  """None: nothing typed in, or taken back."""
  if value is None:
    return None
  if _number(value, LEAST) is None or value > MOST:
    raise ValueError(f'Use {LEAST:.0f} to {MOST:.0f} gallons')
  return round(value, 3)  # as pumps show it


def parse_line(line: bytes) -> dict | None:
  value = parse_json(line)
  if value is None or value.get('kind') != 'pump' or type(value.get('drive')) is not str or not DRIVE.fullmatch(value['drive']):
    return None
  try:
    return {'key': value['drive'], 'kind': 'pump', 'drive': value['drive'], 'gallons': valid_gallons(value.get('gallons'))}
  except ValueError:
    return None


class PumpStore(TripStore):
  """The trip log's kind of file, in one of its own that an older version never opens: lines are only added, the newest one of a fill-up counts."""
  KEY = 'key'
  parse = staticmethod(parse_line)
  follow = staticmethod(lambda before, record: record)


class PumpGallons:
  """A fill-up goes by the drive it was seen in. The caller lets one phone in after the other."""

  def __init__(self, path: Path):
    self.store = PumpStore(path)

  def of(self, drive: str) -> float | None:
    record = self.store.records.get(drive)
    return record['gallons'] if record is not None else None

  def change(self, drive, gallons, before, known: Callable[[], set[str]]):
    """gallons: None takes it back. before: what the phone showed when it was typed in. Another phone can have changed it since."""
    gallons, before = valid_gallons(gallons), valid_gallons(before)
    if type(drive) is not str or drive not in known():
      raise ValueError("This fill-up isn't on the page any more")
    now = self.of(drive)
    if gallons == now:  # sent once more
      return
    if before != now:
      raise ValueError('This has changed since you opened it')
    self.store.append({'key': drive, 'kind': 'pump', 'drive': drive, 'gallons': gallons, 'version': PUMP_VERSION})


def compared(gallons: float | None, counted: float | None) -> str | None:
  """counted: what the engine says went out since the fill-up before. 'counts', or why not: 'first', 'small' or 'off'. None without an amount."""
  if gallons is None:
    return None
  if counted is None:
    return 'first'
  if counted <= 0 or not FITS[0] <= gallons / counted <= FITS[1]:
    return 'off'
  return 'small' if min(gallons, counted) < MIN_GALLONS else 'counts'


def correction(fills: list[dict], mpg: float | None) -> dict | None:
  """fills, the newest first, with 'pump', 'counted' and 'compared'. mpg: by the engine's count."""
  ratios = [fill['pump'] / fill['counted'] for fill in fills if fill['compared'] == 'counts'][:RECENT]
  if len(ratios) < MIN_ENTRIES:
    return None
  ratio = median(ratios)
  return {'count': len(ratios), 'ratio': round(ratio, 3), 'mpg': None if mpg is None else round(mpg / ratio, 1)}
