"""One full log of a drive, read piece by piece, also while the recorder is still writing it.

A closed log is one compressed frame of about 12 MB for 80 MB of messages. Here only a little of it is unpacked at a
time, and a message nobody wants is stepped over by its number without being opened. So a minute of driving costs about
a second of processor time on a PC and a few megabytes. Nothing is locked or written, the recorder notices nothing.

When the comma loses its power the last log is cut off somewhere. Everything before that is intact, so a cut is no error
here: the log just has no more messages.
"""

from collections.abc import Iterable, Iterator
import os
from pathlib import Path
from stat import S_ISREG
from struct import Struct, error as StructError, pack

from capnp import KjException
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
USUAL = pack('<iHH', 0, _event_words, _event.pointerCount)  # the first word of a message: its values follow at once
_table, _pointer, _kind, _stamp = Struct('<II').unpack_from, Struct('<i').unpack_from, Struct('<H').unpack_from, Struct('<Q').unpack_from
_head = Struct(f'<IIi{WORD - 4 + _kind_at}xH')  # a message of that sort up to its kind: no other segments, its length, 0, its kind
_begin, HEAD_BYTES = _head.unpack_from, _head.size


def opened(raw: bytes):
  """A message as cereal reads it. The same as from_bytes, whose 'with' costs more than the opening itself."""
  return next(log.Event.read_multiple_bytes(raw))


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
    while at + HEAD_BYTES <= end:
      more, words, root, number = _begin(data, at)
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
          raw = None
          if root & 3 or more:  # laid out in another way: look properly
            raw = bytes(data[at:stop])
            number = NUMBERS[opened(raw).which()]
          elif root:
            number = _kind(data, at + head + WORD + (root >> 2) * WORD + _kind_at)[0]
        except (KjException, KeyError, StructError):
          self.ended = True  # damaged
          break
        if number in self.wanted:
          yield NAMES[number], raw or bytes(data[at:stop])
      at = stop
    del data[:at]


FRAME_BYTES = 16  # of cereal's CanData
_frame = Struct('<IxxBxiI').unpack_from  # its address, bus and the pointer to its data
_can_schema = log.Event.schema.fields['can'].schema.elementType.node.struct


def can_frames(raw: bytes, lowest, wanted) -> tuple[int, list[tuple[tuple[int, int], bytes]]]:
  """Time of a raw 'can' message and its frames with a key, (bus, address), in wanted. lowest: the lowest bytes of these addresses.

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
      start, end = start + WORD, start + WORD + (count >> 2) * FRAME_BYTES
      if layout == 0x00010001 and end <= len(raw):
        result = []
        for index, low in enumerate(raw[start:end:FRAME_BYTES]):  # three of four are out after a look at one byte
          if low in lowest:
            here = start + index * FRAME_BYTES
            address, bus, shift, size = _frame(raw, here)
            if (bus, address) in wanted:
              data, length = here + FRAME_BYTES + (shift >> 2) * WORD, size >> 3
              if (shift or size) and (shift & 3 != 1 or size & 7 != 2 or not 0 < data <= len(raw) - length):
                break
              result.append(((bus, address), raw[data:data + length]))
        else:
          return _stamp(raw, body)[0], result
  event = opened(raw)
  return int(event.logMonoTime), [((frame.src, frame.address), bytes(frame.dat)) for frame in event.can if (frame.src, frame.address) in wanted]
