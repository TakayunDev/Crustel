// SPDX-FileCopyrightText: 2026 Crustel contributors
// SPDX-License-Identifier: Apache-2.0
import QtQuick

Item {
    id: root
    property bool dark: false
    property var selection: []
    readonly property color ink: dark ? "#f1f3f9" : "#182033"
    readonly property color muted: dark ? "#abb4cd" : "#596580"
    readonly property color accent: dark ? "#a3acff" : "#534bd2"
    signal action(string key, int mode)
    signal renamed(int group, string text)
    implicitHeight: 129
    Flickable {
        id: strip
        anchors.fill: parent
        clip: true
        contentWidth: faces.width
        contentHeight: height
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.HorizontalFlick
        WheelHandler {
            onWheel: event => {
                let delta = event.pixelDelta.x || event.pixelDelta.y || event.angleDelta.x || event.angleDelta.y
                strip.contentX = Math.max(0, Math.min(strip.contentWidth - strip.width, strip.contentX - delta))
            }
        }
        Row {
            id: faces
            spacing: 6
            Repeater {
                model: pageData.entries
                delegate: Item {
                    required property var modelData
                    readonly property bool checked: modelData.all ? !root.selection.length : root.selection.includes(modelData.group)
                    width: 106
                    height: 118
                    Rectangle {
                        id: ring
                        anchors.horizontalCenter: parent.horizontalCenter
                        y: 4; radius: 34; width: 68; height: 68
                        border.color: parent.checked ? root.accent : "transparent"
                        border.width: 3
                        color: "transparent"
                        scale: tap.containsMouse ? 1.05 : 1
                        Behavior on scale { NumberAnimation { duration: 130 } }
                        Art {
                            anchors.fill: parent; anchors.margins: 5
                            radius: width / 2; key: modelData.id
                            resolution: 160
                            tint: "#615be2"
                            Text { visible: modelData.all; anchors.centerIn: parent; text: "▦"; font.pixelSize: 27; color: "white" }
                        }
                        Hit { id: tap; key: modelData.id; caption: modelData.label
                              onSelected: (route, mode) => root.action(route, mode) }
                    }
                    Text {
                        visible: !input.visible
                        y: 76; width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        rightPadding: modelData.editable ? 18 : 0
                        text: modelData.label
                        Text {
                            visible: modelData.editable
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            text: "✎"
                            font.pixelSize: 17
                            color: root.accent
                        }
                        textFormat: Text.PlainText
                        font.pixelSize: 14; font.weight: Font.DemiBold
                        color: parent.checked || edit.containsMouse ? root.accent : root.ink
                        elide: Text.ElideRight
                        Hit {
                            id: edit; caption: modelData.label
                            onSelected: {
                                if (!modelData.editable) { root.action(modelData.id, 0); return }
                                input.text = modelData.alias
                                input.visible = true
                                input.forceActiveFocus()
                                input.selectAll()
                            }
                        }
                    }
                    TextInput {
                        id: input
                        y: 76; width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        visible: false; selectByMouse: true
                        font.pixelSize: 14; color: root.ink
                        onActiveFocusChanged: if (!activeFocus) visible = false
                        onAccepted: { visible = false; root.renamed(modelData.group, text) }
                        Keys.onEscapePressed: visible = false
                        Rectangle { y: parent.height; width: parent.width; height: 2; color: root.accent }
                    }
                    Text {
                        y: 98; anchors.horizontalCenter: parent.horizontalCenter; text: modelData.count
                        font.pixelSize: 12; color: root.muted
                        Hit { key: modelData.id; caption: parent.text; onSelected: (route, mode) => root.action(route, mode) }
                    }
                }
            }
        }
    }
    Rectangle {
        anchors.bottom: parent.bottom
        height: 4; radius: 2
        color: root.accent
        opacity: strip.contentWidth > strip.width ? 0.42 : 0
        width: strip.visibleArea.widthRatio * strip.width
        x: strip.visibleArea.xPosition * strip.width
    }
}
