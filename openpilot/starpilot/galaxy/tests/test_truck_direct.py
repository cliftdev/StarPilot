"""What the truck's pages can change, and from where: only over a direct connection. A real login through the gateway can look and changes nothing."""

import base64
from contextlib import contextmanager
import hashlib
import http.client
import json
from pathlib import Path
import re
import socket
import tempfile
import threading
import types
import unittest

from openpilot.common.basedir import BASEDIR
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.http_server import LOCAL_NETWORKS, ReverseProxy
from openpilot.starpilot.galaxy.remote import RemotePairing
from openpilot.starpilot.galaxy.server import make_remote_server, make_server
from openpilot.starpilot.galaxy.trip_log import TripLog
from openpilot.starpilot.galaxy.trip_marks import TripMarks
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT
from openpilot.starpilot.galaxy.truck_pages import TruckPages

TRAILERS, PRICE = '/api/truck/trailers', '/api/truck/fuel/price'
REFUSED = {TRAILERS: 'Trailers can only be changed with a direct connection to the comma',
           PRICE: 'The price can only be changed with a direct connection to the comma'}


# The address the comma has in its own Wi-Fi, as it is set there, and a phone that is in it.
OWN_WIFI = (lambda own: (own.rsplit('.', 1)[0] + '.77', own))(
  re.search(r'^TETHERING_IP_ADDRESS = "([\d.]+)"$', (Path(BASEDIR) / 'openpilot/system/ui/lib/wifi_manager.py').read_text(), re.MULTILINE)[1])


class Elsewhere(socket.socket):
  """The server's end of a connection, as if it had come in at another of its addresses."""
  address = None

  def getsockname(self):
    return self.address, super().getsockname()[1]


def comes_from(server, peer, destination):
  """From now on every connection looks like one from peer to destination."""
  def accept():
    connection, _ = server.socket.accept()
    moved = Elsewhere(fileno=connection.detach())
    moved.address = destination
    return moved, (peer, 50000)
  server.get_request = accept


@contextmanager
def comma(proxy=None, values=None, off=lambda: True):
  """Galaxy as it runs on the comma: one server for everybody near it, one for the gateway. values: what the truck says, in Park if nothing else is given."""
  values = {'gear': 'P', 'odometerMiles': 149338.4} if values is None else values
  with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    access, pairing = GalaxyAccessOwner(root / 'access'), RemotePairing(root / 'pairing')
    history = types.SimpleNamespace(root=root, snapshot=lambda: {'routes': []})
    pages = TruckPages(TripLog(lambda: FINGERPRINT, off, store=root / 'trip-log.jsonl', history=history,
                               marks=TripMarks(lambda: None, root, root / 'trip-marks.jsonl')), root / 'fuel-prices.jsonl')
    truck = types.SimpleNamespace(snapshot=lambda *_: {'state': 'current', 'values': values}, close=lambda: None)
    local = make_server(port=0, owner=access, remote_pairing=pairing, trips=pages.trips, truck_pages=pages, truck=truck, reverse_proxy=proxy,
                        drive_stats=types.SimpleNamespace(close=lambda: None))
    servers = [local, make_remote_server(local, port=0)]
    for server in servers:
      threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True).start()
    it = types.SimpleNamespace(root=root, pages=pages, local=local, remote=servers[1])

    def sign_in():
      """A real login at the gateway: its cookie, and what else a request from there needs."""
      assert access.configure('password123', lambda: True)
      slug = pairing.pair(hashlib.sha256(b'password123').hexdigest())
      it.prefixes = ('', f'/{slug}')
      return (base64.urlsafe_b64encode(json.dumps({slug: pairing.read()['session']}).encode()).decode().rstrip('='),
              {'host': f'{slug}.devices.local', 'origin': 'https://galaxy.firestar.link'})
    it.sign_in = sign_in
    try:
      yield it
    finally:
      for server in reversed(servers):
        server.shutdown()
        server.server_close()


def ask(server, path, payload=None, *, cookie='', host=None, origin=None, **headers):
  here = host or f'127.0.0.1:{server.server_port}'
  headers |= {'Host': here, 'Cookie': 'galaxy_session=' + cookie}
  if payload is not None:
    headers |= {'Content-Type': 'application/json', 'Origin': origin or f'http://{here}'}
  connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=8)
  try:
    connection.request('GET' if payload is None else 'POST', path, body=None if payload is None else json.dumps(payload), headers=headers)
    response = connection.getresponse()
    return response.status, json.loads(response.read()), response.getheader('Set-Cookie', '').split(';', 1)[0].removeprefix('galaxy_session=')
  finally:
    connection.close()


