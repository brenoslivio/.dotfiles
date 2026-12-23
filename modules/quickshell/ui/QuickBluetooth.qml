import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as Controls
import Quickshell
import Quickshell.Io
import "Palette.js" as Ink
import "Config.js" as Config

Column {
    id: page
    required property var adapter
    required property real availableHeight
    spacing: 6
    signal showPrompt()
    readonly property string adapterPath: adapter?.path ?? ""
    property string message: ""
    property string prompt: ""
    property string pairingName: ""
    readonly property bool listing: visible && !!adapter?.enabled
    readonly property var devices: listing ? adapter.devices.filter(d => d.paired || d.connected || discovery.running) : []
    Process {
        id: discovery
        onExited: code => {
            if (code === 1)
                page.message = "Couldn’t search for devices. Check Bluetooth and try again."
        }
    }
    function scan() {
        if (discovery.running) { discovery.running = false; return }
        message = ""
        discovery.command = Config.commands.bluetooth.concat(adapterPath)
        discovery.running = true
    }
    function cancel() {
        if (pairer.running) {
            pairer.write("null\n")
            page.message = "Pairing canceled"
        }
        page.prompt = ""
    }
    function answer(value) {
        pairer.write(JSON.stringify(value) + "\n")
        pin.clear()
        page.prompt = "progress"
    }
    onListingChanged: if (!listing) { discovery.running = false; cancel(); message = "" }
    onAdapterPathChanged: { discovery.running = false; cancel() }
    Process {
        id: pairer
        stdinEnabled: true
        stdout: SplitParser {
            onRead: data => {
                const result = JSON.parse(data)
                page.prompt = result.kind
                page.message = ["confirm", "input", "display"].includes(result.kind)
                    ? page.pairingName + " · " + result.message : result.message
                page.showPrompt()
                if (result.kind === "input") pin.forceActiveFocus()
            }
        }
        onExited: code => {
            if (code && page.prompt !== "error") page.message = "Pairing stopped. Try again."
            page.prompt = ""; pin.clear()
        }
    }
    Process {
        id: connection
        property string operation
        onExited: code => page.message = code === 0 ? "" : "Couldn’t " + operation + ". Check the device and try again."
    }
    function choose(d) {
        page.message = ""
        if (d.paired || d.connected) {
            connection.operation = d.connected ? "disconnect" : "connect"
            connection.command = Config.commands.bluetoothDevice.concat([d.dbusPath, "org.bluez.Device1", d.connected ? "Disconnect" : "Connect"])
            page.message = d.connected ? "Disconnecting…" : "Connecting…"
            connection.running = true
        } else {
            pairingName = d.name
            prompt = "progress"
            message = "Pairing with " + d.name + "…"
            pairer.command = Config.commands.bluetoothPair.concat(d.dbusPath)
            page.showPrompt()
            pairer.running = true
        }
    }
    QuickChoice {
        id: searchButton
        width: parent.width; visible: !!page.adapter?.enabled && !pairer.running
        text: discovery.running ? "Stop searching" : "Find devices"; trailing: discovery.running ? "×" : "+"
        onClicked: page.scan()
    }
    Text {
        id: status
        width: parent.width; visible: !!text; wrapMode: Text.Wrap; textFormat: Text.PlainText
        text: page.message || (!page.adapter?.enabled ? "Bluetooth is off"
            : !page.devices.length ? (discovery.running ? "Looking for nearby devices…" : "No paired devices") : "")
        color: Ink.muted
    }
    RowLayout {
        id: pairingControls
        width: parent.width; visible: pairer.running
        Controls.TextField {
            id: pin
            Layout.fillWidth: true; visible: page.prompt === "input"
            placeholderText: "PIN or passkey"; echoMode: TextInput.Password
            Accessible.name: placeholderText; color: Ink.text
            background: Rectangle { color: Ink.field; radius: 6; border.color: Ink.lavender }
            onAccepted: if (text) page.answer(text)
        }
        TaskButton {
            visible: ["input", "confirm"].includes(page.prompt)
            label: page.prompt === "confirm" ? "Confirm" : "Submit"
            enabled: page.prompt === "confirm" || !!pin.text
            onTriggered: page.answer(page.prompt === "input" ? pin.text : true)
        }
        TaskButton { label: "Cancel"; onTriggered: page.cancel() }
    }
    ListView {
        id: list
        width: page.width
        height: Math.min(contentHeight, Math.max(53, page.availableHeight
            - (searchButton.visible ? searchButton.height + page.spacing : 0)
            - (status.visible ? status.height + page.spacing : 0)
            - (pairingControls.visible ? pairingControls.height + page.spacing : 0)))
        clip: true; reuseItems: true; spacing: 6; boundsBehavior: Flickable.StopAtBounds
        model: ScriptModel { values: page.devices }
        Controls.ScrollBar.vertical: Controls.ScrollBar { id: scrollbar }
        delegate: QuickChoice {
            required property var modelData
            width: list.width - (list.contentHeight > list.height ? scrollbar.implicitWidth : 0)
            text: modelData?.name || modelData?.address || ""
            current: !!modelData?.connected; enabled: !!modelData && !pairer.running && !connection.running && !modelData.blocked
            detail: (current ? "Connected" : modelData?.paired ? "Paired" : "Nearby")
                + (modelData?.percentage != null ? " · " + modelData.percentage + "%" : "")
            trailing: current ? "Disconnect" : modelData?.paired ? "Connect" : "Pair"
            onClicked: page.choose(modelData)
        }
    }
}
