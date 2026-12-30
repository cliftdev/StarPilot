"""Nothing goes to StarPilot's makers by itself, and what stays on the comma still does."""
import json
import re
import runpy
import socket
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

from openpilot.common import hardware
from openpilot.common.basedir import BASEDIR
from openpilot.starpilot import reports
from openpilot.starpilot.soloist import bugsink_report as soloist_report
from openpilot.starpilot.system.starport import bugsink_report as starport_report
from openpilot.starpilot.system.starport import bugsink_transport
from openpilot.system import sentry
from openpilot.system.manager import process_config


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
  def deny(*args, **kwargs):
    raise AssertionError("nothing may be sent")
  monkeypatch.setattr(socket.socket, 'connect', deny)
  monkeypatch.setattr(socket.socket, 'connect_ex', deny)


def test_off_in_this_version():
  assert reports.SENT_BY_ITSELF is False


def test_a_crash_is_written_here_and_goes_nowhere(monkeypatch, tmp_path):
  loader = Mock()
  monkeypatch.setattr(sentry, 'PC', False)
  monkeypatch.setattr(sentry, 'sdk', None)
  monkeypatch.setattr(sentry, '_initialized_pid', None)
  monkeypatch.setattr(sentry, '_load_sdk', loader)
  monkeypatch.setattr(sentry.Paths, 'log_root', lambda: str(tmp_path))
  assert sentry.init() is False and sentry.init(sentry.SentryProject.SELFDRIVE_NATIVE) is False
  sentry.set_tag('daemon', 'card')
  try:
    raise RuntimeError('a crash')
  except RuntimeError:
    sentry.capture_exception()
  sentry.report_tombstone('file', 'message', 'contents')
  sentry.flush()
  loader.assert_not_called()
  assert sentry.sdk is None
  assert 'a crash' in (tmp_path / 'crash' / 'error.txt').read_text()
  assert len(list((tmp_path / 'crash').glob('*.log'))) == 1


@pytest.mark.parametrize('sent', [False, True])
def test_usage_statistics_never_start_on_the_comma(monkeypatch, sent):
  monkeypatch.setattr(hardware, 'COMMA_HARDWARE', True)
  monkeypatch.setattr(reports, 'SENT_BY_ITSELF', sent)
  procs = {p.name: p for p in runpy.run_path(process_config.__file__)['procs']}
  assert procs['usage_stats'].enabled is sent
  assert procs['tombstoned'].enabled is process_config.managed_processes['tombstoned'].enabled


@pytest.mark.parametrize('config', [None, {}, {'enabled': True}, {'dsn': 'https://key@example.com/7'}])
def test_no_sender_whatever_the_file_says(tmp_path, config):
  path = tmp_path / 'bugsink.json'
  if config is not None:
    path.write_text(json.dumps(config))
  assert bugsink_transport.configured_sender(path) is None


@pytest.mark.parametrize('module', [starport_report, soloist_report])
def test_the_two_reporters_run_and_send_nothing(monkeypatch, module):
  sent, asked = Mock(), []
  monkeypatch.setattr(module, 'send_reports', sent)

  def parked():
    asked.append(True)
    return True
  reporter = module.Reporter(parked=parked, interval=0.01) if module is starport_report else module.Reporter(parked=parked, output=lambda: None, interval=0.01)
  reporter.start()
  end = time.monotonic() + 5
  while len(asked) < 3 and time.monotonic() < end:
    time.sleep(0.01)
  reporter.close()
  assert len(asked) >= 3
  sent.assert_not_called()


def test_no_new_sender_came_with_an_update():
  """Addresses that code sends reports to. A new file here has to be looked at: does it send by itself? Then it belongs to SENT_BY_ITSELF."""
  known = {'openpilot/system/sentry.py',  # off above
           'openpilot/starpilot/analytics/report.py',  # off above
           'openpilot/starpilot/system/starport/bugsink_transport.py',  # off above
           'openpilot/starpilot/galaxy/log_relay_stage.py',  # only when somebody sends logs from the phone page
           'openpilot/starpilot/galaxy/starport_send.py',  # the same
           'openpilot/tools/starport/cars_md.py'}  # a tool for the makers, never runs on the comma
  address = re.compile(r'bugsink\.firestar\.link|workers\.dev/report|WRITE_URL\s*=|_WEBHOOK_DATA\s*=')
  root = Path(BASEDIR)
  found = {str(p.relative_to(root)) for p in (root / 'openpilot').rglob('*.py')
           if 'tests' not in p.parts and not p.name.startswith('test_') and address.search(p.read_text(errors='ignore'))}
  assert found == known
