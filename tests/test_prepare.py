"""Preparation must never activate a system or modify the user's checkout."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import maintenance
import panel_updates
import storage
import update

SHA = "a" * 40


class PreparationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.system = self.directory / "system"
        self.system.mkdir()
        self.path = str(self.system.resolve())
        self.pending = self.directory / "pending-system"
        self.staging = self.directory / "building-system"
        self.manifest = dict(system_path=self.path, ci_url="ci", run_id="10", run_attempt="1")
        self.hint = dict(path=self.path, verified=[SHA, 10, 1])
        update.atomic_json(self.directory / "indicator.json", {"system": self.hint})
        self.enterContext(patch.object(panel_updates, "STATE", self.directory))
        self.enterContext(patch.object(update, "clean_checkout"))
        self.enterContext(patch.object(update, "system_status", return_value=dict(active="old", boot_default="old")))
        self.network = self.enterContext(patch.object(update, "unmetered", return_value=True))
        self.free = self.enterContext(patch.object(storage, "available", return_value=storage.MIN_BUILD))
        self.main = self.enterContext(patch.object(update, "main_sha", return_value=SHA))
        self.ci = self.enterContext(patch.object(update, "evidence", return_value=self.manifest))
        self.evaluate = self.enterContext(patch.object(update, "evaluate_system", return_value=self.path))
        self.command = self.enterContext(patch.object(update, "run", side_effect=self.substitute))
        self.notify = self.enterContext(patch.object(update.subprocess, "run"))

    def substitute(self, *args, **kwargs):
        if args == ("nix", "build", "--out-link", str(self.staging), self.path):
            self.staging.symlink_to(self.path)
        elif args == ("nix-store", "--add-root", str(self.pending), "--indirect", "--realise", self.path):
            self.assertTrue(self.staging.exists())
            self.pending.symlink_to(self.path)
        else:
            self.fail(f"Unexpected background command: {args}")

    def state(self):
        return update.read_state(self.directory)

    def test_prepare_once_reuse_and_notify(self):
        update.prepare(self.directory, automatic=True)
        self.assertEqual(self.state()["pending_system"]["path"], self.path)
        self.assertIn("prepared", panel_updates.system_view(self.hint)["text"])
        self.assertTrue(self.pending.exists())
        self.assertFalse(self.staging.is_symlink())
        update.prepare(self.directory, automatic=True)
        self.assertEqual(self.command.call_count, 2)
        self.evaluate.assert_called_once_with(self.directory, SHA)
        self.notify.assert_called_once()
        self.assertEqual(self.notify.call_args.args[0][:5],
                         ["notify-send", "-t", "0", "-h", f"string:x-dotfiles-update:{SHA}"])

    def test_prepared_badge_survives_checkout_warnings_until_applied_or_scheduled(self):
        update.prepare(self.directory, automatic=True)
        data = {"system": self.hint, "pull_requests": [{"pr": 1, "attention": False}]}
        for warning in ("", "Switch to main before updating.", "Commit or remove local changes."):
            with self.subTest(warning=warning), patch.object(
                    update, "clean_checkout", side_effect=update.UpdateError(warning) if warning else None):
                panel = panel_updates.view(data, False, False)
                self.assertEqual(panel["class"], ["attention"])
                self.assertEqual(panel["preparedRevision"], SHA)
                self.assertIn("Update prepared", panel["tooltip"])
                self.assertIn(warning or "run up", panel["tooltip"])
        for key in ("active", "boot_default"):
            with self.subTest(key=key), patch.object(update, "system_status", return_value={key: self.path}):
                panel = panel_updates.view(data, False, False)
                self.assertEqual(panel["preparedRevision"], "")
                self.assertEqual(panel["class"], ["pending"])

    def test_up_checks_fresh_evidence_without_building_again(self):
        update.prepare(self.directory)
        self.ci.reset_mock()
        with patch.object(update, "git", return_value=SHA), patch.object(update, "run") as commands, \
                patch.object(update, "build_candidate") as build, \
                patch.object(update, "activation_choice", return_value="later"):
            update.update(self.directory, self.directory)
            self.ci.assert_called_once_with(SHA)
            build.assert_not_called()
            commands.assert_called_once_with("sudo", self.path + "/bin/switch-to-configuration",
                                             "dry-activate", capture=False)
            self.assertEqual(self.state()["pending_system"]["choice"], "later")
        panel = panel_updates.view({"system": self.hint}, False, False)
        self.assertEqual(panel["preparedRevision"], SHA)
        self.assertEqual(panel["class"], ["attention"])
        update.prepare(self.directory, automatic=True)
        self.notify.assert_called_once()

    def test_renewed_attempt_or_missing_root_requires_verification(self):
        update.prepare(self.directory)
        expected = update.candidate(SHA, self.manifest)
        self.assertFalse(update.reusable(self.directory, self.state(), dict(expected, run_attempt="2")))
        self.pending.unlink()
        self.assertFalse(update.reusable(self.directory, self.state(), expected))

    def test_insufficient_disk_or_metered_never_collect_or_fetch(self):
        for metered, free in [(False, 0), (True, storage.MIN_BUILD)]:
            self.network.return_value = not metered
            self.free.return_value = free
            update.prepare(self.directory, automatic=True)
            self.assertEqual(self.state()["preparation"]["phase"], "deferred")
            self.assertIn("deferred", panel_updates.system_view(self.hint)["text"])
        self.ci.assert_not_called()
        self.command.assert_not_called()
        self.notify.assert_not_called()

    def test_changed_revision_or_run_preserves_previous_root(self):
        self.pending.symlink_to("previous")
        for tip, second in [("b" * 40, self.manifest), (SHA, dict(self.manifest, run_attempt="2"))]:
            self.main.return_value = tip
            self.ci.side_effect = [self.manifest, second]
            with self.assertRaises(update.UpdateError):
                update.prepare(self.directory, automatic=True)
            self.assertEqual(self.pending.readlink(), Path("previous"))
            self.assertFalse(self.staging.is_symlink())
            (self.directory / "state.json").unlink()

    def test_local_mismatch_stops_before_download(self):
        self.evaluate.return_value = "unexpected"
        with self.assertRaisesRegex(update.UpdateError, "differs"):
            update.prepare(self.directory, automatic=True)
        self.command.assert_not_called()
        self.notify.assert_not_called()

    def test_cache_errors_back_off_and_up_falls_back(self):
        self.command.side_effect = subprocess.CalledProcessError(1, "nix build", stderr="signature rejected")
        with self.assertRaises(subprocess.CalledProcessError):
            update.prepare(self.directory, automatic=True)
        self.assertIn("failed", panel_updates.system_view(self.hint)["text"])
        update.prepare(self.directory, automatic=True)
        self.command.assert_called_once()
        with patch.object(update, "git", return_value=SHA), patch.object(update, "run"), \
                patch.object(update, "build_candidate", return_value=self.path) as build, \
                patch.object(update, "activation_choice", return_value="later"):
            update.update(self.directory, self.directory)
            build.assert_called_once()

    def test_interrupted_activation_blocks_background_work(self):
        update.atomic_json(self.directory / "state.json", {"activation_intent": {"path": "old"}})
        update.prepare(self.directory)
        self.ci.assert_not_called()
        self.command.assert_not_called()


class Safeguards(unittest.TestCase):
    def test_unknown_or_metered_network(self):
        for value in range(5):
            with patch.object(update, "run", return_value=f"u {value}"):
                self.assertEqual(update.unmetered(), value in (2, 4))
        with patch.object(update, "run", side_effect=OSError):
            self.assertFalse(update.unmetered())

    def test_preflight_failure_blocks_rollback(self):
        with patch.object(maintenance, "boot_check") as check, patch.object(subprocess, "run") as run:
            check.return_value.is_file.side_effect = [False, True]
            with self.assertRaisesRegex(ValueError, "predates"):
                maintenance.check_boot("old")
            run.assert_not_called()

    def test_generation_pruning_stops_if_signing_unavailable(self):
        with patch.object(maintenance, "target", return_value="current"), \
                patch.object(maintenance, "verification", return_value={}), \
                patch.object(maintenance, "generations", return_value={i: str(i) for i in range(5)}), \
                patch.object(maintenance, "GOOD") as good, patch.object(Path, "is_mount", return_value=True), \
                patch.object(Path, "glob", return_value=[]), patch.object(maintenance, "prune") as prune, \
                patch.object(maintenance, "check_boot", side_effect=ValueError("keys missing")):
            good.is_symlink.return_value = True
            with self.assertRaisesRegex(ValueError, "keys missing"):
                maintenance.system_profiles(set(), True)
            prune.assert_not_called()
