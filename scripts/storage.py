"""User-side storage checks, notifications and explicit cache cleanup."""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys

import maintenance

GIB = 1024**3
MIN_BUILD = 15 * GIB


def available():
    return shutil.disk_usage("/").free


def preflight():
    if available() < MIN_BUILD:
        print("Less than 15 GiB free. Collecting unreachable Nix store paths.", flush=True)
        subprocess.run(["nix-store", "--gc"], check=True)
        free = available()
        if free < MIN_BUILD:
            raise ValueError(f"{free/GIB:.2f} GiB available. Free another "
                             f"{(MIN_BUILD-free)/GIB:.2f} GiB before building. Run dotfiles-clean to review.")


def level(free, previous):
    if free < 10 * GIB or (previous == 2 and free < 12 * GIB):
        return 2
    if free < 25 * GIB or (previous and free < 27 * GIB):
        return 1
    return 0


def notify():
    file = Path(os.environ["XDG_RUNTIME_DIR"]) / "dotfiles-storage.json"
    old = json.loads(file.read_text()) if file.exists() else {}
    free = available()
    previous = old.get("level", 0)
    current = level(free, previous)
    if current > previous:
        subprocess.run(["notify-send", "-u", "critical" if current == 2 else "normal",
                        "Critical disk space" if current == 2 else "Low disk space",
                        f"{free/GIB:.1f} GiB free on ahimsa. Run dotfiles-clean to review."], check=True)
    verified = maintenance.verification()
    marker = verified.get("at")
    if marker and marker != old.get("promotion") and verified.get("boot_id") == maintenance.BOOT_ID.read_text().strip():
        subprocess.run(["notify-send", "Recovery system updated",
                        "This generation completed 24 hours of logged-in use."], check=True)
    file.write_text(json.dumps(dict(level=current, promotion=marker)))


def caches():
    running = set()
    for path in Path("/proc").glob("[0-9]*/comm"):
        try:
            if path.stat().st_uid == os.getuid():
                name = path.read_text().strip().lower().strip(".").removesuffix("-wrapped")
                running.add(name)
                if name.startswith("python") and b"pip" in path.with_name("cmdline").read_bytes().split(b"\0"):
                    running.add("pip")
        except OSError:
            continue
    groups = [
        ({"code", "code-insiders"}, [".config/Code/" + name for name in
          ("Cache", "CachedData", "CachedExtensionVSIXs", "GPUCache")] + [".cache/vscode-cpptools"]),
        ({"brave", "brave-browser"}, [".cache/BraveSoftware/Brave-Browser/*/Cache"]),
        ({"nemo", "tumblerd"}, [".cache/thumbnails"]),
        ({"pip", "pip3", "uv"}, [".cache/pip/http-v2"]),
    ]
    home = Path.home()
    for processes, patterns in groups:
        for pattern in patterns:
            for path in home.glob(pattern):
                if path.is_dir() and path.resolve() == path and not path.is_mount():
                    yield path, bool(running & processes)


def clean(apply):
    before = available()
    print(f"Available on /: {before/GIB:.1f} GiB", flush=True)
    with maintenance.maintenance_lock():
        maintenance.system_profiles(maintenance.home_profiles(False), False)
    if apply:
        if not maintenance.LOCK.exists():
            raise ValueError("Activate the laptop maintenance service before applying cleanup.")
        subprocess.run(["sudo", "systemctl", "start", "nix-gc.service"], check=True)
    for path, busy in caches():
        print("In use, skipping" if busy else "Removing" if apply else "Would remove", path)
        if apply and not busy:
            shutil.rmtree(path)
    if apply:
        after = available()
        print(f"Available on /: {after/GIB:.1f} GiB. Change: {(after-before)/GIB:+.1f} GiB.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    choices = parser.add_mutually_exclusive_group()
    choices.add_argument("--apply", action="store_true", help="Prune generations and clear inactive caches")
    choices.add_argument("--check", action="store_true", help=argparse.SUPPRESS)
    choices.add_argument("--notify", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if socket.gethostname() != "ahimsa" or os.geteuid() == 0:
        sys.exit("Run dotfiles-clean as your normal user on ahimsa.")
    try:
        if args.check:
            preflight()
        elif args.notify:
            notify()
        else:
            clean(args.apply)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Storage maintenance stopped: {error}")
