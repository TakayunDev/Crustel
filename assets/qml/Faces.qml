// SPDX-FileCopyrightText: 2026 Crustel contributors
// SPDX-License-Identifier: Apache-2.0
import QtQuick

Item {
    id: root
    property bool dark: false
    property var selection: []
    property color ink: dark ? "#f1f3f9" : "#182033"
    property color muted: dark ? "#abb4cd" : "#596580"
    property color accent: dark ? "#a3acff" : "#534bd2"
    property color primary: "#5853db"
    property color selectedInk: "white"
    property color tile: dark ? "#151920" : "#f0f3f8"
    readonly property color selectedTint: Qt.rgba(primary.r, primary.g, primary.b, 0.15)
    signal action(string key, int mode)
    signal renamed(int group, string text)
    readonly property int columns: Math.max(1, Math.floor((width - 16) / 112))
    readonly property string selectedNames: pageData.entries.filter(entry => root.selection.includes(entry.group)).map(entry => entry.label).join(" · ")
    implicitHeight: Math.min(3, Math.max(1, Math.ceil(pageData.entries.length / columns))) * 124 + (selectedNames ? 26 : 0)
    signal requestArt(var item)
    GridView {
        id: strip
        anchors.fill: parent
        anchors.rightMargin: 16
        anchors.topMargin: root.selectedNames ? 26 : 0
        clip: true
        cellWidth: width / root.columns
        cellHeight: 124
        cacheBuffer: 124
        boundsBehavior: Flickable.StopAtBounds
        model: pageData.entries
        delegate: Item {
            required property var modelData
            objectName: "faceChip_" + modelData.id
            readonly property bool checked: modelData.all ? !root.selection.length : root.selection.includes(modelData.group)
            readonly property bool showEditIcon: modelData.editable && !(modelData.alias && modelData.alias.trim())
            width: strip.cellWidth - 6
            height: 118
            Rectangle {
                anchors.fill: parent
                radius: 10
                color: parent.checked ? root.selectedTint : "transparent"
            }
            Rectangle {
                id: ring
                anchors.horizontalCenter: parent.horizontalCenter
                y: 4; radius: 34; width: 68; height: 68
                border.color: parent.checked ? root.primary : "transparent"
                border.width: 2
                color: "transparent"
                scale: tap.containsMouse ? 1.05 : 1
                Behavior on scale { NumberAnimation { duration: 130 } }
                Art {
                    anchors.fill: parent; anchors.margins: 5
                    radius: width / 2; key: modelData.id
                    resolution: 160
                    Component.onCompleted: root.requestArt(artwork)
                    tint: "#615be2"
                    Text { visible: modelData.all; anchors.centerIn: parent; text: "▦"; font.pixelSize: 27; color: "white" }
                }
                Rectangle {
                    visible: ring.parent.checked
                    anchors.right: parent.right; anchors.top: parent.top
                    width: 20; height: 20; radius: 10
                    color: root.primary
                    border.color: root.tile; border.width: 1
                    Text { anchors.centerIn: parent; text: "✓"; color: root.selectedInk; font.bold: true }
                }
                Hit { id: tap; key: modelData.id; caption: modelData.label
                      onSelected: (route, mode) => root.action(route, mode) }
            }
            Text {
                objectName: "faceNameLabel"
                visible: !input.visible
                y: 76; width: parent.width
                horizontalAlignment: Text.AlignHCenter
                rightPadding: parent.showEditIcon ? 18 : 0
                text: modelData.label
                Text {
                    visible: parent.parent.showEditIcon
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    text: "✎"
                    font.pixelSize: 17
                    color: root.accent
                }
                textFormat: Text.PlainText
                font.pixelSize: 14; font.weight: Font.DemiBold
                color: edit.containsMouse ? root.accent : root.ink
                elide: Text.ElideRight
                Hit {
                    id: edit; objectName: "faceNameEdit"; caption: modelData.label
                    onSelected: (route, mode) => {
                        if (!modelData.editable || mode !== 0) { root.action(modelData.id, mode); return }
                        input.text = modelData.alias
                        input.visible = true
                        input.forceActiveFocus()
                        input.selectAll()
                    }
                }
            }
            TextInput {
                id: input
                objectName: "faceNameInput"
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
    MouseArea {
        id: track
        objectName: "faceScrollBar"
        anchors.right: root.right
        anchors.top: strip.top
        anchors.bottom: root.bottom
        width: 16
        hoverEnabled: true
        preventStealing: true
        visible: range > 0
        readonly property real range: Math.max(0, strip.contentHeight - strip.height)
        readonly property real travel: height - thumb.height
        property real offset
        function seek(y) {
            if (travel > 0)
                strip.contentY = strip.originY + Math.max(0, Math.min(1, (y - offset) / travel)) * range
        }
        onPressed: mouse => {
            strip.cancelFlick()
            const delta = mouse.y - thumb.y
            offset = delta >= 0 && delta <= thumb.height ? delta : thumb.height / 2
            seek(mouse.y)
        }
        onPositionChanged: mouse => { if (pressed) seek(mouse.y) }
        Rectangle {
            id: thumb
            anchors.horizontalCenter: parent.horizontalCenter
            width: track.pressed || track.containsMouse ? 12 : 8
            radius: width / 2
            color: root.accent
            opacity: track.pressed || track.containsMouse ? 1 : 0.55
            height: Math.min(track.height, Math.max(32, strip.visibleArea.heightRatio * track.height))
            y: track.range > 0 ? track.travel * Math.max(0, Math.min(1, (strip.contentY - strip.originY) / track.range)) : 0
        }
    }
    Text {
        visible: root.selectedNames !== ""
        width: root.width - 16
        height: 26
        font.pixelSize: 14
        font.weight: Font.DemiBold
        color: root.muted
        elide: Text.ElideRight
        text: "✓ " + root.selection.length + "  ·  " + root.selectedNames
        textFormat: Text.PlainText
    }
}
