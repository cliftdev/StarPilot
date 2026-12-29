"""Driving health requirements for manager-owned services."""

# Projection and local phone access are optional even when requested.
# Their lifecycles remain visible in managerState and their own status.
# A dead Jetlink owner sends the drive back to the small model.
# The rest serve the phone, the map picture and statistics: nothing that steers, brakes, warns or
# watches the driver reads anything from them, so losing one must not switch openpilot off.
ANCILLARY_PROCESSES = frozenset({
  'starportd', 'galaxy_hotspot', 'jetlinkd', 'netwatchd',
  'galaxy',  # web page for the phone; saved settings stay saved, and the phone's position expires by itself
  'galaxy_phone',  # Bluetooth link of the phone app
  'companion_uplink',  # internet through the phone
  'navtilesd',  # downloads the pictures of the map
  'usage_stats',  # statistics, sent while parked
})


def driving_process_failures(processes) -> set[str]:
  return {process.name for process in processes
          if process.shouldBeRunning and not process.running and process.name not in ANCILLARY_PROCESSES}
