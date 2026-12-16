import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import "Backend.js" as Backend

ColumnLayout {
  id: journal
  required property var rows
  required property var profiles
  required property var strings
  property bool detailed: false
  property bool errorsOnly: false
  property string copyStatus: ""
  readonly property var entries: formatRows()
  spacing: Style.space(5)

  function formatRows() {
    var result = []
    var last = null
    var names = {}
    for (var row of rows) {
      var text = strings.t("event_" + row.event, "")
      if (!text) continue
      var value = row.value
      if (["start", "testStart", "operationFailed", "keyring", "reapprove"].includes(row.event)) {
        var profile = profiles.find(p => p.id === value)
        value = profile ? Backend.safeDisplay(profile.name, 80).replace(/[\r\n\t]/g, " ") : value
        names[row.session] = value
      }
      if ((!detailed && row.detail) || (errorsOnly && row.level !== "ERROR")) continue
      var date = new Date(row.time * 1000)
      var title = ""
      if (last !== row.session) {
        title = Qt.formatDateTime(date, "dd.MM  hh:mm:ss") + (names[row.session] ? "   ·   " + names[row.session] : "")
        last = row.session
      }
      result.push({title: title, clock: Qt.formatDateTime(date, "hh:mm:ss"), level: row.level,
                   text: text.includes("%1") ? text.arg(value) : text})
    }
    return result
  }

  Process {
    id: clipboard
    command: ["wl-copy"]
    stdinEnabled: true
    onStarted: {
      write(journal.entries.map(e => (e.title ? "— " + e.title + " —\n" : "") + e.clock + "  " + e.level + "  " + e.text).join("\n"))
      stdinEnabled = false
    }
    onExited: function(code) {
      journal.copyStatus = journal.strings.t(code === 0 ? "copied" : "error")
      resetStatus.restart()
    }
  }
  Timer { id: resetStatus; interval: 1800; onTriggered: journal.copyStatus = "" }
  RowLayout {
    Layout.fillWidth: true
    spacing: Style.space(2)
    VpnButton {
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      text: journal.strings.t(journal.detailed ? "logDetailed" : "logNormal") + " ⇄"
      selected: journal.detailed
      onClicked: journal.detailed = !journal.detailed
    }
    VpnButton {
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      text: journal.strings.t("onlyErrors")
      selected: journal.errorsOnly
      onClicked: journal.errorsOnly = !journal.errorsOnly
    }
    VpnButton {
      text: "󰆏"
      hint: journal.strings.t("copyLog")
      enabled: journal.entries.length > 0 && !clipboard.running
      onClicked: { clipboard.stdinEnabled = true; clipboard.running = true }
    }
  }
  VpnText {
    Layout.fillWidth: true
    visible: !!text
    text: journal.copyStatus || (journal.entries.length ? "" : journal.strings.t(journal.errorsOnly ? "noErrors" : "emptyLog"))
  }
  ListView {
    id: list
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    Layout.preferredHeight: Style.space(220)
    visible: count > 0
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    C.ScrollBar.vertical: C.ScrollBar {}
    spacing: Style.space(6)
    model: journal.entries
    onModelChanged: Qt.callLater(() => list.positionViewAtEnd())
    onVisibleChanged: if (visible) Qt.callLater(() => list.positionViewAtEnd())
    delegate: ColumnLayout {
      id: item
      required property var modelData
      width: Math.max(0, list.width - Style.space(12))
      spacing: Style.space(4)
      VpnText {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Layout.topMargin: Style.space(6)
        visible: !!text
        text: item.modelData.title
        color: Commons.Color.accent
        font.bold: true
      }
      RowLayout {
        Layout.fillWidth: true
        spacing: Style.space(8)
        VpnText {
          Layout.alignment: Qt.AlignTop
          text: item.modelData.clock
          font.pixelSize: Style.font.bodySmall
          color: Qt.alpha(Commons.Color.popups.text, 0.7)
        }
        VpnText {
          Layout.alignment: Qt.AlignTop
          Layout.preferredWidth: Style.space(48)
          text: item.modelData.level
          font.pixelSize: Style.font.bodySmall
          font.bold: true
          color: text === "ERROR" ? Commons.Color.urgent : text === "WARN" ? Commons.Color.warning
                : text === "OK" ? "#73bf89" : "#71aceb"
        }
        VpnText {
          Layout.fillWidth: true
          Layout.minimumWidth: 0
          text: item.modelData.text
          font.pixelSize: Style.font.bodySmall
        }
      }
    }
  }
}
