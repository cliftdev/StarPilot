"""One full log of a drive, read piece by piece, also while the recorder is still writing it.

A closed log is one compressed frame of about 12 MB for 80 MB of messages. Here only a little of it is unpacked at a
time, and a message nobody wants is stepped over by its number without being opened. So a minute of driving costs less
than two seconds of processor time on a PC and a few megabytes. Nothing is locked or written, the recorder notices nothing.

When the comma loses its power the last log is cut off somewhere. Everything before that is intact, so a cut is no error
here: the log just has no more messages.
"""

from collections.abc import Iterable, Iterator
import os
from pathlib import Path
from stat import S_ISREG
from struct import Struct, error as StructError

from capnp import KjException
import numpy as np
import zstandard

from openpilot.cereal import log


PIECE_BYTES = 1 << 16  # compressed: about a third of a second of a drive
BLOCK_BYTES = 1 << 12  # of the file system. When the power goes, garbage can follow the last good one.
MAX_WINDOW_BYTES = 1 << 27
MAX_MESSAGE_WORDS = 1 << 23  # 64 MB. The largest real one is the first message of a drive, a few hundred kilobytes.
MAX_LOG_BYTES = 1 << 30
WORD = 8

_event = log.Event.schema.node.struct
NUMBERS = {field.name: field.discriminantValue for field in _event.fields}
NAMES = {number: name for name, number in NUMBERS.items()}
_kind_at, _event_words = _event.discriminantOffset * 2, _event.dataWordCount
_table, _pointer, _kind, _stamp = Struct('<II').unpack_from, Struct('<i').unpack_from, Struct('<H').unpack_from, Struct('<Q').unpack_from


class LogFollower:
  def __init__(self, path: Path, wanted: Iterable[str], skip: int = 0):
    """skip: so many messages at the beginning are known already."""
    self.wanted = frozenset(NUMBERS[name] for name in wanted)
    self.skip = skip
    self.count = self.unpacked = 0  # messages passed so far, bytes unpacked
    self.ended = False  # nothing more can come from this file
    self.rest = bytearray()
    self.file = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not S_ISREG(os.fstat(self.file).st_mode):
      self.close()
      raise OSError('Not a file')
    self.unpacker = zstandard.ZstdDecompressor(max_window_size=MAX_WINDOW_BYTES).decompressobj()

  def close(self):
    if self.file is not None:
      os.close(self.file)
      self.file = None

  def read(self) -> list[tuple[str, bytes]] | None:
    """Kind and raw bytes of the wanted messages in the next piece, None if nothing was written since."""
    if self.ended or not (packed := os.read(self.file, PIECE_BYTES)):
      return None
    try:
      for at in range(0, len(packed), BLOCK_BYTES):
        part = self.unpacker.decompress(packed[at:at + BLOCK_BYTES])
        self.unpacked += len(part)
        self.rest += part
        if self.unpacker.eof or self.unpacked > MAX_LOG_BYTES:
          self.ended = True
          break
    except zstandard.ZstdError:
      self.ended = True
    return list(self._messages())

  def _messages(self) -> Iterator[tuple[str, bytes]]:
    data, at, end = self.rest, 0, len(self.rest)
    while at + WORD <= end:
      more, words = _table(data, at)
      head = WORD
      if more:  # in several segments
        if more >= 512:
          self.ended = True
          break
        head = (more + 3) // 2 * WORD
        if at + head > end:
          break
        words = sum(Struct(f'<{more + 1}I').unpack_from(data, at + 4))
      if words > MAX_MESSAGE_WORDS:
        self.ended = True  # not a message
        break
      stop = at + head + words * WORD
      if stop > end:
        break
      self.count += 1
      if self.count > self.skip and words > _event_words:
        try:
          root = _pointer(data, at + head)[0]
          if root & 3 or more:  # laid out in another way: look properly
            raw = bytes(data[at:stop])
            with log.Event.from_bytes(raw) as event:
              number = NUMBERS[event.which()]
          else:
            number, raw = _kind(data, at + head + WORD + (root >> 2) * WORD + _kind_at)[0], None
        except (KjException, KeyError, StructError):
          self.ended = True  # damaged
          break
        if number in self.wanted:
          yield NAMES[number], raw or bytes(data[at:stop])
      at = stop
    del data[:at]


FRAME = np.dtype([('address', '<u4'), ('time', '<u2'), ('bus', 'u1'), ('pad', 'u1'), ('data', '<u8')])  # of cereal's CanData
_can_schema = log.Event.schema.fields['can'].schema.elementType.node.struct


def can_frames(raw: bytes, addresses: np.ndarray, wanted) -> tuple[int, list[tuple[tuple[int, int], bytes]]]:
  """Time of a raw 'can' message and its frames with a key, (bus, address), in wanted. addresses: a table of the lowest eleven bits.

  A message has about fifty frames and seven of them are wanted. Opening every one costs more than everything else here
  together, so the list is read straight from its bytes. If it isn't laid out as cereal does it today, cereal reads it.
  """
  more, words = _table(raw, 0)
  root = _pointer(raw, WORD)[0]
  if not more and not root & 3 and _can_schema.dataWordCount == 1 and _can_schema.pointerCount == 1:
    body = 2 * WORD + (root >> 2) * WORD
    place = body + _event_words * WORD
    offset, size = _pointer(raw, place)[0], _table(raw, place)[1]
    start = place + WORD + (offset >> 2) * WORD
    if offset & 3 == 1 and size & 7 == 7 and 0 < start <= len(raw) - WORD:
      count, layout = _table(raw, start)
      count >>= 2
      if layout == 0x00010001 and start + WORD + count * FRAME.itemsize <= len(raw):
        frames, result = np.frombuffer(raw, FRAME, count, start + WORD), []
        for index in np.flatnonzero(addresses[frames['address'] & 0x7ff]).tolist():
          address, _, bus, _, pointer = frames[index].tolist()
          if (bus, address) in wanted:
            here = start + WORD + index * FRAME.itemsize + WORD
            shift, length = pointer & 0xffffffff, pointer >> 35
            shift = (shift - (1 << 32) if shift >> 31 else shift) >> 2
            data = here + WORD + shift * WORD
            if pointer and (pointer & 3 != 1 or pointer >> 32 & 7 != 2 or not 0 < data <= len(raw) - length):
              break
            result.append(((bus, address), raw[data:data + length]))
        else:
          return _stamp(raw, body)[0], result
  with log.Event.from_bytes(raw) as event:
    return int(event.logMonoTime), [((frame.src, frame.address), bytes(frame.dat)) for frame in event.can if (frame.src, frame.address) in wanted]
