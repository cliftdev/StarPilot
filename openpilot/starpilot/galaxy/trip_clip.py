"""Watching a marked moment: about twenty seconds of road video around it, and what the truck and openpilot did meanwhile.

The clip is cut out of the comma's own small road video when somebody looks. The cut copies the pictures as they are, which takes a tenth
of a second. Video and numbers share the recorder's clock: the short log says when each picture was taken, and every message of the full
log carries its time. The comma deletes its oldest recordings, so in Park trip_keep puts the clips of all marks away, and those are shown
from there.

The full log of a minute takes the comma some seconds. So the page gets the video first, and the numbers come from a process of their own
that stands behind everything else and ends with Galaxy, see trip_reader_start. All of it only while the truck is parked.
"""

from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import select
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

import numpy as np

from openpilot.cereal import log
from openpilot.starpilot.galaxy.drive_history import SEGMENT_NAME
from openpilot.starpilot.galaxy.log_follow import LogFollower, can_frames
from openpilot.starpilot.galaxy.recording_http import open_recording
from openpilot.starpilot.galaxy.recording_media import SOURCE_NAME, MediaLease, VerifiedClip
from openpilot.starpilot.galaxy.trip_marks import MARK_ID
from openpilot.starpilot.galaxy.trip_reader import START
from openpilot.starpilot.galaxy.truck_live import CAMERA_BUS, CRUISE, FINGERPRINT, SENT_BUS, Pedals
from openpilot.starpilot.galaxy.truck_rows import FAST_SOURCES, FRESH_S, ROW_INTERVAL_S, SERVICES, project


SECOND, MINUTE = 10**9, 60 * 10**9  # all times here are the recorder's: nanoseconds since the comma started
BEFORE, AFTER = 12 * SECOND, 8 * SECOND  # the driver presses after something happened
PICTURE = SECOND // 20
NEAR = 2 * SECOND  # a mark this close to the recorded pictures belongs to them
KEY_PICTURE = 8  # V4L2_BUF_FLAG_KEYFRAME. Only with such a picture a video can begin: one in 15, every 0.75 s
PICTURES = 'qNarrowRoadEncodeIdx'
COLUMNS = ('speedMph', 'cruise', 'cruiseSetMph', 'autoPedals', 'autoGas', 'autoBrake', 'youGas', 'youBrake', 'steers', 'hands', 'wheelDeg', 'laneLeftIn',
           'laneRightIn', 'aheadFt', 'gapS', 'closingMph')
ADDRESSES = np.isin(np.arange(0x800), [address for _, address in FAST_SOURCES])
READ_TIMEOUT_S, STEP_S = 40, .2  # the longest wait for the numbers, and how often it is asked whether somebody may still see them
KEPT = 8  # answers of the reading process


class NoClip(Exception):
  """state: 'gone' (deleted, or never recorded), 'recording' (its minute isn't finished), 'unreadable', or 'deleted' by the driver."""

  def __init__(self, state: str):
    super().__init__(state)
    self.state = state


@dataclass(frozen=True)
class Clip:
  segments: tuple[tuple[str, int], ...]  # one or two folders, and when the first picture in each was taken
  start: int  # the first picture shown: the video's zero
  end: int  # the last one
  pictures: int


def pictures(folder: Path) -> Iterator[tuple[int, bool]]:
  """When each picture of the small road video was taken, and whether a video can begin with it."""
  with closing(LogFollower(folder / 'qlog.zst', (PICTURES,))) as follower:
    while (messages := follower.read()) is not None:
      for _, raw in messages:
        with log.Event.from_bytes(raw) as event:
          index = getattr(event, PICTURES)
          yield int(index.timestampEof), bool(index.flags & KEY_PICTURE)


def _pictures(folder: Path) -> list[tuple[int, bool]]:
  try:
    return list(pictures(folder))
  except OSError:
    return []


def _closed(folder: Path) -> bool:
  return not any(name.endswith('.lock') for name in os.listdir(folder))


def _video(folder: Path) -> bool:
  path = folder / SOURCE_NAME
  return path.is_file() and path.stat().st_size > 0


