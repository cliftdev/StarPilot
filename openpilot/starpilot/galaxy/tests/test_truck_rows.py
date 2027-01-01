import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from openpilot.cereal import messaging
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.starpilot.galaxy import truck_live, truck_rows
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.filter_live import ENGINE_MODE, FILTER, CleaningTime, FilterTruckLive
from openpilot.starpilot.galaxy.server import make_server
from openpilot.starpilot.galaxy.tests.test_truck_live import can_event, frames, sleeps
from openpilot.starpilot.galaxy import trip_summary
from openpilot.starpilot.galaxy.truck_live import CAMERA_BUS, CRUISE, FINGERPRINT, SENT_BUS, SPEED, TRUCK_BUS, CanReader, TruckLive
from openpilot.starpilot.galaxy.truck_rows import ACCELERATOR, ROW_KEYS, SERVICES, STEERING, project as _project


OFF, READY, ACTIVE = 0x00, 0x10, 0x30


def cruise(state=ACTIVE, gas=None, brake=None):
  """The camera's cruise request: gas in Nm, brake in m/s2."""
  raw_gas = 0 if gas is None else 0x8000 | round((gas + 500) / .25)
  raw_brake = 0 if brake is None else round((brake + 16) / .004885)
  return bytes((raw_gas >> 8, raw_gas & 0xff, state | raw_brake >> 8, raw_brake & 0xff, 0x10 if brake is not None else 0, 0, 0, 0))


def truck(asked=None, sent=None, brake_pedal=0, gas_pedal=0, steering=1024):
  items = frames()
  speed = bytearray(items[TRUCK_BUS, SPEED])
  speed[2], speed[3] = brake_pedal >> 8, brake_pedal & 0xff
  asked = cruise(gas=100) if asked is None else asked
  return items | {(TRUCK_BUS, SPEED): bytes(speed), (TRUCK_BUS, ACCELERATOR): bytes((gas_pedal, 0, 0, 0, 0, 0, 0, 0)), (CAMERA_BUS, CRUISE): asked,
                  (SENT_BUS, CRUISE): asked if sent is None else sent, (SENT_BUS, STEERING): bytes((0, steering >> 8, steering & 0xff, 0, 0, 0, 0, 0))}


def events(steers=True, torque=.5, lead=True, lines=.9, valid=True):
  result = {name: messaging.new_message(name, valid=valid) for name in SERVICES}
  result['carState'].carState.leftBlinker = True
  result['carControl'].carControl.latActive = steers
  result['carControl'].carControl.actuators.torque = torque
  model = result['drivingModelData'].drivingModelData.laneLineMeta
  model.leftY, model.rightY, model.leftProb, model.rightProb = -1.5, 1.8, lines, .9
  radar = result['radarState'].radarState.leadOne
  radar.present, radar.dRel, radar.vRel, radar.vLead = lead, 44.704, -2.2352, 20.
  return result


def messages(**changes):
  return {name: getattr(event.as_reader(), name) for name, event in events(**changes).items()}


def project(frames, messages, pedals=lambda cruise: 'openpilot'):
  return _project(frames, messages, pedals)


