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

# The map program: only its speed limit is read by anything that drives, and only on cars whose speed can follow a limit. Everywhere
# else it fills a sign. When it dies between the manager's look at it and its report, the report says "should run, isn't running" once.
MAP_PROCESS = 'mapd_shadow'


def driving_process_failures(processes, *, map_only_shows: bool = False) -> set[str]:
  """map_only_shows: no speed limit can reach this car's speed (feature_runtime.limit_can_control_speed)."""
  return {process.name for process in processes
          if process.shouldBeRunning and not process.running and process.name not in ANCILLARY_PROCESSES and
          not (map_only_shows and process.name == MAP_PROCESS)}
