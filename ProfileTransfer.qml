import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons

ColumnLayout {
  id: transfer
  required property var strings
  required property bool busy
  required property bool hasProfiles
  required property string action
  required property string path
  signal changed(string mode, string filePath)
  signal browse(string command, string filePath)
  property string feedback: ""
  property bool error: false
  signal requested(string command, string filename)
  spacing: Style.space(4)

  function choose(command) {
    feedback = ""
    changed(action === command ? "" : command, command === "export" ? "~/sstp-profiles-" + Qt.formatDateTime(new Date(), "yyyyMMdd-hhmmss") + ".json" : "")
  }
  function result(text, failed) {
    feedback = text
    error = failed
    if (!failed) changed("", "")
  }

  RowLayout {
    Layout.fillWidth: true
    VpnButton {
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      selected: transfer.action === "import"
      enabled: !transfer.busy
      text: transfer.strings.t("importProfiles")
      onClicked: transfer.choose("import")
    }
    VpnButton {
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      selected: transfer.action === "export"
      enabled: transfer.hasProfiles && !transfer.busy
      text: transfer.strings.t("exportProfiles")
      onClicked: transfer.choose("export")
    }
  }
  ColumnLayout {
    visible: !!transfer.action
    Layout.fillWidth: true
    VpnText {
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      text: transfer.strings.t(transfer.action === "import" ? "importHint" : "exportHint")
      font.pixelSize: Style.font.bodySmall
    }
    RowLayout {
      Layout.fillWidth: true
      VpnField {
        id: filename
        text: transfer.path
        onTextEdited: transfer.changed(transfer.action, text)
        Layout.minimumWidth: 0
        placeholderText: "~/sstp-profiles.json"
        enabled: !transfer.busy
      }
      VpnButton {
        text: "…"
        hint: transfer.strings.t("browse")
        enabled: !transfer.busy
        onClicked: transfer.browse(transfer.action, filename.text)
      }
    }
    VpnButton {
      Layout.fillWidth: true
      enabled: !transfer.busy && !!filename.text.trim()
      selected: true
      text: transfer.strings.t(transfer.action === "import" ? "doImport" : "doExport")
      onClicked: transfer.requested(transfer.action, filename.text.trim())
    }
  }
  VpnText {
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    visible: !!text
    text: transfer.feedback
    color: transfer.error ? Commons.Color.urgent : Commons.Color.accent
  }
}
