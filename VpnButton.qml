import QtQuick
import QtQuick.Controls.Basic as C
import qs.Commons
import qs.Commons as Commons

C.Button {
  id: control
  property bool selected: false
  property bool danger: false
  property bool alignLeft: false
  property string hint: ""
  readonly property color ink: danger ? Commons.Color.urgent : selected ? Commons.Color.accent : Commons.Color.popups.text
  hoverEnabled: true
  opacity: enabled ? 1 : 0.45
  padding: Style.space(8)
  implicitHeight: Math.max(Style.space(34), implicitContentHeight + 2 * padding)
  Accessible.name: hint || text
  C.ToolTip.visible: hovered && hint.length > 0
  C.ToolTip.delay: 450
  C.ToolTip.text: hint
  contentItem: VpnText {
    text: control.text
    color: control.ink
    font.bold: control.selected
    horizontalAlignment: control.alignLeft ? Text.AlignLeft : Text.AlignHCenter
    wrapMode: Text.NoWrap
    elide: Text.ElideRight
  }
  background: Rectangle {
    radius: Math.min(Style.cornerRadius, Style.space(8))
    color: Qt.alpha(control.ink, control.down ? 0.24 : control.hovered ? 0.16 : control.selected ? 0.11 : 0)
    border.color: control.visualFocus ? Commons.Color.accent : "transparent"
  }
}
