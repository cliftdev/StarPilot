"""The Dashboard's page Engine: the gauge's answers from made-up messages, how long a value may live, its usual range, actual IPC and HTTP."""

import contextlib
import http.client
import json
import os
from pathlib import Path
import random
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from openpilot.cereal import messaging
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.starpilot.galaxy import engine_live, trip_reader, truck_live, truck_rows
from openpilot.starpilot.galaxy import engine as after_the_drive
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.engine_live import DIGITS, LIMITS, USUAL, USUAL_EXHAUST_F, EngineTruckLive, Listener, answers_in, reading, usual
from openpilot.starpilot.galaxy.filter_live import CLEANING, ENGINE_MODE, FILTER
from openpilot.starpilot.galaxy.server import make_server
from openpilot.starpilot.galaxy.tests.test_truck_live import can_event, sleeps
from openpilot.starpilot.galaxy.tests.test_truck_rows import truck
from openpilot.starpilot.galaxy.truck_engine import ANSWERS, answer
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT


def one(kind, number, value, size):
  """An answer as the engine gives it: how many bytes, what it is, the number."""
  body = bytes((kind,)) + number.to_bytes(2 if kind == 0x62 else 1, 'big') + value.to_bytes(size, 'big')
  return (bytes((len(body),)) + body).ljust(8, b'\0')


SECOND = 1_000_000_000
# 10.0 psi, 60 thousand rpm, 30.5 and 12.5 psi, 16,000 and 15,500 psi, 100 psi, 170 F, 380 F
ROUND = [one(0x62, 0xa054, 4413, 2), one(0x62, 0xa0e4, 7680, 2), one(0x62, 0xa10c, 4201, 4), one(0x41, 0x33, 86, 1), one(0x62, 0xa06a, 141203, 4), one(0x62, 0xa067, 136790, 4),
         one(0x62, 0xb02c, 100, 1), one(0x62, 0xb010, 10880, 2), one(0x62, 0xa0bd, 380, 4)]
SAID = {'boost': 10.0, 'turbo': 60.0, 'exhaust': 18.0, 'rail': 15500, 'asked': 16000, 'line': 100, 'transmissionF': 170, 'exhaustF': 380}
at = lambda power: {name: usual(power, rows) for name, rows in USUAL.items()}  # noqa: E731


def message(frames, stamp):
  event = messaging.new_message('can', len(frames), valid=True)
  event.logMonoTime = stamp
  for slot, (bus, address, data) in zip(event.can, frames, strict=True):
    slot.src, slot.address, slot.dat = bus, address, data
  return event.to_bytes()


def rounds(stamp, answers=ROUND):
  return [message([(0, 0x108, bytes(8)), (*ANSWERS, data), (2, 0x1f4, bytes(8))], stamp) for data in answers]


class BytesTest(unittest.TestCase):
  def test_the_same_as_opening_the_message(self):
    chance, mark = random.Random(4), engine_live.MARK
    for turn in range(400):
      frames = [(chance.choice((0, 0, 1, 2, 128)), chance.choice((0x7e8, 0x7e8, 0x7e0, 0x108, 0xe8, 0x7e807)),
                 chance.choice((mark, mark * 2, b'', chance.randbytes(3), chance.randbytes(8), chance.choice(ROUND)))) for _ in range(chance.randrange(60))]
      time_, found = answers_in(message(frames, turn + 1))
      self.assertEqual((time_, found), (turn + 1, [data for bus, address, data in frames if (bus, address) == ANSWERS]))

  def test_anything_else_is_left_to_cereal(self):
    raw = message([(0, 0x108, bytes(8)), (*ANSWERS, ROUND[0])], 5)
    for broken in (b'', raw[:8], raw[:40], bytes(len(raw)), b'\xff' * len(raw), b'\1' + raw[1:]):
      self.assertIsNone(answers_in(broken))
    chance = random.Random(7)
    for _ in range(3000):  # never an error, whatever it is
      damaged = bytearray(raw)
      for _ in range(chance.randrange(1, 5)):
        damaged[chance.randrange(len(raw))] = chance.randrange(256)
      answers_in(bytes(damaged))

  def test_a_pointer_that_is_not_to_bytes_behind_the_list(self):
    """Never seen, but then the numbers would be made of something else."""
    raw = message([(0, 0x108, bytes(8)), (*ANSWERS, ROUND[0])], 5)
    place = raw.index(engine_live.MARK) + 8
    near, kind = int.from_bytes(raw[place:place + 4], 'little'), int.from_bytes(raw[place + 4:place + 8], 'little')
    self.assertEqual((answers_in(raw), near & 3, kind & 7), ((5, [ROUND[0]]), 1, 2))
    for wrong in ((near ^ 1, kind), (near ^ 3, kind), (near, kind ^ 1), (near, kind ^ 4), (0xfffffff9, kind), (near + (1 << 12), kind), (near, 1 << 12 | 2)):
      self.assertIsNone(answers_in(raw[:place] + b''.join(value.to_bytes(4, 'little') for value in wrong) + raw[place + 8:]), wrong)

  def test_an_entry_without_a_payload(self):
    event = messaging.new_message('can', 2, valid=True)
    for slot in event.can:
      slot.src, slot.address = ANSWERS
    event.can[1].dat = ROUND[0]
    self.assertIsNone(answers_in(event.to_bytes()))
    event.logMonoTime = 50
    listener = Listener(lambda: 60)
    listener.read([event.to_bytes()], messaging.log_from_bytes)
    self.assertEqual(listener.now()['values']['boost'], 10.0)

  def test_opened_when_the_bytes_are_not_certain(self):
    now = [10 * SECOND]
    listener = Listener(lambda: now[0])
    with mock.patch.object(engine_live, 'answers_in', return_value=None) as tried:
      listener.read(rounds(now[0]), messaging.log_from_bytes)
    self.assertEqual((tried.call_count, listener.now()['values']), (len(ROUND), SAID))


