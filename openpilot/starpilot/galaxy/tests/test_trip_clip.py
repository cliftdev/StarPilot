"""The video around a marked moment: the right pictures, the numbers on the same clock, and nothing for whoever may not look."""

import http.client
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import zstandard

from openpilot.starpilot.galaxy import trip_clip
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.drive_history import DriveHistory
from openpilot.starpilot.galaxy.recording_media import RecordingMedia, RecordingMediaChanged, RecordingMediaMissing, VerifiedClip, _ffmpeg_binary
from openpilot.starpilot.galaxy.server import make_server
from openpilot.starpilot.galaxy.tests.test_trip_log import ROUTE, WALL, drive, event
from openpilot.starpilot.galaxy.trip_clip import COLUMNS, Clip, NoClip, TripClips, find, read_numbers
from openpilot.starpilot.galaxy.trip_log import TripLog
from openpilot.starpilot.galaxy.trip_marks import TripMarks
from openpilot.starpilot.galaxy.trip_reader import read_drive
from openpilot.starpilot.galaxy.truck_live import CAMERA_BUS, CRUISE_SPEED, FINGERPRINT
from openpilot.starpilot.galaxy.truck_rows import ACCELERATOR

SECOND, PICTURE = 10**9, 50_000_000
BEGIN = 100 * SECOND  # the first picture
MINUTES, IN_A_MINUTE = 3, 1200
BITS = 12


def taken(number):
  return BEGIN + number * PICTURE


def film(first, count):
  """Real H.264 as the recorder writes it, a key picture every 15. Each picture shows its own number as black and white bars."""
  raw = b''.join(b''.join((b'\xff' if number >> bit & 1 else b'\x00') * 24 for bit in range(BITS)) * 32
                 for number in range(first, first + count))
  with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / 'video.ts'
    subprocess.run([str(_ffmpeg_binary()), '-nostdin', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{BITS * 8}x32',
                    '-r', '20', '-i', 'pipe:0', '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '15', '-keyint_min', '15', '-sc_threshold', '0',
                    '-bf', '0', '-f', 'mpegts', str(path)],
                   input=raw, check=True, timeout=60)
    return path.read_bytes()


def watch(path):
  """The numbers of the pictures in a video, and when each is shown."""
  raw = subprocess.run([str(_ffmpeg_binary()), '-nostdin', '-loglevel', 'error', '-i', str(path), '-fps_mode', 'passthrough', '-f', 'rawvideo',
                        '-pix_fmt', 'gray', 'pipe:1'], capture_output=True, check=True, timeout=60).stdout
  size = BITS * 8 * 32
  shown = [sum((raw[at + 16 * BITS * 8 + 8 * bit + 4] > 127) << bit for bit in range(BITS)) for at in range(0, len(raw), size)]
  times = subprocess.run([str(_ffmpeg_binary().with_name('ffprobe')), '-v', 'error', '-select_streams', 'v', '-show_entries', 'packet=pts_time',
                          '-of', 'csv=p=0', str(path)], capture_output=True, check=True, timeout=60, text=True).stdout
  return shown, [float(line.strip(',')) for line in times.split()]


def pack(messages):
  return zstandard.compress(b''.join(message.to_bytes() for message in messages))


def index(number):
  message = event('qNarrowRoadEncodeIdx', taken(number) / SECOND + .04)
  entry = message.qNarrowRoadEncodeIdx
  entry.segmentNum, entry.segmentId = number // IN_A_MINUTE, number % IN_A_MINUTE
  entry.timestampEof, entry.timestampSof = taken(number), taken(number) - 11_000_000
  entry.flags = 8 if number % IN_A_MINUTE % 15 == 0 else 0
  return message


def openpilot_state(seconds, *, wheel=0.0, hands=False, ahead=None):
  car = event('carState', seconds)
  car.carState.steeringAngleDeg, car.carState.steeringPressed = wheel, hands
  radar = event('radarState', seconds)
  if ahead is not None:
    lead = radar.radarState.leadOne
    lead.present, lead.dRel, lead.vRel, lead.vLead = True, ahead, -2.0, 24.0
  return [car, radar]