def find(root: Path, route: str, mark: int, whole: bool = False) -> Clip:
  """Where the moment is in the recordings. Raises NoClip. If the next minute isn't closed yet the clip ends early; with whole there is none until then."""
  with os.scandir(root) as entries:
    folders = {int(match['number']): root / entry.name for entry in entries if (match := SEGMENT_NAME.fullmatch(entry.name)) and match['route'] == route}
  if not folders:
    raise NoClip('gone')
  newest = max(folders)
  recording = not _closed(folders[newest])
  begin = None
  for number in sorted(folders):  # the first minutes of a drive can be gone already, or damaged
    try:
      with closing(pictures(folders[number])) as found:
        begin = next(found, None)
    except OSError:
      continue
    if begin is not None:
      break
  if begin is None:
    raise NoClip('recording' if recording else 'unreadable')
  guess = number + (mark - begin[0]) // MINUTE  # a minute is 1,200 pictures and not to the millisecond 60 seconds
  for number in (guess, guess - 1, guess + 1):
    if number in folders and (here := _pictures(folders[number])) and here[0][0] - NEAR <= mark <= here[-1][0] + NEAR:
      break
  else:  # the recorder writes its log in large pieces, so what is on the disk of the newest minute can end long before the mark
    if recording and (guess >= newest or guess + 1 == newest and guess in folders):
      raise NoClip('recording')
    raise NoClip('unreadable' if guess in folders and not _pictures(folders[guess]) else 'gone')
  if not _closed(folders[number]):
    raise NoClip('recording')
  if not _video(folders[number]):
    raise NoClip('gone')
  parts = [(folders[number], here)]
  for other, missing in ((number - 1, mark - BEFORE < here[0][0]), (number + 1, mark + AFTER > here[-1][0] + PICTURE)):
    if not missing or other not in folders:
      continue
    if not _closed(folders[other]):
      if whole:
        raise NoClip('recording')
    elif _video(folders[other]) and (there := _pictures(folders[other])):
      parts.insert(0 if other < number else 1, (folders[other], there))
  keys = [taken for _, part in parts for taken, key in part if key and taken <= mark + AFTER]
  if not keys:
    raise NoClip('unreadable')
  start = max((taken for taken in keys if taken <= mark - BEFORE), default=keys[0])
  shown = [taken for _, part in parts for taken, _ in part if start <= taken <= mark + AFTER]
  return Clip(tuple((folder.name, part[0][0]) for folder, part in parts if part[-1][0] >= start and part[0][0] <= shown[-1]), start, shown[-1], len(shown))


def shown(identifier: str, clip: Clip) -> dict:
  return {'schemaVersion': 1, 'state': 'ready', 'seconds': round((clip.end + PICTURE - clip.start) / SECOND, 2),
          'mark': round((int(identifier.rpartition(':')[2]) - clip.start) / SECOND, 2)}


def _stamp(raw: bytes) -> int:
  with log.Event.from_bytes(raw) as event:
    return int(event.logMonoTime)


def read_numbers(root: Path, segments: list[str], start: int, end: int) -> dict:
  """The Dashboard's values ten times a second, out of the full logs, by the same rules. Index 0 is the video's zero."""
  frames: dict[tuple[int, int], tuple[int, bytes]] = {}
  messages: dict[str, tuple[int, object]] = {}
  pedals, step = Pedals(), round(ROW_INTERVAL_S * SECOND)
  rows: list[dict] = []

  def fresh(latest, seconds, now):
    return {key: value for key, (stamp, value) in latest.items() if 0 <= now - stamp <= seconds * SECOND}

  def row(now):
    known = fresh(messages, FRESH_S, now)
    values = project(fresh(frames, FRESH_S, now), known, lambda cruise: pedals.who(now, cruise)) | {'wheelDeg': None, 'hands': None}
    if (car := known.get('carState')) is not None:
      values['wheelDeg'], values['hands'] = round(car.steeringAngleDeg, 1), bool(car.steeringPressed)
    rows.append(values)

  def take(kind, raw):
    if kind == 'can':
      stamp, found = can_frames(raw, ADDRESSES, FAST_SOURCES)
      advance(stamp)
      frames.update({key: (stamp, data) for key, data in found if len(data) >= FAST_SOURCES[key]})
      cruise = fresh({key: frames[key] for key in ((CAMERA_BUS, CRUISE), (SENT_BUS, CRUISE)) if key in frames}, Pedals.MAX_AGE_S, stamp)
      if (camera := cruise.get((CAMERA_BUS, CRUISE))) is not None:
        pedals.compare(stamp, camera, cruise.get((SENT_BUS, CRUISE)), frames[CAMERA_BUS, CRUISE][0])
      return
    with log.Event.from_bytes(raw) as event:
      advance(stamp := int(event.logMonoTime))
      if kind == 'carParams':
        if str(event.carParams.carFingerprint) != FINGERPRINT:
          raise ValueError('Another vehicle')  # these bytes mean something else there
      elif event.valid or kind == 'carControl':  # whether openpilot steers is right all the same, see truck_rows
        messages[kind] = stamp, getattr(event, kind)
      else:
        messages.pop(kind, None)

  def advance(stamp):
    while (due := start + len(rows) * step) < stamp and due <= end:
      row(due)

  for segment in segments:
    with closing(LogFollower(root / segment / 'rlog.zst', ('can', 'carParams', *SERVICES))) as follower:
      while start + len(rows) * step <= end and (batch := follower.read()) is not None:
        early = bool(batch) and _stamp(batch[-1][1]) < start - SECOND  # a third of a second in one go, long before the clip
        for kind, raw in batch:
          if not early or kind == 'carParams':
            take(kind, raw)
  if not any(value is not None for values in rows for key, value in values.items() if key in COLUMNS):
    raise ValueError('Nothing recorded')
  return {'step': ROW_INTERVAL_S, **{key: [values[key] for values in rows] for key in COLUMNS}}