class ReadingTest(unittest.TestCase):
  KINDS = {'boost': (0x62, 0xa054, 2), 'turbo': (0x62, 0xa0e4, 2), 'beforeTurbo': (0x62, 0xa10c, 4), 'outsidePsi': (0x41, 0x33, 1), 'asked': (0x62, 0xa06a, 4), 'rail': (0x62, 0xa067, 4),
           'line': (0x62, 0xb02c, 1), 'transmissionF': (0x62, 0xb010, 2), 'exhaustF': (0x62, 0xa0bd, 4)}

  def test_what_cannot_be_is_no_value(self):
    self.assertEqual(set(self.KINDS) | {'exhaust'}, set(LIMITS))
    for name, (kind, number, size) in self.KINDS.items():
      most = 1 << 8 * size
      self.assertEqual(reading(one(kind, number, most - 1, size)), (name, None))  # all ones
      for wrong in () if name.endswith('F') else (most - 2, most - 5):  # a little under zero, if it had a sign
        self.assertEqual(reading(one(kind, number, wrong, size)), (name, None) if name != 'line' else (name, wrong))
    for data, said in ((one(0x62, 0xa0bd, (1 << 32) - 5, 4), ('exhaustF', -5)), (one(0x62, 0xb010, 65536 - 5 * 64, 2), ('transmissionF', -5)),
                       (one(0x62, 0xa0bd, 2000, 4), ('exhaustF', 2000)), (one(0x62, 0xa0bd, 2001, 4), ('exhaustF', None)), (one(0x62, 0xa0bd, (1 << 32) - 61, 4), ('exhaustF', None)),
                       (one(0x62, 0xb010, 401 * 64, 2), ('transmissionF', None)), (one(0x62, 0xa054, 36000, 2), ('boost', None)), (one(0x62, 0xa0e4, 26000, 2), ('turbo', None)),
                       (one(0x62, 0xa067, 450_000, 4), ('rail', None)), (one(0x62, 0xa06a, 450_000, 4), ('asked', None)), (one(0x62, 0xa10c, 31_000, 4), ('beforeTurbo', None)),
                       (one(0x41, 0x33, 48, 1), ('outsidePsi', None)), (one(0x41, 0x33, 111, 1), ('outsidePsi', None)), (one(0x41, 0x33, 0, 1), ('outsidePsi', None)), (one(0x62, 0xa10c, 0, 4), ('beforeTurbo', None))):
      self.assertEqual(reading(data), said, data)
    self.assertEqual(round(reading(one(0x41, 0x33, 49, 1))[1], 1), 7.1)
    for data in (b'', b'\5\x62\xb0\x10\1', b'\7\x62\xa0\xbd\0\0\1', one(0x62, 0xb010, 1, 1), one(0x62, 0xa0bd, 1, 2)):  # halves and other lengths
      self.assertIsNone(reading(data), data)

  def test_the_same_limits_as_after_the_drive(self):
    for name in set(LIMITS) & set(after_the_drive.MOMENT):
      self.assertEqual(LIMITS[name], after_the_drive.MOMENT[name], name)
    self.assertEqual(set(LIMITS) - set(after_the_drive.MOMENT), {'beforeTurbo', 'outsidePsi', 'line', 'transmissionF'})

  def test_every_recorded_value_is_inside(self):
    """The least and the most in 93 drives."""
    for name, span in {'boost': (0, 32.9), 'turbo': (0, 120), 'exhaust': (0, 60.2), 'exhaustF': (28, 519), 'rail': (0, 29_522), 'line': (0, 248), 'transmissionF': (20, 196), 'outsidePsi': (11.1, 12.9)}.items():
      for value in span:
        self.assertTrue(LIMITS[name][0] <= value <= LIMITS[name][1], name)


