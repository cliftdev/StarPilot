"""Brings drives that were read on another computer into the comma's trip log. Run by hand, once, while Galaxy isn't running:

  python -m openpilot.starpilot.galaxy.trip_merge FILE.jsonl [--look]

Reading a drive costs the comma seven seconds of processor time a minute, so months of old drives are read elsewhere. This only
adds lines at the end of the trip log, like the trip log itself. So:
- No drive that is there gets lost or doubled: the newest line of a drive counts, and it is only written if it says more.
- The power can go at any moment. What was written stays, a line cut off costs only itself, and the next run does the rest.
- A second run finds nothing left to do.
A line can also have the form of the drive's way ("way"). That goes into the file it has here, and never into the trip log.
"""

import json
from pathlib import Path
import sys

from openpilot.starpilot.galaxy.trip_log import MAX_STORE_BYTES, SAME_SECONDS, TripStore, WayStore, joined, parse_json, parse_record, written


# What truck_facts says since without another TRIP_VERSION, because no drive had to be read again for it. A line can lack it and be of the newest version.
LATER = ('warming', 'hills')


def added(mine: str | None, theirs: str | None) -> str | None:
  """What the truck says as it stands here, and only the later values out of the other line where they are missing."""
  facts, more = (json.loads(text) if text else None for text in (mine, theirs))
  if facts is None or more is None:
    return mine
  new = {key: more[key] for key in LATER if facts.get(key) is None and more.get(key) is not None}
  return json.dumps(facts | new, separators=(',', ':')) if new else mine


def combine(mine: dict | None, theirs: dict) -> dict | None:
  """The line to write, None if the trip log knows all of it. The longer look at a drive counts, see trip_log.joined.
  Of two that are as long the one here counts, but what the truck says comes from the newer program: that knows more. LATER is only ever added."""
  if mine is None:
    return theirs
  best, other = (theirs, mine) if (theirs['seconds'] or 0) > (mine['seconds'] or 0) + SAME_SECONDS else (mine, theirs)
  result = joined(best, other)
  newer = theirs['version'] > mine['version'] and theirs['truck'] is not None and abs((theirs['seconds'] or 0) - (mine['seconds'] or 0)) <= SAME_SECONDS
  if newer:
    result['truck'] = added(theirs['truck'], mine['truck'])
  elif abs((theirs['seconds'] or 0) - (mine['seconds'] or 0)) <= SAME_SECONDS:
    result['truck'] = added(result['truck'], theirs['truck'])
  # The version says what a line holds. With everything in it there is no need to read the drive once more.
  if (best['truck'] is None or newer) and result['truck'] is not None and result['report'] is not None:
    result['version'] = max(best['version'], other['version'])
  return None if result == mine else result


def merge(store: TripStore, lines: bytes, write: bool = True) -> dict:
  counts = {'added': 0, 'completed': 0, 'there': 0, 'damaged': 0}
  ways = WayStore(store.path.with_name('ways.jsonl'))
  size = store.path.stat().st_size if store.path.exists() else 0
  for line in lines.split(b'\n'):
    if not line.strip():
      continue
    if (theirs := parse_record(line)) is None or theirs['miles'] is None:
      counts['damaged'] += 1
      continue
    mine = store.records.get(theirs['routeId'])
    new_way = ways.keep(theirs['routeId'], (parse_json(line) or {}).get('way'), write)
    if (result := combine(mine, theirs)) is None:
      counts['completed' if new_way else 'there'] += 1
      continue
    if write:
      record = written(result)
      size += len(json.dumps(record))
      if size > MAX_STORE_BYTES:
        raise OSError('The trip log has no room for these drives')  # it reads only its last bytes: the oldest drives would be lost
      store.append(record)
    counts['added' if mine is None else 'completed'] += 1
  return counts


def main(arguments: list[str]) -> int:
  from openpilot.starpilot.storage import galaxy_storage_root
  if not arguments or len(arguments) > 2 or arguments[1:] not in ([], ['--look']):
    print('FILE.jsonl [--look]')
    return 2
  look = len(arguments) == 2
  store = TripStore(galaxy_storage_root() / 'trip-log.jsonl')
  before = set(store.records)
  counts = merge(store, Path(arguments[0]).read_bytes(), not look)
  after = set(TripStore(store.path).records)  # as Galaxy will find it
  print(f"{len(before)} drives before, {len(after)} now. " + ('Nothing written. ' if look else '') +
        ', '.join(f'{count} {name}' for name, count in counts.items()) + '. Galaxy reads the trip log when it starts, so the pages show them after that.')
  return 0 if look or before <= after and len(after) == len(before) + counts['added'] else 1


if __name__ == '__main__':
  sys.exit(main(sys.argv[1:]))
