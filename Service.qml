import QtQuick
import qs.Commons as Commons
import Quickshell
import Quickshell.Io

Item {
  id: root
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }
  property var manifest: ({})
  property string omarchyPath: ""
  property var shell: null
  property string pluginDir: Quickshell.env("HOME") + "/.config/omarchy/plugins/" + String(manifest.id || "org.dusec.sstp-manager")
  property var vpnStatus: null
  property bool polling: false
  property bool refreshPending: false
  property double lastUpdate: 0

  // A command may finish while an older sample is still being collected.
  // Discard that sample and coalesce all forced refreshes into one new read.
  function refresh(force) {
    if (polling) {
      if (force) refreshPending = true
      return
    }
    if (!force && lastUpdate && Date.now() - lastUpdate < 1000) return
    nextPoll.stop()
    polling = true
    statusProcess.running = true
  }
  function publish(status) {
    var previous = vpnStatus
    vpnStatus = status
    lastUpdate = Date.now()
    if (!previous || (previous.state === status.state && previous.profileId === status.profileId)) return
    if (!["connected", "disconnected", "error"].includes(status.state)) return
    var title = strings.t(status.state + "Title")
    var body = String(status.message || status.profileName || previous.profileName || title).replace(/[<>]/g, "").slice(0, 240)
    Quickshell.execDetached([(omarchyPath || "/usr/share/omarchy") + "/bin/omarchy-notification-send", title, body])
  }
  Component.onCompleted: refresh(true)
  Timer {
    id: nextPoll
    interval: root.vpnStatus && root.vpnStatus.state === "connecting" ? 1500 : 5000
    onTriggered: root.refresh(true)
  }
  Process {
    id: statusProcess
    command: ["python3", root.pluginDir + "/scripts/backend.py", "status"]
    stdout: StdioCollector { id: output; waitForEnd: true }
    onExited: function(code) {
      root.polling = false
      if (root.refreshPending) {
        root.refreshPending = false
        Qt.callLater(() => root.refresh(true))
        return
      }
      var status = null
      if (code === 0) {
        try { status = JSON.parse(output.text) } catch (_) {}
      }
      if (status && ["connected", "connecting", "disconnected", "error"].includes(status.state)) {
        root.publish(status)
      } else {
        console.warn("SSTP Manager: status check failed", code)
      }
      nextPoll.restart()
    }
  }
}
