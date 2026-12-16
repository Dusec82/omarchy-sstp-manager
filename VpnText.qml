import QtQuick
import qs.Commons
import qs.Commons as Commons

Text {
  LayoutMirroring.enabled: false
  textFormat: Text.PlainText
  font.family: Style.font.family
  font.pixelSize: Style.font.body
  color: Commons.Color.popups.text
  wrapMode: Text.Wrap
  verticalAlignment: Text.AlignVCenter
}
