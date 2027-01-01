// SPDX-FileCopyrightText: 2026 Crustel contributors
// SPDX-License-Identifier: Apache-2.0
import QtQuick

Item {
    id: root
    property bool dark: false
    property real scroll: Math.max(0, list.contentY - list.originY)
    property int zoom: pageData.zoom
    readonly property int columns: Math.max(1, Math.floor((width + 14) / (188 + zoom * 28)))
    readonly property real cell: (width - (columns - 1) * 12) / columns
    property real initialPosition: -1
    property bool collapsed: false
    signal action(string key, int mode)
    signal compact(bool value)
    // ListView estimates pixel offsets for variable-height rows. Keep the photo and
    // fraction of its row instead, including while a new layout is still pending.
    function anchor() {
        if (initialPosition >= 0)
            return initialPosition
        let row = list.itemAt(1, list.contentY + 0.5)
        if (!row)
            return 0
        return row.modelData.start + Math.max(0, Math.min(0.999, (list.contentY - row.y) / row.height))
    }
    function restore(position) {
        list.forceLayout()
        if (!list.count || !position)
            return
        let low = 0
        let high = list.count
        while (low + 1 < high) {
            let mid = Math.floor((low + high) / 2)
            if (list.model[mid].start <= position)
                low = mid
            else
                high = mid
        }
        list.positionViewAtIndex(low, ListView.Beginning)
        let row = list.itemAtIndex(low)
        if (row)
            list.contentY = row.y + (position - Math.floor(position)) * row.height
        list.returnToBounds()
    }
    onColumnsChanged: relayout.restart()
    Timer {
        id: relayout
        interval: 80
        onTriggered: {
            let position = root.anchor()
            root.initialPosition = -1
            list.model = gallerySource.rows(root.columns)
            root.restore(position)
        }
    }
    WheelHandler {
        acceptedModifiers: Qt.ControlModifier
        onWheel: event => {
            root.zoom = Math.max(-3, Math.min(7, root.zoom + (event.angleDelta.y > 0 ? 1 : -1)))
            event.accepted = true
        }
    }
    ListView {
        id: list
        anchors.fill: parent
        clip: true
        cacheBuffer: 280
        boundsBehavior: Flickable.StopAtBounds
        onContentYChanged: {
            if (!root.collapsed && root.scroll > 130 && contentHeight > height + 380) {
                root.collapsed = true
                root.compact(true)
            } else if (root.collapsed && root.scroll < 5) {
                root.collapsed = false
                root.compact(false)
            }
        }
        delegate: Item {
            id: line
            required property var modelData
            width: list.width
            height: pictures.height + pictures.y + 12
            Text {
                text: line.modelData.day
                y: 5
                visible: text !== ""
                font.pixelSize: 17
                font.weight: Font.DemiBold
                color: root.dark ? "#d9def1" : "#343c57"
            }
            Row {
                id: pictures
                y: line.modelData.day ? 41 : 0
                spacing: 12
                Repeater {
                    model: line.modelData.count
                    delegate: Item {
                        id: tile
                        required property int index
                        readonly property int number: line.modelData.start + index
                        width: root.cell
                        height: Math.max(94, width * 0.72)
                        property bool liked: gallerySource.liked(number)
                        HoverHandler { id: photoHover }
                        scale: photoHover.hovered ? 1.025 : 1
                        Behavior on scale { NumberAnimation { duration: 150 } }
                        Art {
                            anchors.fill: parent
                            id: photo
                            key: String(tile.number)
                            radius: 13
                            tint: root.dark ? "#29344c" : "#c4cbe1"
                            Component.onCompleted: gallerySource.request(photo.artwork, tile.number)
                            Rectangle {
                                anchors.fill: parent
                                radius: parent.radius
                                opacity: photoHover.hovered ? 1 : 0
                                Behavior on opacity { NumberAnimation { duration: 140 } }
                                gradient: Gradient {
                                    GradientStop { position: 0.35; color: "#00000000" }
                                    GradientStop { position: 1; color: "#b3131935" }
                                }
                                Text {
                                    anchors { bottom: parent.bottom; left: parent.left; right: parent.right; margins: 12 }
                                    text: mouse.caption
                                    textFormat: Text.PlainText
                                    elide: Text.ElideMiddle
                                    color: "white"
                                    font.pixelSize: 12
                                }
                            }
                            Hit {
                                id: mouse
                                key: String(tile.number)
                                caption: gallerySource.name(tile.number)
                                onSelected: (route, mode) => root.action(route, mode)
                            }
                            Rectangle {
                                anchors { right: parent.right; top: parent.top; margins: 9 }
                                radius: 16; width: 32; height: 32
                                color: "#8a12162e"
                                opacity: photoHover.hovered || heart.containsMouse || tile.liked ? 1 : 0.35
                                Text {
                                    anchors.centerIn: parent
                                    text: tile.liked ? "♥" : "♡"
                                    color: tile.liked ? "#ff7897" : "white"
                                    font.pixelSize: 20
                                    id: symbol
                                    SequentialAnimation {
                                        id: pop
                                        NumberAnimation { target: symbol; property: "scale"; to: 1.35; duration: 100 }
                                        NumberAnimation { target: symbol; property: "scale"; to: 1; duration: 160 }
                                    }
                                }
                                Hit {
                                    id: heart; caption: pageData.favorite
                                    onSelected: { tile.liked = gallerySource.favorite(tile.number); pop.restart() }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    HoverHandler { id: hover }
    Rectangle {
        anchors.right: parent.right
        width: 6; radius: 3
        color: "#929ab5"
        opacity: (hover.hovered || list.moving) && list.contentHeight > list.height ? 0.8 : 0
        Behavior on opacity { NumberAnimation { duration: 150 } }
        height: list.visibleArea.heightRatio * root.height
        y: list.visibleArea.yPosition * root.height
        MouseArea {
            anchors.fill: parent
            property real last
            onPressed: mouse => last = mouse.y
            onPositionChanged: mouse => {
                if (pressed) {
                    list.contentY = list.originY + Math.max(0, Math.min(list.contentHeight - list.height,
                          root.scroll + (mouse.y - last) * list.contentHeight / list.height))
                }
            }
        }
    }
}