class ListenerTest(unittest.TestCase):
  """All times as plain numbers: the table was made for two and thirty seconds of power."""

  def setUp(self):
    self.now = [1000 * SECOND]
    self.listener = Listener(lambda: self.now[0])

  def hear(self, answers=ROUND, stamp=None):
    self.listener.read(rounds(self.now[0] if stamp is None else stamp, answers), messaging.log_from_bytes)

  def drive(self, seconds, power):
    """So long at this power, ten rows a second. The clock stands at the last one."""
    for _ in range(round(seconds * 10)):
      self.now[0] += SECOND // 10
      self.listener.add_power(power)

  def usual(self, **how):
    return self.listener.now(**how)['usual']

  def test_every_value(self):
    self.drive(1, 90)
    self.hear()
    said = self.listener.now()
    self.assertEqual((set(said), said['heard'], said['values']), ({'heard', 'values', 'usual'}, True, SAID))
    self.assertEqual(said['usual'], {**at(90), 'rail': [15070, 17080], 'transmissionF': [144, 179], 'exhaustF': None})
    # Nothing under zero: with the engine off both pressures are the air's.
    self.hear([one(0x62, 0xa10c, 1700, 4)])
    self.assertEqual(self.listener.now()['values']['exhaust'], 0)

  def test_the_kinds_are_those_of_the_page_after_the_drive(self):
    self.assertEqual([reading(data)[0] for data in ROUND], [(answer(data) or ('transmissionF',))[0] for data in ROUND])

  def test_an_old_number_is_gone_with_its_range(self):
    self.drive(1, 90)
    self.hear()
    self.now[0] += 1_500_000_000
    self.assertEqual(self.listener.now()['values'], SAID)
    self.hear([data for data in ROUND if data[2:4] != b'\xa0\x54'])  # only the boost isn't answered any more
    self.now[0] += 1
    self.listener.add_power(90)
    said = self.listener.now()
    self.assertEqual((said['values'], said['usual']['boost'], said['heard']), (SAID | {'boost': None}, None, True))
    self.now[0] += 1_500_000_000
    said = self.listener.now()
    self.assertEqual((set(said['values'].values()), set(said['usual'].values()), said['heard']), ({None}, {None}, True))
    self.now[0] += 3_499_999_999  # five seconds since the last answer
    self.assertIs(self.listener.now()['heard'], True)
    self.now[0] += 1
    self.assertIs(self.listener.now()['heard'], False)

  def test_the_last_answer_counts(self):
    self.listener.read([*rounds(self.now[0] - 6 * SECOND), *rounds(self.now[0] - 1_600_000_000, ROUND[:1]), message([(0, 0x108, bytes(8))], self.now[0])], messaging.log_from_bytes)
    self.assertEqual((self.listener.now()['heard'], set(self.listener.now()['values'].values())), (True, {None}))

  def test_two_answers_of_a_kind_in_one_message(self):
    both = message([(*ANSWERS, ROUND[0]), (*ANSWERS, one(0x62, 0xa054, 8826, 2))], self.now[0])
    self.listener.read([both], messaging.log_from_bytes)
    self.assertEqual(self.listener.now()['values']['boost'], 20)
    self.listener.forget()
    with mock.patch.object(engine_live, 'answers_in', return_value=None):  # opened by cereal: also the later one
      self.listener.read([both], messaging.log_from_bytes)
    self.assertEqual(self.listener.now()['values']['boost'], 20)

  def test_one_pressure_alone_is_no_exhaust_pressure(self):
    for left_out in (b'\xa1\x0c', b'\x33'):
      self.listener.forget()
      self.hear([data for data in ROUND if left_out not in data[:4]])
      self.assertIsNone(self.listener.now()['values']['exhaust'])

  def test_what_cannot_be_is_a_dash_and_the_others_go_on(self):
    self.drive(1, 90)
    for name, data in {'exhaustF': one(0x62, 0xa0bd, (1 << 32) - 100, 4), 'boost': one(0x62, 0xa054, 0xffff, 2), 'turbo': one(0x62, 0xa0e4, 0xfffb, 2), 'rail': one(0x62, 0xa067, (1 << 32) - 1, 4),
                       'line': one(0x62, 0xb02c, 255, 1), 'transmissionF': one(0x62, 0xb010, 0xffff, 2), 'exhaust': one(0x62, 0xa10c, (1 << 32) - 1, 4)}.items():
      self.hear()
      self.hear([data])
      said = self.listener.now()
      self.assertEqual((said['values'], said['usual'][name], said['heard']), (SAID | {name: None}, None, True), name)
    for air in (0, 48, 255):
      self.hear()
      self.hear([one(0x41, 0x33, air, 1)])
      self.assertEqual(self.listener.now()['values'], SAID | {'exhaust': None}, air)
    self.hear()
    self.hear([one(0x62, 0xa10c, 1000, 4)])  # 7.3 psi before the turbo with 12.5 outside
    self.assertIsNone(self.listener.now()['values']['exhaust'])
    self.hear()
    self.hear([one(0x62, 0xa0bd, (1 << 32) - 5, 4), one(0x62, 0xb010, 65536 - 5 * 64, 2)])  # a cold morning
    self.assertEqual(self.listener.now()['values'], SAID | {'exhaustF': -5, 'transmissionF': -5})

  def test_what_waited_in_a_queue_never_shows(self):
    self.hear(stamp=self.now[0] - 1_500_000_001)
    self.hear(stamp=self.now[0] + 15 * SECOND)  # from before the comma's last start
    self.assertEqual(set(self.listener.now()['values'].values()), {None})

  def test_a_time_far_ahead_takes_nothing_away(self):
    self.hear()
    self.hear(stamp=self.now[0] + 10 ** 16)
    said = self.listener.now()
    self.assertEqual((said['values'], said['heard']), (SAID, True))

  def test_not_plugged_in(self):
    self.assertIsNone(self.listener.now()['heard'])
    self.hear([])
    self.now[0] += 2_499_999_999
    self.assertIsNone(self.listener.now()['heard'])
    self.now[0] += 1
    self.assertIs(self.listener.now()['heard'], False)
    # Another device on the same address that asks for other things, refusals and halves of long answers
    self.hear([bytes((3, 0x7f, 0x22, 0x31, 0, 0, 0, 0)), bytes((0x10, 0x0c, 0x62, 0, 0x13, 1, 2, 3)), bytes((0x21, 0x62, 0xb0, 0x10, 1, 2, 3, 4)), one(0x41, 0x0c, 3000, 2), one(0x62, 0xa066, 1, 2), b'', b'\5\x62'])
    self.assertIs(self.listener.now()['heard'], False)
    self.hear()
    self.assertIs(self.listener.now()['heard'], True)

  def test_usual_goes_by_the_last_two_seconds_of_power(self):
    self.hear()
    self.drive(.4, 90)
    self.assertEqual((self.usual()['boost'], self.usual()['rail']), (None, [15070, 17080]))
    self.drive(.1, 90)
    self.assertEqual(self.usual()['boost'], at(90)['boost'])
    self.drive(3, 0)
    self.drive(1, 300)
    self.hear()
    self.assertEqual({name: self.usual()[name] for name in USUAL}, at(150))
    self.drive(1, 300)
    self.hear()
    self.assertEqual({name: self.usual()[name] for name in USUAL}, at(300))
    self.listener.add_power(None)  # the truck's own message is missing: no range rather than an old one
    self.assertIsNone(self.usual()['turbo'])

  def test_the_exhaust_temperature_goes_by_the_last_half_minute(self):
    self.drive(29.9, 20)
    self.hear()
    self.assertIsNone(self.usual()['exhaustF'])
    self.drive(.2, 20)
    self.assertEqual(self.usual()['exhaustF'], usual(20, USUAL_EXHAUST_F))
    self.drive(15, 140)
    self.hear()
    self.assertEqual((self.usual()['exhaustF'], self.usual()['boost']), (usual(80, USUAL_EXHAUST_F), at(140)['boost']))
    for power, known in ((170, True), (171, False), (40, True)):  # too few drives had more for so long
      self.drive(30, power)
      self.hear()
      self.assertEqual(self.usual()['exhaustF'], usual(power, USUAL_EXHAUST_F) if known else None)
    self.assertEqual(self.usual()['exhaustF'], [227, 329])
    self.assertLess(len(self.listener.powers), 303)
    self.now[0] += 1_500_000_001
    self.assertEqual((self.listener.now()['values']['exhaustF'], self.usual()['exhaustF']), (None, None))

  def test_power_from_before_a_hole_never_counts(self):
    """Half a minute at 150 hp on the page Drive, then the Truck page, which has no rows, and back."""
    self.drive(31, 150)
    self.hear()
    self.assertIsNotNone(self.usual()['exhaustF'])
    self.now[0] += 1_500_000_000
    self.hear()
    self.assertEqual(self.usual()['boost'], at(150)['boost'])
    self.now[0] += 1
    self.assertEqual((self.usual()['boost'], self.usual()['exhaustF'], self.listener.now()['values']), (None, None, SAID))
    self.now[0] += 45 * SECOND
    self.drive(.4, 20)
    self.hear()
    self.assertIsNone(self.usual()['boost'])
    self.drive(.6, 20)
    self.assertEqual((self.usual()['boost'], self.usual()['exhaustF']), (at(20)['boost'], None))
    self.drive(29.1, 20)
    self.hear()
    self.assertEqual(self.usual()['exhaustF'], [149, 287])

  def none(self, **how):
    return {name for name, span in self.usual(**how).items() if span is None}

  def test_no_range_where_it_would_not_be_true(self):
    self.drive(31, 90)
    self.hear()
    self.assertEqual(self.none(), set())
    self.assertEqual(self.none(cleaning=True), {'boost', 'turbo', 'exhaust', 'exhaustF'})
    self.assertEqual(self.none(warm=False), {'turbo', 'exhaustF'})
    self.assertEqual(self.none(warm=False, cleaning=True), {'boost', 'turbo', 'exhaust', 'exhaustF'})
    self.assertEqual(self.listener.now(cleaning=True, warm=False)['values'], SAID)

  def test_no_range_around_the_turbo_in_thin_air(self):
    around, others = {'boost', 'turbo', 'exhaust', 'exhaustF'}, [data for data in ROUND if data[1] != 0x41]
    air = lambda kpa, more=others: self.hear([*more, one(0x41, 0x33, kpa, 1)])  # noqa: E731
    self.drive(31, 90)
    air(84)
    self.assertEqual(self.none(), around)  # opened up there: none from the first moment
    air(85)
    self.assertEqual(self.none(), set())
    for _ in range(40):  # a dip in a hard pull takes nothing away, twenty seconds do
      self.assertEqual(self.none(), set())
      self.drive(.5, 90)
      air(84)
    self.assertEqual(self.none(), set())
    self.drive(.1, 90)
    self.assertEqual((self.none(), self.listener.now()['values']['boost']), (around, 10))
    air(85)
    self.assertEqual(self.none(), set())
    self.listener.mute()
    self.hear(others)  # not known how high
    self.assertEqual(self.none() - {'exhaust'}, around - {'exhaust'})


