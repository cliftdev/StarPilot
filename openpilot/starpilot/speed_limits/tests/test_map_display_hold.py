from openpilot.starpilot.speed_limits import acceptance as acc
from openpilot.starpilot.speed_limits.map_display_hold import HOLD_NS, MapDisplayHold

S = 1_000_000_000
UNKNOWN = acc.Observation(acc.ObservationKind.UNKNOWN)
STALE = acc.Observation(acc.ObservationKind.STALE)
ABSENT = acc.Observation(acc.ObservationKind.ABSENT)


def valid(mps, ident="a"):
  return acc.Observation(acc.ObservationKind.VALID,
                         acc.Candidate('map', acc.ObservationIdentity(acc.IdentityKind.GEOGRAPHIC, value=ident * 64), mps))


def test_holds_through_short_unknown_gaps():
  h, v70 = MapDisplayHold(), valid(31.29)
  assert h.step(v70, now_boot_ns=100 * S, display_only=True) == v70
  assert h.step(UNKNOWN, now_boot_ns=105 * S, display_only=True) == v70
  assert h.step(UNKNOWN, now_boot_ns=100 * S + HOLD_NS, display_only=True) == v70
  assert h.step(UNKNOWN, now_boot_ns=100 * S + HOLD_NS + 1, display_only=True) == UNKNOWN
  # expired: a later UNKNOWN does not bring the old limit back
  assert h.step(UNKNOWN, now_boot_ns=101 * S + HOLD_NS, display_only=True) == UNKNOWN


def test_new_valid_replaces_and_restarts_the_hold():
  h, v70, v65 = MapDisplayHold(), valid(31.29), valid(29.06, "b")
  h.step(v70, now_boot_ns=0, display_only=True)
  assert h.step(v65, now_boot_ns=8 * S, display_only=True) == v65
  assert h.step(UNKNOWN, now_boot_ns=17 * S, display_only=True) == v65


def test_absent_clears_at_once():
  h, v70 = MapDisplayHold(), valid(31.29)
  h.step(v70, now_boot_ns=0, display_only=True)
  assert h.step(ABSENT, now_boot_ns=1 * S, display_only=True) == ABSENT
  assert h.step(UNKNOWN, now_boot_ns=2 * S, display_only=True) == UNKNOWN


def test_holds_through_short_stale_gaps():
  # mapd late by > 250 ms for a frame or two, mixed with ambiguous-way UNKNOWNs (truck drives 12-11)
  h, v70 = MapDisplayHold(), valid(31.29)
  h.step(v70, now_boot_ns=0, display_only=True)
  assert h.step(STALE, now_boot_ns=1 * S, display_only=True) == v70
  assert h.step(UNKNOWN, now_boot_ns=2 * S, display_only=True) == v70
  assert h.step(STALE, now_boot_ns=HOLD_NS, display_only=True) == v70
  # a provider that stays gone clears after the hold
  assert h.step(STALE, now_boot_ns=HOLD_NS + 1, display_only=True) == STALE
  assert h.step(UNKNOWN, now_boot_ns=HOLD_NS + 2, display_only=True) == UNKNOWN


def test_never_holds_in_control_mode():
  h, v70 = MapDisplayHold(), valid(31.29)
  h.step(v70, now_boot_ns=0, display_only=False)
  assert h.step(UNKNOWN, now_boot_ns=1 * S, display_only=False) == UNKNOWN
  # a hold from display mode does not leak into control mode
  h.step(v70, now_boot_ns=2 * S, display_only=True)
  assert h.step(UNKNOWN, now_boot_ns=3 * S, display_only=False) == UNKNOWN


def test_clock_going_backwards_does_not_hold():
  h, v70 = MapDisplayHold(), valid(31.29)
  h.step(v70, now_boot_ns=10 * S, display_only=True)
  assert h.step(UNKNOWN, now_boot_ns=9 * S, display_only=True) == UNKNOWN


def test_runtime_wires_the_hold():
  import os
  src = open(os.path.join(os.path.dirname(__file__), "..", "runtime.py")).read()
  assert "self.map_hold = MapDisplayHold()" in src
  assert "display_only=not self.settings.enabled" in src
  assert src.count("self.map_hold.reset()") == 3  # source off, maps not selected, and on the Ram HD a road without a limit
