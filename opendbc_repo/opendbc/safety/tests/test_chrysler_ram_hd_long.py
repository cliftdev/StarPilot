"""RamPilot gas/brake for the Ram HD (safety param RAM_HD | RAM_HD_LONG): the panda writes the host's staged
engine-torque or brake request into the camera's DAS_3 as it forwards it, and nothing else."""
import unittest

from opendbc.car import structs
from opendbc.car.chrysler.values import ChryslerSafetyFlags
from opendbc.safety.tests.libsafety import libsafety_py
from opendbc.safety.tests.common import CANPackerSafety

DAS_3 = 0x1F4
HD = ChryslerSafetyFlags.RAM_HD.value
HD_LONG = (ChryslerSafetyFlags.RAM_HD | ChryslerSafetyFlags.RAM_HD_LONG).value

CAMERA = dict(ACC_AVAILABLE=1, ACC_ACTIVE=1, ENGINE_TORQUE_REQUEST_MAX=1, ENGINE_TORQUE_REQUEST=300.0, ACC_DECEL_REQ=0,
              ACC_DECEL=3.994, DISABLE_FUEL_SHUTOFF=1, GR_MAX_REQ=0, COUNTER=7)
TORQUE = dict(CAMERA, ENGINE_TORQUE_REQUEST=520.0, COUNTER=3)
BRAKE = dict(CAMERA, ENGINE_TORQUE_REQUEST_MAX=0, ENGINE_TORQUE_REQUEST=-90.0, ACC_DECEL_REQ=1, ACC_DECEL=-1.2,
             DISABLE_FUEL_SHUTOFF=0, COUNTER=3)
COAST = dict(CAMERA, ENGINE_TORQUE_REQUEST_MAX=0, ENGINE_TORQUE_REQUEST=-90.0, DISABLE_FUEL_SHUTOFF=0, COUNTER=3)


def debug_library(safety) -> bool:
  return safety.set_safety_hooks(structs.CarParams.SafetyModel.allOutput, 0) == 0


