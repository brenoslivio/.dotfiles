import Quickshell
import Quickshell.Io
import "Config.js" as Config

Scope {
    id: control
    property var status: null
    readonly property var profiles: status?.profiles ?? []
    readonly property string activeNames: profiles.filter(p => p.state === "activated").map(p => p.name).join(", ")
    readonly property string summary: {
        if (!status) return "Loading…"
        if (!status.available) return "NetworkManager unavailable"
        if (activeNames) return activeNames
        if (profiles.some(p => p.state === "activating")) return "Connecting…"
        return profiles.length ? "Disconnected" : "No saved VPNs"
    }
    Feed {
        command: Config.commands.vpnWatch
        onLine: data => control.status = JSON.parse(data)
        onExited: control.status = { available: false, profiles: [] }
    }

    property string error: ""
    property string pendingUuid: ""
    readonly property bool busy: action.running
    function toggle(profile) {
        if (busy || !status?.available) return
        const up = profile.state === "deactivated"
        if (!up && profile.state !== "activated") return
        error = ""
        pendingUuid = profile.uuid
        action.command = Config.commands.nmcli.concat(["--wait", "90", "connection",
            up ? "up" : "down", "uuid", profile.uuid])
        action.running = true
    }
    Process {
        id: action
        stderr: StdioCollector { id: errors }
        onExited: code => {
            if (code !== 0) control.error = errors.text.trim() || "NetworkManager could not change the VPN connection."
            control.pendingUuid = ""
        }
    }
}
