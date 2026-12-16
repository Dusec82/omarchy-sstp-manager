import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons
import "Backend.js" as Backend

ColumnLayout {
  id: tokens
  required property string title
  required property string kind
  required property string example
  required property var strings
  property var values: []
  readonly property var pending: entry.text.split(/[,\s]+/).filter(v => v.length > 0)
  readonly property var combined: values.concat(pending).filter((v, i, a) => a.indexOf(v) === i)
  readonly property int limit: kind === "dns" ? 8 : 32
  readonly property string problem: combined.length > limit ? strings.t("limit").arg(limit)
    : pending.some(v => !Backend.validToken(kind, v)) ? strings.t("invalid").arg(example) : ""
  Layout.fillWidth: true
  Layout.minimumWidth: 0
  spacing: Style.space(5)

  function add() {
    if (problem || !pending.length) return
    values = combined
    entry.clear()
  }

  VpnText { text: tokens.title; font.bold: true }
  Flow {
    id: chips
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    Layout.preferredHeight: implicitHeight
    visible: tokens.values.length > 0
    spacing: Style.space(4)
    Repeater {
      model: tokens.values
      delegate: VpnButton {
        required property int index
        required property string modelData
        width: Math.min(implicitWidth, chips.width)
        selected: true
        text: modelData + "  ×"
        hint: tokens.strings.t("remove").arg(modelData.replace(/[<>]/g, ""))
        onClicked: tokens.values = tokens.values.filter((_, i) => i !== index)
      }
    }
  }
  RowLayout {
    Layout.fillWidth: true
    VpnField {
      id: entry
      Accessible.name: tokens.title
      placeholderText: tokens.example
      invalid: tokens.problem !== ""
      onAccepted: tokens.add()
    }
    VpnButton {
      text: "＋"
      hint: tokens.strings.t("add")
      enabled: !tokens.problem && tokens.pending.length > 0
      onClicked: tokens.add()
    }
  }
  VpnText {
    Layout.fillWidth: true
    visible: text !== ""
    color: Commons.Color.urgent
    text: tokens.problem
  }
}
