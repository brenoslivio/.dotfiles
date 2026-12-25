"""Validate actual Home Manager output; syntax checks do not assert GUI behavior."""
import json
import os
from configparser import ConfigParser
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import json5

root = Path(sys.argv[1])
with (root / ".config/fastfetch/config.jsonc").open() as stream:
    json5.load(stream)

units = root / ".config/systemd/user"
unit = ConfigParser(interpolation=None)
unit.read(units / "quickshell-panel.service")
assert os.access(unit["Service"]["ExecStart"], os.X_OK)
assert unit["Service"]["BusName"] == "org.freedesktop.Notifications"
activation = ConfigParser()
activation.read(root / ".local/share/dbus-1/services/org.freedesktop.Notifications.service")
assert activation["D-BUS Service"]["SystemdService"] == "quickshell-panel.service"
assert not (units / "swaync.service").exists()
assert (units / "battery-alert.timer").exists()
assert (units / "wayland-session@hyprland.desktop.target.wants/quickshell-panel.service").exists()
assert not (units / "waybar.service").exists()
client = ConfigParser(interpolation=None)
client.read(units / "graphical-session.target.wants/nextcloud-client.service")
assert client["Service"]["ExecStart"].endswith("/bin/nextcloud --background")
with tempfile.TemporaryDirectory() as home:
    def merge_exclusions():
        subprocess.run([client["Service"]["ExecStartPre"]], check=True, env={"HOME": home})

    rules = Path(home) / ".config/Nextcloud/sync-exclude.lst"
    merge_exclusions()
    assert "*.part" in rules.read_text().splitlines()
    rules.write_text("custom-pattern\n].git/\n.venv/\n")
    rules.chmod(0o444)
    merge_exclusions()
    expected = ["custom-pattern", ".git/", ".venv/", "venv/", "node_modules/",
                "__pycache__/", ".pytest_cache/", ".mypy_cache/", ".direnv/", "result"]
    assert rules.read_text().splitlines() == expected
    merge_exclusions()
    assert rules.read_text().splitlines() == expected

icons = ConfigParser(interpolation=None)
icons.read(units / "graphical-session.target.wants/nemo-folder-icons.service")
assert icons["Unit"]["After"] == "graphical-session.target"
assert icons["Service"]["Type"] == "oneshot"
with tempfile.TemporaryDirectory() as home:
    for folder in ("Documents", "Downloads"):
        (Path(home) / folder).mkdir()
    # The local GIO backend has no GVfs metadata support. Try both folders anyway.
    result = subprocess.run([icons["Service"]["ExecStart"]], check=True, text=True,
                            env=dict(os.environ, HOME=home, GIO_USE_VFS="local"), stderr=subprocess.PIPE)
    assert "Documents" in result.stderr and "Downloads" in result.stderr
    assert "Pictures" not in result.stderr
ui = Path(sys.argv[2])
commands = json.loads((ui / "Config.js").read_text().removeprefix("var commands = "))
for name, command in commands.items():
    if isinstance(command, str):
        assert Path(command.removeprefix("file://")).is_file(), name
        continue
    assert os.access(command[0], os.X_OK), name
    for argument in command[1:]:
        if argument.startswith("/nix/store/"):
            assert Path(argument).is_file(), (name, argument)

with (root / ".config/containers/containers.conf").open("rb") as stream:
    tomllib.load(stream)
power_actions = json.loads((ui / "PowerActions.js").read_text().removeprefix("var actions = "))
assert [(action["label"], action["key"]) for action in power_actions] == [
    ("Lock", "l"), ("Suspend", "u"), ("Hibernate", "h"),
    ("Log Out", "e"), ("Reboot", "r"), ("Shut Down", "s"),
]
for action in power_actions:
    assert (ui / (action["symbol"] + "-symbolic.svg")).is_file(), action["label"]
    assert os.access(action["command"][0], os.X_OK), action["label"]
assert os.access(root / ".config/quickshell/power-menu", os.X_OK)
for directory in (".config/hypr", ".config/rofi"):
    for path in (root / directory).rglob("*.sh"):
        subprocess.run(["bash", "-n", str(path)], check=True)
for path in (root / ".local/share/applications").glob("*.desktop"):
    subprocess.run(["desktop-file-validate", str(path)], check=True)
