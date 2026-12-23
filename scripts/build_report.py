"""Run nix build with live diagnostics and a cache summary, preserving stdout for --json."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

# Nix internal-json activity and result types are separate namespaces.
COPY_PATH, FILE_TRANSFER, BUILD = 100, 101, 105
BUILD_LOG_LINE, PROGRESS = 101, 105


class BuildReport:
    def __init__(self, verbose=False):
        self.verbose = verbose
        self.copies = {}
        self.completed = set()
        self.transfers = {}
        self.builds = set()

    def event(self, event):
        action, kind = event.get("action"), event.get("type")
        fields, key = event.get("fields", []), event.get("id")
        if action == "start":
            if kind == COPY_PATH and len(fields) >= 3 and fields[2] == "local":
                self.copies[key] = fields[1].rstrip("/")
            elif kind == FILE_TRANSFER and event.get("parent") in self.copies:
                # Count compressed archive bytes, excluding narinfo and flake requests.
                self.transfers[key] = 0
            elif kind == BUILD and len(fields) >= 2 and not fields[1]:
                self.builds.add(fields[0])
            if event.get("level", 3) <= 3:
                return event.get("text")
        elif action == "result" and fields:
            if kind == PROGRESS:
                if key in self.transfers:
                    self.transfers[key] = fields[0]  # Cumulative, not a delta.
                elif key in self.copies and len(fields) >= 2 and fields[0] == fields[1] > 0:
                    self.completed.add(key)
            elif kind == BUILD_LOG_LINE and self.verbose:
                return f"  {fields[0]}"
        elif action == "msg" and event.get("level", 3) <= 3:
            return event.get("msg")

    def summary(self, label, elapsed):
        caches = [self.copies[key] for key in self.completed]
        private = caches.count("https://cache.breno.science")
        upstream = caches.count("https://cache.nixos.org")
        size = sum(self.transfers.values())
        downloaded = f"{size} B" if size < 1024 else f"{size / 1024:.1f} KiB"
        if size >= 2**20:
            downloaded = f"{size / 2**20:.1f} MiB"
        return (f"{label} build took {elapsed:.1f}s. Private cache hits {private}, "
                f"upstream copies {upstream}, local builds {len(self.builds)}, "
                f"archive downloads {downloaded}.")


def main(label, *args):
    report = BuildReport(verbose="-L" in args)
    start = time.monotonic()
    with subprocess.Popen(["nix", "build", "--log-format", "internal-json", *args],
                          stderr=subprocess.PIPE, text=True, errors="replace") as proc:
        for line in proc.stderr:
            message = line.rstrip()
            if line.startswith("@nix "):
                try:
                    message = report.event(json.loads(line[5:]))
                except json.JSONDecodeError:
                    pass
            if message:
                print(message, file=sys.stderr)
    if proc.returncode:
        return proc.returncode
    summary = report.summary(label, time.monotonic() - start)
    print(summary, file=sys.stderr)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as stream:
            print(f"- {summary}", file=stream)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
