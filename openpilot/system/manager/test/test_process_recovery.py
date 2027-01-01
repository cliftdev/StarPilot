import unittest
from unittest.mock import patch

from opendbc.car.structs import car
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.system.manager import process


class Child:
  def __init__(self, **kwargs):
    self.exitcode: int | None = None
    self.pid = 123
    self.joined = False

  def start(self):
    pass

  def join(self):
    self.joined = True

  def is_alive(self):
    return self.exitcode is None


class TestProcessRecovery(unittest.TestCase):
  def setUp(self):
    self.enterContext(OpenpilotPrefix())
    self.params = Params()
    self.cp = car.CarParams.new_message(brand="hyundai", carFingerprint="HYUNDAI_IONIQ_6")
    self.now = 100.0
    self.enterContext(patch.object(process, "Process", Child))
    self.enterContext(patch.object(process.time, "monotonic", lambda: self.now))
    self.enterContext(patch.object(process, "cloudlog"))
    self.enterContext(patch.object(process.os, "kill"))
    self.enterContext(patch.object(process, "join_process", lambda p, timeout: setattr(p, "exitcode", 0)))

  def make_process(self, restart=True):
    return process.PythonProcess("ui", "ui", lambda started, params, cp: started, restart_on_exit=restart)

  def step(self, p, started=True, ignored=None):
    process.ensure_running({p.name: p}.values(), started, self.params, self.cp, not_run=ignored)

  def test_crash_restarts_after_delay_and_reaps_child(self):
    p = self.make_process()
    self.step(p)
    old = p.proc
    old.exitcode = 1
    self.step(p)
    self.assertIs(p.proc, old)
    self.now += 0.99
    self.step(p)
    self.assertIs(p.proc, old)
    self.now += 0.02
    self.step(p)
    self.assertIsNot(p.proc, old)
    self.assertTrue(old.joined)

  def test_backoff_caps_and_stable_run_resets(self):
    p = self.make_process()
    self.step(p)
    for delay in (1, 2, 4, 8, 16, 30, 30):
      p.proc.exitcode = 1
      self.step(p)
      self.assertEqual(p.restart_at - self.now, delay)
      self.now += delay
      self.step(p)
    self.now += 60
    self.step(p)
    self.assertEqual(p.restart_failures, 0)
    p.proc.exitcode = 0
    self.step(p)
    self.assertEqual(p.restart_at - self.now, 1)

  def test_gates_cancel_pending_restart(self):
    for reason in ("predicate", "disabled", "ignored"):
      with self.subTest(reason=reason):
        p = self.make_process()
        self.step(p)
        p.proc.exitcode = 1
        self.step(p)
        p.enabled = reason != "disabled"
        started = reason != "predicate"
        ignored = ["ui"] if reason == "ignored" else None
        self.step(p, started, ignored)
        self.assertIsNone(p.proc)
        self.assertEqual(p.restart_at, 0)
        self.now += 40
        self.step(p, started, ignored)
        self.assertIsNone(p.proc)

  def test_other_processes_do_not_restart(self):
    p = self.make_process(restart=False)
    self.step(p)
    old = p.proc
    old.exitcode = 1
    self.now += 100
    self.step(p)
    self.assertIs(p.proc, old)

  def test_intentional_stop_is_not_crash(self):
    p = self.make_process()
    self.step(p)
    p.stop(block=False)
    self.assertTrue(p.shutting_down)
    p.proc.exitcode = 0
    self.step(p)
    self.assertEqual(p.restart_failures, 0)
    self.assertEqual(p.restart_at, 0)

  def test_a_crashed_jetlink_owner_restarts(self):
    from openpilot.system.manager.process_config import managed_processes
    configured = managed_processes["jetlinkd"]
    self.assertTrue(configured.restart_on_exit)
    assert isinstance(configured, process.PythonProcess)
    p = process.PythonProcess("jetlinkd", "unused", lambda started, params, cp: True, restart_on_exit=configured.restart_on_exit)
    self.step(p)
    old = p.proc
    assert isinstance(old, Child)
    old.exitcode = 1
    self.step(p)
    self.assertIs(p.proc, old)
    self.now += 1.01
    self.step(p)
    self.assertIsNot(p.proc, old)
    self.assertTrue(old.joined)

  def galaxy(self):
    from openpilot.system.manager.process_config import managed_processes
    configured = managed_processes["galaxy"]
    assert isinstance(configured, process.PythonProcess)
    return process.PythonProcess(configured.name, configured.module, configured.should_run, restart_on_exit=configured.restart_on_exit,
                                 max_restart_wait=configured.max_restart_wait, max_drive_restarts=configured.max_drive_restarts)

  def run_for(self, p, seconds, lives, started=True, exitcode=1):
    """The manager looks twice a second; each start of p lives that long, then ends. Returns the times of the starts."""
    starts, begin, born = [], self.now, self.now
    seen = p.proc
    while self.now < begin + seconds:
      self.step(p, started)
      if p.proc is not None and p.proc is not seen:
        seen, born = p.proc, self.now
        starts.append(self.now - begin)
      if p.proc is not None and self.now - born >= lives:
        p.proc.exitcode = exitcode
      self.now += 0.5
    return starts

  def test_dead_galaxy_page_comes_back_while_driving(self):
    for exitcode in (1, 0, -9):  # crash, quiet end, killed for memory
      starts = self.run_for(self.galaxy(), 300, lives=100, exitcode=exitcode)
      self.assertEqual(len(starts), 3)
      self.assertLessEqual(starts[1] - 100, 2)

  def test_galaxy_page_that_keeps_crashing_is_started_less_and_less(self):
    starts = self.run_for(self.galaxy(), 7200, lives=0)
    waits = [later - earlier for earlier, later in zip(starts, starts[1:], strict=False)]
    self.assertGreaterEqual(waits[0], 1)
    self.assertEqual(waits, sorted(waits))
    self.assertLessEqual(len([t for t in starts if t < 60]), 6)
    self.assertLessEqual(waits[-1], 302)
    self.assertGreater(starts[-1], 20 * 60)  # keeps trying for a good while

  def test_galaxy_page_has_a_fixed_number_of_starts_in_one_drive(self):
    # Every start keeps a reader's place in the message queues, also one that ran for more than the minute that resets the waits.
    for lives in (0, 5, 59, 61, 600):
      with self.subTest(lives=lives):
        p = self.galaxy()
        self.assertEqual(len(self.run_for(p, 12 * 3600, lives)), 1 + 12)
        self.assertFalse(p.proc.is_alive())  # stays off, and the manager still reports it

  def test_parked_galaxy_page_starts_afresh(self):
    p = self.galaxy()
    self.run_for(p, 3 * 3600, lives=0)
    parked = self.run_for(p, 3600, lives=0, started=False)
    self.assertLessEqual(parked[0], 2)
    self.assertLessEqual(parked[1] - parked[0], 4)  # and the waits begin small again
    self.assertGreater(len(self.run_for(p, 6 * 3600, lives=0, started=False)), 12)  # no limit while parked
    self.assertEqual(len(self.run_for(p, 12 * 3600, lives=61)), 12)  # the next drive has its own count

  def test_only_galaxy_has_a_limit(self):
    from openpilot.system.manager.process_config import procs
    self.assertEqual([p.name for p in procs if getattr(p, "max_drive_restarts", None) is not None], ["galaxy"])
    p = self.make_process()
    self.assertGreater(len(self.run_for(p, 3600, lives=0)), 100)
    self.step(p)
    waiting = p.restart_at
    p.should_run = lambda *_: True
    self.step(p, started=False)
    self.assertEqual((p.restart_at, p.restart_failures > 5), (waiting, True))  # parking changes nothing for the others

  def test_learner_recovers_with_backoff_onroad_and_never_runs_parked(self):
    from openpilot.system.manager.process_config import managed_processes
    configured = managed_processes["steerlearnerd"]
    self.assertTrue(configured.restart_on_exit)
    p = process.PythonProcess(configured.name, configured.module, configured.should_run,
                              restart_on_exit=configured.restart_on_exit)
    self.step(p)
    old = p.proc
    self.assertIsNotNone(old)
    assert isinstance(old, Child)
    old.exitcode = 1
    self.step(p)
    self.assertIs(p.proc, old)
    self.now += 1.01
    self.step(p)
    self.assertIsNot(p.proc, old)
    self.assertTrue(old.joined)
    assert isinstance(p.proc, Child)
    p.proc.exitcode = 1
    self.step(p)
    self.step(p, started=False)
    self.now += 60
    self.step(p, started=False)
    self.assertIsNone(p.proc)  # it would analyze the last drives and may save a steering change
    self.assertEqual(p.restart_at, 0)
    self.step(p)  # the next drive
    assert isinstance(p.proc, Child)
    self.step(p, ignored=[configured.name])
    self.assertTrue(p.shutting_down)
    p.proc.exitcode = 0
    self.step(p, ignored=[configured.name])
    self.assertIsNone(p.proc)
    self.assertEqual(p.restart_at, 0)

  def test_boot_racing_processes_restart(self):
    from openpilot.system.manager.process_config import procs
    restarting = {p.name for p in procs if getattr(p, "restart_on_exit", False)}
    self.assertLessEqual({"ui", "soundd", "starportd"}, restarting)


  def test_sensor_three_recovery_cycles_obey_backoff_and_stop_eligibility(self):
    from openpilot.system.manager import process_config
    configured = process_config.managed_processes['sensord']
    p = process.PythonProcess('sensord', configured.module, configured.should_run,
                             restart_on_exit=configured.restart_on_exit)
    with patch.object(process_config, 'sentry_enabled', return_value=False):
      self.step(p)
      for delay in (1, 2, 4):
        old = p.proc
        assert isinstance(old, Child)
        old.exitcode = 1
        self.step(p)
        self.assertEqual(p.restart_at - self.now, delay)
        self.now += delay - .01
        self.step(p)
        self.assertIs(p.proc, old)
        self.now += .02
        self.step(p)
        self.assertIsNot(p.proc, old)
        self.assertTrue(old.joined)
      self.step(p, started=False)
      self.assertTrue(p.shutting_down)
      stopping = p.proc
      self.step(p, started=False)
      self.assertIs(p.proc, stopping)
      assert isinstance(stopping, Child)
      stopping.exitcode = 0
      self.step(p, started=False)
      self.assertIsNone(p.proc)
      self.now += 60
      self.step(p, started=False)
      self.assertIsNone(p.proc)
      p.enabled = False
      self.step(p, started=True)
      self.assertIsNone(p.proc)
