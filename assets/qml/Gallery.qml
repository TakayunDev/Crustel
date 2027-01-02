// SPDX-FileCopyrightText: 2026 Crustel contributors
// SPDX-License-Identifier: Apache-2.0
import QtQuick

Item {
    id: root
    property bool dark: false
    property color ink: dark ? "#d9def1" : "#343c57"
    property color accent: dark ? "#a3acff" : "#5048d5"
    property real scroll: Math.max(0, list.contentY - list.originY)
    property int zoom: pageData.zoom
    readonly property int columns: Math.max(1, Math.floor((list.width + 14) / (188 + zoom * 28)))
    readonly property real cell: (list.width - (columns - 1) * 12) / columns
    property real initialPosition: -1
    property bool collapsed: false
    property string scrollDate: ""
    property int dateIndex: -1
    property bool skipping: false
    Timer { id: fastScroll; interval: 95; onTriggered: root.skipping = false }
    property real lastY: 0
    NumberAnimation {
        id: wheelMotion
        target: list
        property: "contentY"
        duration: 155
        easing.type: Easing.OutQuad
    }
    function scrollWheel(steps) {
        const base = wheelMotion.running && (wheelMotion.to - list.contentY) * steps < 0
                   ? wheelMotion.to : list.contentY
        wheelMotion.stop()
        list.cancelFlick()
        wheelMotion.to = list.originY + Math.max(0, Math.min(track.range, base - list.originY - steps * 100))
        wheelMotion.start()
    }
    function updateScrollDate() {
        const row = list.itemAt(1, list.contentY + 0.5)
        if (!row) {
            if (dateTimeout.running || track.pressed || list.moving)
                retryDate.restart()
            return
        }
        if (dateIndex !== row.modelData.start) {
            dateIndex = row.modelData.start
            scrollDate = gallerySource.photoDate(dateIndex)
        }
    }
    Timer { id: retryDate; interval: 32; onTriggered: root.updateScrollDate() }
    Timer { id: dateTimeout; interval: 1100 }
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
    property int layoutColumns: 0
    onColumnsChanged: relayout.restart()
    Timer {
        id: relayout
        interval: 80
        onTriggered: {
            if (root.layoutColumns === root.columns) return
            wheelMotion.stop()
            let position = root.anchor()
            root.initialPosition = -1
            root.layoutColumns = root.columns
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
        anchors.rightMargin: track.width
        clip: true
        cacheBuffer: 280
        reuseItems: true
        boundsBehavior: Flickable.StopAtBounds
        onContentYChanged: {
            if (Math.abs(contentY - root.lastY) > root.cell * 0.55) {
                root.skipping = true
                fastScroll.restart()
            }
            root.lastY = contentY
            dateTimeout.restart()
            Qt.callLater(root.updateScrollDate)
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
            property bool pooled: false
            ListView.onPooled: pooled = true
            ListView.onReused: pooled = false
            width: list.width
            height: pictures.height + pictures.y + 12
            Text {
                text: line.modelData.day
                y: 5
                visible: text !== ""
                font.pixelSize: 17
                font.weight: Font.DemiBold
                color: root.ink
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
                        property bool liked: !root.skipping && gallerySource.liked(number)
                        HoverHandler { id: photoHover; enabled: !list.moving && !track.pressed && !wheelMotion.running }
                        scale: photoHover.hovered ? 1.025 : 1
                        Behavior on scale { NumberAnimation { duration: 150 } }
                        Art {
                            anchors.fill: parent
                            id: photo
                            key: String(tile.number)
                            radius: 13
                            tint: root.dark ? "#29344c" : "#c4cbe1"
                            property int sourceIndex: line.pooled || root.skipping ? -1 : tile.number
                            property int requested: -1
                            artwork.visible: requested === tile.number
                            property bool initialized: false
                            function refresh() {
                                if (sourceIndex < 0 || sourceIndex === requested) return
                                requested = sourceIndex
                                gallerySource.request(artwork, sourceIndex, list.moving || track.pressed)
                            }
                            Component.onCompleted: { initialized = true; refresh() }
                            onSourceIndexChanged: if (initialized) refresh()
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
                                    text: photoHover.hovered ? mouse.caption : ""
                                    textFormat: Text.PlainText
                                    elide: Text.ElideMiddle
                                    color: "white"
                                    font.pixelSize: 12
                                }
                            }
                            Hit {
                                id: mouse
                                key: String(tile.number)
                                caption: root.skipping ? "" : gallerySource.name(tile.number)
                                onSelected: (route, mode) => root.action(route, mode)
                            }
                            Rectangle {
                                anchors { left: parent.left; top: parent.top; margins: 9 }
                                radius: 8; width: similarLabel.implicitWidth + 16; height: 32
                                color: "#bd12162e"
                                visible: photoHover.hovered || similarHit.containsMouse || similarHit.activeFocus
                                Text { id: similarLabel; anchors.centerIn: parent; text: tile.width >= 220 ? pageData.similar : "⌕"; color: "white"; font.pixelSize: tile.width >= 220 ? 12 : 22 }
                                Hit {
                                    id: similarHit; caption: pageData.similar
                                    onSelected: root.action(String(tile.number), 5)
                                }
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
                                    onSelected: {
                                        gallerySource.favorite(tile.number)
                                        tile.liked = Qt.binding(() => !root.skipping && gallerySource.liked(tile.number))
                                        pop.restart()
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    Rectangle {
        anchors.right: track.left
        anchors.top: parent.top
        anchors.margins: 12
        width: dateLabel.implicitWidth + 28
        height: dateLabel.implicitHeight + 16
        radius: height / 2
        color: "#e51b2030"
        opacity: root.scrollDate && (dateTimeout.running || track.pressed || list.moving) ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 120 } }
        Text {
            id: dateLabel
            anchors.centerIn: parent
            text: root.scrollDate
            color: "white"
            font.pixelSize: 16
            font.weight: Font.DemiBold
        }
    }
    MouseArea {
        id: track
        anchors.right: parent.right
        width: 20
        height: parent.height
        visible: range > 0
        hoverEnabled: true
        preventStealing: true
        readonly property real range: Math.max(0, list.contentHeight - list.height)
        readonly property real travel: height - thumb.height
        property real offset
        function seek(y) {
            if (travel <= 0) return
            const fraction = Math.max(0, Math.min(1, (y - offset) / travel))
            list.contentY = list.originY + fraction * range
        }
        onPressed: mouse => {
            wheelMotion.stop()
            list.cancelFlick()
            root.updateScrollDate()
            const delta = mouse.y - thumb.y
            offset = delta >= 0 && delta <= thumb.height ? delta : thumb.height / 2
            seek(mouse.y)
        }
        onReleased: dateTimeout.restart()
        onPositionChanged: mouse => { if (pressed) seek(mouse.y) }
        Rectangle {
            id: thumb
            objectName: "galleryScrollThumb"
            anchors.horizontalCenter: parent.horizontalCenter
            width: track.containsMouse || track.pressed ? 14 : 10
            radius: width / 2
            color: track.pressed ? root.accent : "#929ab5"
            height: Math.min(track.height, Math.max(48, list.visibleArea.heightRatio * track.height))
            y: track.range > 0 ? track.travel * Math.min(1, root.scroll / track.range) : 0
        }
    }
}
