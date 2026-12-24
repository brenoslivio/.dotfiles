"""Generation retention and the laptop's boot verification timer."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import time

PROFILES = Path("/nix/var/nix/profiles")
SYSTEM = PROFILES / "system"
GOOD = PROFILES / "dotfiles-known-good"
STATE = Path("/var/lib/dotfiles/verification.json")
LOCK = Path("/run/dotfiles-maintenance.lock")
DAY = 24 * 3600
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


@contextmanager
def maintenance_lock():
    # Both the updater and system services lock this root-owned inode.
    # Older installations have no maintenance service yet.
    if not LOCK.exists() and os.geteuid() != 0:
        yield
        return
    with LOCK.open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def target(link):
    path = link.resolve(strict=True)
    if path.parent != Path("/nix/store"):
        raise ValueError(f"Unrecognized profile target at {link}")
    return str(path)


def verification():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def sample(previous, current, booted, boot_id, session, now):
    """Credit only adjacent samples from the same boot and desktop login."""
    if current != booted:
        return {}
    same = previous.get("candidate") == current
    seconds = previous["seconds"] if same else 0
    if same and session and previous["session"] == session and previous["boot_id"] == boot_id:
        delta = now - previous["sample"]
        if 0 < delta <= 360:  # Never credit a missed timer or a stopped monitor.
            seconds += delta
    return dict(candidate=current, seconds=min(seconds, DAY), boot_id=boot_id,
                session=session, sample=now)


def desktop_session(user):
    sessions = json.loads(subprocess.check_output(["loginctl", "list-sessions", "--json=short"]))
    for login in sessions:
        if login["user"] != user or login["class"] != "user":
            continue
        sid = login["session"]
        data = subprocess.check_output(["loginctl", "show-session", sid, "-p", "Active",
                                        "-p", "Type", "-p", "Remote", "-p", "Class"], text=True)
        props = dict(line.split("=", 1) for line in data.splitlines())
        if (props.get("Active") == "yes" and props.get("Remote") == "no"
                and props.get("Class") == "user" and props.get("Type") in ("wayland", "x11")):
            return sid
    return None


def verify(user):
    current = target(Path("/run/current-system"))
    booted = target(Path("/run/booted-system"))
    good = target(GOOD) if GOOD.is_symlink() else None
    old = verification()
    if current == good or current != booted:
        if not old or old.get("promoted") == current == good:
            return
        state = {}
    else:
        state = sample(old, current, booted, BOOT_ID.read_text().strip(),
                       desktop_session(user), int(time.monotonic()))
        if state["seconds"] >= DAY and state["session"]:
            if current != target(Path("/run/current-system")) or current != target(SYSTEM):
                return
            subprocess.run(["nix-env", "--profile", GOOD, "--set", current], check=True)
            if target(GOOD) != current:
                raise ValueError("Known-good profile did not switch")
            state = {"promoted": current, "boot_id": state["boot_id"], "at": int(time.time())}
    if old == state:
        return
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state))
    temp.replace(STATE)


def generations(profile):
    if not profile.is_symlink():
        raise ValueError(f"Missing profile {profile}")
    result = {}
    for link in profile.parent.glob(f"{profile.name}-*-link"):
        number = int(link.name[len(profile.name) + 1:-5])
        result[number] = target(link)
    if target(profile) not in result.values():
        raise ValueError(f"Unrecognized current generation for {profile}")
    return result


def obsolete(entries, current, protected):
    retained = set(sorted(entries)[-3:])
    return [i for i in sorted(entries)
            if i not in retained and entries[i] != current and entries[i] not in protected]


def prune(profile, protected, apply):
    entries = generations(profile)
    current = target(profile)
    if profile == GOOD:
        selected = int(os.readlink(profile).split("-")[-2])
        ids = sorted(set(entries) - {selected})
    else:
        ids = obsolete(entries, current, protected)
    print(f"{profile.name} generations to remove: {ids}", file=sys.stderr, flush=True)
    if ids and apply:
        if entries != generations(profile) or current != target(profile):
            raise ValueError("Profile changed during cleanup")
        subprocess.run(["nix-env", "--profile", profile, "--delete-generations", *map(str, ids)],
                       check=True, stdout=sys.stderr)
    return ids


def home_profiles(apply):
    state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    directory = state / "dotfiles"
    protected = set()
    for kind in ("home", "system"):
        for stage in ("building", "pending"):
            link = directory / f"{stage}-{kind}"
            if link.is_symlink() or link.exists():
                protected.add(target(link))
    info = directory / "state.json"
    if info.exists():
        data = json.loads(info.read_text())
        for key in ("pending_home", "pending_system", "activation_intent"):
            if data.get(key):
                protected.add(target(Path(data[key]["path"])))
    active = state / "home-manager/gcroots/current-home"
    if active.is_symlink():
        protected.add(target(active))
    profile = state / "nix/profiles/home-manager"
    if profile.is_symlink() or profile.exists():
        prune(profile, protected, apply)
    return protected


def boot_check(system):
    return Path(system) / "sw/bin/dotfiles-check-boot"


def check_boot(system, *, privileged=False):
    check = boot_check(system)
    if check.is_file():
        subprocess.run([*(() if privileged else ("sudo",)), str(check), str(system)], check=True)
    elif boot_check("/run/current-system").is_file() or boot_check(SYSTEM).is_file():
        raise ValueError("Target predates signed boot. Use the recovery procedure in README.md.")


def previous_system():
    entries = generations(SYSTEM)
    selected = int(os.readlink(SYSTEM).split("-")[-2])
    previous = max((x for x in entries if x < selected), default=None)
    if previous is None:
        raise ValueError("No previous NixOS generation.")
    return entries[previous]


def system_profiles(protected, apply):
    for link in (Path("/run/current-system"), Path("/run/booted-system"), SYSTEM):
        protected.add(target(link))
    candidate = verification().get("candidate")
    if candidate:
        protected.add(target(Path(candidate)))
    if GOOD.is_symlink():
        protected.add(target(GOOD))
    elif GOOD.exists():
        raise ValueError("Invalid known-good profile")
    # A one-shot or persistent firmware override can select an older entry.
    efi = Path("/sys/firmware/efi/efivars")
    override = any(any(efi.glob(f"LoaderEntry{name}-*")) for name in ("OneShot", "Default"))
    if override or not Path("/boot").is_mount() or not efi.is_mount():
        print("Skipping system pruning. Check the ESP mount and EFI boot overrides.", file=sys.stderr)
    elif apply:
        # Pruning also rewrites the ESP. Check the boot-default generation first.
        current = target(SYSTEM)
        if obsolete(generations(SYSTEM), current, protected):
            check_boot(current, privileged=True)
            if prune(SYSTEM, protected, True):
                subprocess.run([SYSTEM / "bin/switch-to-configuration", "boot"], check=True)
    else:
        prune(SYSTEM, protected, False)
    if GOOD.is_symlink():
        prune(GOOD, set(), apply)


def collect(user):
    account = pwd.getpwnam(user)
    # Only the profile owner reads files from home or modifies Home Manager.
    raw = subprocess.check_output([sys.executable, "-I", __file__, "home"], user=account.pw_uid,
                                  group=account.pw_gid, extra_groups=[], cwd="/",
                                  env={"HOME": account.pw_dir, "USER": user, "PATH": os.environ["PATH"]})
    protected = set(json.loads(raw))
    system_profiles(protected, True)
    subprocess.run(["nix-store", "--gc"], check=True)


if __name__ == "__main__":
    if sys.argv[1] == "home" and os.geteuid() != 0:
        print(json.dumps(sorted(home_profiles(True))))
    elif os.geteuid() == 0:
        try:
            with maintenance_lock():
                {"collect": collect, "verify": verify}[sys.argv[1]](sys.argv[2])
        except BlockingIOError:
            if sys.argv[1] != "verify":
                sys.exit("Another update or maintenance job is running.")
    else:
        sys.exit("Run dotfiles-clean as your normal user.")
