import QtQuick
import QtQuick.Controls.Basic as C
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Backend.js" as Backend

Panel {
  id: root
  moduleName: "org.dusec.sstp-manager"
  ipcTarget: "org.dusec.sstp-manager"
  property var manifest: ({})
  property string omarchyPath: ""
  property var shell: null
  property var profiles: []
  // The built-in bar injects its scoped shell through bar, the standalone panel directly.
  readonly property var pluginShell: shell || (bar ? bar.shell : null)
  readonly property var monitor: pluginShell ? pluginShell.serviceFor("org.dusec.sstp-manager") : null
  readonly property bool monitorReady: !!monitor && !!monitor.vpnStatus
  readonly property var activeStatus: monitorReady ? monitor.vpnStatus : ({state: "disconnected"})
  onMonitorReadyChanged: if (monitorReady) console.debug("SSTP Manager: shared status ready", shell ? "panel" : "bar")
  property bool wasConnecting: false
  property string previousProfile: ""
  onActiveStatusChanged: {
    if (!monitorReady) return
    if (activeStatus.state !== "connected" || activeStatus.profileId !== previousProfile) {
      report = null
      details = false
    }
    previousProfile = activeStatus.profileId || ""
    if (operation === "connect" || operation === "disconnect") return
    if ((startingId || wasConnecting) && activeStatus.state === "disconnected") {
      failed = true
      message = trCatalog.t("connectFailed")
    }
    startingId = ""
    wasConnecting = activeStatus.state === "connecting"
  }
  property var draft: null
  property string menuId: ""
  property bool confirming: false
  property bool toolsOpen: false
  property string transferAction: ""
  property string transferPath: ""
  property bool returningFromPicker: false
  property bool pickerFailed: false
  signal transferResult(string feedback, bool error)
  readonly property bool retryPending: !!monitor && !!monitor.retryPending
  readonly property bool retryRunning: !!monitor && !!monitor.retryRunning
  function selectFile(action, path) {
    var args = ["/usr/bin/env", "/usr/bin/zenity", "--file-selection", "--file-filter=JSON | *.json"]
    if (action === "export")
      args.push("--save", "--filename=" + path.replace(/^~\//, Quickshell.env("HOME") + "/"))
    returningFromPicker = true
    root.close()
    picker.command = args
    picker.running = true
  }
  Process {
    id: picker
    stdout: StdioCollector { id: picked; waitForEnd: true }
    stderr: StdioCollector {}
    onExited: function(code) {
      root.pickerFailed = code !== 0 && code !== 1
      if (code === 0 && picked.text.trim()) root.transferPath = picked.text.trim()
      root.toolsOpen = true
      root.returningFromPicker = false
      root.open()
    }
  }
  property var systemInfo: null
  property string setupError: ""
  property string setupAction: ""
  readonly property bool modifying: setupAction === "install" || setupAction === "uninstall"
  readonly property bool needsSetup: (systemInfo && systemInfo.needsSetup) || !!setupError
  property bool details: false
  property bool showLog: false
  property var logRows: []
  property string logJson: ""
  property bool listPending: false
  property var queuedAction: null
  property int nowSeconds: Math.floor(Date.now() / 1000)
  Timer {
    running: root.opened && (root.connected || root.retryPending)
    interval: 1000
    repeat: true
    triggeredOnStart: true
    onTriggered: root.nowSeconds = Math.floor(Date.now() / 1000)
  }
  property var report: null
  property string message: ""
  property bool failed: false
  property string operation: ""
  property string pendingInput: ""
  property string startingId: ""
  readonly property bool connected: activeStatus.state === "connected"
  readonly property bool connecting: activeStatus.state === "connecting" || startingId !== ""
  readonly property bool activeVpn: connected || connecting
  readonly property string activeId: startingId || activeStatus.profileId || ""
  readonly property bool busy: retryRunning || !!queuedAction || (operation !== "" && operation !== "logs")
  readonly property string pluginDir: Quickshell.env("HOME") + "/.config/omarchy/plugins/" + String(manifest.id || moduleName)
  readonly property color ink: Commons.Color.popups.text
  readonly property color accentInk: Commons.Color.accent
  readonly property color muted: Qt.alpha(ink, 0.7)
  implicitWidth: barButton.implicitWidth
  implicitHeight: barButton.implicitHeight
  Commons.Translations { id: trCatalog; directory: Qt.resolvedUrl("i18n") }

  function setup(action) {
    if (setupAction || (action !== "check" && (activeVpn || busy))) return
    if (action !== "check" && monitor) monitor.cancelRetry()
    setupAction = action
    setupError = ""
    if (action === "check") {
      installer.command = ["/bin/sh", pluginDir + "/scripts/check.sh"]
    } else {
      showLog = false
      menuId = ""
      installer.command = ["/usr/bin/pkexec", "--disable-internal-agent", "/usr/bin/python3", "-I", pluginDir + "/scripts/setup.py", action]
    }
    installer.running = true
  }
  Process {
    id: installer
    stdout: StdioCollector { id: setupOutput; waitForEnd: true }
    stderr: StdioCollector { id: setupErrors; waitForEnd: true }
    onExited: function(code) {
      var action = root.setupAction
      root.setupAction = ""
      if (action === "check") {
        try {
          if (code !== 0) throw new Error()
          root.systemInfo = JSON.parse(setupOutput.text)
        } catch (_) {
          root.systemInfo = null
          root.setupError = code === 42 ? trCatalog.t("noPython") : String(setupErrors.text).trim().slice(-300) || trCatalog.t("error")
        }
        return
      }
      root.failed = code !== 0
      root.message = root.failed ? String(setupErrors.text).trim().slice(-300) || trCatalog.t("error")
                                 : trCatalog.t(action === "install" ? "setupDone" : "removed")
      root.setup("check")
      root.run("list")
    }
  }
  function edit(item) {
    menuId = ""
    message = ""
    toolsOpen = false
    showLog = false
    draft = item || {pppOptions: ["require-mschap-v2", "refuse-eap", "usepeerdns", "noauth"]}
  }
  function resumeWorker() {
    if (operation) return
    if (queuedAction) {
      var action = queuedAction
      queuedAction = null
      run(action.cmd, action.args, action.data)
    } else if (listPending) {
      run("list")
    }
  }
  function run(cmd, args, data) {
    if (monitor && (cmd === "connect" || cmd === "disconnect" || cmd === "test"
          || (args && args[0] === monitor.armedId && ["delete", "revoke", "set-retry"].includes(cmd)))) {
      monitor.cancelRetry()
    }
    // Reading the log must not disable controls or swallow a click.
    if (operation || queuedAction) {
      if (cmd === "list") listPending = true
      else if (!busy && cmd !== "logs") queuedAction = {cmd: cmd, args: args, data: data}
      return
    }
    if (cmd === "list") listPending = false
    if (cmd !== "logs" && cmd !== "list") {
      message = ""
      failed = false
    }
    if (cmd === "save" && monitor && draft && draft.id === monitor.armedId) monitor.cancelRetry()
    if (cmd === "connect") startingId = args[0]
    if (cmd === "disconnect" || cmd === "connect") report = null
    operation = cmd
    pendingInput = data || ""
    worker.command = ["python3", pluginDir + "/scripts/backend.py", cmd].concat(args || [])
    worker.running = true
  }
  function copyValue(value) {
    Quickshell.execDetached(["wl-copy", "--", value])
    failed = false
    message = trCatalog.t("copied")
  }
  onMenuIdChanged: confirming = false
  onOpenedChanged: {
    if (opened) {
      setup("check")
      run("list")
    } else {
      menuId = ""
      toolsOpen = false
      if (!returningFromPicker) {
        transferAction = ""
        transferPath = ""
        pickerFailed = false
      }
      showLog = false
      report = null
      draft = null
      message = ""
    }
  }
  Process {
    id: worker
    stdinEnabled: true
    stdout: StdioCollector { id: output; waitForEnd: true }
    stderr: StdioCollector { id: errors; waitForEnd: true }
    onStarted: {
      if (root.operation === "save") {
        write(root.pendingInput)
        root.pendingInput = ""
      }
    }
    onExited: function(code) {
      var cmd = root.operation
      var result = String(output.text || "").trim()
      var error = String(errors.text || "").trim()
      root.operation = ""
      if (root.queuedAction || root.listPending) Qt.callLater(root.resumeWorker)
      root.pendingInput = ""
      if (code !== 0) {
        if (cmd === "connect") root.startingId = ""
        try { error = JSON.parse(error).error || error } catch (_) {}
        if (cmd === "import" || cmd === "export") {
          root.transferResult(trCatalog.t(error, trCatalog.t("invalidBundle")), true)
          return
        }
        root.failed = true
        root.message = error === "retryApproval" ? trCatalog.t("retryApproval")
          : error.startsWith("Secret Service operation failed") ? trCatalog.t("keyringFailed")
          : error.startsWith("Secret Service unavailable") ? trCatalog.t("keyringUnavailable")
          : error || trCatalog.t("error")
        return
      }
      try {
        if (cmd === "import" || cmd === "export") {
          var summary = JSON.parse(result)
          root.transferResult(cmd === "export" ? trCatalog.t("exported").arg(summary.count).arg(summary.path)
                            : trCatalog.t("imported").arg(summary.count).arg(summary.skipped), false)
          if (cmd === "import") root.run("list")
        } else if (cmd === "set-retry") {
          if (root.monitor) {
            root.monitor.ignoredSession = ""
            root.monitor.refresh(true)
          }
          root.run("list")
        } else if (cmd === "list") {
          root.profiles = JSON.parse(result)
          if (root.monitor) root.monitor.refresh(false)
        } else if (cmd === "logs" || cmd === "clear-logs") {
          var json = cmd === "logs" ? result : "[]"
          if (root.logJson !== json) {
            root.logRows = JSON.parse(json)
            root.logJson = json
          }
        }
        else if (cmd === "diagnostics") root.report = JSON.parse(result)
        else if (cmd === "test") {
          root.failed = /failed/i.test(result)
          root.message = result
        } else if (cmd === "connect" || cmd === "disconnect") {
          if (cmd === "disconnect") {
            root.wasConnecting = false
            root.startingId = ""
          }
          if (root.monitor) root.monitor.refresh(true)
        } else {
          root.draft = null
          root.menuId = ""
          root.run("list")
        }
      } catch (_) {
        root.failed = true
        root.message = trCatalog.t("error")
      }
    }
  }
  Timer { interval: 2500; repeat: true; running: root.opened && root.showLog; onTriggered: root.run("logs") }

  BarIconButton {
    id: barButton
    text: root.connected ? "󰌾" : "󰌿"
    active: root.activeVpn
    activeColor: root.accentInk
    foreground: root.barForeground
    tooltipText: root.connected ? Backend.safeDisplay(root.activeStatus.profileName, 80) + " · " + (root.activeStatus.ip || "") : trCatalog.t(root.connecting ? "connecting" : "offline")
    onPressed: function(buttonCode) { if (buttonCode === Qt.LeftButton) root.toggle() }
  }

  component Divider: Rectangle {
    Layout.fillWidth: true
    implicitHeight: 1
    color: Qt.alpha(Commons.Color.popups.text, 0.15)
  }
  component Datum: RowLayout {
    id: datum
    required property string label
    required property string value
    Layout.fillWidth: true
    VpnText { text: datum.label; color: root.muted }
    VpnText { Layout.fillWidth: true; Layout.minimumWidth: 0; horizontalAlignment: Text.AlignRight; text: datum.value }
  }
  component ActionRow: VpnButton {
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    alignLeft: true
  }

  KeyboardPanel {
    id: popup
    anchorItem: barButton
    owner: root
    bar: root.bar
    open: root.opened
    contentWidth: popup.fittedContentWidth(Style.space(420))
    contentHeight: popup.fittedContentHeight(popup.loadedContentHeight, Style.space(640))
    content: PanelKeyCatcher {
      anchors.fill: parent
      blocked: true
      implicitHeight: body.implicitHeight + Style.space(24)
      Keys.onEscapePressed: {
        if (root.menuId) root.menuId = ""
        else if (root.draft) root.draft = null
        else root.close()
      }
      C.ScrollView {
        id: scroll
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth
        contentHeight: body.implicitHeight + Style.space(24)
        C.ScrollBar.horizontal.policy: C.ScrollBar.AlwaysOff
        ColumnLayout {
          id: body
          x: Style.space(12)
          y: Style.space(12)
          width: Math.max(0, scroll.availableWidth - Style.space(24))
          spacing: Style.space(7)
          Loader {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            active: !!root.draft
            visible: active
            onActiveChanged: scroll.contentItem.contentY = 0
            sourceComponent: ProfileEditor {
              profile: root.draft || ({})
              strings: trCatalog
              busy: root.busy
              canTest: !root.activeVpn
              onResetScroll: scroll.contentItem.contentY = 0
              onCancelled: { root.draft = null; root.message = "" }
              onTestRequested: root.run("test", [profile.id])
              onSaveRequested: data => root.run("save", [], JSON.stringify({id: data.id, profile: data}) + "\n")
            }
          }
          ColumnLayout {
            visible: !root.draft
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: Style.space(6)
            RowLayout {
              Layout.fillWidth: true
              VpnText {
                text: root.connected ? "󰌾" : "󰌿"
                color: root.activeVpn ? root.accentInk : root.muted
                font.pixelSize: Style.font.displayLarge
              }
              ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: Style.space(3)
                VpnText { text: "SSTP Manager"; font.bold: true; font.pixelSize: Style.font.heading }
                VpnText {
                  Layout.fillWidth: true
                  Layout.minimumWidth: 0
                  color: root.activeVpn ? root.accentInk : root.muted
                  text: root.connected ? trCatalog.t("online") + " · " + root.activeStatus.ip + " · " + Backend.elapsedSince(root.activeStatus.since, root.nowSeconds)
                    : trCatalog.t(root.connecting ? "connecting" : "offline")
                }
              }
              C.BusyIndicator { visible: running; running: !!root.setupAction || root.connecting || root.operation === "test"; implicitWidth: Style.space(24); implicitHeight: implicitWidth }
              VpnButton { enabled: !root.modifying; text: "＋"; hint: trCatalog.t("new"); onClicked: root.edit(null) }
              VpnButton { text: "󰒓"; hint: trCatalog.t("tools"); selected: root.toolsOpen; onClicked: { root.toolsOpen = !root.toolsOpen; root.menuId = ""; if (root.toolsOpen) root.setup("check") } }
            }
            RowLayout {
              visible: root.toolsOpen
              VpnButton { text: trCatalog.t("refresh"); enabled: !root.busy; onClicked: root.run("list") }
              VpnButton {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: trCatalog.t("path")
                onClicked: root.copyValue(Quickshell.env("HOME") + "/.config/omarchy/sstp-manager/profiles")
              }
            }
            ProfileTransfer {
              id: transfer
              visible: root.toolsOpen
              Layout.fillWidth: true
              Layout.minimumWidth: 0
              strings: trCatalog
              busy: root.busy || root.modifying || picker.running
              hasProfiles: root.profiles.length > 0
              action: root.transferAction
              path: root.transferPath
              onChanged: (mode, filePath) => { root.transferAction = mode; root.transferPath = filePath }
              onBrowse: (mode, filePath) => root.selectFile(mode, filePath)
              onRequested: (command, filename) => root.run(command, [filename])
              Component.onCompleted: if (root.pickerFailed) transfer.result(trCatalog.t("noPicker"), true)
              Connections {
                target: root
                function onTransferResult(feedback, error) { transfer.result(feedback, error) }
              }
            }
            Divider {}
            SystemSetup {
              Layout.fillWidth: true
              Layout.minimumWidth: 0
              visible: root.toolsOpen || root.needsSetup || root.modifying
              strings: trCatalog
              info: root.systemInfo || ({})
              errorText: root.setupError
              version: String(root.manifest.version || "")
              busy: !!root.setupAction || root.busy
              vpnActive: root.activeVpn
              onRequested: action => root.setup(action)
            }
            Divider { visible: root.toolsOpen || root.needsSetup }
            RowLayout {
              visible: root.retryPending
              Layout.fillWidth: true
              VpnText {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: !root.retryPending ? "" : root.retryRunning ? trCatalog.t("retryNow")
                      : trCatalog.t("retryIn").arg(Math.max(0, Math.ceil(root.monitor.retryAt / 1000) - root.nowSeconds))
              }
              VpnButton { text: trCatalog.t("cancel"); enabled: !root.retryRunning; onClicked: root.monitor.cancelRetry() }
            }
            VpnText { text: trCatalog.t("profiles").toUpperCase(); font.pixelSize: Style.font.bodySmall; font.bold: true; color: root.muted; Layout.topMargin: Style.space(5) }
            ActionRow { visible: !root.profiles.length; enabled: !root.modifying; text: trCatalog.t("new"); selected: true; onClicked: root.edit(null) }
            Repeater {
              model: root.profiles
              delegate: ColumnLayout {
                id: row
                required property var modelData
                readonly property bool current: root.activeVpn && root.activeId === modelData.id
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: Style.space(2)
                Rectangle {
                  Layout.fillWidth: true
                  Layout.minimumWidth: 0
                  implicitHeight: line.implicitHeight + Style.space(12)
                  radius: Math.min(Style.cornerRadius, Style.space(8))
                  color: row.current ? Qt.alpha(root.accentInk, 0.1) : hover.hovered ? Qt.alpha(root.ink, 0.06) : "transparent"
                  HoverHandler { id: hover }
                  RowLayout {
                    id: line
                    anchors.fill: parent
                    anchors.margins: Style.space(6)
                    spacing: Style.space(8)
                    VpnText { text: row.current ? "●" : "○"; color: row.current ? root.accentInk : root.muted }
                    ColumnLayout {
                      Layout.fillWidth: true
                      Layout.minimumWidth: 0
                      spacing: Style.space(3)
                      VpnText {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: row.modelData.name
                        font.bold: true
                        font.pixelSize: Style.font.title
                        wrapMode: Text.NoWrap
                        elide: Text.ElideRight
                        color: row.current ? root.accentInk : root.ink
                      }
                      VpnText {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: row.modelData.server + (row.modelData.autoReconnect ? "  ↻" : "")
                        color: root.muted
                        wrapMode: Text.NoWrap
                        elide: Text.ElideMiddle
                      }
                    }
                    ToggleSwitch {
                      checked: row.current
                      enabled: root.monitorReady && !root.modifying && (row.current || (!root.activeVpn && !root.needsSetup))
                      opacity: enabled ? 1 : 0.4
                      busy: root.busy || !!root.startingId
                      Accessible.name: row.modelData.name
                      onToggled: {
                        root.menuId = ""
                        if (!row.current && !row.modelData.hasPassword) root.edit(row.modelData)
                        else root.run(row.current ? "disconnect" : "connect", [row.modelData.id])
                      }
                    }
                    VpnButton {
                      text: "•••"
                      enabled: !root.modifying
                      hint: trCatalog.t("actions")
                      selected: root.menuId === row.modelData.id
                      onClicked: { root.menuId = selected ? "" : row.modelData.id; root.toolsOpen = false }
                    }
                  }
                }
                ColumnLayout {
                  visible: root.menuId === row.modelData.id
                  Layout.fillWidth: true
                  Layout.leftMargin: Style.space(18)
                  spacing: 0
                  enabled: !root.busy
                  ActionRow { visible: !root.confirming; text: "󰏫   " + trCatalog.t("edit"); onClicked: root.edit(row.modelData) }
                  ActionRow { visible: !root.confirming; text: "󰆏   " + trCatalog.t("duplicate"); onClicked: root.run("duplicate", [row.modelData.id, Backend.profileId()]) }
                  ActionRow { visible: !root.confirming; enabled: !root.activeVpn && !!row.modelData.hasPassword; text: "󰒍   " + trCatalog.t("test"); onClicked: root.run("test", [row.modelData.id]) }
                  RowLayout {
                    visible: !root.confirming
                    Layout.fillWidth: true
                    VpnText {
                      Layout.fillWidth: true
                      Layout.minimumWidth: 0
                      Layout.leftMargin: Style.space(8)
                      text: trCatalog.t("quick")
                    }
                    ToggleSwitch {
                      checked: !!row.modelData.quick
                      enabled: !!row.modelData.hasPassword && row.modelData.quickAvailable && (!row.modelData.caCert || checked)
                      opacity: enabled ? 1 : 0.4
                      Accessible.name: trCatalog.t("quick")
                      onToggled: root.run(checked ? "revoke" : "approve", [row.modelData.id])
                    }
                  }
                  VpnText {
                    visible: !root.confirming
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.leftMargin: Style.space(8)
                    Layout.bottomMargin: Style.space(6)
                    color: root.muted
                    font.pixelSize: Style.font.bodySmall
                    text: trCatalog.t(!row.modelData.quickAvailable ? "quickInstall" : row.modelData.caCert ? "quickCa" : "quickHint")
                  }
                  RowLayout {
                    visible: !root.confirming
                    Layout.fillWidth: true
                    Layout.leftMargin: Style.space(8)
                    VpnText { Layout.fillWidth: true; Layout.minimumWidth: 0; text: trCatalog.t("retryLabel") }
                    ToggleSwitch {
                      checked: !!row.modelData.autoReconnect
                      enabled: !!row.modelData.quick
                      opacity: enabled ? 1 : 0.4
                      Accessible.name: trCatalog.t("retryLabel")
                      onToggled: root.run("set-retry", [row.modelData.id, checked ? "off" : "on"])
                    }
                  }
                  VpnText {
                    visible: !root.confirming
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.leftMargin: Style.space(8)
                    color: root.muted
                    font.pixelSize: Style.font.bodySmall
                    text: trCatalog.t(row.modelData.quick ? "retryHint" : "retryApproval")
                  }
                  ActionRow { visible: !root.confirming; enabled: !row.current; danger: true; text: "󰆴   " + trCatalog.t("delete"); onClicked: root.confirming = true }
                  VpnText { visible: root.confirming; Layout.fillWidth: true; text: trCatalog.t("confirm").arg(row.modelData.name) }
                  RowLayout {
                    visible: root.confirming
                    VpnButton { text: trCatalog.t("cancel"); onClicked: root.confirming = false }
                    VpnButton { text: trCatalog.t("delete"); danger: true; enabled: !row.current; onClicked: root.run("delete", [row.modelData.id]) }
                  }
                }
              }
            }
            Divider {}
            VpnText {
              Layout.fillWidth: true
              visible: root.connected && !!text
              color: Commons.Color.urgent
              text: (root.activeStatus.dnsErrors || []).join("\n")
            }
            ActionRow {
              visible: root.connected
              text: (root.details ? "⌄   " : "›   ") + trCatalog.t("details")
              selected: root.details
              onClicked: root.details = !root.details
            }
            ColumnLayout {
              visible: root.connected && root.details
              Layout.fillWidth: true
              Layout.leftMargin: Style.space(12)
              Layout.rightMargin: Style.space(10)
              spacing: Style.space(8)
              RowLayout {
                Layout.fillWidth: true
                Datum { label: "IP"; value: root.activeStatus.ip || "—" }
                VpnButton { text: "󰆏"; hint: trCatalog.t("copy"); onClicked: root.copyValue(root.activeStatus.ip) }
              }
              Datum { label: trCatalog.t("interface"); value: root.activeStatus.pppInterface || "—" }
              Datum { label: trCatalog.t("routing"); value: trCatalog.t(root.activeStatus.routeMode === "full" ? "full" : "split") }
              Datum { label: "DNS"; value: (root.activeStatus.dns || []).join("\n") || "—" }
              Datum { label: trCatalog.t("domains"); value: (root.activeStatus.dnsDomains || []).join("\n") || "—" }
              Datum { label: trCatalog.t("received"); value: Backend.traffic(root.activeStatus.rxBytes) }
              Datum { label: trCatalog.t("sent"); value: Backend.traffic(root.activeStatus.txBytes) }
            }
            ActionRow {
              visible: root.connected
              enabled: !root.busy
              selected: !!root.report
              text: "⇄   " + trCatalog.t("check")
              onClicked: { if (root.report) root.report = null; else root.run("diagnostics") }
            }
            ColumnLayout {
              Layout.fillWidth: true
              visible: root.connected && !!root.report
              Layout.leftMargin: Style.space(12)
              Repeater {
                model: root.report ? [{network: trCatalog.t("internet"), interface: root.report.internetInterface, ok: root.report.internetOk, error: root.report.internetRouteError}].concat(root.report.routes || []) : []
                delegate: VpnText {
                  required property var modelData
                  Layout.fillWidth: true
                  color: modelData.ok ? root.accentInk : Commons.Color.urgent
                  text: (modelData.ok ? "✓ " : "× ") + modelData.network + " → " + (modelData.interface || "—") + " " + (modelData.error || "")
                }
              }
              VpnText { Layout.fillWidth: true; visible: !!text; color: Commons.Color.urgent; text: root.report ? root.report.routeErrors.join("\n") : "" }
            }
            RowLayout {
              Layout.fillWidth: true
              ActionRow {
                selected: root.showLog
                text: "≡   " + trCatalog.t("log")
                onClicked: { root.showLog = !root.showLog; if (root.showLog) root.run("logs") }
              }
              VpnButton { visible: root.showLog; enabled: !root.busy; text: trCatalog.t("clear"); onClicked: root.run("clear-logs") }
            }
            VpnLog {
              Layout.fillWidth: true
              Layout.minimumWidth: 0
              visible: root.showLog
              rows: root.logRows
              profiles: root.profiles
              strings: trCatalog
            }
          }
          VpnText {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            visible: !!text
            color: root.failed ? Commons.Color.urgent : root.accentInk
            text: root.operation === "test" ? trCatalog.t("testing") : root.message
          }
        }
      }
    }
  }
}
