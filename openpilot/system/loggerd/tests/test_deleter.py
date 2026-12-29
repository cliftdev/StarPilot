import os
import random
from collections import namedtuple
from pathlib import Path
from collections.abc import Sequence
from unittest import mock

import openpilot.system.loggerd.deleter as deleter
from openpilot.system.loggerd.tests.loggerd_tests_common import UploaderTestCase

Stats = namedtuple("Stats", ['f_bavail', 'f_blocks', 'f_frsize'])

NOW = 1_765_900_000
BEHIND = NOW - 62 * 86400  # what the comma's clock says until GPS sets it


class TestDeleter(UploaderTestCase):
  # Deletion behavior is independent of file size; use smaller files to keep these tests fast.
  def make_file_with_data(self, f_dir: str, fn: str, size_mb: float = .001, lock: bool = False,
                          upload_xattr: bytes | None = None, preserve_xattr: bytes | None = None) -> Path:
    return super().make_file_with_data(f_dir, fn, size_mb, lock, upload_xattr, preserve_xattr)

  def fake_statvfs(self, d):
    return self.fake_stats

  def setup_method(self):
    self.f_type = "fcamera.hevc"
    super().openpilot_setup_method()
    self.fake_stats = Stats(f_bavail=0, f_blocks=10, f_frsize=4096)
    deleter.os.statvfs = self.fake_statvfs  # ty: ignore[invalid-assignment]  # test double

  def test_delete(self):
    f_path = self.make_file_with_data(self.seg_dir, self.f_type)
    assert deleter.deleter_step() == (True, str(f_path.parent))
    assert not f_path.exists()

  def assertDeleteOrder(self, f_paths: Sequence[Path]) -> None:
    deleted_order = []
    for _ in f_paths:
      out_of_space, deleted_path = deleter.deleter_step()
      assert out_of_space and deleted_path is not None
      deleted_order.append(next(f for f in f_paths if f.parent == Path(deleted_path)))

    assert deleted_order == f_paths, "Files not deleted in expected order"

  def test_delete_order(self):
    self.assertDeleteOrder([
      self.make_file_with_data(self.seg_format.format(0), self.f_type),
      self.make_file_with_data(self.seg_format.format(1), self.f_type),
      self.make_file_with_data(self.seg_format2.format(0), self.f_type),
    ])

  def test_delete_many_preserved(self):
    self.assertDeleteOrder([
      self.make_file_with_data(self.seg_format.format(0), self.f_type),
      self.make_file_with_data(self.seg_format.format(1), self.f_type, preserve_xattr=deleter.PRESERVE_ATTR_VALUE),
      self.make_file_with_data(self.seg_format.format(2), self.f_type),
    ] + [
      self.make_file_with_data(self.seg_format2.format(i), self.f_type, preserve_xattr=deleter.PRESERVE_ATTR_VALUE)
      for i in range(5)
    ])

  def test_delete_last(self):
    preserved = self.make_file_with_data(self.seg_format.format(0), self.f_type, preserve_xattr=deleter.PRESERVE_ATTR_VALUE)
    self.assertDeleteOrder([
      self.make_file_with_data(self.seg_format.format(1), self.f_type),
      self.make_file_with_data(self.seg_format2.format(0), self.f_type),
      preserved,
      self.make_file_with_data("boot", self.seg_format[:-4]),
      self.make_file_with_data("crash", self.seg_format2[:-4]),
    ])

  def test_delete_order_after_route_count_reset(self):
    old = [self.make_file_with_data(f"000000e8--dcc621904d--{i}", "qlog.zst") for i in range(2)]
    new = [self.make_file_with_data(f"00000007--29d39f1644--{i}", "qlog.zst") for i in range(2)]
    for n, f in enumerate(old + new):
      os.utime(f, (1_700_000_000 + n, 1_700_000_000 + n))
    self.assertDeleteOrder(old + new)

  def test_delete_order_ignores_video_deletion_and_unsynced_clock(self):
    old = self.make_file_with_data("000000e8--dcc621904d--0", "qlog.zst")
    unsynced = self.make_file_with_data("00000007--29d39f1644--0", "qlog.zst")
    synced = self.make_file_with_data("00000007--29d39f1644--1", "qlog.zst")
    for f, t in ((old, 1_700_000_000), (unsynced, 1_600_000_000), (synced, 1_800_000_000)):
      os.utime(f, (t, t))
    os.utime(old.parent, (1_900_000_000, 1_900_000_000))
    self.assertDeleteOrder([old, unsynced, synced])

  def drive(self, name: str, segments, when: int, locked: int | None = None, marked: tuple[int, ...] = ()) -> list[Path]:
    files = []
    for i in segments:
      f = self.make_file_with_data(f"{name}--{i}", "qlog.zst", lock=i == locked,
                                   preserve_xattr=deleter.PRESERVE_ATTR_VALUE if i in marked else None)
      os.utime(f, (when + 60 * i, when + 60 * i))
      files.append(f)
    return files

  def recording(self, name: str) -> None:
    """What loggerd leaves behind when it starts a drive."""
    self.params.put("RouteCount", int(name.split("--", maxsplit=1)[0], 16) + 1, block=True)
    self.params.put("CurrentRoute", name, block=True)

  def assertNothingLeft(self) -> None:
    assert deleter.deleter_step() == (True, None)

  def test_running_drive_with_its_clock_behind_is_deleted_last(self):
    old = self.drive("0000017a--3557291da3", range(3), NOW - 20 * 86400)
    last = self.drive("000001ad--9bdfc576bb", range(2), NOW - 86400)
    running = self.drive("000001ae--424370711b", range(4), BEHIND, locked=3)
    self.recording("000001ae--424370711b")
    self.assertDeleteOrder(old + last + running[:3])
    self.assertNothingLeft()
    assert running[3].exists(), "The minute being recorded was deleted"

  def test_running_drive_is_protected_by_its_name_alone(self):
    # Newer than anything else by clock and number, and still not touched before the running drive.
    newer = self.drive("000001b0--7ef3a9bb1a", range(2), NOW)
    clips = self.make_file_with_data("clips", "clip.mp4")
    running = self.drive("000001ae--424370711b", range(3), BEHIND, locked=2)
    self.params.put("CurrentRoute", "000001ae--424370711b", block=True)
    deleted = [deleter.deleter_step()[1] for _ in range(5)]
    assert set(deleted[:3]) == {str(f.parent) for f in [*newer, clips]}
    assert deleted[3:] == [str(f.parent) for f in running[:2]]
    self.assertNothingLeft()

  def test_running_drive_is_newest_by_its_number_alone(self):
    old = self.drive("0000017a--3557291da3", range(2), NOW - 20 * 86400)
    running = self.drive("000001ae--424370711b", range(3), BEHIND, locked=2)
    self.recording("000001ae--424370711b")
    self.params.remove("CurrentRoute")
    self.assertDeleteOrder(old + running[:2])

  def test_drive_that_never_got_the_time_keeps_its_place(self):
    first = self.drive("0000017b--f719ffbccf", range(2), NOW - 3 * 86400)
    short = self.drive("0000017c--90302788c4", range(1), BEHIND)
    also_short = self.drive("0000017d--c605db5774", range(1), BEHIND)
    third = self.drive("0000017e--450c24f130", range(2), NOW - 86400)
    self.recording("000001ae--424370711b")
    self.assertDeleteOrder(first + short + also_short + third)

  def test_drives_from_before_a_count_reset_go_first(self):
    old = self.drive("000000e8--dcc621904d", range(2), NOW - 9 * 86400) + self.drive("000000e9--dcc621904e", range(1), BEHIND)
    new = self.drive("00000000--29d39f1644", range(1), BEHIND) + self.drive("00000001--29d39f1645", range(2), NOW - 86400)
    running = self.drive("00000002--29d39f1646", range(2), BEHIND, locked=1)
    self.recording("00000002--29d39f1646")
    self.assertDeleteOrder(old + new + running[:1])

  def test_other_folders_are_sorted_by_time_among_the_drives(self):
    before = self.drive("0000017b--f719ffbccf", range(1), NOW - 3 * 86400)
    after = self.drive("0000017c--90302788c4", range(1), NOW - 86400) + self.drive("0000017d--c605db5774", range(1), BEHIND)
    clips = self.make_file_with_data("clips", "clip.mp4")
    os.utime(clips.parent, (NOW - 2 * 86400, NOW - 2 * 86400))
    self.recording("000001ae--424370711b")
    self.assertDeleteOrder([*before, clips, *after])

  def test_deleter_goes_on_without_params(self):
    old = self.drive("0000017a--3557291da3", range(2), NOW - 86400)
    new = self.drive("0000017b--f719ffbccf", range(2), NOW)
    with mock.patch.object(deleter, "Params", side_effect=RuntimeError("no params")):
      self.assertDeleteOrder(old + new)

  def test_one_long_drive_alone_loses_its_first_minutes(self):
    running = self.drive("000001ae--424370711b", range(12), BEHIND, locked=11)
    self.recording("000001ae--424370711b")
    self.assertDeleteOrder(running[:11])  # by number, not 0, 1, 10, 2
    self.assertNothingLeft()

  def test_marked_drives_stay_longer_than_the_running_one(self):
    marked = self.drive("0000008d--7a2d9500dd", range(3), NOW - 9 * 86400, marked=(2,))
    boot = self.make_file_with_data("boot", "log")
    ordinary = self.drive("0000017a--3557291da3", range(2), NOW - 86400)
    running = self.drive("000001ae--424370711b", range(3), BEHIND, locked=2)
    self.recording("000001ae--424370711b")
    self.assertDeleteOrder([*ordinary, *running[:2], *marked, boot])
    self.assertNothingLeft()

  def test_mark_in_the_running_drive_is_the_newest(self):
    marks = [f for i in range(deleter.PRESERVE_COUNT)
             for f in self.drive(f"{0x24 + i:08x}--18d4f871d7", range(1), NOW - (9 - i) * 86400, marked=(0,))]
    running = self.drive("000001ae--424370711b", range(2), BEHIND, locked=1, marked=(0,))
    self.recording("000001ae--424370711b")
    self.assertDeleteOrder([marks[0], *marks[1:], running[0]])  # the oldest mark makes room for the new one

  def test_everything_that_can_go_goes_in_any_mix(self):
    # The order must never make the deleter stop: whatever isn't locked is deleted in the end, the running drive after all
    # drives without a mark.
    rand = random.Random(4)
    for _ in range(25):
      number, names = rand.randrange(1, 40), []
      for n in rand.choices(range(60), k=rand.randrange(1, 9)):  # after a reset a number can be there twice
        name = f"{n:08x}--{rand.randrange(16 ** 10):010x}"
        size = rand.randrange(1, 5)
        self.drive(name, range(size), rand.choice((NOW, BEHIND)) + n * 1000, locked=rand.choice((None, None, size - 1)),
                   marked=tuple(i for i in range(size) if rand.random() < .15))
        names.append(name)
      for extra in rand.sample(("boot", "crash", "clips", "2024-05-01--12-00-00--3"), 2):
        self.make_file_with_data(extra, "file")
      running = rand.choice((None, *names))
      self.params.put("RouteCount", number, block=True)
      if running is None:
        self.params.remove("CurrentRoute")
      else:
        self.params.put("CurrentRoute", running, block=True)
      root = Path(deleter.Paths.log_root())
      free = {d.name for d in root.iterdir() if not any(f.name.endswith(".lock") for f in d.iterdir())}
      protected = {item.name for item in deleter._directories_by_age(deleter.recording_roots())
                   if item.key in deleter._preserved_directories(deleter._directories_by_age(deleter.recording_roots()))[0]}
      deleted = []
      while (step := deleter.deleter_step())[1] is not None:
        deleted.append(Path(step[1]).name)
      assert step == (True, None)
      assert sorted(deleted) == sorted(free)
      if running is not None:
        own = [d for d in deleted if d.startswith(running) and d not in protected]
        others = [d for d in deleted if not d.startswith(running) and d not in protected and d not in deleter.DELETE_LAST]
        assert deleted[:len(others)] == others and deleted[len(others):len(others) + len(own)] == own
      for d in root.iterdir():
        deleter.shutil.rmtree(d)

  def test_no_delete_when_available_space(self):
    f_path = self.make_file_with_data(self.seg_dir, self.f_type)

    block_size = 4096
    available = (10 * 1024 * 1024 * 1024) / block_size  # 10GB free
    self.fake_stats = Stats(f_bavail=available, f_blocks=10, f_frsize=block_size)

    assert deleter.deleter_step() == (False, None)
    assert f_path.exists(), "File deleted with available space"

  def test_no_delete_with_lock_file(self):
    f_path = self.make_file_with_data(self.seg_dir, self.f_type, lock=True)

    assert deleter.deleter_step() == (True, None)
    assert f_path.exists(), "File deleted when locked"
