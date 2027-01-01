// SPDX-FileCopyrightText: 2026 Crustel contributors
// SPDX-License-Identifier: Apache-2.0
import QtQuick

Item {
    id: root
    property bool dark: false
    property bool compact: false
    property string section: pageData.section
    readonly property color ink: dark ? "#f1f3f9" : "#182033"
    readonly property color muted: dark ? "#abb4cd" : "#596580"
    readonly property color accent: dark ? "#a3acff" : "#534bd2"
    readonly property color background: dark ? "#10121a" : "#f7f8fc"
    signal action(string key, int mode)
    signal renamed(string text)
    implicitHeight: tabs.y + tabs.height
    function editName() {
        field.text = pageData.name
        field.visible = true
        field.forceActiveFocus()
        field.selectAll()
    }
    Art {
        id: cover
        width: root.width
        height: root.compact ? 4 : Math.max(128, Math.min(222, root.width * 0.17))
        Behavior on height { NumberAnimation { duration: 170; easing.type: Easing.OutCubic } }
        key: "cover"
        radius: 22
        resolution: 1600
        Hit { caption: pageData.title; key: "photo"; onSelected: (route, mode) => root.action(route, mode) }
        Rectangle {
            visible: parent.height > 80
            anchors { right: parent.right; bottom: parent.bottom; margins: 16 }
            width: change.width + 28; height: 33; radius: 17
            color: "#a014162c"
            Text { id: change; anchors.centerIn: parent; text: pageData.change; color: "white"; font.pixelSize: 13 }
            Hit { key: "cover"; caption: change.text; onSelected: (route, mode) => root.action(route, mode) }
        }
    }
    Rectangle {
        id: avatar
        x: 24
        y: Math.max(8, cover.height - 46)
        width: root.compact ? 64 : 116
        height: width
        radius: width / 2
        color: root.background
        Art {
            anchors.fill: parent
            anchors.margins: 5
            radius: width / 2
            key: "portrait"
            hovered: iconTap.containsMouse
            Hit {
                id: iconTap
                key: "portrait"; caption: pageData.icon
                onSelected: (route, mode) => root.action(route, mode)
            }
        }
    }
    Item {
        id: details
        x: avatar.x + avatar.width + 18
        y: cover.height + 10
        width: Math.max(160, actions.x - x - 12)
        height: 61
        Text {
            id: name
            text: pageData.title + "  ✎"
            font.pixelSize: 25; font.bold: true
            color: nameTap.containsMouse ? root.accent : root.ink
            visible: !field.visible
            width: parent.width
            elide: Text.ElideRight
            textFormat: Text.PlainText
            Hit { id: nameTap; caption: pageData.title; onSelected: root.editName() }
        }
        TextInput {
            id: field
            objectName: "profileName"
            visible: false
            width: parent.width
            color: root.ink
            font.pixelSize: 25
            font.bold: true
            maximumLength: 80
            selectByMouse: true
            selectionColor: root.accent
            onActiveFocusChanged: if (!activeFocus) visible = false
            onAccepted: { visible = false; root.renamed(text) }
            Keys.onEscapePressed: visible = false
            Rectangle { y: parent.height; width: parent.width; height: 2; color: root.accent }
        }
        Text {
            y: 38
            width: parent.width
            text: pageData.details
            elide: Text.ElideRight
            color: root.muted
            font.pixelSize: 14
        }
    }
    Row {
        id: actions
        anchors.right: parent.right
        y: details.y + 9
        spacing: 12
        Repeater {
            model: [pageData.manage, "•••"]
            delegate: Rectangle {
                required property int index
                required property string modelData
                radius: 19
                height: 38
                width: actionText.width + 32
                color: index ? (root.dark ? "#252a40" : "#e9ebf8") : "#5853db"
                Text { id: actionText; anchors.centerIn: parent; text: modelData; color: index ? root.ink : "white"; font.pixelSize: 14 }
                Hit {
                    key: index ? "more" : "manage"; caption: modelData
                    onSelected: (route, mode) => root.action(route, mode)
                }
            }
        }
    }
    Rectangle { y: tabs.y + tabs.height - 1; height: 1; width: parent.width; color: root.dark ? "#35394a" : "#e2e5f1" }
    Flow {
        id: tabs
        x: 10
        y: details.y + details.height + 10
        width: parent.width - 20
        spacing: Math.max(10, Math.min(34, root.width / 35))
        Repeater {
            model: pageData.sections
            delegate: Item {
                required property var modelData
                readonly property bool merge: modelData.id === "merge_person"
                readonly property bool selected: modelData.id === root.section
                width: tabText.width + (merge ? 32 : 10)
                height: 46
                Rectangle {
                    visible: parent.merge
                    anchors.centerIn: parent
                    width: parent.width
                    height: 36
                    radius: 18
                    border.color: root.accent
                    color: parent.selected || tabTap.containsMouse ? root.accent
                          : (root.dark ? "#282b48" : "#eeedff")
                }
                Text {
                    id: tabText
                    text: modelData.label
                    anchors.centerIn: parent
                    color: parent.merge ? (parent.selected || tabTap.containsMouse ? root.background : root.accent)
                                        : (parent.selected || tabTap.containsMouse ? root.accent : root.muted)
                    font.pixelSize: 15; font.weight: Font.DemiBold
                }
                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width; height: 3; radius: 1.5; color: root.accent
                    visible: parent.selected && !parent.merge
                }
                Hit { id: tabTap; key: modelData.id; caption: tabText.text
                      onSelected: (route, mode) => root.action(route, mode) }
            }
        }
    }
}