def tell(arguments: list[str]):
  """The reading process, see trip_reader_start."""
  root, start, end, *segments = arguments
  try:
    answer = read_numbers(Path(root), segments, int(start), int(end))
  except (OSError, ValueError):
    return  # no answer is one too
  sys.stdout.write(json.dumps(answer, separators=(',', ':'), allow_nan=False))


def read_apart(root: Path, clip: Clip, output) -> subprocess.Popen:
  """Starts the reading process for one clip. It writes the numbers to output."""
  command = [sys.executable, '-m', START, str(os.getpid()), 'clip', str(root), str(clip.start), str(clip.end), *(name for name, _ in clip.segments)]
  return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
                          env=os.environ | {'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1'})


class TripClips:
  """Galaxy's side: finds the clips, and has one process at a time read the numbers of one."""

  def __init__(self, root: Path, marked: Callable[[str], bool], kept=None):
    """marked says whether an id is a moment the driver marked: nothing else of a drive is shown here. kept: see trip_keep.KeptClips."""
    self.root, self.marked, self.kept = root, marked, kept
    self.lock = threading.Lock()
    self.clips: dict[str, Clip] = {}
    self.numbers_of: dict[Clip, dict] = {}
    self.child: subprocess.Popen | None = None
    self.closed = False

  def _keep(self, answers: dict, key, answer):
    with self.lock:
      answers.pop(key, None)
      answers[key] = answer
      if len(answers) > KEPT:
        del answers[next(iter(answers))]

  def _not_deleted(self, identifier: str):
    """What the driver deleted isn't shown out of the recording either."""
    if self.kept is not None and self.kept.deleted(identifier) is not None:
      raise NoClip('deleted')

  def allowed(self, identifier: str) -> re.Match:
    if (match := MARK_ID.fullmatch(identifier)) is None or SEGMENT_NAME.fullmatch(f"{match['route']}--0") is None:
      raise ValueError('Invalid mark')
    if not self.marked(identifier):
      raise LookupError('This mark is gone')
    return match

  def find(self, identifier: str) -> Clip:
    """Always looks at the recordings: the minute after the mark may be finished by now, or the drive deleted."""
    match = self.allowed(identifier)
    clip = find(self.root, match['route'], int(match['mono']))
    self._keep(self.clips, identifier, clip)
    return clip

  def known(self, identifier: str) -> Clip:
    """For the video and the numbers of the clip the page was told about. A browser asks for one video several times."""
    self._not_deleted(identifier)
    return self.clips.get(identifier) or self.find(identifier)

  def look(self, identifier: str) -> dict:
    self.allowed(identifier)
    if self.kept is not None:
      if (clip := self.kept.clip(identifier)) is not None:
        return shown(identifier, clip) | {'kept': True}
      if (undo := self.kept.deleted(identifier)) is not None:
        return {'schemaVersion': 1, 'state': 'deleted', 'undo': undo}
    try:
      return shown(identifier, self.find(identifier)) | {'kept': False}
    except NoClip as reason:
      return {'schemaVersion': 1, 'state': reason.state}

  def video(self, identifier: str) -> MediaLease | None:
    """The one that was put away, None if there is none."""
    self.allowed(identifier)
    return self.kept.video(identifier) if self.kept is not None else None

  def change(self, payload) -> dict:
    """Takes a clip that was put away off the comma, or brings it back."""
    if type(payload) is not dict or set(payload) != {'mark', 'action'} or type(payload['mark']) is not str or payload['action'] not in ('delete', 'restore'):
      raise ValueError('Invalid change')
    self.allowed(payload['mark'])
    if self.kept is None:
      raise ValueError('No clip is kept')
    (self.kept.delete if payload['action'] == 'delete' else self.kept.restore)(payload['mark'])
    return self.look(payload['mark'])

  def numbers(self, identifier: str, wanted: Callable[[], bool] = lambda: True) -> dict | None:
    """None if they can't be read, or if somebody looked at another moment meanwhile: only the newest question is worked on.
    wanted is asked all the time: once it says no, the reading ends at once."""
    self.allowed(identifier)
    clip = None
    if self.kept is not None:
      if (answer := self.kept.numbers(identifier)) is not None:
        return answer
      clip = self.kept.clip(identifier)  # its numbers couldn't be read yet
    clip = clip or self.known(identifier)
    if (answer := self.numbers_of.get(clip)) is not None:
      return answer
    if not wanted():
      return None
    with self.lock:
      if self.closed:
        return None
      if self.child is not None:
        self.child.kill()
      child = self.child = read_apart(self.root, clip, subprocess.PIPE)
    try:
      if (written := self._written(child, wanted)) is None:
        return None
      answer = {'schemaVersion': 1} | json.loads(written)
    except ValueError:
      return None
    finally:
      child.kill()
      child.wait()
      with self.lock:
        if self.child is child:
          self.child = None
    self._keep(self.numbers_of, clip, answer)
    return answer

  @staticmethod
  def _written(child, wanted: Callable[[], bool]) -> bytes | None:
    until = time.monotonic() + READ_TIMEOUT_S
    while True:
      try:
        return child.communicate(timeout=STEP_S)[0]
      except subprocess.TimeoutExpired:
        if time.monotonic() >= until or not wanted():
          return None

  def close(self):
    with self.lock:
      self.closed = True
      if self.child is not None:
        self.child.kill()


