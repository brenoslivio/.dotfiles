"""Watch BlueZ adapter/device state or hold one device discovery session."""
import json
import sys

from gi.repository import Gio, GLib


ADAPTER = "org.bluez.Adapter1"
DEVICE = "org.bluez.Device1"


def prop(proxy, key, default=None):
    value = proxy.get_cached_property(key)
    return value.unpack() if value is not None else default


def snapshot(manager):
    adapters = []
    devices = []
    for obj in manager.get_objects():
        adapter = obj.get_interface(ADAPTER)
        device = obj.get_interface(DEVICE)
        if adapter:
            adapters.append(adapter)
        elif device:
            devices.append((device, obj.get_interface("org.bluez.Battery1")))
    if not adapters:
        return None
    adapter = min(adapters, key=lambda a: (not prop(a, "Powered", False), a.get_object_path()))
    path = adapter.get_object_path()
    rows = []
    for device, battery in devices:
        if prop(device, "Adapter") != path:
            continue
        rows.append({
            "dbusPath": device.get_object_path(), "address": prop(device, "Address"),
            "name": prop(device, "Alias") or prop(device, "Name"),
            "connected": prop(device, "Connected", False), "paired": prop(device, "Paired", False),
            "blocked": prop(device, "Blocked", False),
            "percentage": prop(battery, "Percentage") if battery else None,
        })
    rows.sort(key=lambda d: (not d["connected"], not d["paired"], (d["name"] or d["address"] or "").casefold()))
    return {"path": path, "enabled": prop(adapter, "Powered", False),
            "blocked": prop(adapter, "PowerState") == "off-blocked", "devices": rows}


def watch():
    manager = Gio.DBusObjectManagerClient.new_for_bus_sync(
        Gio.BusType.SYSTEM, Gio.DBusObjectManagerClientFlags.DO_NOT_AUTO_START,
        "org.bluez", "/", None, None, None)
    pending = 0
    previous = ""

    def publish():
        nonlocal pending, previous
        pending = 0
        line = json.dumps(snapshot(manager))
        if line != previous:
            print(line, flush=True)
            previous = line
        return False

    def changed(*_):
        nonlocal pending
        if not pending:
            pending = GLib.timeout_add(100, publish)

    for signal in ("object-added", "object-removed", "interface-added", "interface-removed",
                   "interface-proxy-properties-changed", "notify::name-owner"):
        manager.connect(signal, changed)
    publish()
    GLib.MainLoop().run()


def discover(path):
    # BlueZ ties discovery to the caller's bus connection and releases it on exit.
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
    bus.call_sync("org.bluez", path, ADAPTER, "StartDiscovery", None, None,
                  Gio.DBusCallFlags.NONE, 10000)
    loop = GLib.MainLoop()
    GLib.timeout_add_seconds(20, loop.quit)
    loop.run()


if __name__ == "__main__":
    if len(sys.argv) == 2:
        discover(sys.argv[1])
    else:
        watch()
