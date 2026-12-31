"""What the pump showed: what may be typed in, two phones, and what it corrects. How a fill-up is found is in test_truck_pages."""

import base64
import hashlib
import http.client
import json
from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest import mock

from openpilot.starpilot.galaxy import pump_gallons
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.pump_gallons import PumpGallons, compared, correction, parse_line, valid_gallons
from openpilot.starpilot.galaxy.remote import RemotePairing
from openpilot.starpilot.galaxy.server import make_remote_server, make_server
from openpilot.starpilot.galaxy.tests.test_truck_pages import FINGERPRINT, ZONE, day, line, part
from openpilot.starpilot.galaxy.trip_log import TripLog
from openpilot.starpilot.galaxy.truck_pages import TruckPages

STRANGE = ('24.6', '', True, False, float('nan'), float('inf'), -float('inf'), -24.6, 0, .9, 60.1, 246, 10 ** 400, [], [24.6], {}, {'gallons': 5})


def tanks(count, start=0):
  """Drives of a tank each: 200 miles and 14 gallons from full to 13, and full again when the next one starts."""
  return [line(start + number, miles=200.0, gallons=14.0, counterStart=1_000_000 + 2000 * (start + number), counterEnd=1_002_000 + 2000 * (start + number),
               changes={'whole': part(200.0, 14.0), 'gaugeStart': 28.0, 'gaugeEnd': 13.0}) for number in range(count)]


class TypedInTest(unittest.TestCase):
  def test_only_what_a_pump_can_show(self):
    self.assertEqual([valid_gallons(value) for value in (None, 1, 24, 24.637, 24.6374, 60)], [None, 1, 24, 24.637, 24.637, 60])
    for value in STRANGE:
      with self.assertRaisesRegex(ValueError, 'Use 1 to 60 gallons', msg=repr(value)):
        valid_gallons(value)

  def test_damaged_lines_are_left_out(self):
    good = {'key': 'a--1', 'kind': 'pump', 'drive': 'a--1', 'gallons': 24.6, 'version': 1}
    self.assertEqual(parse_line(json.dumps(good).encode()), {key: value for key, value in good.items() if key != 'version'})
    self.assertEqual(parse_line(json.dumps(good | {'more': 1, 'version': 7, 'gallons': None}).encode())['gallons'], None)
    changes = ({'kind': 'price'}, {'drive': None}, {'drive': 'a/../b'}, {'drive': 'a' * 200}, {'gallons': 'x'}, {'gallons': 500}, {'gallons': True})
    for wrong in (b'', b'{', b'null', b'[]', b'\xff\xfe', b'9' * 5000, *(json.dumps(good | change).encode() for change in changes)):
      self.assertIsNone(parse_line(wrong), wrong[:60])

  def test_two_taps_two_phones_and_taking_it_back(self):
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder) / 'pump-gallons.jsonl'
      own, known = PumpGallons(path), lambda: {'a', 'b'}
      own.change('a', 24.6, None, known)
      kept = path.read_bytes()
      own.change('a', 24.6, None, known)  # a second tap, or once more after a lost connection
      self.assertEqual(path.read_bytes(), kept)
      with self.assertRaisesRegex(ValueError, 'has changed since'):  # a phone that still shows nothing
        own.change('a', 21.0, None, known)
      with self.assertRaisesRegex(ValueError, 'has changed since'):
        own.change('a', None, 21.0, known)
      own.change('a', 24.1, 24.6, known)
      own.change('b', 13.0, None, known)
      own.change('a', None, 24.1, known)
      own.change('a', None, 24.1, known)
      self.assertEqual((own.of('a'), own.of('b'), own.of('c'), path.read_bytes().count(b'\n')), (None, 13.0, None, 4))
      for drive in ('c', None, 5, ['a'], {}):
        with self.assertRaisesRegex(ValueError, "isn't on the page"):
          own.change(drive, 20.0, None, known)
      again = PumpGallons(path)
      self.assertEqual((again.of('a'), again.of('b')), (None, 13.0))
      path.write_bytes(path.read_bytes() + b'{"key":"b","kind":"pu')  # the power went in the middle of a line
      again = PumpGallons(path)
      again.change('b', 13.5, 13.0, known)
      self.assertEqual(PumpGallons(path).of('b'), 13.5)


