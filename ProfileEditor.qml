import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Backend.js" as Backend

ColumnLayout {
  id: editor
  required property var profile
  required property var strings
  required property bool busy
  required property bool canTest
  property int tab: 0
  property bool full: profile.routeMode === "full"
  property bool custom: (profile.dnsServers || []).length > 0
  property string problem: ""
  signal saveRequested(var data)
  signal cancelled()
  signal testRequested()
  signal resetScroll()
  spacing: Style.space(10)
  onTabChanged: resetScroll()

  function save() {
    problem = ""
    if (!nameField.text.trim() || !server.text.trim() || !user.text.trim() || (!password.text && !profile.hasPassword)) {
      tab = 0
      problem = strings.t("required")
      return
    }
    if ((!full && (networks.problem || !networks.combined.length))
        || (custom && (servers.problem || domains.problem || !servers.combined.length || !domains.combined.length))) {
      tab = 1
      problem = strings.t("networkError")
      return
    }
    var data = Object.assign({}, profile, {
      id: profile.id || Backend.profileId(), name: nameField.text.trim(), server: server.text.trim(),
      port: 443, username: user.text, password: password.text,
      routeMode: full ? "full" : "split", routes: full ? networks.values : networks.combined,
      dnsServers: custom ? servers.combined : [], dnsDomains: custom ? domains.combined : [],
      certWarn: cert.value, tlsExt: tls.value, saveServerRoute: preserve.value,
      debugLogging: debug.value, caCert: ca.text.trim(),
      pppOptions: options.text.split(",").map(v => v.trim()).filter(v => v.length > 0)
    })
    saveRequested(data)
  }

  component Setting: RowLayout {
    id: setting
    required property string label
    property bool value: false
    Layout.fillWidth: true
    VpnText { Layout.fillWidth: true; Layout.minimumWidth: 0; text: setting.label }
    ToggleSwitch {
      checked: setting.value
      Accessible.name: setting.label
      onToggled: setting.value = !setting.value
    }
  }

  RowLayout {
    Layout.fillWidth: true
    VpnButton { text: "←"; hint: editor.strings.t("cancel"); enabled: !editor.busy; onClicked: editor.cancelled() }
    VpnText {
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      font.pixelSize: Style.font.heading
      font.bold: true
      text: editor.strings.t(editor.profile.id ? "edit" : "new")
    }
    VpnButton { selected: true; text: editor.strings.t("save"); enabled: !editor.busy; onClicked: editor.save() }
  }
  RowLayout {
    Layout.fillWidth: true
    spacing: Style.space(2)
    Repeater {
      model: ["general", "network", "advanced"]
      delegate: VpnButton {
        required property int index
        required property string modelData
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        text: editor.strings.t(modelData)
        selected: editor.tab === index
        onClicked: editor.tab = index
      }
    }
  }
  ColumnLayout {
    Layout.fillWidth: true
    visible: editor.tab === 0
    spacing: Style.space(6)
    VpnText { text: editor.strings.t("name") }
    VpnField { id: nameField; maximumLength: 80; text: editor.profile.name || ""; placeholderText: editor.strings.t("work") }
    VpnText { text: editor.strings.t("server") }
    VpnField { id: server; maximumLength: 253; text: editor.profile.server || ""; placeholderText: "vpn.example.org" }
    VpnText { text: editor.strings.t("user") }
    VpnField { id: user; maximumLength: 256; text: editor.profile.username || "" }
    VpnText { text: editor.strings.t("password") }
    RowLayout {
      Layout.fillWidth: true
      VpnField {
        id: password
        maximumLength: 1024
        echoMode: reveal.selected ? TextInput.Normal : TextInput.Password
        placeholderText: editor.profile.hasPassword ? editor.strings.t("keep") : ""
      }
      VpnButton {
        id: reveal
        text: selected ? "󰈉" : "󰈈"
        hint: editor.strings.t(selected ? "hide" : "show")
        onClicked: selected = !selected
      }
    }
    VpnButton {
      visible: !!editor.profile.id
      text: editor.strings.t("testSaved")
      enabled: editor.canTest && !!editor.profile.hasPassword && !editor.busy
      onClicked: editor.testRequested()
    }
  }
  ColumnLayout {
    Layout.fillWidth: true
    visible: editor.tab === 1
    spacing: Style.space(10)
    VpnText { text: editor.strings.t("routing"); font.bold: true }
    RowLayout {
      Layout.fillWidth: true
      VpnButton { Layout.fillWidth: true; Layout.minimumWidth: 0; text: editor.strings.t("split"); selected: !editor.full; onClicked: editor.full = false }
      VpnButton { Layout.fillWidth: true; Layout.minimumWidth: 0; text: editor.strings.t("full"); selected: editor.full; onClicked: editor.full = true }
    }
    VpnTokens {
      id: networks
      visible: !editor.full
      strings: editor.strings
      kind: "network"
      title: strings.t("networks")
      example: "10.20.0.0/16, 192.168.1.0/24"
      values: editor.profile.routes || []
    }
    RowLayout {
      Layout.fillWidth: true
      VpnText { Layout.fillWidth: true; text: editor.strings.t("custom"); font.bold: true }
      ToggleSwitch { checked: editor.custom; onToggled: editor.custom = !editor.custom }
    }
    VpnTokens {
      id: servers
      visible: editor.custom
      strings: editor.strings
      kind: "dns"
      title: strings.t("dns")
      example: "10.20.0.2, 10.20.0.3"
      values: editor.profile.dnsServers || []
    }
    VpnTokens {
      id: domains
      visible: editor.custom
      strings: editor.strings
      kind: "domain"
      title: strings.t("domains")
      example: "office.example.org"
      values: editor.profile.dnsDomains || []
    }
    VpnText { Layout.fillWidth: true; visible: editor.custom; opacity: 0.72; text: editor.strings.t("scope") }
  }
  ColumnLayout {
    Layout.fillWidth: true
    visible: editor.tab === 2
    VpnText { text: editor.strings.t("security"); font.bold: true; color: Commons.Color.accent }
    Setting { id: cert; label: editor.strings.t("cert"); value: !!editor.profile.certWarn }
    Setting { id: tls; label: editor.strings.t("tls"); value: !!editor.profile.tlsExt }
    VpnText { text: editor.strings.t("ca") }
    VpnField { id: ca; text: editor.profile.caCert || ""; placeholderText: "/etc/ssl/…" }
    VpnText { Layout.topMargin: Style.space(8); text: editor.strings.t("connection"); font.bold: true; color: Commons.Color.accent }
    Setting { id: preserve; label: editor.strings.t("preserve"); value: editor.profile.saveServerRoute !== false }
    Setting { id: debug; label: editor.strings.t("debug"); value: !!editor.profile.debugLogging }
    VpnText { text: editor.strings.t("options") }
    VpnField { id: options; text: (editor.profile.pppOptions || []).join(", ") }
  }
  VpnText { Layout.fillWidth: true; visible: !!text; text: editor.problem; color: Commons.Color.urgent }
}