class ProjectTest(unittest.TestCase):
  def test_every_value(self):
    row = project(truck(asked=cruise(gas=0), sent=cruise(gas=425), brake_pedal=500, gas_pedal=100, steering=1024 - 180), messages())
    self.assertEqual(row, {
      'speedMph': 50.0, 'gear': 'D5', 'engineRpm': 1500, 'torqueLbFt': 109, 'horsepower': 31, 'boostPsi': 10.0, 'cruise': 'active', 'cruiseSetMph': 55,
      'youBrake': 25, 'youGas': 40, 'autoBrake': 0, 'autoGas': 50, 'autoPedals': 'openpilot', 'steers': True, 'asked': 180, 'given': -180,
      'left': True, 'right': False, 'laneLeftIn': 59, 'laneRightIn': 71, 'aheadFt': 147, 'aheadMph': 44.7, 'gapS': 2.0, 'closingMph': 5.0})
    self.assertEqual(tuple(row), ROW_KEYS)

  def test_nothing_received_is_unknown_and_never_zero(self):
    self.assertEqual(project({}, {}), dict.fromkeys(ROW_KEYS))
    for key in truck():
      row = project({name: data for name, data in truck().items() if name != key}, messages())
      if key in truck_rows.FAST_SOURCES and key[1] != truck_live.GEAR:
        self.assertIn(None, row.values(), key)

  def test_whose_foot_it_is(self):
    for who in ('openpilot', 'cruise', None):
      self.assertEqual(project(truck(), {}, lambda cruise, who=who: who)['autoPedals'], who)
    for state in (OFF, READY):
      row = project(truck(cruise(state), cruise(state, gas=200)), {}, lambda cruise: 'you')
      self.assertEqual((row['autoPedals'], row['autoGas'], row['autoBrake']), (None, None, None))

  def test_percentages_stay_within_the_bar(self):
    row = project(truck(cruise(gas=0), cruise(gas=1100, brake=-9), brake_pedal=4000, gas_pedal=255), {})
    self.assertEqual([row[key] for key in ('autoGas', 'autoBrake', 'youBrake', 'youGas')], [100, 100, 100, 100])
    row = project(truck(cruise(gas=0), cruise(gas=-300, brake=2)), {})
    self.assertEqual([row[key] for key in ('autoGas', 'autoBrake', 'youBrake', 'youGas')], [0, 0, 0, 0])

  def test_steering_values_only_while_openpilot_steers(self):
    row = project(truck(steering=1024 + 300), messages(steers=False))
    self.assertEqual((row['steers'], row['asked'], row['given']), (False, None, None))
    self.assertEqual(project(truck(steering=1024 + 361), messages(torque=1))['given'], 361)

  def test_car_ahead_and_lane_only_when_seen(self):
    row = project(truck(), messages(lead=False, lines=.4))
    self.assertEqual([row[key] for key in ('aheadFt', 'aheadMph', 'gapS', 'closingMph', 'laneLeftIn', 'laneRightIn')], [None] * 6)
    # Standing, a gap in seconds means nothing.
    standing = truck() | {(TRUCK_BUS, SPEED): bytes(8)}
    self.assertEqual([project(standing, messages())[key] for key in ('speedMph', 'aheadFt', 'gapS')], [0, 147, None])


class FakeReader:
  def __init__(self):
    self.samples = self.rows = self.forgotten = 0
    self.broken = False

  def sample(self):
    self.samples += 1
    return frames()

  def row(self):
    self.rows += 1
    if self.broken:
      raise ValueError('a value nobody expected')
    return {'number': self.rows}

  def forget(self):
    self.forgotten += 1

  def close(self):
    pass


