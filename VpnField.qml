import QtQuick
import QtQuick.Controls.Basic as C
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons

C.TextField {
  id: field
  Layout.fillWidth: true
  Layout.minimumWidth: 0
  property bool invalid: false
  font.family: Style.font.family
  font.pixelSize: Style.font.body
  padding: Style.space(10)
  color: Commons.Color.popups.text
  placeholderTextColor: Qt.alpha(color, 0.58)
  selectionColor: Commons.Color.accent
  selectedTextColor: Commons.Color.background
  background: Rectangle {
    radius: Math.min(Style.cornerRadius, Style.space(7))
    color: Qt.alpha(field.color, 0.045)
    border.color: field.invalid ? Commons.Color.urgent : field.activeFocus ? Commons.Color.accent : Qt.alpha(field.color, 0.24)
  }
}
