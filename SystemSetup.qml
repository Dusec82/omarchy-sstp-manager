import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons

ColumnLayout {
  id: page
  required property var strings
  required property var info
  readonly property var stateInfo: info.groups ? info : ({versions: {}, groups: {}, missing: []})
  required property string version
  required property string errorText
  required property bool busy
  required property bool vpnActive
  property bool confirming: false
  signal requested(string action)
  onVisibleChanged: confirming = false
  onVpnActiveChanged: confirming = false
  spacing: Style.space(5)

  component Line: VpnText {
    Layout.fillWidth: true
    Layout.minimumWidth: 0
  }
  component Entry: RowLayout {
    id: entry
    required property string label
    required property string value
    property bool warning: false
    Layout.fillWidth: true
    Line { text: entry.label }
    VpnText {
      text: entry.value
      color: entry.warning ? Commons.Color.urgent : Commons.Color.accent
    }
  }
  Entry { label: page.strings.t("system"); value: page.version }
  Line { visible: !!text; text: page.errorText; color: Commons.Color.urgent }
  ColumnLayout {
    Layout.fillWidth: true
    visible: !!page.info.groups
    spacing: Style.space(4)
    Repeater {
      model: page.info.groups ? ["python", "sstp-client", "ppp", "libsecret"] : []
      delegate: Entry {
        required property string modelData
        label: modelData
        warning: !!page.stateInfo.missing.includes(modelData)
        value: warning ? page.strings.t("missing") : page.stateInfo.versions[modelData] || page.strings.t("ready")
      }
    }
    Repeater {
      model: page.info.groups ? ["helper", "hooks", "policy"] : []
      delegate: Entry {
        required property string modelData
        label: page.strings.t(modelData)
        warning: page.stateInfo.groups[modelData] !== "ready"
        value: page.strings.t(page.stateInfo.groups[modelData] || "missing")
      }
    }
    Entry {
      label: "Secret Service"
      warning: page.stateInfo.secrets !== "ready"
      value: page.strings.t(page.stateInfo.secrets || "unavailable")
    }
    Entry {
      label: "systemd-resolved"
      warning: !page.stateInfo.resolved
      value: page.strings.t(warning ? "inactive" : "ready")
    }
    Line { visible: page.stateInfo.secrets !== "ready"; text: page.strings.t("unlockHint") }
    Line { visible: !page.stateInfo.resolved; text: page.strings.t("dnsHint") }
    Line { visible: !page.stateInfo.pkexec; text: page.strings.t("noPolkit") }
    Line { visible: page.vpnActive; text: page.strings.t("idleHint") }
    Line {
      visible: !!page.stateInfo.needsSetup
      text: page.strings.t("setupHint") + (page.stateInfo.missing.length ? " " + page.strings.t("packages").arg(page.info.missing.join(", ")) : "")
    }
    VpnButton {
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      visible: !!page.stateInfo.needsSetup && !page.confirming
      selected: true
      enabled: !page.busy && !page.vpnActive && !!page.stateInfo.pkexec
      text: page.strings.t(page.stateInfo.installed ? "updateSystem" : "finishSetup")
      onClicked: page.requested("install")
    }
    Line { visible: page.confirming; text: page.strings.t("removeHint") }
  }
  RowLayout {
    Layout.fillWidth: true
    VpnButton {
      enabled: !page.busy
      text: page.strings.t(page.confirming ? "cancel" : "recheck")
      onClicked: {
        if (page.confirming) page.confirming = false
        else page.requested("check")
      }
    }
    VpnButton {
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      visible: !!page.stateInfo.installed
      enabled: !page.busy && !page.vpnActive && !!page.stateInfo.pkexec
      danger: true
      text: page.strings.t(page.confirming ? "removeNow" : "removeSystem")
      onClicked: {
        if (page.confirming) {
          page.confirming = false
          page.requested("uninstall")
        } else page.confirming = true
      }
    }
  }
}
