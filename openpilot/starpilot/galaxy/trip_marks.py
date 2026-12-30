"""Moments the driver marked: one press on the phone's "Mark" button, found again in the trip log.

The comma's own bookmark (a swipe to the left on its road picture) is in the recording already, and the trip log reads
it from there. This file is for the button on the phone. It doesn't send openpilot's bookmark message: that belongs to
the comma's screen program, and selfdrived would show a notice over the road for it. Instead the press is written here,
with the recording's own clock, and the minute being recorded gets the same "keep" flag that a swipe gives it. The
deleter protects only the five newest such minutes of all drives (and the two before each). So one drive full of marks
takes two of these places at most, and pushes out at most two older ones. The marks themselves are all in the list.

A press costs one short line and one fsync in Galaxy's process. Who was driving and how fast is read from the recording
later, together with the drive.
"""

from collections.abc import Callable
import math
import os
from pathlib import Path
import re
import threading
import time

from openpilot.common.swaglog import cloudlog
from openpilot.starpilot.galaxy.drive_history import DIR_FLAGS, SEGMENT_NAME
from openpilot.starpilot.galaxy.recording_library import PRESERVE_ATTR
from openpilot.starpilot.galaxy.trip_log import TripStore, parse_json


MARK_VERSION = 1
MAX_MARKS_PER_DRIVE = 100
MAX_KEPT_PER_DRIVE = 2
MAX_AGO_MS = 60_000
MAX_WORD = 60
PRESS = re.compile(r'[0-9a-f]{16}')
MARK_ID = re.compile(r'(?P<route>[^:]{1,160}):(?P<mono>[0-9]{1,19})')
ROTATION_S = .3  # between two minutes the new folder exists for a moment without its lock


class NotRecording(Exception):
  pass


def mark_id(route: str, mono_ns: int) -> str:
  return f'{route}:{mono_ns}'


def valid_word(value) -> str:
  if type(value) is not str or len(value) > MAX_WORD or not value.isprintable():
    raise ValueError(f'Use up to {MAX_WORD} characters')
  return value.strip()


def parse_mark(line: bytes) -> dict | None:
  """Only what this version knows. A damaged line, or one without its place in a recording, is left out."""
  value = parse_json(line)
  if value is None or type(value.get('id')) is not str or not (match := MARK_ID.fullmatch(value['id'])):
    return None
  try:
    word = valid_word(value.get('word', ''))
  except ValueError:
    word = ''
  wall, press = value.get('wallTime'), value.get('press')
  return {'id': value['id'], 'routeId': match['route'], 'monoNs': int(match['mono']), 'source': 'screen' if value.get('source') == 'screen' else 'phone',
          'wallTime': wall if type(wall) in (int, float) and math.isfinite(wall) and 0 < wall < 1e10 else None,
          'press': press if type(press) is str and PRESS.fullmatch(press) else None, 'word': word}


class MarkStore(TripStore):
  """The trip log's kind of file: lines are only added, the newest one of a mark counts, a power cut costs at most the last."""
  KEY = 'id'
  parse = staticmethod(parse_mark)
  follow = staticmethod(lambda before, record: record)


class TripMarks:
  def __init__(self, route: Callable[[], str | None], root: Path, store: Path, *,
               clock=time.time,  # noqa: TID251 the time of day for the list; places in the recording go by boottime
               boottime=lambda: time.clock_gettime_ns(time.CLOCK_BOOTTIME)):
    """route returns the drive the recorder is writing now, boottime is the clock of every recorded message."""
    self.route, self.root, self.clock, self.boottime = route, root, clock, boottime
    self.store = MarkStore(store)
    self.lock = threading.Lock()

  def records(self) -> dict[str, dict]:
    with self.lock:
      return dict(self.store.records)

  def times(self, route: str) -> list[int]:
    return [mark['monoNs'] for mark in self.records().values() if mark['routeId'] == route and mark['source'] == 'phone']

  def _recording(self) -> tuple[str, int] | None:
    """The drive and the minute being recorded, None if nothing is."""
    route = self.route()
    if type(route) is not str or not SEGMENT_NAME.fullmatch(f'{route}--0'):
      return None
    for attempt in range(2):
      if attempt:
        time.sleep(ROTATION_S)
      with os.scandir(self.root) as entries:
        numbers = [int(match['number']) for entry in entries if (match := SEGMENT_NAME.fullmatch(entry.name)) and match['route'] == route]
      if numbers and (self.root / f'{route}--{max(numbers)}' / 'rlog.lock').exists():
        return route, max(numbers)
    return None

  def _kept(self, segment: str) -> bool:
    try:
      return os.getxattr(self.root / segment, PRESERVE_ATTR, follow_symlinks=False) == b'1'
    except OSError:
      return False  # not kept, or gone

  def _keep(self, route: str, number: int) -> bool:
    try:
      kept = {other for other in range(number + 1) if self._kept(f'{route}--{other}')}
      if number in kept or len(kept) >= MAX_KEPT_PER_DRIVE:
        return number in kept
      fd = os.open(self.root / f'{route}--{number}', DIR_FLAGS)
      try:
        os.setxattr(fd, PRESERVE_ATTR, b'1')
      finally:
        os.close(fd)
      return True
    except OSError:
      cloudlog.exception("a marked minute can't be kept from the deleter")
      return False

  def mark(self, payload) -> dict:
    """One press. The phone repeats a press it got no answer for, with the same number and its age, so it counts once and at its own time."""
    now = self.boottime()
    if (type(payload) is not dict or set(payload) != {'press', 'agoMs'} or
        type(payload['press']) is not str or not PRESS.fullmatch(payload['press']) or
        type(payload['agoMs']) is not int or not 0 <= payload['agoMs'] <= MAX_AGO_MS):
      raise ValueError('Invalid mark')
    with self.lock:
      known = next((mark for mark in self.store.records.values() if mark['press'] == payload['press']), None)
      if known is not None:
        return {'saved': True, 'id': known['id']}
      if (recording := self._recording()) is None:
        raise NotRecording('No drive is being recorded')
      route, segment = recording
      if sum(mark['routeId'] == route for mark in self.store.records.values()) >= MAX_MARKS_PER_DRIVE:
        raise NotRecording('This drive has enough marks')
      identifier = mark_id(route, now - payload['agoMs'] * 1_000_000)
      self.store.append({'id': identifier, 'version': MARK_VERSION, 'source': 'phone', 'press': payload['press'],
                         'wallTime': round(self.clock() - payload['agoMs'] / 1000, 1), 'word': ''})
      cloudlog.event('trip mark', id=identifier)  # recorded with the drive, so whoever has the logs finds the place without this file
      return {'saved': True, 'id': identifier, 'kept': self._keep(route, segment)}

  def word(self, payload, on_screen: Callable[[str], bool]) -> dict:
    """The word for a mark. on_screen says whether an id is a swipe on the comma that the trip log has read."""
    if type(payload) is not dict or set(payload) != {'id', 'word'} or type(payload['id']) is not str:
      raise ValueError('Invalid word')
    word = valid_word(payload['word'])
    with self.lock:
      mark = self.store.records.get(payload['id'])
      if mark is None:
        if not MARK_ID.fullmatch(payload['id']) or not on_screen(payload['id']):
          raise ValueError('This mark is gone')
        mark = {'id': payload['id'], 'source': 'screen', 'wallTime': None, 'press': None}
      self.store.append({key: mark[key] for key in ('id', 'source', 'wallTime', 'press')} | {'version': MARK_VERSION, 'word': word})
    return {'saved': True}