@mock.patch.object(truck_live, 'SAMPLE_INTERVAL_S', .05)
@mock.patch.object(truck_rows, 'ROW_INTERVAL_S', .005)
class WorkerTest(unittest.TestCase):
  def setUp(self):
    self.now, self.reader = [100.0], FakeReader()
    self.source = TruckLive(lambda: FINGERPRINT, mock.Mock(return_value=self.reader), lambda: self.now[0])
    self.addCleanup(self.source.close)

  def wait(self, condition, after=0):
    deadline = time.monotonic() + 3
    while not condition(result := self.source.snapshot(after)) and time.monotonic() < deadline:
      time.sleep(.002)
    self.assertTrue(condition(result), result)
    return result

  def test_rows_since_the_last_answer(self):
    first = self.wait(lambda result: result['rows'])
    self.assertEqual((first['state'], set(first['values'])), ('current', set(truck_live.VALUE_KEYS)))
    last = first['rows'][-1]
    more = self.wait(lambda result: result['rows'], last['ms'])['rows']
    self.assertTrue(all(row['ms'] > last['ms'] for row in more))
    self.assertEqual([row['number'] for row in more], list(range(more[0]['number'], more[0]['number'] + len(more))))
    self.assertLessEqual(more[0]['number'] - last['number'], 3)
    # The comma was started again since: its clock is behind the phone's newest row.
    self.assertTrue(self.source.snapshot(10**14)['rows'])

  def test_no_more_than_a_few_seconds_are_kept(self):
    self.wait(lambda result: self.reader.rows > truck_rows.ROWS_KEPT + 20)
    self.assertEqual(len(self.source.snapshot(0)['rows']), truck_rows.ROWS_KEPT)

  def test_the_truck_page_alone_never_reads_rows(self):
    deadline = time.monotonic() + 3
    while self.reader.samples < 3 and time.monotonic() < deadline:
      self.assertNotIn('rows', self.source.snapshot())
      time.sleep(.005)
    self.assertEqual((self.reader.rows, self.source.rows), (0, None))

  def test_several_phones_share_one_reader_and_it_sleeps_after_the_last_one(self):
    self.wait(lambda result: result['rows'])
    threads = [threading.Thread(target=lambda: [self.source.snapshot(0) for _ in range(50)]) for _ in range(4)]
    for thread in threads:
      thread.start()
    for thread in threads:
      thread.join()
    self.source.reader_factory.assert_called_once()
    self.now[0] += truck_live.CLIENT_IDLE_S
    sleeps(self, self.source)
    rows, samples = self.reader.rows, self.reader.samples
    time.sleep(.1)
    self.assertEqual((self.reader.rows, self.reader.samples, len(self.source.rows)), (rows, samples, 0))
    self.assertEqual(self.reader.forgotten, 0)
    self.wait(lambda result: result['rows'])
    self.assertEqual(self.reader.forgotten, 1)
    self.source.reader_factory.assert_called_once()

  def test_back_to_once_a_second_when_only_the_truck_page_is_left(self):
    self.wait(lambda result: result['rows'])
    self.now[0] += truck_live.CLIENT_IDLE_S
    self.source.snapshot()
    time.sleep(.1)
    rows, samples = self.reader.rows, self.reader.samples
    time.sleep(.2)
    self.assertEqual(self.reader.rows, rows)
    self.assertGreater(self.reader.samples, samples)

  def test_an_error_in_a_row_leaves_the_truck_page_alone_and_ends_by_itself(self):
    self.wait(lambda result: result['rows'])
    self.reader.broken = True
    broken = self.wait(lambda result: result['state'] == 'unavailable')
    self.assertEqual((broken['rows'], broken['values']), ([], None))
    for _ in range(20):
      self.assertEqual(self.source.snapshot()['state'], 'current')
      time.sleep(.005)
    self.reader.broken = False
    self.wait(lambda result: result['state'] == 'current' and result['rows'])


