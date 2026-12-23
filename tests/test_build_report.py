import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from build_report import BuildReport


class BuildReporting(unittest.TestCase):
    def test_only_completed_copies_and_archive_bytes(self):
        report = BuildReport()
        for key, host in enumerate(["cache.breno.science", "cache.nixos.org", "cache.breno.science"]):
            report.event(dict(action="start", type=100, id=key, fields=["path", f"https://{host}", "local"]))
        for key in (0, 1):
            report.event(dict(action="result", type=105, id=key, fields=[512, 512, 0, 0]))
        # Copy 2 failed and Nix built it locally.
        report.event(dict(action="result", type=105, id=2, fields=[128, 512, 0, 0]))
        report.event(dict(action="start", type=105, fields=["foo.drv", "", 1, 1]))
        for key, parent in [(3, 0), (4, 1), (5, 99)]:  # Unrelated metadata request.
            report.event(dict(action="start", type=101, id=key, parent=parent))
            for done in (64, 128):
                report.event(dict(action="result", type=105, id=key, fields=[done, 128, 0, 0]))
        summary = report.summary("test", 1.25)
        self.assertIn("Private cache hits 1, upstream copies 1, local builds 1", summary)
        self.assertIn("archive downloads 256 B", summary)

    def test_ci_split_and_failure_propagation(self):
        with tempfile.TemporaryDirectory() as tmp:
            nix = Path(tmp) / "nix"
            nix.write_text(f"#!{shutil.which('bash')}\n" + """
echo "$@" >> "$COMMANDS"
echo '[]'
echo '@nix {"action":"msg","level":0,"msg":"diagnostic"}' >&2
exit "${STATUS:-0}"
""")
            nix.chmod(0o755)
            commands = Path(tmp) / "commands"
            summary = Path(tmp) / "summary"
            env = dict(os.environ, CI="true", PATH=tmp + os.pathsep + os.environ["PATH"],
                       COMMANDS=str(commands), GITHUB_STEP_SUMMARY=str(summary), DOTFILES_REPO=str(SCRIPTS.parent))
            for mode in ("shared", "ahimsa"):
                commands.write_text("")
                subprocess.run(["bash", SCRIPTS / "check.sh", mode], env=env, check=True, capture_output=True)
                log = commands.read_text()
                self.assertEqual("linux.updater" in log, mode == "shared")
                for check in ("generated-config", "notifications", "ahimsa-vm", "ahimsa-install"):
                    self.assertEqual(f"linux.{check}" in log, mode == "ahimsa")
                self.assertIn(f"{mode} build took", summary.read_text())
            cmd = [sys.executable, SCRIPTS / "build_report.py", "test", "--json"]
            result = subprocess.run(cmd, env=dict(env, STATUS="42"), capture_output=True, text=True)
            self.assertEqual(result.returncode, 42)
            self.assertIn("diagnostic", result.stderr)
            self.assertEqual(json.loads(result.stdout), [])
            self.assertNotIn("test build took", summary.read_text())
