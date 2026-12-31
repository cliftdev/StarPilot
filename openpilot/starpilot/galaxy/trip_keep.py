"""Clips of marked moments that stay when the comma deletes the recording: the same twenty seconds and numbers as in trip_clip, in a folder
of their own beside the trip log.

The deleter's keep flag isn't enough for that. It only says what goes last: the five newest flagged minutes of all drives with the two before
each. A sixth mark isn't covered, nor is the minute after a mark, and with a full disk the flagged ones go too. Nothing here sets a flag or
holds a recording back, so the deleter works as if this didn't exist.

Everything is made only in Park, one thing after another, behind everything else, and stopped at once when the truck leaves Park. First the
videos, then their numbers: the recording can be gone tomorrow. A clip is made in a folder nobody looks at and gets its name in one go when
it is safely on the disk. After a power cut in between that folder is thrown away and the clip is made next time.

A clip is about 0.7 MB. When the room is used up, or the disk is as full as the deleter lets it get, no more are made. None is ever deleted
here except by the driver. A deleted one can be brought back for ten minutes, and its empty folder stays, so that it isn't made again.
"""

from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

from openpilot.starpilot.galaxy.drive_history import SEGMENT_NAME
from openpilot.starpilot.galaxy.recording_media import FILE_FLAGS, MediaLease, VerifiedClip, _ffmpeg_binary, remux_command
from openpilot.starpilot.galaxy.trip_clip import AFTER, PICTURE, Clip, NoClip, find, read_apart
from openpilot.starpilot.galaxy.trip_marks import MARK_ID
from openpilot.starpilot.galaxy.trip_reader import START


ROOM = 300_000_000  # about 430 clips
# Twenty seconds of the small road video were 0.67 MB on average and 0.78 at most in 579 recorded minutes, the numbers are 0.02.
LARGEST = 2_000_000
UNDO_S = 600.0
SCAN_S, REST_S = 60.0, 2.0  # a look for new marks, and the pause between two pieces of work
CUT_TIMEOUT_S, READ_TIMEOUT_S = 60.0, 180.0  # nobody waits for these
TRIES = 2  # of each piece until Galaxy starts again
ABOUT, VIDEO, NUMBERS = 'clip.json', 'video.mp4', 'numbers.json'
MAKING, PARTS, READING = '.making', 'parts.txt', '.numbers'
DELETED = '.deleted'


@dataclass(frozen=True)
class Kept:
  clip: Clip | None  # None: nothing that can be shown
  bytes: int
  numbers: bool
  deleted_at: float = math.inf  # for deleted ones, by the monotonic clock


def _sync(path: Path):
  fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
  try:
    os.fsync(fd)
  finally:
    os.close(fd)


def _write(path: Path, value: dict):
  fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
  with os.fdopen(fd, 'w') as stream:
    json.dump(value, stream, separators=(',', ':'), allow_nan=False)
    stream.flush()
    os.fsync(stream.fileno())


def _read(path: Path) -> dict | None:
  try:
    value = json.loads(path.read_bytes())
  except (OSError, ValueError, RecursionError):
    return None
  return value if isinstance(value, dict) and value.get('schemaVersion') == 1 else None


def _clip(value: dict | None) -> Clip | None:
  """Only what makes sense, whatever is in the file."""
  if value is None:
    return None
  numbers, segments = [value.get(key) for key in ('start', 'end', 'pictures')], value.get('segments')
  if any(type(number) is not int for number in numbers) or not isinstance(segments, list) or not 1 <= len(segments) <= 2:
    return None
  if any(not isinstance(part, list) or len(part) != 2 or type(part[0]) is not str or not SEGMENT_NAME.fullmatch(part[0]) or type(part[1]) is not int
         for part in segments) or not 0 <= numbers[0] <= numbers[1]:
    return None
  return Clip(tuple((name, taken) for name, taken in segments), *numbers)


class KeptVideo:
  """What MediaLease wants of a recording: it stays the same as long as it is there."""

  def __init__(self, there: Callable[[], bool]):
    self.current = there

  def close(self):
    pass