class CorrectionTest(unittest.TestCase):
  def fills(self, *amounts, counted=20.0):
    return [{'pump': pump, 'counted': counted, 'compared': compared(pump, counted)} for pump in amounts]

  def test_what_counts(self):
    for pump, counted, says in ((None, 20.0, None), (None, None, None), (20.0, None, 'first'), (20.0, 19.0, 'counts'), (16.0, 20.0, 'counts'),
                                (15.9, 20.0, 'off'),
                                (25.0, 20.0, 'counts'), (25.1, 20.0, 'off'), (9.9, 10.5, 'small'), (10.5, 9.9, 'small'), (5.0, 24.0, 'off'),
                                (20.0, 0.0, 'off'), (20.0, -3.0, 'off')):
      self.assertEqual(compared(pump, counted), says, (pump, counted))

  def test_from_three_on_the_one_in_the_middle(self):
    self.assertIsNone(correction([], 15.0))
    self.assertIsNone(correction(self.fills(21, 21, None, 12), 15.0))
    self.assertEqual(correction(self.fills(21, 21, 21), 15.0), {'count': 3, 'ratio': 1.05, 'mpg': 14.3})
    self.assertIsNone(correction(self.fills(21, 21, 21), None)['mpg'])

  def test_one_wrong_amount_changes_little_and_a_very_wrong_one_nothing(self):
    right = [20.8, 21.0, 21.2, 21.4]
    for wrong in (1.0, 12.6, 15.9, 16.1, 18.0, 23.0, 24.9, 25.1, 42.0, 60.0):
      found = correction(self.fills(wrong, *right), 15.0)
      self.assertTrue(1.04 <= found['ratio'] <= 1.07, (wrong, found))
      self.assertEqual(found['count'], 5 if 16 <= wrong <= 25 else 4)

  def test_only_the_newest_ten(self):
    self.assertEqual(correction(self.fills(*[21] * 10, *[17] * 20), 15.0)['ratio'], 1.05)


class PagesTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)
    history = types.SimpleNamespace(root=self.folder, snapshot=lambda: {'routes': []})
    self.log = TripLog(lambda: FINGERPRINT, lambda: True, store=self.folder / 'trip-log.jsonl', history=history, clock=lambda: day(20, 12))

  def add(self, *items):
    for item in items:
      self.log._keep(item['routeId'], 1, {key: value for key, value in item.items() if key not in ('routeId', 'version', 'segments')})

  def pages(self):
    return TruckPages(self.log, self.folder / 'fuel-prices.jsonl', clock=lambda: day(20, 12))

  def fuel(self, pages):
    return pages.page('fuel', ZONE.key)['fuel']

  def test_it_corrects_the_mpg_and_never_the_miles_left(self):
    self.add(*tanks(6))
    pages = self.pages()
    before, live = self.fuel(pages), pages.miles_left(20.0, False)
    self.assertEqual([(tank['pump'], tank['counted'], tank['compared']) for tank in before['tanks']], [(None, 14.0, None)] * 4 + [(None, None, None)])
    self.assertIsNone(before['pump'])
    for number, tank in enumerate(before['tanks'][:3]):
      self.assertIsNone(self.fuel(pages)['pump'])
      self.assertEqual(pages.pumped({'drive': tank['drive'], 'gallons': 15.4 + number / 100, 'before': None}), {'saved': True})
    after = self.fuel(pages)
    self.assertEqual(after['pump'], {'count': 3, 'ratio': 1.101, 'mpg': 13.0})
    self.assertEqual([tank['compared'] for tank in after['tanks']], ['counts'] * 3 + [None] * 2)
    # Nothing else on the page and nothing of the miles left, whatever is typed in.
    same = lambda page: {key: value for key, value in page.items() if key not in ('pump', 'tanks')}  # noqa: E731
    pages.pumped({'drive': before['tanks'][3]['drive'], 'gallons': 60.0, 'before': None})
    self.assertEqual((same(self.fuel(pages)), pages.miles_left(20.0, False)), (same(before), live))
    self.assertEqual(self.fuel(pages)['pump'], after['pump'])
    self.assertEqual(self.fuel(self.pages()), self.fuel(pages))  # after a restart

  def test_a_tank_that_was_only_partly_filled(self):
    drives = tanks(4)
    drives[2]['truck'] |= {'gaugeStart': 21.0, 'gaugeEnd': 6.0}
    self.add(*drives)
    # Seven gallons on the gauge less than the fill-up before, and the next one puts them back. The engine counts 14 while the gauge falls by 15.
    self.assertEqual([tank['counted'] for tank in self.fuel(self.pages())['tanks']], [round(14 + 7 * 14 / 15, 1), round(14 - 7 * 14 / 15, 1), None])

  def test_an_unknown_tank_before_it_is_nothing_to_compare_with(self):
    drives = tanks(4)
    drives[1]['gallons'] = None
    self.add(*drives)
    self.assertEqual([tank['counted'] for tank in self.fuel(self.pages())['tanks']], [14.0, None, None])

  def test_strange_changes(self):
    self.add(*tanks(3))
    pages = self.pages()
    good = {'drive': self.fuel(pages)['tanks'][0]['drive'], 'gallons': 15.0, 'before': None}
    plain = line(0)['routeId']  # a drive without a fill-up
    wrong = [None, [], 'x', {}, good | {'more': 1}, {'drive': good['drive'], 'gallons': 15.0},
             good | {'drive': plain}, good | {'drive': 'nowhere'}, good | {'before': 'x'}, *(good | {'gallons': value} for value in STRANGE)]
    for change in wrong:
      with self.assertRaises(ValueError, msg=repr(change)):
        pages.pumped(change)
    self.assertFalse((self.folder / 'pump-gallons.jsonl').exists())
    pages.pumped(good)
    self.assertEqual(self.fuel(pages)['tanks'][0]['pump'], 15.0)

  def ask(self, port, method, path, payload, cookie, host=None, origin=None):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=8)
    try:
      headers = {'Host': host or f'127.0.0.1:{port}', 'Cookie': 'galaxy_session=' + cookie}
      if payload is not None:
        headers |= {'Content-Type': 'application/json', 'Origin': origin or f'http://127.0.0.1:{port}'}
      connection.request(method, path, body=None if payload is None else json.dumps(payload), headers=headers)
      response = connection.getresponse()
      return response.status, json.loads(response.read()), response.getheader('Set-Cookie', '')
    finally:
      connection.close()

  def test_only_parked_and_never_through_the_gateway(self):
    """With a real login at the gateway: it can read, and changes nothing."""
    self.add(*tanks(3))
    pages, truck, off = self.pages(), {'gear': 'P'}, [True]
    self.log.permitted = lambda: off[0]
    access, pairing = GalaxyAccessOwner(self.folder / 'access'), RemotePairing(self.folder / 'pairing')
    local = make_server(port=0, owner=access, remote_pairing=pairing, trips=self.log, truck_pages=pages,
                        truck=types.SimpleNamespace(snapshot=lambda: {'state': 'current', 'values': dict(truck)}, close=lambda: None),
                        drive_stats=types.SimpleNamespace(close=lambda: None))
    remote = make_remote_server(local, port=0)
    for server in (local, remote):
      threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True).start()
      self.addCleanup(server.server_close)
      self.addCleanup(server.shutdown)
    self.assertTrue(access.configure('password123', lambda: True))
    slug = pairing.pair(hashlib.sha256(b'password123').hexdigest())
    login = base64.urlsafe_b64encode(json.dumps({slug: pairing.read()['session']}).encode()).decode().rstrip('=')
    cookie = self.ask(local.server_port, 'GET', '/api/auth/session', None, '')[2].split(';', 1)[0].removeprefix('galaxy_session=')
    path, file = '/api/truck/fuel/pump', self.folder / 'pump-gallons.jsonl'
    drive = self.fuel(pages)['tanks'][0]['drive']
    change = {'drive': drive, 'gallons': 15.0, 'before': None}
    here = lambda payload: self.ask(local.server_port, 'POST', path, payload, cookie)[:2]  # noqa: E731
    away = lambda method, where, payload=None: self.ask(remote.server_port, method, where, payload, login, f'{slug}.devices.local',  # noqa: E731
                                                        'https://galaxy.firestar.link')[:2]
    for gear, permitted in (('D', True), ('R', False), ('N', True), (None, False)):
      truck['gear'], off[0] = gear, permitted
      self.assertEqual(here(change), (409, {'error': "The pump's gallons can be changed while the truck is parked"}), (gear, permitted))
    self.assertFalse(file.exists())
    truck['gear'], off[0] = None, True  # the truck is off
    self.assertEqual(here(change), (200, {'saved': True}))
    truck['gear'] = 'P'
    kept = file.read_bytes()
    for prefix in ('', f'/{slug}'):
      status, body = away('GET', prefix + '/api/truck/fuel')
      self.assertEqual((status, body['fuel']['tanks'][0]['pump']), (200, 15.0))
      for payload in (change, change | {'gallons': 14.0, 'before': 15.0}, change | {'gallons': None, 'before': 15.0}, {}):
        self.assertEqual(away('POST', prefix + path, payload),
                         (403, {'error': "The pump's gallons can only be changed with a direct connection to the comma", 'code': 'local_only'}))
    self.assertEqual(self.ask(local.server_port, 'POST', path, change, 'nobody')[0], 401)
    self.assertEqual(here({**change, 'gallons': 246}), (400, {'error': 'Use 1 to 60 gallons'}))
    self.assertEqual(here({**change, 'gallons': 14.0}), (400, {'error': 'This has changed since you opened it'}))
    with mock.patch.object(pump_gallons.PumpStore, 'append', side_effect=OSError(28, 'No space left on device')):
      self.assertEqual(here({**change, 'gallons': 14.0, 'before': 15.0}), (503, {'error': 'It could not be saved'}))
    self.assertEqual(file.read_bytes(), kept)
    self.assertEqual(here({**change, 'gallons': None, 'before': 15.0}), (200, {'saved': True}))
    self.assertIsNone(self.fuel(pages)['tanks'][0]['pump'])


if __name__ == '__main__':
  unittest.main()