class DirectTest(unittest.TestCase):
  def saved(self, it):
    return {file.name: file.read_bytes() for file in it.root.glob('*.jsonl')}

  def test_signed_in_through_the_gateway(self):
    with comma() as it:
      cookie = ask(it.local, '/api/auth/session')[2]
      self.assertEqual(ask(it.local, TRAILERS, {'action': 'add', 'name': 'Boat'}, cookie=cookie)[:2], (200, {'saved': True, 'trailer': 1}))
      self.assertEqual(ask(it.local, PRICE, {'price': 3.5, 'timezone': 'UTC'}, cookie=cookie)[0], 200)
      login, gateway = it.sign_in()
      kept = self.saved(it)
      self.assertEqual(set(kept), {'trailers.jsonl', 'fuel-prices.jsonl'})
      for prefix in it.prefixes:
        def away(path, payload=None, cookie=login, prefix=prefix):
          return ask(it.remote, prefix + path, payload, cookie=cookie, **gateway)[:2]
        # The login is real: it reads every page but the one that stays on the comma, see test_usual_routes.
        for page in TruckPages.NAMES:
          self.assertEqual((page, away(f'/api/truck/{page}')[0]), (page, 403 if page == 'routes' else 200))
        self.assertEqual(away(TRAILERS, cookie='nobody')[0], 401)
        for change in ({'action': 'add', 'name': 'Camper'}, {'action': 'rename', 'trailer': 1, 'name': 'Ski boat'}, {'action': 'remove', 'trailer': 1},
                       {'action': 'restore', 'trailer': 1}, {'action': 'now', 'trailer': 1}, {'action': 'now', 'trailer': None},
                       {'action': 'drives', 'trailer': 1, 'drives': ['a']}, {}):
          self.assertEqual(away(TRAILERS, change), (403, {'error': REFUSED[TRAILERS], 'code': 'local_only'}), change)
        for change in ({'price': 9.99, 'timezone': 'UTC'}, {}):
          self.assertEqual(away(PRICE, change), (403, {'error': REFUSED[PRICE], 'code': 'local_only'}), change)
      self.assertEqual(self.saved(it), kept)
      # Marks are set while driving, so they keep to the login alone: nothing is being recorded here, and that is what it says.
      self.assertEqual(away('/api/truck/marks', {'press': 'a' * 16, 'agoMs': 0}), (409, {'error': 'No drive is being recorded'}))
      # And here it still works.
      self.assertEqual(ask(it.local, TRAILERS, {'action': 'now', 'trailer': 1}, cookie=cookie)[0], 200)

  def test_which_connections_are_direct(self):
    """The comma's own Wi-Fi, the network at home, a VPN into it, and the phone's Bluetooth. Whoever gets in here without a password can change something."""
    with comma() as it:
      price = 2.0
      home, vpn = '10.20.0.46', '10.99.0.20'
      for what, peer, destination in (("the comma's own Wi-Fi", *OWN_WIFI), ("the phone's own hotspot", '172.20.10.1', '172.20.10.4'),
                                      ('at home', '10.20.0.23', home), ('at home, from another network there', '172.16.7.23', home),
                                      ('a VPN with addresses of its own', '10.99.0.3', vpn), ('a VPN into the network at home', '10.99.0.3', home),
                                      ('Bluetooth, or on the comma', '127.0.0.1', '127.0.0.1'),
                                      *((f'one of {network}', str(network[77]), str(network[-2])) for network in LOCAL_NETWORKS)):
        comes_from(it.local, peer, destination)
        host = f'{destination}:{it.local.server_port}'
        status, body, cookie = ask(it.local, '/api/auth/session', host=host)
        self.assertEqual((status, body.get('localAccess')), (200, True), what)
        price += .5
        self.assertEqual(ask(it.local, PRICE, {'price': price, 'timezone': 'UTC'}, cookie=cookie, host=host)[0], 200, what)
        self.assertEqual(ask(it.local, TRAILERS, {'action': 'add', 'name': what[:24]}, cookie=cookie, host=host)[0], 200, what)
        kept = self.saved(it)
        for header in ('Forwarded', 'X-Forwarded-For', 'Via'):  # somebody passed it on
          for path, change in ((PRICE, {'price': 9.0, 'timezone': 'UTC'}), (TRAILERS, {'action': 'add', 'name': 'Zebra'})):
            self.assertEqual(ask(it.local, path, change, cookie=cookie, host=host, **{header: ''})[:2],
                             (403, {'error': REFUSED[path], 'code': 'local_only'}), what)
        self.assertEqual(self.saved(it), kept)
      for what, peer, destination in (('the internet', '203.0.113.8', home), ('a public address', '10.20.0.23', '203.0.113.9'),
                                      ("a provider's shared addresses", '100.64.0.3', '100.64.0.20')):
        comes_from(it.local, peer, destination)
        host = f'{destination}:{it.local.server_port}'
        self.assertFalse(ask(it.local, '/api/auth/session', host=host)[1].get('localAccess'), what)
        for path in (PRICE, TRAILERS):
          self.assertEqual(ask(it.local, path, {}, cookie=cookie, host=host)[:2], (403, {'error': REFUSED[path], 'code': 'local_only'}), what)
      self.assertEqual(self.saved(it), kept)

  def test_a_proxy_somebody_set_up(self):
    """Its address is one of the home network. It still only passes on what comes from somewhere else."""
    with comma(ReverseProxy('10.20.0.2', 'https://galaxy.example')) as it:
      comes_from(it.local, '10.20.0.2', '10.20.0.46')
      for path in (PRICE, TRAILERS):
        self.assertEqual(ask(it.local, path, {}, host='galaxy.example', origin='https://galaxy.example')[:2],
                         (403, {'error': REFUSED[path], 'code': 'local_only'}))
      self.assertEqual(self.saved(it), {})


if __name__ == '__main__':
  unittest.main()