class KeptClips:
  """The folder. One folder per mark in it, named after the mark, with .deleted behind it once the driver deleted the clip."""

  def __init__(self, folder: Path, *, monotonic=time.monotonic, disk=os.statvfs):
    self.folder, self.monotonic, self.disk = folder, monotonic, disk
    self.lock = threading.Lock()
    self.clips: dict[str, Kept] = {}
    self.gone: dict[str, Kept] = {}
    self.unwanted: set[str] = set()  # drives the driver deleted
    try:
      names = [entry.name for entry in os.scandir(folder) if entry.is_dir(follow_symlinks=False)]
    except OSError:
      names = []  # nothing was kept yet
    for name in names:
      if MARK_ID.fullmatch(identifier := name.removesuffix(DELETED)):
        if name != identifier:
          self.gone[identifier] = replace(self._look(name), deleted_at=-math.inf)
        elif (found := self._look(name)).clip is not None:
          self.clips[identifier] = found

  def _look(self, name: str) -> Kept:
    sizes = {}
    try:
      with os.scandir(self.folder / name) as entries:
        sizes = {entry.name: entry.stat(follow_symlinks=False).st_size for entry in entries}
    except OSError:
      pass
    return Kept(_clip(_read(self.folder / name / ABOUT)) if sizes.get(VIDEO) else None, sum(sizes.values()), NUMBERS in sizes)

  # ---- For the page

  def clip(self, identifier: str) -> Clip | None:
    return kept.clip if (kept := self.clips.get(identifier)) is not None else None

  def deleted(self, identifier: str) -> bool | None:
    """Whether the clip can still be brought back, None if it wasn't deleted."""
    return kept.clip is not None if (kept := self.gone.get(identifier)) is not None else None

  def numbers(self, identifier: str) -> dict | None:
    return _read(self.folder / identifier / NUMBERS) if identifier in self.clips else None

  def video(self, identifier: str) -> MediaLease | None:
    if identifier not in self.clips:
      return None
    return MediaLease(KeptVideo(lambda: identifier in self.clips), os.open(self.folder / identifier / VIDEO, FILE_FLAGS))

  def drives(self) -> dict[str, int]:
    """How many clips there are of each drive."""
    with self.lock:
      return dict(Counter(identifier.rpartition(':')[0] for identifier in self.clips))

  def refuse(self, drive: str):
    with self.lock:
      self.unwanted.add(drive)

  def refuses(self, identifier: str) -> bool:
    return identifier.rpartition(':')[0] in self.unwanted

  def used(self) -> int:
    with self.lock:
      return sum(kept.bytes for kept in (*self.clips.values(), *self.gone.values()))

  def delete(self, identifier: str):
    with self.lock:
      if identifier not in self.clips:
        raise ValueError('This clip was already deleted')
      self._rename(identifier, identifier + DELETED)
      self.gone[identifier] = replace(self.clips.pop(identifier), deleted_at=self.monotonic())

  def restore(self, identifier: str):
    with self.lock:
      if identifier not in self.gone or self.gone[identifier].clip is None:
        raise ValueError('Nothing to bring back')
      self._rename(identifier + DELETED, identifier)
      self.clips[identifier] = replace(self.gone.pop(identifier), deleted_at=math.inf)

  def _rename(self, before: str, after: str):
    os.rename(self.folder / before, self.folder / after)
    _sync(self.folder)

  # ---- For the keeper

  def room(self) -> str | None:
    """Why there is no room for another clip: 'full', or 'disk' where the deleter begins to delete recordings. It never has to do that for a clip."""
    if self.used() + LARGEST > ROOM:
      return 'full'
    from openpilot.system.loggerd.deleter import MIN_BYTES, MIN_PERCENT
    disk = self.disk(next(folder for folder in (self.folder, *self.folder.parents) if folder.is_dir()))
    free = disk.f_bavail * disk.f_frsize - LARGEST
    return 'disk' if free < MIN_BYTES or 100 * free < MIN_PERCENT * disk.f_blocks * disk.f_frsize else None

  def begin(self) -> Path:
    """An empty folder to make a clip in."""
    self.discard()
    self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    (making := self.folder / MAKING).mkdir(mode=0o700)
    return making

  def discard(self):
    shutil.rmtree(self.folder / MAKING, ignore_errors=True)
    (self.folder / READING).unlink(missing_ok=True)

  def add(self, identifier: str, clip: Clip) -> bool:
    """What was made is complete: onto the disk, and then it gets its name. False if its drive was deleted by the driver meanwhile."""
    making = self.folder / MAKING
    (making / PARTS).unlink(missing_ok=True)
    _write(making / ABOUT, {'schemaVersion': 1, 'segments': clip.segments, 'start': clip.start, 'end': clip.end, 'pictures': clip.pictures})
    os.chmod(making / VIDEO, 0o600)
    _sync(making / VIDEO)
    _sync(making)
    with self.lock:
      if self.refuses(identifier):
        return False
      if (self.folder / identifier).exists():
        shutil.rmtree(self.folder / identifier)  # one that can't be shown, else nobody would have made it again
      self._rename(MAKING, identifier)
      self.clips[identifier] = self._look(identifier)
      return True

  def add_numbers(self, identifier: str, numbers: dict):
    _write(self.folder / READING, {'schemaVersion': 1} | numbers)
    with self.lock:
      if identifier in self.clips:  # else it was deleted meanwhile
        os.replace(self.folder / READING, self.folder / identifier / NUMBERS)
        _sync(self.folder / identifier)
        self.clips[identifier] = self._look(identifier)

  def due(self) -> list[str]:
    now = self.monotonic()
    with self.lock:
      return [identifier for identifier, kept in self.gone.items() if kept.bytes and now - kept.deleted_at >= UNDO_S]

  def purge(self):
    """Deleted ones for good. What says that it is a clip goes first, so half of one is never brought back."""
    for identifier in self.due():
      with self.lock:
        if identifier in self.gone:
          folder = self.folder / (identifier + DELETED)
          for path in sorted(folder.iterdir(), key=lambda path: path.name != ABOUT):
            path.unlink()
          self.gone[identifier] = Kept(None, 0, False)