class UsualTest(unittest.TestCase):
  def test_the_table(self):
    self.assertEqual({len(row) for rows in USUAL.values() for row in rows}, {19})
    self.assertEqual({len(row) for row in USUAL_EXHAUST_F}, {9})
    for name, rows in (*USUAL.items(), ('exhaustF', USUAL_EXHAUST_F)):
      for power in range(-50, 600):
        low, high = usual(power, rows)
        self.assertLess(low, high, (name, power))
      self.assertEqual((usual(-20, rows), usual(900, rows)), ([row[0] for row in rows], [row[-1] for row in rows]))
    self.assertEqual((at(100)['boost'], at(110)['boost'], at(360)['turbo'], usual(50, USUAL_EXHAUST_F)), ([3.9, 8.0], [4.9, 9.1], [102, 113], [251.5, 344.5]))
    self.assertEqual(set(USUAL) | {'rail', 'transmissionF', 'asked', 'exhaustF'}, set(DIGITS))


@mock.patch.object(truck_live, 'SAMPLE_INTERVAL_S', .05)
@mock.patch.object(truck_rows, 'ROW_INTERVAL_S', .005)
class LiveTest(unittest.TestCase):
  def setUp(self):
    prefix = OpenpilotPrefix()
    self.addCleanup(prefix.__exit__, None, None, None)
    prefix.__enter__()
    self.publisher, self.now = messaging.PubMaster(['can']), [100.0]

  def send(self, gauge=True, more=()):
    self.publisher.send('can', can_event(truck() | dict(more), truck_live.boot_ns()))
    if gauge:
      for data in ROUND:
        self.publisher.send('can', can_event({ANSWERS: data}, truck_live.boot_ns()))

  def until(self, done, look, **how):
    end = time.monotonic() + 5
    while not done(found := look()):
      self.assertLess(time.monotonic(), end, found)
      self.send(**how)
      time.sleep(.005)
    return found

  def places(self):
    with Path(f'/dev/shm/msgq_{os.environ["OPENPILOT_PREFIX"]}/can').open('rb') as queue:
      return int.from_bytes(queue.read(8), 'little')

  def test_only_while_a_phone_shows_it(self):
    source = EngineTruckLive(lambda: FINGERPRINT, clock=lambda: self.now[0])
    self.addCleanup(source.close)
    with mock.patch.object(engine_live, 'answers_in', wraps=answers_in) as work:
      self.until(lambda result: len(result['rows']) > 10, lambda: source.snapshot(0))  # the page Drive
      self.assertEqual((work.call_count, source.listener.since, source.listener.values), (0, None, {}))

      def engine():
        source.snapshot(0)
        return source.engine()
      said = self.until(lambda said: said['values'] == SAID and said['usual']['boost'], engine)
      self.assertEqual((said['heard'], said['usual']['boost']), (True, at(31)['boost']))
      self.assertEqual(source.engine()['values'], SAID)  # a second phone
      self.now[0] += truck_live.CLIENT_IDLE_S  # back to Drive
      self.until(lambda _: source.listener.since is None, lambda: source.snapshot(0))
      asked = work.call_count
      for _ in range(20):
        self.send()
        source.snapshot(0)
        time.sleep(.005)
      self.assertEqual((work.call_count, source.listener.values), (asked, {}))
    self.assertEqual(self.places(), 1)  # no place of its own in the queue

  def test_the_phone_slept(self):
    source = EngineTruckLive(lambda: FINGERPRINT, clock=lambda: self.now[0])
    self.addCleanup(source.close)

    def engine():
      source.snapshot(0)
      return source.engine()
    self.until(lambda said: said['values'] == SAID, engine)
    self.now[0] += truck_live.CLIENT_IDLE_S
    sleeps(self, source)
    self.send()  # waits in the queue meanwhile
    before = truck_live.boot_ns()
    engine()
    self.until(lambda since: since is not None and since > before, lambda: source.listener.since)  # listening anew, not for hours without an answer
    with mock.patch.object(engine_live, 'FRESH_NS', 20_000_000):
      time.sleep(.03)
      self.assertEqual(set(engine()['values'].values()), {None})
      time.sleep(.1)
      self.assertEqual(set(engine()['values'].values()), {None})
    self.until(lambda said: said['values'] == SAID, engine)
    self.assertEqual(self.places(), 1)

  def test_the_reader_forgets_all_of_it(self):
    """Also when its last rows before the phone slept had failed: otherwise the first answer afterwards would say that the gauge isn't plugged in."""
    source = EngineTruckLive(lambda: FINGERPRINT, clock=lambda: self.now[0])
    reader = source.reader_factory()
    self.addCleanup(reader.close)
    for _ in range(5):
      source.listener.add_power(90)
    source.listener.read(rounds(truck_live.boot_ns()), messaging.log_from_bytes)
    self.assertEqual((source.listener.now()['heard'], source.listener.now()['usual']['boost']), (True, at(90)['boost']))
    reader.forget()
    self.assertEqual((source.listener.now()['heard'], len(source.listener.powers), source.listener.now()['values']['boost'], source.listener.thick), (None, 0, None, None))

  def rows(self, source, reader, count=1, **how):
    """The reader by hand: what comes in, one row after the other."""
    for _ in range(count):
      self.send(**how)
      row = reader.row()
    return row

  def by_hand(self):
    source = EngineTruckLive(lambda: FINGERPRINT, clock=lambda: self.now[0])
    reader = source.reader_factory()
    self.addCleanup(reader.close)
    source.engine_asked = self.now[0]
    self.assertIsNone(reader.row())  # the first look only opens the queues
    self.until(lambda row: row, reader.row)
    return source, reader

  def test_an_error_costs_the_rows_nothing(self):
    source, reader = self.by_hand()
    self.assertEqual(source.listener.now()['values'], SAID)
    for broken in ('read', 'add_power', 'forget'):
      with mock.patch.object(source.listener, broken, side_effect=ValueError('damaged')), mock.patch.object(truck_live.CanReader, 'row', return_value=None) if broken == 'forget' else contextlib.nullcontext():
        row = self.rows(source, reader)
      self.assertEqual((row and row['horsepower'], source.listener.now()['heard'], set(source.listener.now()['values'].values())), (None if broken == 'forget' else 31, None, {None}), broken)
      self.rows(source, reader)
      self.assertEqual(source.listener.now()['values'], SAID)

  def test_damaged_messages_cost_the_rows_nothing(self):
    source, reader = self.by_hand()
    chance, whole, base, errors = random.Random(11), [*rounds(truck_live.boot_ns()), message([(*ANSWERS, data) for data in ROUND], truck_live.boot_ns())], self.rows(source, reader), []
    read = source.listener.read

    def counted(*arguments):
      try:
        read(*arguments)
      except Exception as error:
        errors.append(error)
        raise
    with mock.patch.object(source.listener, 'read', counted):
      for _ in range(3000):
        raw = bytearray(chance.choice(whole))
        for _ in range(chance.randrange(1, 6)):
          raw[chance.randrange(len(raw))] = chance.randrange(256)
        with mock.patch.object(truck_live.CanReader, 'row', lambda reader, raw=bytes(raw): reader.seen.append(raw) or base):
          self.assertEqual(reader.row(), base)
        reader.seen.clear()
        for name, value in source.listener.now()['values'].items():
          self.assertTrue(value is None or LIMITS[name][0] <= value <= LIMITS[name][1], (name, value))
    self.assertGreater(len(errors), 20)

  def test_after_the_key_was_off_it_listens_anew(self):
    source, reader = self.by_hand()
    self.assertEqual((source.listener.now()['heard'], len(source.listener.powers) > 0), (True, True))
    with mock.patch.object(truck_live.CanReader, 'row', return_value=None):
      reader.row()
    self.assertEqual((source.listener.now()['heard'], len(source.listener.powers)), (None, 0))
    later = truck_live.boot_ns() + 3600 * SECOND  # an hour, the page stayed open and the comma on
    source.listener.clock_ns = lambda: later
    self.rows(source, reader, gauge=False)
    self.assertIsNone(source.listener.now()['heard'])  # not yet: "only while it is plugged in"
    later += 3 * SECOND
    self.assertIs(source.listener.now()['heard'], False)

  def test_all_of_it_again_when_the_oldest_were_dropped(self):
    source, reader = self.by_hand()
    source.listener.mute()
    with mock.patch.object(engine_live, 'MAX_EVENTS', 12), mock.patch.object(truck_live, 'MAX_EVENTS', 12):
      self.rows(source, reader, 4, gauge=False)
      reader.seen = reader.seen[-3:] * 4  # as full as it gets
      self.rows(source, reader)
    self.assertEqual(source.listener.now()['values'], SAID)

  def test_power_counts_without_the_trucks_own_boost(self):
    source, reader = self.by_hand()
    for row in ({'horsepower': 0, 'boostPsi': None}, {'horsepower': None, 'boostPsi': 5}):
      source.listener.forget()
      with mock.patch.object(truck_live.CanReader, 'row', return_value=row):
        for _ in range(6):
          reader.row()
      self.assertEqual(len(source.listener.powers), 6 if row['horsepower'] == 0 else 0)

  def test_a_cold_engine(self):
    source, _ = self.by_hand()
    for coolant, warm in ((None, False), (139, False), (140, True), (190, True)):
      source.values = {'coolantF': coolant}
      with mock.patch.object(source.listener, 'now') as said:
        source.engine()
      self.assertEqual(said.call_args.kwargs, {'cleaning': False, 'warm': warm})
    source.values = None
    with mock.patch.object(source.listener, 'now') as said:
      source.engine()
    self.assertEqual(said.call_args.kwargs, {'cleaning': False, 'warm': False})

  def test_the_range_of_the_exhaust_temperature_is_there_at_once(self):
    source = EngineTruckLive(lambda: FINGERPRINT, clock=lambda: self.now[0])
    self.addCleanup(source.close)
    with mock.patch.object(engine_live, 'LAG_NS', 100_000_000):
      self.until(lambda rows: len(rows) > 30, lambda: source.snapshot(0)['rows'])  # half a minute on the page Drive

      def engine():
        source.snapshot(0)
        return source.engine()
      said = self.until(lambda said: said['values'] == SAID, engine)
      source.values = {**source.snapshot(0)['values'], 'coolantF': 180}
      self.assertEqual(source.engine()['usual']['exhaustF'], usual(31, USUAL_EXHAUST_F))

  def test_unplugged_on_the_way(self):
    source = EngineTruckLive(lambda: FINGERPRINT, clock=lambda: self.now[0])
    self.addCleanup(source.close)

    def engine():
      source.snapshot(0)
      return source.engine()
    self.until(lambda said: said['heard'], engine)
    with mock.patch.multiple(engine_live, FRESH_NS=50_000_000, SILENT_NS=100_000_000, LISTEN_NS=100_000_000):
      said = self.until(lambda said: said['heard'] is False, engine, gauge=False)
    self.assertEqual((set(said['values'].values()), len(source.snapshot(0)['rows']) > 0), ({None}, True))

  def test_over_http(self):
    with tempfile.TemporaryDirectory() as directory:
      owner = GalaxyAccessOwner(Path(directory) / 'access')
      owner.configure('password123', lambda: True)
      source = EngineTruckLive(lambda: FINGERPRINT)
      pages = types.SimpleNamespace(miles_left=lambda *_: None)
      server = make_server(port=0, owner=owner, truck=source, trips=types.SimpleNamespace(newest=lambda: None), truck_pages=pages)
      thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
      thread.start()

      def request(path, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
        try:
          connection.request('GET', path, headers=headers or {})
          response = connection.getresponse()
          return response.status, json.loads(response.read()), dict(response.getheaders())
        finally:
          connection.close()
      try:
        self.assertEqual(request('/api/truck/dashboard?after=0&engine=1', {'Forwarded': 'for=203.0.113.8'})[0], 401)
        cookie = {'Cookie': request('/api/auth/session')[2]['Set-Cookie'].split(';', 1)[0]}
        for wrong in ('?engine=1', '?after=1&engine=0', '?after=1&engine=1&engine=1', '?after=1&engine=1&filter=1', '?engine=1&after=1'):
          self.assertEqual(request('/api/truck/dashboard' + wrong, cookie)[0], 400, wrong)
        self.assertIsNone(source.worker)
        silent = request('/api/truck/dashboard?after=0&engine=1', cookie)[1]  # the truck says nothing: neither does the gauge, and nobody listens for it
        self.assertEqual((silent['values'], silent['engine'], source.engine_asked), (None, None, float('-inf')))
        self.until(lambda result: result['rows'], lambda: request('/api/truck/dashboard?after=0', cookie)[1])
        self.assertNotIn('engine', request('/api/truck/dashboard?after=0', cookie)[1])
        self.assertEqual(source.engine_asked, float('-inf'))
        look = '/api/truck/dashboard?after=0&engine=1'
        cleans = {FILTER: bytes((0x50, 3, 0, 0, 0, 81, 0, 0)), ENGINE_MODE: bytes((0, 0xc8, 0, 0, 0, 0, 69, 0))}
        result = self.until(lambda result: (said := result['engine']) and said['values'] == SAID and said['usual']['boost'], lambda: request(look, cookie)[1])
        self.assertEqual((set(result['engine']), result['engine']['usual']['exhaust'] is not None, bool(result['rows'])), ({'heard', 'values', 'usual'}, True, True))
        result = self.until(lambda result: result['engine']['usual']['exhaust'] is None and result['engine']['usual']['line'], lambda: request(look, cookie)[1], more=cleans)
        self.assertEqual(source.filter[1], CLEANING)
        for trouble in (OSError, KeyError, TypeError):  # the other numbers go on
          with mock.patch.object(source, 'engine', side_effect=trouble):
            self.send()
            status, result, _ = request(look, cookie)
          self.assertEqual((status, result['engine'], result['values'] is not None), (200, None, True), trouble)
      finally:
        server.shutdown()
        thread.join(2)
        server.server_close()


class TripLogTest(unittest.TestCase):
  def test_drives_are_not_read_again_for_it(self):
    """The trip log reads every drive again after a change in one of its files. This page isn't among them."""
    for name in ('trip_reader', 'trip_summary', 'truck_live', 'drive_report', 'truck_facts', 'truck_course', 'truck_engine', 'log_follow'):
      self.assertNotIn('engine_live', Path(trip_reader.__file__).with_name(f'{name}.py').read_text())


if __name__ == '__main__':
  unittest.main()