class TestChryslerRamHdLong(unittest.TestCase):
  def setUp(self):
    self.safety = libsafety_py.libsafety
    self.packer = CANPackerSafety("chrysler_ram_hd_generated")
    if not debug_library(self.safety):
      self.skipTest("RamPilot gas/brake is DEBUG firmware only")
    self.mode(HD_LONG)

  def mode(self, param):
    self.safety.init_tests()
    self.assertEqual(self.safety.set_safety_hooks(structs.CarParams.SafetyModel.chrysler, param), 0)
    self.safety.set_timer(1_000_000)

  def das_3(self, bus, values):
    return self.packer.make_can_msg_safety("DAS_3", bus, values)

  def forward(self, packet):
    output = libsafety_py.new_CANPacket()
    replaced = libsafety_py.ffi.new('bool *')
    bus = self.safety.safety_fwd_output_hook(packet, output, replaced)
    return bus, bool(replaced[0]), bytes(output[0].data[0:8])

  def fields(self, data: bytes):
    return dict(torque_flag=data[0] >> 7, torque=((data[0] & 0x1F) << 8 | data[1]) * 0.25 - 500,
                decel=((data[2] & 0xF) << 8 | data[3]) * 0.004885 - 16, decel_req=(data[4] >> 4) & 7,
                fuel=data[2] >> 7, available=(data[2] >> 4) & 1, active=(data[2] >> 5) & 1, gr_max=data[4] & 0xF,
                counter=data[6] >> 4, low6=data[6] & 0xF, byte5=data[5])

  def checksum_ok(self, data: bytes) -> bool:
    crc = 0xFF
    for b in data[:7]:
      crc ^= b
      for _ in range(8):
        crc = ((crc << 1) ^ 0x1D) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return (~crc & 0xFF) == data[7]

  def allow(self):
    self.safety.set_controls_allowed(True)
    self.safety.set_aol_test_heartbeat(True)
    self.safety.set_gas_pressed_prev(False)

  def stage(self, values):
    return self.safety.safety_stage_tx_hook(self.das_3(0, values))

  # --- configuration

  def test_only_the_long_param_uses_the_camera_slot(self):
    camera = self.das_3(2, CAMERA)
    self.mode(HD)
    self.assertFalse(self.safety.safety_uses_camera_slot(camera))
    self.mode(HD_LONG)
    self.assertTrue(self.safety.safety_uses_camera_slot(camera))
    self.assertFalse(self.safety.safety_uses_camera_slot(self.packer.make_can_msg_safety("LKAS_COMMAND", 0, {})))
    # the long bit means nothing without the HD platform
    self.mode(ChryslerSafetyFlags.RAM_HD_LONG.value)
    self.assertFalse(self.safety.safety_uses_camera_slot(camera))

  def test_release_library_has_no_camera_slot(self):
    release = libsafety_py.ffi.dlopen(libsafety_py._build_libsafety(release=True))
    release.set_safety_hooks(structs.CarParams.SafetyModel.chrysler, HD_LONG)
    self.assertFalse(release.safety_uses_camera_slot(self.das_3(2, CAMERA)))

  def test_host_can_never_send_das_3_directly(self):
    self.allow()
    for values in (TORQUE, BRAKE, COAST, CAMERA):
      self.assertFalse(self.safety.safety_tx_hook(self.das_3(0, values)))
      self.assertFalse(self.safety.safety_tx_hook(self.das_3(2, values)))

  # --- replacement

  def test_camera_passes_unchanged_without_a_request(self):
    self.allow()
    camera = self.das_3(2, CAMERA)
    self.assertEqual(self.forward(camera)[:2], (0, False))

  def test_torque_request_written_into_camera_frame(self):
    self.allow()
    self.assertTrue(self.stage(TORQUE))
    bus, replaced, data = self.forward(self.das_3(2, dict(CAMERA, GR_MAX_REQ=5)))
    self.assertEqual((bus, replaced), (0, True))
    f = self.fields(data)
    self.assertEqual((f["torque_flag"], f["torque"], f["decel_req"], f["fuel"]), (1, 520.0, 0, 1))
    self.assertEqual((f["counter"], f["available"], f["active"], f["gr_max"]), (7, 1, 1, 5))  # camera's
    self.assertTrue(self.checksum_ok(data))

  def test_brake_and_coast_requests(self):
    self.allow()
    self.assertTrue(self.stage(BRAKE))
    _, replaced, data = self.forward(self.das_3(2, CAMERA))
    f = self.fields(data)
    self.assertTrue(replaced)
    self.assertEqual((f["torque_flag"], f["decel_req"], f["fuel"]), (0, 1, 0))
    self.assertAlmostEqual(f["decel"], -1.2, places=2)
    self.assertTrue(self.checksum_ok(data))
    self.assertTrue(self.stage(COAST))
    _, replaced, data = self.forward(self.das_3(2, CAMERA))
    f = self.fields(data)
    self.assertTrue(replaced)
    self.assertEqual((f["torque_flag"], f["decel_req"]), (0, 0))
    self.assertAlmostEqual(f["decel"], 3.994, places=2)

  def test_request_goes_stale(self):
    self.allow()
    self.assertTrue(self.stage(TORQUE))
    self.safety.set_timer(1_050_000)
    self.assertTrue(self.forward(self.das_3(2, CAMERA))[1])
    self.safety.set_timer(1_050_001)
    self.assertFalse(self.forward(self.das_3(2, CAMERA))[1])
    # and stays stale until the host stages again
    self.safety.set_timer(1_050_002)
    self.assertFalse(self.forward(self.das_3(2, CAMERA))[1])

  def test_invalid_stage_clears_the_request(self):
    self.allow()
    self.assertTrue(self.stage(TORQUE))
    self.assertFalse(self.stage(dict(TORQUE, ENGINE_TORQUE_REQUEST=900.0)))
    self.assertFalse(self.forward(self.das_3(2, CAMERA))[1])

  def test_not_allowed(self):
    camera = self.das_3(2, CAMERA)
    # not engaged
    self.safety.set_controls_allowed(False)
    self.assertFalse(self.stage(TORQUE))
    self.assertFalse(self.forward(camera)[1])
    # engaged, but staged before the driver pressed the gas
    self.allow()
    self.assertTrue(self.stage(TORQUE))
    self.safety.set_gas_pressed_prev(True)
    self.assertFalse(self.forward(camera)[1])
    self.assertFalse(self.stage(TORQUE))
    # disengaged after staging
    self.allow()
    self.assertTrue(self.stage(TORQUE))
    self.safety.set_controls_allowed(False)
    self.assertFalse(self.forward(camera)[1])
    # relay malfunction
    self.allow()
    self.assertTrue(self.stage(TORQUE))
    self.safety.set_relay_malfunction(True)
    self.assertFalse(self.forward(camera)[1])
    self.safety.set_relay_malfunction(False)
    # openpilot not engaged (heartbeat), even with the stock cruise engaged
    self.allow()
    self.assertTrue(self.stage(TORQUE))
    self.safety.set_aol_test_heartbeat(False)
    self.assertFalse(self.forward(camera)[1])
    self.assertFalse(self.stage(TORQUE))

  def test_works_with_aol_lateral_only_permission(self):
    # AOL on the HD grants the host only the lateral axis; the stock cruise stays the longitudinal owner
    self.safety.init_tests()
    self.safety.set_alternative_experience(32)
    self.assertEqual(self.safety.set_safety_hooks(structs.CarParams.SafetyModel.chrysler, HD_LONG), 0)
    self.safety.set_timer(1_000_000)
    self.allow()
    self.safety.aol_set_host_request(1)
    self.assertTrue(self.stage(TORQUE))
    self.assertTrue(self.forward(self.das_3(2, CAMERA))[1])
    self.safety.set_alternative_experience(0)

  def test_camera_states_never_replaced(self):
    self.allow()
    for name, values in (("ACC off", dict(CAMERA, ACC_ACTIVE=0)), ("ACC unavailable", dict(CAMERA, ACC_AVAILABLE=0)),
                         ("ACC faulted", dict(CAMERA, ACC_FAULTED=1)), ("standstill", dict(CAMERA, ACC_STANDSTILL=1)),
                         ("go", dict(CAMERA, ACC_GO=1)), ("collision prep", dict(CAMERA, COLLISION_BRK_PREP=1)),
                         ("emergency brake", dict(BRAKE, ACC_DECEL=-3.6)), ("unknown decel req", dict(BRAKE, ACC_DECEL_REQ=2))):
      with self.subTest(name):
        self.assertTrue(self.stage(TORQUE))
        self.assertFalse(self.forward(self.das_3(2, values))[1])
    # a camera brake at exactly the limit is still ours to replace
    self.assertTrue(self.stage(TORQUE))
    self.assertTrue(self.forward(self.das_3(2, dict(BRAKE, ACC_DECEL=-3.49)))[1])

  def test_camera_unknown_bits_and_bad_checksum_never_replaced(self):
    self.allow()
    camera = self.das_3(2, CAMERA)
    for byte, bit in ((2, 6), (4, 7), (5, 0), (5, 5), (6, 2), (6, 3)):
      with self.subTest(byte=byte, bit=bit):
        self.assertTrue(self.stage(TORQUE))
        odd = libsafety_py.make_CANPacket(DAS_3, 2, bytes(camera[0].data[0:8]))
        odd[0].data[byte] |= 1 << bit
        odd[0].data[7] = 0
        crc = 0xFF
        for b in bytes(odd[0].data[0:7]):
          crc ^= b
          for _ in range(8):
            crc = ((crc << 1) ^ 0x1D) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
        odd[0].data[7] = ~crc & 0xFF
        self.assertFalse(self.forward(odd)[1])
    self.assertTrue(self.stage(TORQUE))
    bad = libsafety_py.make_CANPacket(DAS_3, 2, bytes(camera[0].data[0:8]))
    bad[0].data[7] ^= 0xFF
    self.assertFalse(self.forward(bad)[1])

  def test_request_limits(self):
    self.allow()
    for name, values, ok in (
      ("torque 850", dict(TORQUE, ENGINE_TORQUE_REQUEST=850.0), True),
      ("torque 850.25", dict(TORQUE, ENGINE_TORQUE_REQUEST=850.25), False),
      ("torque -150", dict(TORQUE, ENGINE_TORQUE_REQUEST=-150.0), True),
      ("torque -150.25", dict(TORQUE, ENGINE_TORQUE_REQUEST=-150.25), False),
      ("brake -3.49", dict(BRAKE, ACC_DECEL=-3.49), True),
      ("brake -3.51", dict(BRAKE, ACC_DECEL=-3.51), False),
      ("brake positive", dict(BRAKE, ACC_DECEL=0.2), False),
      ("brake with torque flag", dict(BRAKE, ENGINE_TORQUE_REQUEST_MAX=1), False),
      ("torque with decel value", dict(TORQUE, ACC_DECEL=-1.0), False),
      ("decel req 2", dict(BRAKE, ACC_DECEL_REQ=2), False),
      ("coast with decel value", dict(COAST, ACC_DECEL=0.0), False),
    ):
      with self.subTest(name):
        self.assertEqual(self.stage(values), ok)
        self.assertEqual(self.forward(self.das_3(2, CAMERA))[1], ok)

  def test_only_request_fields_change(self):
    self.allow()
    weird = dict(TORQUE, ACC_ACTIVE=0, ACC_AVAILABLE=0, ACC_FAULTED=3, COLLISION_BRK_PREP=1, ACC_BRK_PREP=1, GR_MAX_REQ=9,
                 COUNTER=12, ACC_STANDSTILL=1)
    self.assertTrue(self.stage(weird))
    camera = self.das_3(2, dict(CAMERA, ACC_BRK_PREP=1))
    _, replaced, data = self.forward(camera)
    self.assertTrue(replaced)
    original = bytes(camera[0].data[0:8])
    mask = (0x9F, 0xFF, 0x8F, 0xFF, 0x70, 0, 0)
    for i in range(7):
      self.assertEqual(data[i] & ~mask[i] & 0xFF, original[i] & ~mask[i] & 0xFF, f"byte {i}")

  def test_bus_0_das_3_is_forwarded_as_is(self):
    self.allow()
    self.assertTrue(self.stage(TORQUE))
    self.assertEqual(self.forward(self.das_3(0, CAMERA))[:2], (2, False))


if __name__ == "__main__":
  unittest.main()