SET_SPEED = (CAMERA_BUS, CRUISE_SPEED)
SPELLS = [(65, {'mph': 60, 'cruise': False}), (10, {'mph': 60, 'steering': True, 'openpilot_speed': True}),
          (5, {'mph': 40, 'steering': True}), (100, {'mph': 40, 'cruise': False})]


class DriveCase(unittest.TestCase):
  """Three minutes: 60 mph, openpilot from second 65 to 75, then 40 mph with the truck's cruise until 80."""

  @classmethod
  def setUpClass(cls):
    cls.made = tempfile.TemporaryDirectory()
    cls.addClassCleanup(cls.made.cleanup)
    messages = [*drive(SPELLS, clock=False)]
    for tenth in range(MINUTES * 600):
      at = 100 + tenth / 10 + .003
      messages += openpilot_state(at, wheel=-12.0 if 700 <= tenth < 720 else 3.0, hands=710 <= tenth < 720, ahead=30.48 if 720 <= tenth < 760 else None)
    messages.sort(key=lambda message: message.logMonoTime)
    name = messages.pop(next(place for place, message in enumerate(messages) if message.which() == 'carParams'))
    for minute in range(MINUTES):
      folder = Path(cls.made.name) / f'{ROUTE}--{minute}'
      folder.mkdir()
      (folder / 'qcamera.ts').write_bytes(film(minute * IN_A_MINUTE, IN_A_MINUTE))
      (folder / 'qlog.zst').write_bytes(pack(index(number) for number in range(minute * IN_A_MINUTE, (minute + 1) * IN_A_MINUTE)))
      inside = [message for message in messages if minute * 60 <= message.logMonoTime / SECOND - 100 < (minute + 1) * 60]
      (folder / 'rlog.zst').write_bytes(pack([name, *inside]))

  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = Path(folder.name) / 'realdata'
    shutil.copytree(self.made.name, self.root)

  def folder(self, minute):
    return self.root / f'{ROUTE}--{minute}'

  def find(self, seconds) -> Clip:
    return find(self.root, ROUTE, BEGIN + round(seconds * SECOND))

  def state(self, seconds):
    with self.assertRaises(NoClip) as raised:
      self.find(seconds)
    return raised.exception.state

  def film(self, clip):
    media = RecordingMedia(self.root)
    try:
      media.open_source(VerifiedClip(self.root, clip)).close()
      return watch(media._cache_path)
    finally:
      media.close()

  def numbers(self, clip):
    return read_numbers(self.root, [name for name, _ in clip.segments], clip.start, clip.end)


