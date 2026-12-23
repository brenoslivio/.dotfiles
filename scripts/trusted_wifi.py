"""Refresh the temporary LAN allowlist from NetworkManager's applied settings."""
import fcntl
import json
import re
import subprocess
import sys

NM = "org.freedesktop.NetworkManager"
DEVICE = NM + ".Device"


def trusted(settings):
    def get(group, key):
        return settings.get(group, {}).get(key, {}).get("data")

    uuid = get("connection", "uuid")
    ssid = get("802-11-wireless", "ssid")
    auth = get("802-11-wireless-security", "key-mgmt")
    if uuid == "76c5e695-c2d8-4618-915d-d8e89f1a925c":
        return ssid == list(b"inter_web") and auth == "wpa-psk"
    return (uuid == "6437c97e-6ba2-4d9b-a0eb-49306f05bfdd"
            and ssid == list(b"eduroam") and auth == "wpa-eap"
            and get("802-1x", "eap") == ["ttls"]
            and get("802-1x", "domain-suffix-match") == "semfio.usp.br"
            and get("802-1x", "ca-cert") == list(b"file:///etc/ssl/certs/ca-bundle.crt\0"))


def bus(method, *args):
    return json.loads(subprocess.check_output(
        ["busctl", "--timeout=2s", "--json=short", method, NM, *args], timeout=3))["data"]


def allowed(exclude):
    for obj in bus("call", "/org/freedesktop/NetworkManager", NM, "GetDevices")[0]:
        if bus("get-property", obj, DEVICE, "DeviceType") != 2:
            continue
        dev = bus("get-property", obj, DEVICE, "Interface")
        if dev == exclude or not re.fullmatch(r'[a-zA-Z0-9_.-]{1,15}', dev):
            continue
        if bus("get-property", obj, DEVICE, "State") == 100:
            settings = bus("call", obj, DEVICE, "GetAppliedConnection", "u", "0")[0]
            if trusted(settings):
                yield dev


def main():
    exclude = sys.argv[1] if len(sys.argv) > 2 and sys.argv[2] in (
        "pre-up", "pre-down", "down", "sleep") else None
    with open("/run/ahimsa-lan.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rules = "flush set inet nixos-fw ahimsa_lan\n"
        try:
            devices = set(allowed(exclude))
        except (subprocess.SubprocessError, ValueError, KeyError, IndexError):
            devices = set()
        for dev in devices:
            rules += f'add element inet nixos-fw ahimsa_lan {{ "{dev}" timeout 45s }}\n'
        subprocess.run(["nft", "-f", "-"], input=rules, text=True, check=True)


if __name__ == "__main__":
    main()
