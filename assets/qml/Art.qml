// SPDX-FileCopyrightText: 2026 Crustel contributors
// SPDX-License-Identifier: Apache-2.0
import QtQuick
import Crustel 1.0

Rectangle {
    id: frame
    property alias artwork: picture
    property string key
    property int resolution: 480
    property bool hovered: false
    property color tint: "#445187"
    color: tint
    radius: 18
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop { position: 0; color: Qt.darker(frame.tint, 1.12) }
        GradientStop { position: 1; color: Qt.lighter(frame.tint, 1.35) }
    }
    Artwork {
        id: picture
        anchors.fill: parent
        property string artKey: frame.key
        property int resolution: frame.resolution
        property bool ready: false
        radius: frame.radius
        opacity: ready ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 260 } }
    }
    Rectangle {
        anchors.fill: parent
        radius: parent.radius
        color: "white"
        opacity: frame.hovered ? 0.09 : 0
        Behavior on opacity { NumberAnimation { duration: 160 } }
    }
}
