"""The Dashboard's page Engine: the gauge's answers from made-up messages, how long a value may live, its usual range, actual IPC and HTTP."""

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
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.engine_live import (DIGITS, FRESH_NS, LAG_ROWS, LISTEN_NS, POWER_LEAST, POWER_ROWS, SILENT_NS, USUAL, USUAL_EXHAUST_F, EngineTruckLive,
                                                   Listener, answers_in, usual)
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


# 10.0 psi, 60 thousand rpm, 30 and 12 psi, 16,000 and 15,500 psi, 100 psi, 170 F, 380 F
ROUND = [one(0x62, 0xa054, 4413, 2), one(0x62, 0xa0e4, 7680, 2), one(0x62, 0xa10c, 4137, 4), one(0x41, 0x33, 83, 1), one(0x62, 0xa06a, 141203, 4), one(0x62, 0xa067, 136790, 4),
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
    now = [10 * FRESH_NS]
    listener = Listener(lambda: now[0])
    with mock.patch.object(engine_live, 'answers_in', return_value=None) as tried:
      listener.read(rounds(now[0]), messaging.log_from_bytes)
    self.assertEqual((tried.call_count, listener.now()['values']), (len(ROUND), SAID))


class ListenerTest(unittest.TestCase):
  def setUp(self):
    self.now = [100 * FRESH_NS]
    self.listener = Listener(lambda: self.now[0])

  def hear(self, answers=ROUND, power=90, stamp=None):
    self.listener.add_power(power)
    self.listener.read(rounds(self.now[0] if stamp is None else stamp, answers), messaging.log_from_bytes)

  def test_every_value(self):
    for _ in range(POWER_LEAST):
      self.hear()
    said = self.listener.now()
    self.assertEqual((said['heard'], said['power'], said['values']), (True, 90, SAID))
    self.assertEqual(said['usual'], {**at(90), 'rail': [15070, 17080], 'transmissionF': [144, 179], 'exhaustF': None})
    # Nothing under zero: with the engine off both pressures are the air's.
    self.hear([one(0x62, 0xa10c, 1600, 4)])
    self.assertEqual(self.listener.now()['values']['exhaust'], 0)

  def test_the_kinds_are_those_of_the_page_after_the_drive(self):
    self.assertEqual({name for data in ROUND if (name := (answer(data) or ('transmissionF',))[0])}, {'boost', 'turbo', 'beforeTurbo', 'outsidePsi', 'asked', 'rail', 'line', 'transmissionF',
                                                                                                      'exhaustF'})

  def test_an_old_number_is_gone_with_its_range(self):
    for _ in range(POWER_LEAST):
      self.hear()
    self.now[0] += FRESH_NS
    self.assertEqual(self.listener.now()['values'], SAID)
    self.hear([data for data in ROUND if data[2:4] != b'\xa0\x54'])  # only the boost isn't answered any more
    self.now[0] += 1
    said = self.listener.now()
    self.assertEqual((said['values'], said['usual']['boost'], said['heard']), (SAID | {'boost': None}, None, True))
    self.now[0] += FRESH_NS
    said = self.listener.now()
    self.assertEqual((set(said['values'].values()), set(said['usual'].values()), said['heard']), ({None}, {None}, True))
    self.now[0] += SILENT_NS
    self.assertIs(self.listener.now()['heard'], False)

  def test_one_pressure_alone_is_no_exhaust_pressure(self):
    for left_out in (b'\xa1\x0c', b'\x33'):
      self.listener.forget()
      self.hear([data for data in ROUND if left_out not in data[:4]])
      self.assertIsNone(self.listener.now()['values']['exhaust'])

  def test_what_waited_in_a_queue_never_shows(self):
    self.hear(stamp=self.now[0] - FRESH_NS - 1)
    self.hear(stamp=self.now[0] + 10 * FRESH_NS)  # from before the comma's last start
    self.assertEqual(set(self.listener.now()['values'].values()), {None})

  def test_a_time_far_ahead_takes_nothing_away(self):
    self.hear()
    self.hear(stamp=self.now[0] + 10 ** 16)
    said = self.listener.now()
    self.assertEqual((said['values'], said['heard']), (SAID, True))

  def test_not_plugged_in(self):
    self.assertIsNone(self.listener.now()['heard'])
    self.hear([])
    self.now[0] += LISTEN_NS - 1
    self.assertIsNone(self.listener.now()['heard'])
    self.now[0] += 1
    self.assertIs(self.listener.now()['heard'], False)
    # Another device on the same address that asks for other things, refusals and halves of long answers
    self.hear([bytes((3, 0x7f, 0x22, 0x31, 0, 0, 0, 0)), bytes((0x10, 0x0c, 0x62, 0, 0x13, 1, 2, 3)), bytes((0x21, 0x62, 0xb0, 0x10, 1, 2, 3, 4)), one(0x41, 0x0c, 3000, 2), one(0x62, 0xa066, 1, 2), b'', b'\5\x62'])
    self.assertIs(self.listener.now()['heard'], False)
    self.hear()
    self.assertIs(self.listener.now()['heard'], True)

  def test_usual_goes_by_the_last_two_seconds_of_power(self):
    for _ in range(POWER_LEAST - 1):
      self.hear()
    self.assertEqual((self.listener.now()['power'], self.listener.now()['usual']['boost'], self.listener.now()['usual']['rail']), (None, None, [15070, 17080]))
    for power in (0, 0, 300):
      for _ in range(POWER_ROWS // 2):
        self.hear(power=power)
    self.assertEqual((self.listener.now()['power'], self.listener.now()['usual']['turbo']), (150, at(150)['turbo']))
    self.hear(power=None)  # the truck's own message is missing: no range rather than an old one
    self.assertIsNone(self.listener.now()['usual']['turbo'])

  def test_the_exhaust_temperature_goes_by_the_last_half_minute(self):
    span = lambda: self.listener.now()['usual']['exhaustF']  # noqa: E731
    self.hear()
    for _ in range(LAG_ROWS - 2):
      self.listener.add_power(20)
    self.assertIsNone(span())
    self.listener.add_power(300)
    self.assertEqual((span(), self.listener.now()['usual']['boost']), (usual((90 + 20 * (LAG_ROWS - 2) + 300) / LAG_ROWS, USUAL_EXHAUST_F), at((20 * (POWER_ROWS - 1) + 300) / POWER_ROWS)['boost']))
    for power, known in ((engine_live.EXHAUST_MOST_HP, True), (engine_live.EXHAUST_MOST_HP + 1, False)):  # too few drives had more for so long
      for _ in range(LAG_ROWS):
        self.listener.add_power(power)
      self.assertEqual(span() is not None, known)
    self.hear(power=None)
    self.assertIsNone(span())
    for _ in range(LAG_ROWS):
      self.listener.add_power(40)
    self.assertEqual(span(), [227, 329])
    self.now[0] += FRESH_NS + 1
    self.assertEqual((self.listener.now()['values']['exhaustF'], span()), (None, None))

  def test_no_range_around_the_turbo_while_the_filter_is_cleaned(self):
    for _ in range(LAG_ROWS):
      self.listener.add_power(90)
    self.hear()
    self.assertNotIn(None, self.listener.now()['usual'].values())
    self.assertEqual({name for name, span in self.listener.now(cleaning=True)['usual'].items() if span is None}, {'exhaust', 'exhaustF'})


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
      said = self.until(lambda said: said['values'] == SAID and said['power'] is not None, engine)
      self.assertEqual((said['heard'], said['power']), (True, 31))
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
    for _ in range(LAG_ROWS):
      source.listener.add_power(90)
    source.listener.read(rounds(truck_live.boot_ns()), messaging.log_from_bytes)
    self.assertIs(source.listener.now()['heard'], True)
    reader.forget()
    self.assertEqual((source.listener.now()['heard'], source.listener.now()['power'], source.listener.now()['values']['boost']), (None, None, None))

  def test_the_range_of_the_exhaust_temperature_is_there_at_once(self):
    source = EngineTruckLive(lambda: FINGERPRINT, clock=lambda: self.now[0])
    self.addCleanup(source.close)
    with mock.patch.object(engine_live, 'LAG_ROWS', 20):
      source.listener.forget()
      self.until(lambda rows: len(rows) > 25, lambda: source.snapshot(0)['rows'])  # half a minute on the page Drive

      def engine():
        source.snapshot(0)
        return source.engine()
      said = self.until(lambda said: said['values'] == SAID, engine)
      self.assertEqual(said['usual']['exhaustF'], usual(31, USUAL_EXHAUST_F))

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
        self.until(lambda result: result['rows'], lambda: request('/api/truck/dashboard?after=0', cookie)[1])
        self.assertNotIn('engine', request('/api/truck/dashboard?after=0', cookie)[1])
        self.assertEqual(source.engine_asked, float('-inf'))
        look = '/api/truck/dashboard?after=0&engine=1'
        cleans = {FILTER: bytes((0x50, 3, 0, 0, 0, 81, 0, 0)), ENGINE_MODE: bytes((0, 0xc8, 0, 0, 0, 0, 69, 0))}
        result = self.until(lambda result: (said := result['engine']) and said['values'] == SAID and said['usual']['boost'], lambda: request(look, cookie)[1])
        self.assertEqual((set(result['engine']), result['engine']['usual']['exhaust'] is not None, bool(result['rows'])), ({'heard', 'power', 'values', 'usual'}, True, True))
        result = self.until(lambda result: result['engine']['usual']['exhaust'] is None and result['engine']['usual']['boost'], lambda: request(look, cookie)[1], more=cleans)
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
