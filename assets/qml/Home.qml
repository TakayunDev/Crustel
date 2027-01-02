// SPDX-FileCopyrightText: 2026 Crustel contributors
// SPDX-License-Identifier: Apache-2.0
import QtQuick

Item {
    id: root
    property bool dark: false
    property bool dense: false
    readonly property color ink: dark ? "#f1f3f9" : "#182033"
    readonly property color muted: dark ? "#aab2ca" : "#5e6a86"
    readonly property color accent: dark ? "#a3acff" : "#5048d5"
    readonly property color tile: dark ? "#1d2132" : "#ffffff"
    property int heroIndex: 0
    property int viewportHeight: 0
    property bool editing: false
    property var draft: []
    property var hiddenKeys: []
    function moveSection(from, to) {
        if (from < 0 || to < 0 || to >= draft.length || from === to) return
        const order = draft.slice()
        order.splice(to, 0, order.splice(from, 1)[0])
        draft = order
    }
    function toggleSection(key) {
        if (hiddenKeys.includes(key))
            hiddenKeys = hiddenKeys.filter(k => k !== key)
        else if (hiddenKeys.length + 1 < draft.length)
            hiddenKeys = hiddenKeys.concat([key])
    }
    property bool autoColumns: true
    readonly property bool twoColumns: autoColumns && width >= 1120 && width >= viewportHeight * 1.25
                                       && stack.visibleKeys.length > 1
    property string pendingLabel: pageData.tools[0].label
    signal action(string key, int mode)
    readonly property int pageHeight: Math.ceil(stack.implicitHeight + 38)

    component Heading: Item {
        id: heading
        property string text
        property string link: ""
        property string route: ""
        width: stack.width
        height: root.dense ? 28 : 36
        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: parent.text
            font.pixelSize: root.dense ? 18 : 21
            font.weight: Font.DemiBold
            color: root.ink
            textFormat: Text.PlainText
        }
        Text {
            id: linkLabel
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: parent.link + "   ›"
            visible: parent.link !== ""
            color: root.accent
            font.pixelSize: 14
            font.weight: Font.DemiBold
            font.underline: linkHit.containsMouse
        }
        Hit {
            id: linkHit
            anchors.fill: undefined
            anchors.right: parent.right
            width: linkLabel.implicitWidth + 20
            height: parent.height
            visible: heading.link !== ""
            caption: heading.link
            key: heading.route
            onSelected: (route, mode) => root.action(route, mode)
        }
    }
    component Links: Flow {
        property var links
        width: stack.width
        spacing: 10
        Repeater {
            model: parent.links
            delegate: Rectangle {
                required property var modelData
                height: root.dense ? 34 : 44
                width: Math.min(stack.width, link.implicitWidth + 38)
                radius: 22
                color: tap.containsMouse ? (root.dark ? "#303655" : "#e3e5ff") : root.tile
                Behavior on color { ColorAnimation { duration: 150 } }
                Text {
                    id: link
                    anchors.centerIn: parent
                    text: modelData.id === "organize" ? root.pendingLabel : modelData.label
                    font.pixelSize: 14
                    color: tap.containsMouse ? root.accent : root.ink
                    textFormat: Text.PlainText
                }
                Hit { id: tap; caption: link.text; key: modelData.id; onSelected: (route, mode) => root.action(route, mode) }
            }
        }
    }
    Item {
        id: stack
        objectName: "homeStack"
        readonly property var blocks: ({recent: recent, today: hero, recent_people: people,
                                         explore: explore, links: linksBlock, organize: tools, restore: closed})
        // Position the existing sections without re-creating their images on refresh.
        readonly property var visibleKeys: root.editing ? root.draft : pageData.sections.filter(key => blocks[key] && blocks[key].visible)
        readonly property real paddingX: root.width < 920 ? 16 : 28
        readonly property real gap: 28
        readonly property int columns: root.twoColumns ? 2 : 1
        function columnX(key) {
            return visibleKeys.indexOf(key) % columns === 1 ? width + gap : 0
        }
        readonly property int sectionGap: root.dense ? 12 : 20
        function columnHeight(column, end) {
            let top = 0
            for (let i = column; i < end; i += columns)
                top += blocks[visibleKeys[i]].height + sectionGap
            return top
        }
        readonly property int slotHeight: Math.max(46, Math.min(78,
            Math.floor((root.viewportHeight - 280) / Math.ceil(Object.keys(pageData.sectionNames).length / columns))))
        readonly property int cardHeight: slotHeight - 10
        function sectionY(key, previewHeight) {
            return offset(key) + (root.editing ? (cardHeight - previewHeight) / 2 : 0)
        }
        function previewScale(h) {
            if (!root.editing) return 1
            return width > 440 ? Math.min(120 / width, (cardHeight - 10) / Math.max(1, h)) : 0
        }
        function offset(key) {
            const index = visibleKeys.indexOf(key)
            if (root.editing) return Math.floor(index / columns) * slotHeight
            return index < 0 ? 0 : columnHeight(index % columns, index)
        }
        implicitHeight: root.editing ? Math.ceil(visibleKeys.length / columns) * slotHeight : Math.max(0, columnHeight(0, visibleKeys.length) - sectionGap,
                                 columns === 2 ? columnHeight(1, visibleKeys.length) - sectionGap : 0)
        readonly property real availableWidth: root.width - paddingX * 2
        width: columns === 1 ? Math.max(280, Math.min(1550, availableWidth))
                             : Math.floor((availableWidth - gap) / 2)
        x: Math.round((root.width - width * columns - gap * (columns - 1)) / 2)
        y: 14

        Column {
            id: recent
            objectName: "homePreview_recent"
            x: stack.columnX("recent") + (root.editing ? 10 : 0)
            y: stack.sectionY("recent", height * scale)
            transformOrigin: Item.TopLeft
            scale: stack.previewScale(height)
            visible: (root.editing || pageData.sections.includes("recent")) && pageData.recent.length > 0
            spacing: root.dense ? 6 : 12
            Heading { text: pageData.recentTitle; link: pageData.month; route: "month" }
            Row {
                spacing: 12
                Repeater {
                    model: pageData.recent
                    delegate: Art {
                        required property var modelData
                        required property int index
                        visible: index < (stack.width < 950 ? 4 : 6)
                        width: (stack.width + 12) / (stack.width < 950 ? 4 : 6) - 12
                        height: root.dense ? Math.min(156, width * 0.6) : Math.min(240, width * 0.78)
                        key: modelData.id
                        hovered: recentTap.containsMouse
                        scale: hovered ? 1.03 : 1
                        Behavior on scale { NumberAnimation { duration: 140 } }
                        Hit { id: recentTap; key: modelData.id; caption: modelData.label
                              onSelected: (route, mode) => root.action(route, mode) }
                    }
                }
            }
        }
        Item {
            id: hero
            x: stack.columnX("today") + (root.editing ? 10 : 0)
            y: stack.sectionY("today", height * scale)
            transformOrigin: Item.TopLeft
            scale: stack.previewScale(height)
            visible: (root.editing || pageData.sections.includes("today"))
            width: stack.width
            height: root.dense ? Math.min(238, Math.max(166, width * 0.18)) : Math.min(380, Math.max(220, width * 0.255))
            Repeater {
                model: pageData.heroes
                delegate: Art {
                    required property var modelData
                    required property int index
                    anchors.fill: parent
                    opacity: root.heroIndex === index ? 1 : 0
                    Behavior on opacity { NumberAnimation { duration: 340 } }
                    key: modelData.id
                    resolution: 1600
                    radius: 26
                    tint: "#403a94"
                }
            }
            Rectangle {
                anchors.fill: parent
                radius: 26
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0; color: "#d010142f" }
                    GradientStop { position: 0.7; color: "#3410142f" }
                    GradientStop { position: 1; color: "#1410142f" }
                }
            }
            Column {
                x: hero.width < 850 ? 28 : 46
                anchors.verticalCenter: parent.verticalCenter
                spacing: root.dense ? 7 : 13
                Text {
                    text: pageData.heroes[root.heroIndex].date
                    color: "#dce1ff"
                    font.pixelSize: 15
                    font.letterSpacing: 1.1
                }
                Text {
                    text: pageData.heroes[root.heroIndex].label
                    color: "white"
                    font.pixelSize: root.dense ? 30 : Math.max(30, Math.min(hero.width * 0.042, 52))
                    font.bold: true
                    width: hero.width - 100
                    elide: Text.ElideRight
                }
                Rectangle {
                    width: cta.implicitWidth + 44
                    height: root.dense ? 34 : 43
                    radius: 22
                    color: heroTap.containsMouse ? "#dadeff" : "white"
                    Text {
                        id: cta
                        anchors.centerIn: parent
                        text: pageData.heroes[root.heroIndex].cta + "    →"
                        color: "#262553"
                        font.pixelSize: 14
                        font.weight: Font.DemiBold
                    }
                }
            }
            Hit {
                id: heroTap
                key: pageData.heroes[root.heroIndex].id
                caption: pageData.heroes[root.heroIndex].label
                onSelected: (route, mode) => root.action(route, mode)
            }
            Row {
                anchors { right: parent.right; bottom: parent.bottom; margins: 22 }
                visible: pageData.heroes.length > 1
                Repeater {
                    model: pageData.heroes.length
                    delegate: Item {
                        required property int index
                        width: 32; height: 30
                        Rectangle {
                            anchors.centerIn: parent
                            width: index === root.heroIndex ? 24 : 8
                            Behavior on width { NumberAnimation { duration: 150 } }
                            height: 8
                            radius: 4
                            color: index === root.heroIndex ? "#ffffff" : "#8cffffff"
                        }
                        Hit { caption: String(index + 1); onSelected: root.heroIndex = index }
                    }
                }
            }
        }

        Column {
            id: people
            x: stack.columnX("recent_people") + (root.editing ? 10 : 0)
            y: stack.sectionY("recent_people", height * scale)
            transformOrigin: Item.TopLeft
            scale: stack.previewScale(height)
            visible: (root.editing || pageData.sections.includes("recent_people")) && pageData.people.length > 0
            spacing: root.dense ? 6 : 14
            Heading { text: pageData.peopleTitle; link: pageData.peopleLink; route: "people" }
            Row {
                spacing: 10
                Repeater {
                    model: pageData.people
                    delegate: Item {
                        required property var modelData
                        required property int index
                        visible: index < Math.max(1, Math.floor(stack.width / 106))
                        width: 96
                        height: name.y + name.implicitHeight
                        Rectangle {
                            anchors.centerIn: portrait
                            width: portrait.width + 8
                            height: width
                            radius: width / 2
                            color: "transparent"
                            border.width: 2
                            border.color: root.accent
                            opacity: person.containsMouse ? 1 : 0
                            Behavior on opacity { NumberAnimation { duration: 120 } }
                        }
                        Art {
                            id: portrait
                            width: root.dense ? 58 : 78; height: width; radius: width / 2
                            key: modelData.id
                            anchors.horizontalCenter: parent.horizontalCenter
                        }
                        Text {
                            id: name
                            y: portrait.height + 8
                            text: modelData.label
                            textFormat: Text.PlainText
                            color: person.containsMouse ? root.accent : root.ink
                            font.pixelSize: 14
                            width: parent.width
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                        }
                        Hit {
                            id: person
                            caption: modelData.label
                            key: modelData.id
                            onSelected: (route, mode) => root.action(route, mode)
                        }
                    }
                }
            }
        }
        Column {
            id: explore
            x: stack.columnX("explore") + (root.editing ? 10 : 0)
            y: stack.sectionY("explore", height * scale)
            transformOrigin: Item.TopLeft
            scale: stack.previewScale(height)
            visible: (root.editing || pageData.sections.includes("explore"))
            spacing: root.dense ? 6 : 12
            Heading { text: pageData.explore; link: pageData.all; route: "photos" }
            Grid {
                columns: stack.width < 890 ? 2 : 4
                spacing: 16
                Repeater {
                    model: pageData.actions
                    delegate: Item {
                        required property var modelData
                        width: (stack.width - (parent.columns - 1) * 16) / parent.columns
                        height: root.dense ? 108 : Math.max(130, Math.min(width * 0.56, 182))
                        Art {
                            anchors.fill: parent
                            anchors.topMargin: tap.containsMouse ? -4 : 0
                            Behavior on anchors.topMargin { NumberAnimation { duration: 150 } }
                            key: modelData.id
                            tint: modelData.tint
                            Rectangle {
                                anchors.fill: parent
                                radius: parent.radius
                                gradient: Gradient {
                                    GradientStop { position: 0; color: "#10121b22" }
                                    GradientStop { position: 1; color: "#ed101529" }
                                }
                            }
                            Column {
                                x: 18
                                anchors.bottom: parent.bottom
                                anchors.bottomMargin: 18
                                spacing: 5
                                Text { text: modelData.label; color: "white"; font.pixelSize: 18; font.bold: true
                                       width: parent.parent.width - 32; elide: Text.ElideRight }
                                Text { text: modelData.detail; color: "#d9e1ff"; font.pixelSize: 12
                                       width: parent.parent.width - 32; elide: Text.ElideRight }
                            }
                            Hit { id: tap; caption: modelData.label; key: modelData.id
                                  onSelected: (route, mode) => root.action(route, mode) }
                        }
                    }
                }
            }
        }
        Column {
            id: linksBlock
            x: stack.columnX("links") + (root.editing ? 10 : 0)
            y: stack.sectionY("links", height * scale)
            transformOrigin: Item.TopLeft
            scale: stack.previewScale(height)
            visible: (root.editing || pageData.sections.includes("links"))
            spacing: root.dense ? 6 : 12
            Heading { text: pageData.sectionNames.links }
            Grid {
                columns: stack.width >= 798 ? 5 : Math.min(3, Math.max(1, Math.floor((stack.width + 12) / 180)))
                spacing: 12
                Repeater {
                    model: pageData.links
                    delegate: Rectangle {
                        required property var modelData
                        objectName: "collection_" + modelData.id
                        width: (stack.width + 12) / parent.columns - 12
                        height: root.dense ? 94 : 120
                        radius: 15
                        color: collectionTap.containsMouse ? (root.dark ? "#303655" : "#eef0ff") : root.tile
                        border.color: collectionTap.containsMouse ? root.accent : (root.dark ? "#30354a" : "#dfe3ee")
                        Behavior on color { ColorAnimation { duration: 120 } }
                        Image {
                            x: 16; y: root.dense ? 8 : 14
                            width: root.dense ? 22 : 27; height: width
                            source: modelData.icon
                        }
                        Text {
                            anchors.right: parent.right
                            anchors.rightMargin: 17
                            y: 10
                            text: "›"
                            color: collectionTap.containsMouse ? root.accent : root.muted
                            font.pixelSize: 24
                        }
                        Text {
                            x: 16; y: root.dense ? 36 : 52
                            width: parent.width - 28
                            text: modelData.label
                            color: root.ink
                            font.pixelSize: 16
                            font.bold: true
                            elide: Text.ElideRight
                        }
                        Text {
                            x: 16; y: root.dense ? 64 : 82
                            width: parent.width - 28
                            text: modelData.detail
                            color: root.muted
                            font.pixelSize: 13
                            elide: Text.ElideRight
                        }
                        Hit {
                            id: collectionTap
                            key: modelData.id
                            caption: modelData.label + " · " + modelData.detail
                            onSelected: (route, mode) => root.action(route, mode)
                        }
                    }
                }
            }
        }
        Column {
            id: tools
            x: stack.columnX("organize") + (root.editing ? 10 : 0)
            y: stack.sectionY("organize", height * scale)
            transformOrigin: Item.TopLeft
            scale: stack.previewScale(height)
            visible: (root.editing || pageData.sections.includes("organize"))
            spacing: root.dense ? 6 : 12
            Heading { text: pageData.organize }
            Links { links: pageData.tools }
        }
        Column {
            id: closed
            x: stack.columnX("restore") + (root.editing ? 10 : 0)
            y: stack.sectionY("restore", height * scale)
            transformOrigin: Item.TopLeft
            scale: stack.previewScale(height)
            visible: (root.editing || pageData.sections.includes("restore")) && pageData.closed.length > 0
            spacing: root.dense ? 6 : 12
            Heading { text: pageData.closedTitle }
            Links { links: pageData.closed }
        }
        property string dragKey: ""
        Rectangle {
            visible: stack.dragKey !== ""
            x: stack.columnX(stack.dragKey)
            y: stack.offset(stack.dragKey)
            width: stack.width
            height: stack.cardHeight
            radius: 12
            color: "#245853db"
            border.color: root.accent
            border.width: 2
            Rectangle {
                y: -6
                width: parent.width
                height: 4
                radius: 2
                color: root.accent
            }
        }
        Repeater {
            model: Object.keys(pageData.sectionNames)
            delegate: Rectangle {
                id: card
                visible: root.editing
                required property string modelData
                readonly property int slot: root.draft.indexOf(modelData)
                readonly property bool checked: !root.hiddenKeys.includes(modelData)
                readonly property bool moving: stack.dragKey === modelData
                readonly property Item preview: stack.blocks[modelData]
                // Keep the live section above the opaque drag card until release or cancellation.
                Binding {
                    target: card.preview
                    property: "x"
                    value: card.x + 10
                    when: root.editing
                }
                Binding {
                    target: card.preview
                    property: "y"
                    value: card.y + (card.height - card.preview.height * card.preview.scale) / 2
                    when: root.editing
                }
                Binding {
                    target: card.preview
                    property: "z"
                    value: card.z + 1
                    when: card.moving
                }
                objectName: "homeCard_" + modelData
                width: stack.width
                height: stack.cardHeight
                x: moving ? dragArea.dragX : stack.columnX(modelData)
                y: moving ? dragArea.dragY : stack.offset(modelData)
                Behavior on x {
                    enabled: stack.dragKey !== "" && !card.moving
                    NumberAnimation { duration: 140; easing.type: Easing.OutCubic }
                }
                Behavior on y {
                    enabled: stack.dragKey !== "" && !card.moving
                    NumberAnimation { duration: 140; easing.type: Easing.OutCubic }
                }
                z: moving ? 3 : 2
                color: moving ? root.tile : checked ? "#105858dd" : "#506c7388"
                radius: 12
                border.width: moving || dragArea.containsMouse || activeFocus ? 2 : 1
                border.color: moving || dragArea.containsMouse || activeFocus ? root.accent : "#557984ac"
                activeFocusOnTab: true
                Keys.onUpPressed: root.moveSection(slot, slot - stack.columns)
                Keys.onDownPressed: root.moveSection(slot, slot + stack.columns)
                Keys.onLeftPressed: root.moveSection(slot, slot - 1)
                Keys.onRightPressed: root.moveSection(slot, slot + 1)
                Keys.onSpacePressed: root.toggleSection(modelData)
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    x: parent.width > 440 ? 144 : 28
                    width: parent.width - x - 58
                    text: "⠿   " + pageData.sectionNames[card.modelData]
                    elide: Text.ElideRight
                    color: card.checked ? root.ink : root.muted
                    font.pixelSize: 16
                    font.bold: true
                }
                MouseArea {
                    id: dragArea
                    anchors.fill: parent
                    hoverEnabled: true
                    preventStealing: true
                    cursorShape: pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor
                    property point grip
                    property real dragX
                    property real dragY
                    property var original
                    onPressed: mouse => {
                        card.forceActiveFocus()
                        original = root.draft.slice()
                        grip = Qt.point(mouse.x, mouse.y)
                        dragX = card.x
                        dragY = card.y
                        stack.dragKey = card.modelData
                    }
                    onPositionChanged: mouse => {
                        if (!card.moving) return
                        const pos = mapToItem(stack, mouse.x, mouse.y)
                        dragX = pos.x - grip.x
                        dragY = pos.y - grip.y
                        const column = stack.columns === 2 && pos.x > stack.width + stack.gap / 2 ? 1 : 0
                        const target = Math.floor(pos.y / stack.slotHeight) * stack.columns + column
                        const inside = pos.x >= 0 && pos.x <= stack.width * stack.columns + stack.gap
                                       && pos.y >= 0 && pos.y < stack.height
                        if (inside)
                            root.moveSection(card.slot, Math.min(root.draft.length - 1, target))
                        else
                            root.draft = original
                    }
                    onCanceled: {
                        root.draft = original
                        stack.dragKey = ""
                    }
                    onReleased: stack.dragKey = ""
                    Component.onDestruction: if (stack.dragKey === card.modelData) stack.dragKey = ""
                }
                Rectangle {
                    anchors.right: parent.right
                    anchors.rightMargin: 18
                    anchors.verticalCenter: parent.verticalCenter
                    width: 22; height: 22; radius: 6
                    color: card.checked ? "#5853db" : "transparent"
                    border.color: card.checked ? "#5853db" : root.muted
                    Text { anchors.centerIn: parent; text: "✓"; color: "white"; visible: card.checked }
                    MouseArea {
                        objectName: "homeCheck_" + card.modelData
                        anchors.fill: parent
                        anchors.margins: -8
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.toggleSection(card.modelData)
                    }
                }
            }
        }
    }
}