class FindTest(DriveCase):
  def test_the_video_holds_exactly_the_pictures_around_the_mark(self):
    # In the middle of a minute, and across the end of one: from the last key picture 12 seconds before to 8 seconds after.
    for mark, minutes, first, last in ((30.01, [0], 360, 760), (30.8, [0], 375, 776), (66.0, [0, 1], 1080, 1480), (54.0, [0, 1], 840, 1240),
                                       (119.98, [1, 2], 2145, 2559)):
      with self.subTest(mark):
        clip = self.find(mark)
        self.assertEqual([name for name, _ in clip.segments], [f'{ROUTE}--{minute}' for minute in minutes])
        shown, times = self.film(clip)
        self.assertEqual((shown[0], shown[-1], len(shown)), (first, last, last - first + 1))
        self.assertEqual(shown, list(range(first, last + 1)))
        self.assertEqual((clip.start, clip.end, clip.pictures), (taken(first), taken(last), len(shown)))
        for place, (number, at) in enumerate(zip(shown, times, strict=True)):  # what is shown at a second of the video was taken then
          self.assertAlmostEqual(at, (taken(number) - clip.start) / SECOND, delta=.002, msg=str(place))

  def test_at_the_ends_of_a_drive_there_is_less(self):
    clip = self.find(3)
    self.assertEqual((self.film(clip)[0][0], clip.start, clip.end), (0, taken(0), taken(220)))
    clip = self.find(177)
    self.assertEqual(((177 - 12.75) * SECOND < clip.start - BEGIN <= (177 - 12) * SECOND, clip.end), (True, taken(3599)))
    self.assertEqual(self.film(clip)[0][-1], 3599)
    # The log goes on a little before and after the pictures.
    self.assertEqual((self.find(-1.5).start, self.find(181).end), (taken(0), taken(3599)))
    self.assertEqual((self.state(-3), self.state(183)), ('gone', 'gone'))

  def test_what_the_comma_deleted_is_gone_and_the_rest_is_still_shown(self):
    shutil.rmtree(self.folder(0))
    self.assertEqual(self.state(30), 'gone')
    self.assertEqual(self.find(66).start, taken(1200))  # the minute before it is gone: it starts with its own
    self.assertEqual([name[-1] for name, _ in self.find(150).segments], ['2'])
    (self.folder(1) / 'qcamera.ts').unlink()
    self.assertEqual((self.state(66), self.find(125).start), ('gone', taken(2400)))
    (self.folder(2) / 'qcamera.ts').write_bytes(b'')
    self.assertEqual(self.state(150), 'gone')
    for minute in (1, 2):
      shutil.rmtree(self.folder(minute))
    self.assertEqual(self.state(150), 'gone')

  def test_a_minute_that_is_still_recorded_has_to_wait(self):
    (self.folder(2) / 'rlog.lock').touch()
    self.assertEqual(self.state(150), 'recording')
    clip = self.find(115)
    self.assertEqual(([name[-1] for name, _ in clip.segments], clip.end), (['1'], taken(2399)))
    (self.folder(2) / 'rlog.lock').unlink()
    self.assertEqual(self.find(115).end, taken(2460))

  def test_the_log_of_the_minute_being_recorded_is_behind(self):
    # The recorder writes its logs in large pieces. A mark in this minute lies after everything that is on the disk, and isn't gone.
    whole = (self.folder(2) / 'qlog.zst').read_bytes()
    (self.folder(2) / 'qlog.lock').touch()
    for size in (0, len(whole) // 3):
      (self.folder(2) / 'qlog.zst').write_bytes(whole[:size])
      self.assertLess(len(trip_clip._pictures(self.folder(2))), 900)
      for mark in (145, 170, 178):
        self.assertEqual(self.state(mark), 'recording', (size, mark))
      self.assertEqual(self.find(90).end, taken(1960))  # the minute before it is there
      shutil.move(self.folder(1), self.root.parent / 'deleted')
      self.assertEqual(self.state(70), 'gone')
      shutil.move(self.root.parent / 'deleted', self.folder(1))
    for minute in (0, 1):  # a drive of one minute so far
      shutil.rmtree(self.folder(minute))
    (self.folder(2) / 'qlog.zst').write_bytes(b'')
    self.assertEqual(self.state(150), 'recording')
    (self.folder(2) / 'qlog.lock').unlink()
    self.assertEqual(self.state(150), 'unreadable')

  def test_a_damaged_short_log_is_no_guess(self):
    (self.folder(1) / 'qlog.zst').write_bytes(b'nothing')
    self.assertEqual(self.state(90), 'unreadable')
    self.assertEqual(self.find(50).end, taken(1160))
    (self.folder(0) / 'qlog.zst').unlink()  # the first minute can't say when it began, the third one can
    self.assertEqual(self.find(150).end, taken(3160))
    (self.folder(2) / 'qlog.zst').unlink()
    self.assertEqual(self.state(150), 'unreadable')

  def test_minutes_that_are_not_sixty_seconds_long(self):
    real = trip_clip.pictures
    slower = {BEGIN + number * PICTURE: BEGIN + round(number * PICTURE * 1.01) for number in range(MINUTES * IN_A_MINUTE)}
    with mock.patch.object(trip_clip, 'pictures', lambda folder: ((slower[at], key) for at, key in real(folder))):
      for mark, minute in ((60.3, 0), (60.7, 1), (120.5, 1), (121.4, 2)):
        self.assertIn(f'{ROUTE}--{minute}', [name for name, _ in self.find(mark).segments])

  def test_a_recording_that_changes_is_not_shown(self):
    clip = self.find(66)
    media = RecordingMedia(self.root)
    self.addCleanup(media.close)
    lease = media.open_source(VerifiedClip(self.root, clip))
    self.assertTrue(lease.source.current())
    with (self.folder(1) / 'qcamera.ts').open('ab') as video:
      video.write(b'more')
    self.assertFalse(lease.source.current())
    lease.close()
    (self.folder(0) / 'rlog.lock').touch()
    with self.assertRaises(RecordingMediaChanged):
      VerifiedClip(self.root, clip)
    shutil.rmtree(self.folder(0))
    with self.assertRaises(RecordingMediaMissing):
      VerifiedClip(self.root, clip)

  def test_two_marks_in_the_same_minute_are_two_videos(self):
    media = RecordingMedia(self.root)
    self.addCleanup(media.close)
    for mark, first in ((30.01, 360), (40.01, 555), (30.01, 360)):
      media.open_source(VerifiedClip(self.root, self.find(mark))).close()
      self.assertEqual(watch(media._cache_path)[0][0], first)
    self.assertTrue(media.open(f'{ROUTE}--0').size)  # the recordings page still gets its whole minute
    self.assertEqual(len(watch(media._cache_path)[0]), IN_A_MINUTE)


class NumbersTest(DriveCase):
  def test_the_numbers_are_on_the_videos_clock(self):
    clip = self.find(72)  # from 60 to 80 seconds
    numbers = self.numbers(clip)
    self.assertEqual((clip.start, numbers['step'], len(numbers['steers'])), (taken(1200), .1, 201))
    self.assertEqual(set(numbers), {'step', *COLUMNS})
    def at(key, seconds):
      return numbers[key][round((seconds - 60) * 10)]
    # Every change is in its place, to the tenth of a second.
    self.assertEqual((at('steers', 64.9), at('steers', 65.1), at('steers', 79.9), at('steers', 80)), (False, True, True, True))
    self.assertEqual([at('speedMph', second) for second in (60, 74.9, 75.1, 80)], [60, 60, 40, 40])
    self.assertEqual([at('cruise', second) for second in (64.9, 65.1)], ['ready', 'active'])
    self.assertEqual([at('autoPedals', second) for second in (64.9, 66, 74, 76)], [None, 'openpilot', 'openpilot', 'cruise'])
    self.assertEqual([at('wheelDeg', second) for second in (69.9, 70.1, 71.9, 72.1)], [3, -12, -12, 3])
    self.assertEqual([at('hands', second) for second in (70.9, 71.1, 72.1)], [False, True, False])
    self.assertEqual([at('aheadFt', second) for second in (71.9, 72.1, 75.9, 76.1)], [None, 100, 100, None])
    self.assertEqual((at('gapS', 73), at('closingMph', 73)), (round(30.48 / (60 * .44704), 1), 4.5))
    self.assertEqual({value for key in ('laneLeftIn', 'laneRightIn', 'youGas', 'cruiseSetMph') for value in numbers[key]}, {None})  # never recorded here
    json.dumps(numbers, allow_nan=False)

  def test_the_trip_log_says_the_same_of_the_moment(self):
    for mark in (40.0, 62.0, 70.0, 78.0, 90.0):
      with self.subTest(mark):
        clip = self.find(mark)
        numbers, place = self.numbers(clip), round((BEGIN + mark * SECOND - clip.start) / SECOND * 10)
        [found] = read_drive(self.root, ROUTE, marks=[BEGIN + round(mark * SECOND)])['marks']
        who = numbers['autoPedals'][place] if numbers['cruise'][place] == 'active' else 'you'
        self.assertEqual((found['driving'], found['speedMph']), ([numbers['steers'][place], who], numbers['speedMph'][place]))

  def write(self, messages):
    (self.folder(0) / 'rlog.zst').write_bytes(pack(messages))
    return read_numbers(self.root, [f'{ROUTE}--0'], BEGIN, BEGIN + 2 * SECOND)

  def test_a_message_from_just_after_the_tenth_takes_nothing_away(self):
    # The recorder puts a newer message of one kind before an older one of another. Each tenth has what was known until then.
    messages = [message for message in drive([(3, {'mph': 50, 'steering': True})], clock=False) if message.which() != 'carControl']
    for tenth in range(30):
      control = event('carControl', 100 + tenth / 10 + .0001)
      control.carControl.latActive = tenth >= 10
      after = (place for place, message in enumerate(messages) if message.which() == 'can' and message.logMonoTime > BEGIN + tenth * SECOND // 10)
      messages.insert(next(after, len(messages)), control)
    numbers = self.write(messages)
    self.assertEqual(numbers['steers'][1:], [False] * 10 + [True] * 10)

  def test_what_stopped_coming_is_unknown_and_not_held(self):
    messages = [message for message in drive([(3, {'mph': 50})], clock=False) if message.which() != 'can' or message.logMonoTime < BEGIN + SECOND]
    numbers = self.write(messages)
    self.assertEqual((numbers['speedMph'][5], numbers['speedMph'][14], numbers['speedMph'][16], numbers['steers'][16]), (50, 50, None, False))
    invalid = event('carState', 100.55, valid=False)
    states = [message for tenth in range(5) for message in openpilot_state(100 + tenth / 10, wheel=5.0)]
    messages = sorted([*messages, *states, invalid], key=lambda message: message.logMonoTime)
    numbers = self.write(messages)
    self.assertEqual((numbers['wheelDeg'][4], numbers['wheelDeg'][6]), (5, None))

  def test_gas_brake_and_set_speed(self):
    changes = {'extra': [(ACCELERATOR, (25,))]}
    messages = [*drive([(3, changes)], clock=False)]
    for message in messages:
      if message.which() == 'can':
        first = message.can[0]
        first.src, first.address, first.dat = *SET_SPEED, bytes((0, 0, 70, 0, 0, 0, 0, 0))
    numbers = self.write(messages)
    self.assertEqual((numbers['youGas'][10], numbers['youBrake'][10], numbers['cruiseSetMph'][10], numbers['cruise'][10]), (10, 0, 70, 'active'))
    self.assertEqual((numbers['autoGas'][10], numbers['autoBrake'][10]), (74, 0))  # what the truck got: 632 of 850 Nm

  def test_another_vehicle_or_nothing_at_all_has_no_numbers(self):
    with self.assertRaises(ValueError):
      self.write(drive([(3, {})], fingerprint='HONDA_CIVIC', clock=False))
    with self.assertRaises(ValueError):
      self.write([])
    (self.folder(0) / 'rlog.zst').unlink()
    with self.assertRaises(OSError):
      read_numbers(self.root, [f'{ROUTE}--0'], BEGIN, BEGIN + SECOND)

  def test_a_log_that_was_cut_off_gives_what_it_has(self):
    log = self.folder(1) / 'rlog.zst'
    log.write_bytes(log.read_bytes()[:-2000])
    clip = self.find(114)
    self.assertLess(100, len(self.numbers(clip)['steers']))
    self.assertLessEqual(len(self.numbers(clip)['steers']), 201)


class ClipsTest(DriveCase):
  def setUp(self):
    super().setUp()
    self.mark = f'{ROUTE}:{BEGIN + 72 * SECOND}'
    self.clips = TripClips(self.root, lambda mark: mark.startswith(f'{ROUTE}:') and not mark.endswith(':7'))
    self.addCleanup(self.clips.close)

  def test_the_page_is_told_what_there_is(self):
    self.assertEqual(self.clips.look(self.mark), {'schemaVersion': 1, 'state': 'ready', 'seconds': 20.05, 'mark': 12.0, 'kept': False})
    self.assertEqual(self.clips.look(f'{ROUTE}:{BEGIN + 900 * SECOND}'), {'schemaVersion': 1, 'state': 'gone'})
    with self.assertRaises(LookupError):
      self.clips.look(f'{ROUTE}:7')  # nobody marked that
    for wrong in ('', 'x', '../../etc:5', f'{ROUTE}/..:5', f'{ROUTE}:-5', f'{ROUTE}:5:5x'):
      with self.assertRaises(ValueError):
        self.clips.look(wrong)

  def test_a_process_of_its_own_reads_the_numbers_once(self):
    clip = self.clips.find(self.mark)
    before = time.monotonic()
    numbers = self.clips.numbers(self.mark)
    self.assertEqual(numbers, {'schemaVersion': 1} | self.numbers(clip))
    self.assertLess(time.monotonic() - before, 30)
    with mock.patch.object(trip_clip.subprocess, 'Popen', side_effect=AssertionError):
      self.assertIs(self.clips.numbers(self.mark), numbers)
    self.assertIsNone(self.clips.child)

  def test_it_stands_back_like_the_drive_reader_and_reads_nothing_else(self):
    seen = []
    real = subprocess.Popen
    def start(command, **options):
      seen.append(command)
      return real(command, **options)
    with mock.patch.object(trip_clip.subprocess, 'Popen', start):
      self.clips.numbers(self.mark)
    self.assertEqual([str(part) for part in seen[0][1:]], ['-m', 'openpilot.starpilot.galaxy.trip_reader_start', str(os.getpid()), 'clip', str(self.root),
                                                          str(taken(1200)), str(taken(1600)), f'{ROUTE}--1'])

  def test_only_the_newest_question_is_worked_on(self):
    waiting, answers = threading.Event(), []
    class Slow:
      def __init__(self, *_, **__):
        self.killed = threading.Event()
        waiting.set()
      def communicate(self, timeout):
        self.killed.wait(10)
        return b'', None
      def kill(self):
        self.killed.set()
      def wait(self):
        pass
    with mock.patch.object(trip_clip.subprocess, 'Popen', Slow):
      first = threading.Thread(target=lambda: answers.append(self.clips.numbers(self.mark)))
      first.start()
      waiting.wait(5)
      mine = self.clips.child
    self.assertIsNotNone(self.clips.numbers(f'{ROUTE}:{BEGIN + 30 * SECOND}'))
    first.join(5)
    self.assertEqual((mine.killed.is_set(), answers, self.mark in self.clips.numbers_of), (True, [None], False))

  def test_a_reader_that_dies_or_hangs_is_no_answer_and_closing_ends_it(self):
    (self.folder(1) / 'rlog.zst').unlink()
    self.assertIsNone(self.clips.numbers(self.mark))
    hung = mock.Mock(communicate=mock.Mock(side_effect=subprocess.TimeoutExpired('x', 1)))
    with mock.patch.object(trip_clip.subprocess, 'Popen', return_value=hung), mock.patch.object(trip_clip, 'READ_TIMEOUT_S', .1):
      self.assertIsNone(self.clips.numbers(self.mark))
    hung.kill.assert_called()
    self.clips.child = child = mock.Mock()
    self.clips.close()
    child.kill.assert_called_once()
    with mock.patch.object(trip_clip.subprocess, 'Popen', side_effect=AssertionError):
      self.assertIsNone(self.clips.numbers(self.mark))

  def test_reading_ends_as_soon_as_nobody_may_or_wants_to_see_it(self):
    started, start = [], subprocess.Popen
    def stopped(*command, **options):  # held, so that it can't be done already
      started.append(start(*command, **options))
      started[-1].send_signal(signal.SIGSTOP)
      return started[-1]
    asked = []
    def wanted():
      asked.append(time.monotonic())
      return len(asked) < 4
    with mock.patch.object(trip_clip.subprocess, 'Popen', stopped):
      self.assertIsNone(self.clips.numbers(self.mark, wanted))
      self.assertEqual((len(asked), len(started), started[0].returncode, self.clips.child), (4, 1, -signal.SIGKILL, None))
      self.assertLess(max(after - before for before, after in zip(asked, asked[1:], strict=False)), 1.5)  # a few times a second
      self.assertIsNone(self.clips.numbers(self.mark, lambda: False))
      self.assertEqual(len(started), 1)  # and nothing is begun
    self.assertIsNotNone(self.clips.numbers(self.mark, lambda: True))  # it was no failure

  def test_only_the_last_few_answers_are_kept(self):
    with mock.patch.object(trip_clip, 'KEPT', 2):
      for second in (30, 31, 32):
        self.clips.look(f'{ROUTE}:{BEGIN + second * SECOND}')
    self.assertEqual([mark[-12:] for mark in self.clips.clips], ['131000000000', '132000000000'])


class HTTPCase(DriveCase):
  def setUp(self):
    super().setUp()
    galaxy = self.root.parent / 'galaxy'
    self.offroad, self.live = [False], {'state': 'current', 'values': {'gear': 'P'}}
    marks = TripMarks(lambda: None, self.root, galaxy / 'trip-marks.jsonl')
    self.mark = f'{ROUTE}:{BEGIN + 72 * SECOND}'
    marks.store.append({'id': self.mark, 'version': 1, 'source': 'phone', 'press': '0' * 16, 'wallTime': WALL, 'word': ''})
    log = TripLog(lambda: FINGERPRINT, lambda: self.offroad[0], root=self.root, store=galaxy / 'trip-log.jsonl', marks=marks, clock=lambda: WALL)
    swipe = BEGIN + 30 * SECOND
    found = {'monoNs': swipe, 'atSeconds': 30.0, 'source': 'screen', 'segment': 0, 'second': 30.0, 'speedMph': 60, 'driving': [False, 'you'],
             'before': None, 'beforeSeconds': None}
    log.store.append(read_drive(self.root, ROUTE) | {'routeId': ROUTE, 'version': 5, 'segments': 3, 'startTime': WALL, 'marks': [found]})
    self.swipe = f'{ROUTE}:{swipe}'
    self.log = log
    self.server = make_server(port=0, owner=GalaxyAccessOwner(galaxy), trips=log, recordings=DriveHistory(self.root), parked=lambda: True,
                              truck=types.SimpleNamespace(snapshot=lambda: self.live, close=lambda: None))
    thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
    thread.start()
    def stop():
      self.server.shutdown()
      thread.join(5)
      self.server.server_close()
    self.addCleanup(stop)
    self.cookie = None

  def request(self, path, method='GET', body=None, **headers):
    connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=60)
    try:
      connection.request(method, path, body, headers=({'Cookie': self.cookie} if self.cookie else {}) | headers)
      response = connection.getresponse()
      self.cookie = (response.getheader('Set-Cookie') or self.cookie or '').split(';', 1)[0]
      answer = response.read()
      return response.status, answer if response.getheader('Content-Type') == 'video/mp4' else json.loads(answer or b'null'), response
    finally:
      connection.close()

  def ask(self, part='', mark=None, **options):
    return self.request(f'/api/truck/clip{part}?mark={mark or self.mark}', **options)

  def sign_in(self):
    self.assertEqual(self.request('/api/auth/session')[0], 200)


class HTTPTest(HTTPCase):
  def test_nothing_without_a_login_or_from_far_away(self):
    parts = ('', '/video', '/numbers')
    self.assertEqual([self.ask(part)[0] for part in parts], [401] * 3)
    self.live['values'] = {'gear': 'D4'}
    self.assertEqual([self.ask(part)[0] for part in parts], [401] * 3)  # nor is a stranger told that the truck drives
    self.assertIsNone(getattr(self.server, 'clips_source', None))  # and no recording was opened for him
    self.live['values'] = {'gear': 'P'}
    self.sign_in()
    self.assertEqual([self.ask(part, **{'X-Forwarded-For': '1.2.3.4'})[:2] for part in parts],
                     [(403, {'error': 'Routes require a local Galaxy connection', 'code': 'local_only'})] * 3)
    self.cookie = 'galaxy_session=wrong'
    self.assertEqual([self.ask(part)[0] for part in parts], [401] * 3)

  def test_only_while_the_truck_is_parked(self):
    self.sign_in()
    for state, values, off, allowed in (('current', {'gear': 'P'}, False, True), ('current', {'gear': 'D4'}, False, False),
                                        ('current', {'gear': 'D4'}, True, False), ('current', {'gear': None}, False, False),
                                        ('off', None, False, False), ('off', None, True, True)):
      with self.subTest((state, values, off)):
        self.live.update(state=state, values=values)
        self.offroad[0] = off
        self.assertEqual(self.ask()[1]['state'], 'ready' if allowed else 'driving')
        self.assertEqual((self.ask('/video')[0], self.ask('/numbers')[0]), (200, 200) if allowed else (409, 409))

  def test_the_phone_gets_the_video_in_pieces_and_the_numbers(self):
    self.sign_in()
    self.assertEqual(self.ask('/video', method='HEAD')[0], 202)  # asking what it is starts no work
    self.assertEqual(self.ask()[1], {'schemaVersion': 1, 'state': 'ready', 'seconds': 20.05, 'mark': 12.0, 'kept': False})
    status, video, response = self.ask('/video')
    self.assertEqual((status, response.getheader('Content-Type'), response.getheader('Cache-Control')), (200, 'video/mp4', 'no-store'))
    status, piece, response = self.ask('/video', Range='bytes=100-199')
    self.assertEqual((status, piece, response.getheader('Content-Range')), (206, video[100:200], f'bytes 100-199/{len(video)}'))
    path = self.root.parent / 'got.mp4'
    path.write_bytes(video)
    self.assertEqual(watch(path)[0], list(range(1200, 1601)))
    status, numbers, _ = self.ask('/numbers')
    self.assertEqual((status, len(numbers['speedMph']), numbers['speedMph'][120]), (200, 201, 60))
    self.assertEqual((self.ask(mark=self.swipe)[1]['mark'], self.ask('/video', self.swipe)[0]), (12, 200))  # a swipe on the comma

  def test_leaving_park_or_hanging_up_ends_the_reading(self):
    self.sign_in()
    self.ask()
    started, start = [], subprocess.Popen
    def stopped(*command, **options):
      started.append(start(*command, **options))
      started[-1].send_signal(signal.SIGSTOP)
      return started[-1]
    def wait(done):
      until = time.monotonic() + 10
      while not done():
        self.assertLess(time.monotonic(), until)
        time.sleep(.01)
    def gone():
      wait(lambda: started[-1].returncode is not None)
      return started[-1].returncode
    with mock.patch.object(trip_clip.subprocess, 'Popen', stopped):
      answers = []
      phone = threading.Thread(target=lambda: answers.append(self.ask('/numbers')[:2]))
      phone.start()
      wait(lambda: started)
      self.live['values'] = {'gear': 'R'}
      self.assertEqual(gone(), -signal.SIGKILL)
      phone.join(10)
      self.assertEqual(answers, [(409, {'error': 'Only while parked'})])

      self.live['values'] = {'gear': 'P'}
      connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=60)
      connection.request('GET', f'/api/truck/clip/numbers?mark={self.mark}', headers={'Cookie': self.cookie})
      wait(lambda: len(started) == 2)
      connection.close()  # the page was closed
      self.assertEqual(gone(), -signal.SIGKILL)
    self.assertEqual(self.ask('/numbers')[0], 200)

  def test_an_honest_answer_for_everything_else(self):
    self.sign_in()
    self.assertEqual([self.ask(part, f'{ROUTE}:{BEGIN + SECOND}')[0] for part in ('', '/video', '/numbers')], [404] * 3)  # not a mark
    for query in ('', '?mark=', '?mark=x', f'?mark={self.mark}&mark={self.mark}', f'?mark={self.mark}&more=1', '?mark=..%2F..%2Fetc:5'):
      self.assertEqual(self.request('/api/truck/clip' + query)[0], 400, query)
    self.assertEqual(self.request(f'/api/truck/clip/other?mark={self.mark}')[0], 404)
    (self.folder(1) / 'rlog.zst').unlink()
    self.assertEqual((self.ask('/numbers')[:2], self.ask('/video')[0]), ((503, {'error': "This can't be read"}), 200))
    shutil.rmtree(self.folder(1))
    self.assertEqual((self.ask()[1], self.ask('/video')[0]), ({'schemaVersion': 1, 'state': 'gone'}, 404))
    self.assertEqual(self.ask('/video', self.swipe)[0], 200)
    (self.folder(0) / 'qcamera.ts').write_bytes(b'no video' * 100)
    self.assertEqual(self.ask('/video', self.swipe)[0], 415)

  def test_the_drives_page_can_name_its_marks(self):
    self.sign_in()
    self.assertEqual(self.request(f'/api/truck/trips/report?timezone=UTC&drive={ROUTE}')[1]['marks'], [{'id': self.swipe, 't': 30, 'word': ''}])

  def test_galaxy_takes_its_reader_with_it(self):
    self.sign_in()
    self.ask()
    with mock.patch.object(self.server.clips_source, 'close', wraps=self.server.clips_source.close) as closed:
      self.server.server_close()
    closed.assert_called_once()


if __name__ == '__main__':
  unittest.main()
