// SPDX-FileCopyrightText: 2026 Crustel contributors
// SPDX-License-Identifier: Apache-2.0
import QtQuick

MouseArea {
    id: hit
    anchors.fill: parent
    property string key
    property string caption
    signal selected(string route, int mode)
    cursorShape: Qt.PointingHandCursor
    hoverEnabled: true
    acceptedButtons: Qt.LeftButton | Qt.MiddleButton | Qt.RightButton
    activeFocusOnTab: true
    Accessible.role: Accessible.Button
    Accessible.name: caption
    Accessible.onPressAction: selected(key, 0)
    onClicked: mouse => selected(key, mouse.button === Qt.RightButton ? 4 :
                                mouse.button === Qt.MiddleButton ? 2 :
                                mouse.modifiers & Qt.ShiftModifier ? 3 :
                                mouse.modifiers & Qt.ControlModifier ? 1 : 0)
    Keys.onReturnPressed: selected(key, 0)
    Keys.onSpacePressed: selected(key, 0)
    Rectangle {
        anchors.fill: parent
        color: "transparent"
        radius: 16
        border.width: 2
        border.color: "#8786ff"
        visible: hit.activeFocus
    }
}
