import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import maintenance as m
import storage as s


class VerificationTests(unittest.TestCase):
    def test_only_same_boot_and_session_can_add_time(self):
        state = {}
        def tick(t, boot="1", session="5", current="a", booted="a"):
            nonlocal state
            state = m.sample(state, current, booted, boot, session, t)
            return state.get("seconds")
        self.assertIsNone(tick(0, booted="old"))
        self.assertEqual(tick(30), 0)
        self.assertEqual(tick(330), 300)
        self.assertEqual(tick(331), 301)  # Suspend advances the monotonic clock only while awake.
        self.assertEqual(tick(600, session=None), 301)
        self.assertEqual(tick(900, session="6"), 301)
        self.assertEqual(tick(9000, session="6"), 301)
        self.assertEqual(tick(30, boot="2"), 301)
        self.assertEqual(tick(330, boot="2"), 601)
        self.assertEqual(tick(630, current="b", booted="b"), 0)

    def test_promotion_only_after_full_day_and_successful_switch(self):
        with TemporaryDirectory() as d, patch.object(m, "STATE", Path(d)/"state"), \
                patch.object(m, "GOOD", Path(d)/"good"), patch.object(m, "target") as target, \
                patch.object(m, "desktop_session", return_value="5"), \
                patch.object(m.time, "monotonic", return_value=300), patch.object(m.subprocess, "run") as run:
            target.side_effect = lambda p: "old" if p == m.GOOD else "new"
            m.GOOD.symlink_to("old")
            boot = Path(d) / "boot"
            boot.write_text("1")
            boot_id = patch.object(m, "BOOT_ID", boot)
            boot_id.start()
            self.addCleanup(boot_id.stop)
            bid = "1"
            data = m.sample({}, "new", "new", bid, "5", 0)
            data["seconds"] = m.DAY - 301
            m.STATE.write_text(json.dumps(data))
            m.verify("user")
            run.assert_not_called()
            self.assertEqual(m.verification()["seconds"], m.DAY - 1)
            with patch.object(m.time, "monotonic", return_value=301):
                run.side_effect = subprocess.CalledProcessError(1, "nix-env")
                with self.assertRaises(subprocess.CalledProcessError):
                    m.verify("user")
                self.assertEqual(m.verification()["seconds"], m.DAY - 1)
                def promote(*args, **kwargs):
                    target.side_effect = None
                    target.return_value = "new"
                run.side_effect = promote
                m.verify("user")
                self.assertEqual(m.verification()["promoted"], "new")
                m.verify("user")
                self.assertEqual(run.call_count, 2)


class CleanupTests(unittest.TestCase):
    def test_preserve_old_boot_and_pending_and_three_newest(self):
        entries = {i: str(i) for i in range(1, 11)}
        self.assertEqual(m.obsolete(entries, "2", {"1", "3", "4", "5"}), [6, 7])
        self.assertEqual(m.obsolete({1: "a"}, "a", set()), [])

    def test_lock_excludes_concurrent_update(self):
        with TemporaryDirectory() as d, patch.object(m, "LOCK", Path(d)/"lock"):
            m.LOCK.touch()
            with m.maintenance_lock(), self.assertRaises(BlockingIOError):
                with m.maintenance_lock():
                    self.fail("concurrent maintenance")

    def test_unverified_targets_abort_before_deletion(self):
        with TemporaryDirectory() as d, patch.object(m.subprocess, "run") as run:
            profile = Path(d)/"profile"
            profile.symlink_to("profile-1-link")
            (Path(d)/"profile-1-link").symlink_to("missing")
            with self.assertRaises(FileNotFoundError):
                m.prune(profile, set(), True)
            run.assert_not_called()

    def test_preview_and_cache_scope(self):
        with TemporaryDirectory() as d, patch.object(Path, "home", return_value=Path(d)), \
                patch.object(m, "maintenance_lock"), patch.object(m, "system_profiles"), \
                patch.object(m, "home_profiles"), patch.object(s.subprocess, "run") as run:
            cache = Path(d)/".cache/thumbnails"
            cache.mkdir(parents=True)
            personal = Path(d)/"Documents"
            personal.mkdir()
            code = Path(d)/".config/Code"
            code.mkdir(parents=True)
            (code/"Cache").symlink_to(personal)
            (code/"WebStorage").mkdir()
            self.assertEqual([p for p, busy in s.caches()], [cache])
            s.clean(False)
            self.assertTrue(cache.exists())
            run.assert_not_called()

    def test_automatic_gc_before_blocking(self):
        with patch.object(s, "available", side_effect=[s.MIN_BUILD, 0, s.MIN_BUILD, 0, 0]), \
                patch.object(s.subprocess, "run") as run:
            s.preflight()
            run.assert_not_called()
            s.preflight()
            run.assert_called_once_with(["nix-store", "--gc"], check=True)
            with self.assertRaisesRegex(ValueError, "15.00 GiB"):
                s.preflight()

    def test_notification_thresholds_and_recovery(self):
        level = 0
        result = []
        for gib in (25, 24, 25, 10, 9, 11, 12, 26, 27):
            level = s.level(gib*s.GIB, level)
            result.append(level)
        self.assertEqual(result, [0, 1, 1, 1, 2, 2, 1, 1, 0])