def _hung_up(connection) -> bool:
  try:
    return bool(select.select([connection], [], [], 0)[0]) and not connection.recv(1, socket.MSG_PEEK)
  except (OSError, ValueError):
    return True


def answer(handler, path: str, clips: TripClips, media, parked: Callable[[], bool]):
  """GET /api/truck/clip, .../video and .../numbers, each with ?mark=, and .../kept: how many clips of each drive were put away, for whoever
  is about to delete a drive. The login and the direct connection are checked by the server before."""
  if path == '/api/truck/clip/kept':
    return handler.json(200, {'schemaVersion': 1, 'drives': clips.kept.drives() if clips.kept is not None else {}})
  try:
    query = parse_qs(urlsplit(handler.path).query, max_num_fields=1)
    if set(query) != {'mark'} or len(query['mark']) != 1:
      raise ValueError('Invalid query')
    mark = query['mark'][0]
    if not parked():
      return handler.json(200, {'schemaVersion': 1, 'state': 'driving'}) if path == '/api/truck/clip' else handler.json(409, {'error': 'Only while parked'})
    if path == '/api/truck/clip/video':
      if (lease := clips.video(mark)) is None:
        clip = clips.known(mark)
        lease = open_recording(handler, lambda: media().open_source(VerifiedClip(clips.root, clip), prepare=handler.command != 'HEAD'))
      if lease is not None:
        handler.send_recording(lease)
      return None
    result = clips.look(mark) if path == '/api/truck/clip' else clips.numbers(mark, lambda: parked() and not _hung_up(handler.connection))
    if result is None and not parked():
      return handler.json(409, {'error': 'Only while parked'})
  except ValueError:
    return handler.json(400, {'error': 'Invalid mark'}) if handler.require_session() else None
  except LookupError:
    return handler.json(404, {'error': 'This mark is gone'}) if handler.require_session() else None
  except NoClip:
    return handler.json(404, {'error': 'There is no video of this moment'}) if handler.require_session() else None
  except (OSError, RuntimeError):
    result = None
  if handler.require_session():
    return handler.json(200, result) if result is not None else handler.json(503, {'error': "This can't be read"})


def change(handler, payload, clips: TripClips, parked: Callable[[], bool]):
  """POST /api/truck/clip. The login and the direct connection are checked by the server before."""
  try:
    if not parked():
      return handler.json(409, {'error': 'Clips can be deleted while the truck is parked'})
    result = clips.change(payload)
  except ValueError as error:
    return handler.json(400, {'error': str(error)})
  except LookupError:
    return handler.json(404, {'error': 'This mark is gone'})
  except (OSError, RuntimeError):
    return handler.json(503, {'error': 'It could not be saved'})
  return handler.json(200, result)