@dataclass
class Work:
  piece: tuple[str, bool]
  clip: Clip
  child: subprocess.Popen
  until: float
  source: VerifiedClip | None  # for a video: held open, so the cut is whole also if the deleter comes in between
  output: Path


class ClipKeeper:
  """Makes the clips that are missing. The trip log asks it a few times a second, and it never holds the trip log up for long."""

  def __init__(self, kept: KeptClips, root: Path, stands: Callable[[], bool], *, binary: Path | None = None, monotonic=time.monotonic):
    """stands says whether the truck is in Park or off, also if the comma was put offroad by hand. It is only asked when there is something to do."""
    self.kept, self.root, self.stands, self.binary, self.monotonic = kept, root, stands, binary, monotonic
    self.work: Work | None = None
    self.missing: list[str] = []
    self.tries: dict[tuple[str, bool], int] = {}
    self.hopeless: set[str] = set()  # their recording is gone
    self.scan_at = self.next_at = -math.inf
    self.why: str | None = None

  def turn(self, may: bool, marks: Callable[[], Iterable[str]], live: str | None) -> bool:
    """may: the truck is parked and nobody else needs the time. live: the drive that is being recorded. False: nothing to do for now."""
    now = self.monotonic()
    try:
      return self._turn(may, marks, live, now)
    except Exception:
      self.close()
      self.next_at = now + SCAN_S  # a damaged disk isn't asked five times a second
      raise

  def _turn(self, may: bool, marks: Callable[[], Iterable[str]], live: str | None, now: float) -> bool:
    if self.work is not None:
      if not may or not self.stands():
        self._stop()
        self.tries[self.work.piece] -= 1  # it wasn't its fault
        self.work = None
      elif self.work.child.poll() is not None or now >= self.work.until:
        self._finish()
        self.next_at = now + REST_S
      return True
    if not may:
      return False
    if now < self.next_at:
      return bool(self.missing or self.kept.due())
    if now >= self.scan_at:
      self.scan_at, self.missing, self.why = now + SCAN_S, self._missing(marks()), None
    self._ask_for_room()
    if not self.missing and not self.kept.due():
      return False
    if self.stands():
      if self.kept.due():
        self.kept.purge()
        self.scan_at = -math.inf  # there may be room again
      if self.missing:
        self._start(self.missing.pop(0), live, now)
    return True

  def _ask_for_room(self):
    """Without room the videos wait for the next look. Numbers of clips that are here already are always written."""
    if self.missing and self.missing[0] not in self.kept.clips and (why := self.kept.room()) is not None:
      self.why, self.missing = why, [identifier for identifier in self.missing if identifier in self.kept.clips]

  def _piece(self, identifier: str) -> tuple[str, bool]:
    """A clip without its video first needs that, then its numbers."""
    return identifier, identifier in self.kept.clips

  def _routes(self) -> set[str]:
    with os.scandir(self.root) as entries:
      return {match['route'] for entry in entries if (match := SEGMENT_NAME.fullmatch(entry.name))}

  @contextmanager
  def deleting(self) -> Iterator[Callable[[str], None]]:
    """While the driver deletes whole drives. Yields what has to be told each drive before that: from then on it gets no more clips, also not
    the one that is being cut. On the disk it looks the same when the deleter makes room, and then that clip is wanted."""
    try:
      yield self.kept.refuse
    except BaseException:
      with self.kept.lock:
        self.kept.unwanted -= self._routes()  # what is still there gets its clips after all
      raise

  def _missing(self, marks: Iterable[str]) -> list[str]:
    """The oldest first, as the deleter goes too, and all videos before the first numbers."""
    routes = self._routes()
    wanted = [(identifier in self.kept.clips, match['route'], int(match['mono']), identifier) for identifier in set(marks)
              if (match := MARK_ID.fullmatch(identifier)) and match['route'] in routes and not self.kept.refuses(identifier)
              and identifier not in self.kept.gone and identifier not in self.hopeless
              and not ((kept := self.kept.clips.get(identifier)) is not None and kept.numbers) and self.tries.get(self._piece(identifier), 0) < TRIES]
    return [identifier for *_, identifier in sorted(wanted)]

  def _start(self, identifier: str, live: str | None, now: float):
    if self.kept.refuses(identifier):
      return
    piece, source = self._piece(identifier), None
    self.tries[piece] = self.tries.get(piece, 0) + 1
    if (clip := self.kept.clip(identifier)) is not None:
      self.kept.discard()
      output = self.kept.folder / READING
      with os.fdopen(os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as stream:
        child = read_apart(self.root, clip, stream)
    else:
      route, _, mono = identifier.rpartition(':')
      try:
        clip = find(self.root, route, int(mono), True)  # whole: also after the key went off the last minute is open for a moment
      except NoClip as reason:
        if reason.state == 'recording':
          self.tries[piece] -= 1  # with the next look
        else:
          self.hopeless.add(identifier)
        return
      if route == live and clip.end < int(mono) + AFTER - PICTURE:
        self.tries[piece] -= 1  # the rest is still being recorded
        return
      if not self.stands():  # looking for it took a moment
        self.tries[piece] -= 1
        self.missing.insert(0, identifier)
        return
      making = self.kept.begin()
      output = making / VIDEO
      source = VerifiedClip(self.root, clip)
      try:
        command, files = remux_command(self.binary or _ffmpeg_binary(), source, making / PARTS, output)
        child = subprocess.Popen([sys.executable, '-m', START, str(os.getpid()), 'cut', *command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, pass_fds=files)
      except BaseException:
        source.close()
        raise
    self.work = Work(piece, clip, child, now + (READ_TIMEOUT_S if source is None else CUT_TIMEOUT_S), source, output)

  def _finish(self):
    work, done = self.work, self.work.child.poll() == 0
    self._stop(clean=False)
    self.work = None
    identifier, numbers = work.piece
    try:
      if done and numbers:
        self.kept.add_numbers(identifier, json.loads(work.output.read_bytes()))
      elif done and 0 < work.output.stat().st_size <= LARGEST:
        if self.kept.add(identifier, work.clip):
          self.missing.append(identifier)  # now its numbers
    except (OSError, ValueError):
      pass  # there may be another try
    finally:
      self.kept.discard()

  def _stop(self, clean=True):
    work = self.work
    work.child.kill()
    work.child.wait()
    if work.source is not None:
      work.source.close()
    if clean:
      self.kept.discard()

  def close(self):
    if self.work is not None:
      self._stop()
      self.work = None

  def state(self) -> dict:
    """What the trip log says about it. A full disk is only worth a word while something waits for it."""
    return {'kept': len(self.kept.clips), 'megabytes': round(self.kept.used() / 1e6), 'room': round(ROOM / 1e6),
            'why': 'full' if self.kept.used() + LARGEST > ROOM else self.why}

