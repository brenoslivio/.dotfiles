"""Publish saved NetworkManager VPN profiles and their live connection states."""
import json

import gi

gi.require_version("NM", "1.0")
from gi.repository import GLib, NM


def main():
    client = NM.Client.new(None)
    watched = {}

    def refresh(*_):
        profiles = [profile for profile in client.get_connections()
                    if profile.get_connection_type() in ("vpn", "wireguard")]
        active = {conn.get_uuid(): conn for conn in client.get_active_connections()}
        signals = {profile: "changed" for profile in client.get_connections()}
        signals.update({conn: "notify::state" for conn in active.values()})
        for obj in watched.keys() - signals.keys():
            obj.disconnect(watched.pop(obj))
        for obj in signals.keys() - watched.keys():
            watched[obj] = obj.connect(signals[obj], refresh)

        rows = []
        for profile in sorted(profiles, key=lambda p: (p.get_id().casefold(), p.get_uuid())):
            uuid = profile.get_uuid()
            state = active[uuid].get_state().value_nick if uuid in active else "deactivated"
            rows.append({"uuid": uuid, "name": profile.get_id(), "state": state})
        print(json.dumps({"available": client.get_nm_running(), "profiles": rows}), flush=True)

    for prop in ("connections", "active-connections", "nm-running"):
        client.connect("notify::" + prop, refresh)
    refresh()
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
