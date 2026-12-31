"""Starts trip_reader, or trip_clip for the numbers of one marked moment, or ffmpeg to cut out its video for trip_keep.

First of all, before anything large is loaded, it ties its life to Galaxy's and steps back behind everything else.
"""

import ctypes
import os
from pathlib import Path
import signal
import sys


CORES = {0, 1, 2}
NICE = 10  # in Park, where it may take what the others leave
PR_SET_PDEATHSIG = 1


def give_way(parked: bool):
  """While driving only what nobody else wants. In Park nobody waits for the processor, but somebody for the report."""
  try:
    os.sched_setscheduler(0, os.SCHED_OTHER if parked else os.SCHED_IDLE, os.sched_param(0))
  except PermissionError:
    pass  # some systems let nobody back up again: then it stays at the very end of the line


def settle_down():
  os.setpriority(os.PRIO_PROCESS, 0, max(NICE, os.getpriority(os.PRIO_PROCESS, 0)))
  give_way(False)
  if cores := CORES & os.sched_getaffinity(0):
    os.sched_setaffinity(0, cores)
  Path('/proc/self/oom_score_adj').write_text('1000')  # the first to go when memory runs out


def main():
  parent = int(sys.argv[1])
  if ctypes.CDLL(None).prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent:
    return
  settle_down()
  if sys.argv[2] == 'clip':  # only while parked, see trip_clip
    give_way(True)
    from openpilot.starpilot.galaxy.trip_clip import tell
    return tell(sys.argv[3:])
  if sys.argv[2] == 'cut':  # the same process goes on as ffmpeg, so it still dies with Galaxy
    give_way(True)
    os.execv(sys.argv[3], sys.argv[3:])
  os.write(1, b'{"kind":"ready","route":null}\n')  # from here on Galaxy may hold it: also held it dies with Galaxy
  from openpilot.starpilot.galaxy.trip_reader import run
  run(Path(sys.argv[2]), Path(sys.argv[3]))


if __name__ == '__main__':
  main()