class IpcTest(unittest.TestCase):
  def setUp(self):
    prefix = OpenpilotPrefix()  # an own queue: tests running at the same time must not share one
    self.addCleanup(prefix.__exit__, None, None, None)
    prefix.__enter__()
    self.publisher = messaging.PubMaster(['can', *SERVICES])

  def send(self, items=None, **changes):
    self.publisher.send('can', can_event(truck() if items is None else items, truck_live.boot_ns()))
    for name, event in events(**changes).items():
      self.publisher.send(name, event)

  def test_a_row_from_the_queues_and_the_same_values_for_the_truck_page(self):
    reader = CanReader()
    self.assertIsNone(reader.row())  # opens the queues; nothing was sent yet
    slow = {key: data for key, data in truck().items() if key not in truck_rows.FAST_SOURCES}
    self.send(slow)
    for _ in range(3):
      self.send({key: data for key, data in truck().items() if key in truck_rows.FAST_SOURCES})
      self.assertEqual(reader.row(), project(truck(), messages(), lambda cruise: 'cruise'))
    self.assertEqual({key: data for key, data in reader.sample().items() if key in truck_live.SOURCES}, {key: truck()[key] for key in truck_live.SOURCES})
    reader.close()

  def test_who_has_the_pedals_is_the_trip_logs_own_answer(self):
    self.assertIs(trip_summary.Pedals, truck_live.Pedals)
    now, reader, log = [100_000_000_000], None, trip_summary.TripSummary()
    reader = CanReader(lambda: now[0])
    reader.row()
    said = []
    for step in range(60):  # tenths of a second: the truck's cruise, openpilot, the truck's cruise, off
      now[0] += 100_000_000
      state = cruise(gas=100) if step < 50 else cruise(READY)
      sent = cruise(gas=300) if 20 <= step < 40 else state
      event = can_event(truck(state, sent), now[0])
      self.publisher.send('can', event)
      log.add(event.as_reader())
      row = reader.row()
      said.append(row['autoPedals'])
      self.assertEqual(row['autoPedals'] or 'you', log.pedals.who(now[0], row['cruise']), step)
      if step == 30:
        # carControl.longActive is off on this truck while openpilot does gas and brake.
        self.assertEqual((messages()['carControl'].longActive, row['autoPedals']), (False, 'openpilot'))
    self.assertEqual([said[step] for step in (0, 19, 25, 39, 45, 55)], ['cruise', 'cruise', 'openpilot', 'openpilot', 'cruise', None])
    reader.close()

  def test_old_messages_never_show(self):
    now = [100.0]
    reader = CanReader()
    with mock.patch.object(truck_rows.Messages, '__init__', lambda self, real=truck_rows.Messages.__init__: real(self, lambda: now[0])):
      reader.row()
    self.send()
    self.assertEqual(reader.row()['aheadFt'], 147)
    now[0] += truck_rows.FRESH_S + .1
    self.assertEqual([reader.row()[key] for key in ('aheadFt', 'steers', 'left', 'laneLeftIn')], [None] * 4)
    self.send()  # waits in the queues while nobody is looking
    reader.forget()
    self.publisher.send('can', can_event(truck(), truck_live.boot_ns()))
    self.assertEqual([reader.row()[key] for key in ('speedMph', 'aheadFt', 'steers')], [50, None, None])
    reader.close()

  def test_a_frame_that_stopped_coming_leaves_the_row_before_the_truck_page(self):
    now = [100_000_000_000]
    reader = CanReader(lambda: now[0])
    reader.row()
    self.publisher.send('can', can_event(truck(), now[0]))
    self.assertEqual(reader.row()['boostPsi'], 10)
    now[0] += round((truck_rows.FRESH_S + .1) * 1e9)
    self.publisher.send('can', can_event({(TRUCK_BUS, SPEED): truck()[TRUCK_BUS, SPEED]}, now[0]))
    row = reader.row()
    self.assertEqual((row['speedMph'], row['boostPsi'], row['cruise']), (50, None, None))
    self.assertIn((TRUCK_BUS, truck_live.BOOST), reader.sample())
    now[0] += round(truck_rows.FRESH_S * 2e9)
    self.assertIsNone(reader.row())
    reader.close()

  def test_a_message_that_calls_itself_wrong_is_not_shown(self):
    reader = CanReader()
    reader.row()
    self.send(valid=False)
    self.assertEqual([reader.row()[key] for key in ('aheadFt', 'left', 'laneLeftIn', 'steers')], [None, None, None, True])
    reader.close()

  def test_opening_it_again_takes_no_new_place_in_any_queue(self):
    def places(name):
      with Path(f'/dev/shm/msgq_{os.environ["OPENPILOT_PREFIX"]}/{name}').open('rb') as queue:
        return int.from_bytes(queue.read(8), 'little')
    now = [100.0]
    with mock.patch.object(truck_live, 'SAMPLE_INTERVAL_S', .02), mock.patch.object(truck_rows, 'ROW_INTERVAL_S', .005):
      source = TruckLive(lambda: FINGERPRINT, clock=lambda: now[0])
      self.addCleanup(source.close)
      for _ in range(4):
        deadline = time.monotonic() + 3
        while not (rows := source.snapshot(0)['rows']) and time.monotonic() < deadline:
          self.send()
          time.sleep(.005)
        self.assertEqual(rows[-1]['cruise'], 'active')
        now[0] += truck_live.CLIENT_IDLE_S
        sleeps(self, source)
      self.assertEqual({name: places(name) for name in ('can', *SERVICES)}, dict.fromkeys(('can', *SERVICES), 1))

  def test_over_http_with_a_session_only(self):
    with tempfile.TemporaryDirectory() as directory, mock.patch.object(truck_live, 'SAMPLE_INTERVAL_S', .02), \
         mock.patch.object(truck_rows, 'ROW_INTERVAL_S', .005):
      owner = GalaxyAccessOwner(Path(directory) / 'access')
      owner.configure('password123', lambda: True)
      source = FilterTruckLive(lambda: FINGERPRINT)
      trips, pages = types.SimpleNamespace(newest=lambda: None), types.SimpleNamespace(miles_left=mock.Mock(side_effect=OSError))
      server = make_server(port=0, owner=owner, truck=source, trips=trips, truck_pages=pages)
      pages.filter_now = mock.Mock(return_value={'load': 3})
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
        self.assertEqual(request('/api/truck/dashboard?after=0', {'Forwarded': 'for=203.0.113.8'})[0], 401)
        self.assertIsNone(source.worker)
        cookie = {'Cookie': request('/api/auth/session')[2]['Set-Cookie'].split(';', 1)[0]}
        for wrong in ('', '?', '?after=', '?after=-1', '?after=1.5', '?after=1&after=2', '?after=1&x=1', '?before=1', '?after=1&filter=0',
                      '?after=1&filter=1&filter=1', '?filter=1&after=1', '?filter=1', '?after=' + '9' * 16):
          self.assertEqual(request('/api/truck/dashboard' + wrong, cookie)[0], 400, wrong)
        self.assertIsNone(source.worker)
        deadline, result = time.monotonic() + 3, {}
        while not result.get('rows') and time.monotonic() < deadline:
          self.send()
          status, result, headers = request('/api/truck/dashboard?after=0', cookie)
          self.assertEqual((status, headers['Cache-Control']), (200, 'no-store'))
          time.sleep(.02)
        self.assertEqual({key: value for key, value in result['rows'][0].items() if key != 'ms'}, project(truck(), messages(), lambda cruise: 'cruise'))
        self.assertNotIn('rows', request('/api/truck/live', cookie)[1])
        self.assertIsNone(result['report'])
        trips.newest = lambda: {'drive': 'a', 'made': 3, 'miles': 2.5}
        self.assertEqual(request('/api/truck/dashboard?after=0', cookie)[1]['report'], trips.newest())
        for trouble in (OSError, RuntimeError, KeyError, MemoryError, TypeError):  # the numbers go on whatever happens to the report
          trips.newest = mock.Mock(side_effect=trouble)
          status, result, _ = request('/api/truck/dashboard?after=0', cookie)
          self.assertEqual((status, result['report'], bool(result['rows'])), (200, None, True), trouble)
        # The miles left: by the tank's own gauge and tow/haul as it is now. Like the report, they never cost the numbers.
        self.assertIsNone(result['range'])
        self.assertNotIn('range', request('/api/truck/live', cookie)[1])
        pages.miles_left = mock.Mock(return_value={'now': 1})
        self.send()
        wait = time.monotonic() + 3
        while (result := request('/api/truck/dashboard?after=0', cookie)[1])['range'] is None and time.monotonic() < wait:
          self.send()
          time.sleep(.02)
        self.assertEqual((result['range'], pages.miles_left.call_args.args), ({'now': 1}, (result['values']['fuelGallons'], result['values']['towHaul'])))
        for trouble in (OSError, KeyError, TypeError):
          pages.miles_left = mock.Mock(side_effect=trouble)
          self.send()
          self.assertEqual(request('/api/truck/dashboard?after=0', cookie)[1]['range'], None, trouble)
        # The exhaust filter only for a phone that shows it: until then nothing was asked, looked for or worked out.
        self.assertNotIn('filter', request('/api/truck/dashboard?after=0', cookie)[1])
        self.assertEqual((pages.filter_now.call_count, source.filter_asked, source.filter), (0, float('-inf'), (None, None)))
        self.assertFalse(hasattr(server, 'cleaning_time'))
        cleans = truck() | {FILTER: bytes((0x50, 3, 0, 0, 0, 81, 0, 0)), ENGINE_MODE: bytes((0, 0xc8, 0, 0, 0, 0, 40, 0))}
        counted = self.enterContext(mock.patch.object(CleaningTime, 'ask', return_value=(16, True)))
        wait = time.monotonic() + 3
        while source.filter == (None, None) and time.monotonic() < wait:
          self.publisher.send('can', can_event(cleans, truck_live.boot_ns()))
          status, result, _ = request('/api/truck/dashboard?after=0&filter=1', cookie)
          time.sleep(.02)
        status, result, _ = request('/api/truck/dashboard?after=0&filter=1', cookie)
        self.assertEqual((status, result['filter']), (200, {'load': 3}))
        self.assertEqual(pages.filter_now.call_args.args, (3, 'cleaning', (16, True), result['values']['odometerMiles']))
        counted.assert_called_with('cleaning')
        for trouble in (OSError, KeyError, TypeError):
          pages.filter_now = mock.Mock(side_effect=trouble)
          self.send()
          status, result, _ = request('/api/truck/dashboard?after=0&filter=1', cookie)
          self.assertEqual((status, result['filter'], result['values'] is not None), (200, None, True), trouble)
      finally:
        server.shutdown()
        thread.join(2)
        server.server_close()


if __name__ == '__main__':
  unittest.main()
