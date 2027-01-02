// SPDX-FileCopyrightText: 2026 Crustel contributors
// SPDX-License-Identifier: Apache-2.0
import QtQuick

Rectangle {
    id: root
    property var player: slideshow
    property bool full: false
    property bool windowMode: false
    property bool compact: false
    property bool editing: false
    property color cornerColor: "#ffffff"
    readonly property var slideState: player.state
    readonly property var photo: slideState.photo
    readonly property var media: player.mediaInfo
    property int activeBuffer: 0
    property bool controlsVisible: true
    property string clockText: Qt.formatTime(new Date(), "HH:mm")
    color: full ? "black" : "#24293b"
    radius: full ? 0 : 26
    clip: true
    focus: full
    width: 800; height: 360

    function updatePhoto() {
        const url = photo.url
        if (url === String(front.source)) { activeBuffer = 0; return }
        if (url === String(back.source)) { activeBuffer = 1; return }
        const target = activeBuffer === 0 ? back : front
        target.source = url
        if (!url) activeBuffer = target === front ? 0 : 1
    }
    onPhotoChanged: updatePhoto()
    Component.onCompleted: updatePhoto()
    Image {
        id: front
        anchors.fill: parent
        asynchronous: true; autoTransform: true
        sourceSize.width: root.full ? Math.max(1920, root.width) : 1600
        sourceSize.height: root.full ? Math.max(1080, root.height) : 1600
        fillMode: root.full && slideState.fit ? Image.PreserveAspectFit : Image.PreserveAspectCrop
        opacity: root.activeBuffer === 0 && status === Image.Ready ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 380 } }
        onStatusChanged: if (status === Image.Ready && String(source) === photo.url) root.activeBuffer = 0
    }
    Image {
        id: back
        anchors.fill: parent
        asynchronous: true; autoTransform: true
        sourceSize.width: front.sourceSize.width
        sourceSize.height: front.sourceSize.height
        fillMode: front.fillMode
        opacity: root.activeBuffer === 1 && status === Image.Ready ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 380 } }
        onStatusChanged: if (status === Image.Ready && String(source) === photo.url) root.activeBuffer = 1
    }
    Image {
        // Prime the local image cache for the next slide without creating a grid of delegates.
        visible: false; asynchronous: true; autoTransform: true
        source: slideState.count > 1 ? slideState.next : ""
        sourceSize.width: front.sourceSize.width
        sourceSize.height: front.sourceSize.height
    }
    Rectangle {
        anchors.fill: parent
        visible: !root.full || root.controlsVisible || slideState.date || slideState.details || slideState.media || slideState.clock
        gradient: Gradient {
            GradientStop { position: 0; color: "#50000000" }
            GradientStop { position: 0.50; color: "#00000000" }
            GradientStop { position: 1; color: "#c8000000" }
        }
    }
    HoverHandler {
        onPointChanged: if (root.full) { root.controlsVisible = true; hideControls.restart() }
        onHoveredChanged: if (!root.full) player.hover(hovered)
    }
    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        acceptedButtons: Qt.NoButton
        cursorShape: root.full && !root.controlsVisible ? Qt.BlankCursor : Qt.ArrowCursor
        onPositionChanged: if (root.full) { root.controlsVisible = true; hideControls.restart() }
    }
    Timer {
        id: hideControls
        interval: 3000
        running: root.full
        onTriggered: root.controlsVisible = false
    }
    Timer {
        interval: 1000; running: root.full && slideState.clock; repeat: true
        onTriggered: root.clockText = Qt.formatTime(new Date(), "HH:mm")
    }
    component Control: Rectangle {
        property string text
        property string tip
        signal pressed()
        height: root.compact ? 27 : 32
        width: Math.max(height, caption.implicitWidth + 18)
        radius: height / 2
        color: hit.containsMouse ? "#aaffffff" : "#50000000"
        border.color: "#60ffffff"
        Text { textFormat: Text.PlainText; id: caption; anchors.centerIn: parent; text: parent.text; color: "white"; font.pixelSize: root.compact ? 13 : 15 }
        Hit { id: hit; caption: parent.tip; onSelected: parent.pressed() }
    }
    Hit {
        anchors.fill: parent
        visible: (slideState.count > 0 || root.windowMode) && !root.editing
        caption: slideState.labels.open
        onSelected: (key, mode) => { if (slideState.count > 0 && !windowDrag.active) player.open_photo(mode) }
        onPositionChanged: if (root.full) { root.controlsVisible = true; hideControls.restart() }
        cursorShape: root.full && !root.controlsVisible ? Qt.BlankCursor : Qt.PointingHandCursor
        DragHandler {
            id: windowDrag
            objectName: "slideshowWindowDrag"
            target: null
            enabled: root.windowMode
            acceptedButtons: Qt.LeftButton
            onActiveChanged: {
                if (active) player.begin_window_move()
                else player.end_window_move()
            }
            onActiveTranslationChanged: if (active) player.update_window_move()
        }
    }
    Row {
        anchors { left: parent.left; top: parent.top; margins: root.compact ? 12 : 18 }
        spacing: 6
        visible: (!root.full || root.controlsVisible) && !root.editing
        Control { text: slideState.mode + "  ▾"; tip: slideState.labels.mode; onPressed: player.choose_mode() }
        Control { text: "⚙"; tip: slideState.labels.settings; onPressed: player.configure() }
    }
    Row {
        anchors { right: parent.right; top: parent.top; margins: root.compact ? 12 : 18 }
        spacing: 6
        visible: (!root.full || root.controlsVisible) && !root.editing
        Control { text: root.windowMode ? "▣" : "□"; tip: root.windowMode ? slideState.labels.exit_fullscreen : slideState.labels.window_fullscreen; onPressed: player.toggle_window() }
        Control { text: root.full && !root.windowMode ? "▣" : "⛶"; tip: root.full && !root.windowMode ? slideState.labels.exit_fullscreen : slideState.labels.fullscreen; onPressed: player.toggle_fullscreen() }
    }
    Text {
        anchors { top: parent.top; horizontalCenter: parent.horizontalCenter; topMargin: 16 }
        text: root.clockText; visible: root.full && slideState.clock; color: "white"; font.pixelSize: 30
    }
    Column {
        anchors { left: parent.left; bottom: parent.bottom; margins: root.compact ? 12 : 20; bottomMargin: root.compact ? 48 : 58 }
        width: parent.width - 40
        spacing: 3
        visible: !root.full || root.controlsVisible || slideState.date || slideState.details
        Text { textFormat: Text.PlainText; text: photo.date; visible: slideState.date && !!photo.date; color: "#dce1ff"; font.pixelSize: 13 }
        Text { textFormat: Text.PlainText; text: slideState.count ? photo.label : slideState.labels.empty; visible: !root.full || root.controlsVisible || !slideState.count; color: "white"; font.bold: true; font.pixelSize: root.compact ? 22 : Math.min(36, Math.max(24, root.width * .038)); width: parent.width; elide: Text.ElideRight }
        Text { textFormat: Text.PlainText; text: photo.detail; visible: slideState.details && !!photo.detail; color: "#eeeeee"; width: parent.width; elide: Text.ElideRight; font.pixelSize: 13 }
    }
    Row {
        anchors { bottom: parent.bottom; right: parent.right; margins: root.compact ? 10 : 16 }
        spacing: 5
        visible: (!root.full || root.controlsVisible) && !root.editing && slideState.count > 0
        Control { text: photo.favorite ? "♥" : "♡"; tip: slideState.labels.favorite; onPressed: player.favorite() }
        Control { text: slideState.shuffle ? "⤨" : "→"; tip: slideState.labels.shuffle; onPressed: player.shuffle() }
        Control { text: "‹"; tip: slideState.labels.previous; onPressed: player.step(-1) }
        Control { text: slideState.playing ? "Ⅱ" : "▶"; tip: slideState.playing ? slideState.labels.pause : slideState.labels.play; onPressed: player.play() }
        Control { text: "›"; tip: slideState.labels.next; onPressed: player.step(1) }
        Text { anchors.verticalCenter: parent.verticalCenter; text: slideState.index + "/" + slideState.count; color: "white"; font.pixelSize: 12 }
    }
    Row {
        anchors { left: parent.left; bottom: parent.bottom; margins: root.compact ? 10 : 16 }
        spacing: 7
        width: Math.max(0, parent.width - 275)
        visible: slideState.media && (!!media.title || media.error) && !root.editing && width > 65
        Image { source: media.artwork || ""; visible: !!media.artwork; width: 34; height: 34; asynchronous: true; fillMode: Image.PreserveAspectFit }
        Column {
            width: parent.width - (media.artwork ? 41 : 0)
            Text { textFormat: Text.PlainText; text: media.error ? slideState.labels.media_unavailable : "♫  " + (media.title || ""); color: "white"; elide: Text.ElideRight; width: parent.width; font.pixelSize: 13 }
            Text { textFormat: Text.PlainText; text: [media.artist, media.album].filter(v => !!v).join(" · "); color: "#c5c8d5"; elide: Text.ElideRight; width: parent.width; font.pixelSize: 11 }
        }
    }
    Canvas {
        id: roundedCorners
        anchors.fill: parent
        visible: !root.full
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        Connections { target: root; function onCornerColorChanged() { roundedCorners.requestPaint() } }
        onPaint: {
            const c = getContext("2d")
            c.clearRect(0, 0, width, height)
            c.fillStyle = root.cornerColor
            const r = Math.min(root.radius, width / 2, height / 2)
            c.beginPath()
            c.moveTo(0, r); c.lineTo(0, 0); c.lineTo(r, 0); c.arcTo(0, 0, 0, r, r); c.closePath()
            c.moveTo(width-r, 0); c.lineTo(width, 0); c.lineTo(width, r); c.arcTo(width, 0, width-r, 0, r); c.closePath()
            c.moveTo(width, height-r); c.lineTo(width, height); c.lineTo(width-r, height); c.arcTo(width, height, width, height-r, r); c.closePath()
            c.moveTo(r, height); c.lineTo(0, height); c.lineTo(0, height-r); c.arcTo(0, height, r, height, r); c.closePath()
            c.fill()
        }
    }
    Keys.onEscapePressed: if (root.full) { if (root.windowMode) player.toggle_window(); else player.toggle_fullscreen() }
    Keys.onLeftPressed: player.step(-1)
    Keys.onRightPressed: player.step(1)
    Keys.onSpacePressed: player.play()
}
