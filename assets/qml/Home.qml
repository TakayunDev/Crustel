// SPDX-FileCopyrightText: 2026 Crustel contributors
// SPDX-License-Identifier: Apache-2.0
import QtQuick

Item {
    id: root
    property bool dark: false
    readonly property color ink: dark ? "#f1f3f9" : "#182033"
    readonly property color muted: dark ? "#aab2ca" : "#5e6a86"
    readonly property color accent: dark ? "#a3acff" : "#5048d5"
    readonly property color tile: dark ? "#1d2132" : "#ffffff"
    property int heroIndex: 0
    property string pendingLabel: pageData.tools[0].label
    signal action(string key, int mode)
    readonly property int pageHeight: Math.ceil(stack.implicitHeight + 38)

    component Heading: Item {
        id: heading
        property string text
        property string link: ""
        property string route: ""
        width: stack.width
        height: 36
        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: parent.text
            font.pixelSize: 21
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
                height: 44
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
    Column {
        id: stack
        width: Math.min(1550, Math.max(300, root.width - (root.width < 920 ? 48 : 80)))
        anchors.horizontalCenter: parent.horizontalCenter
        y: 14
        spacing: 20

        Item {
            id: hero
            width: stack.width
            height: Math.min(380, Math.max(220, width * 0.255))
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
                spacing: 13
                Text {
                    text: pageData.heroes[root.heroIndex].date
                    color: "#dce1ff"
                    font.pixelSize: 15
                    font.letterSpacing: 1.1
                }
                Text {
                    text: pageData.heroes[root.heroIndex].label
                    color: "white"
                    font.pixelSize: Math.max(30, Math.min(hero.width * 0.042, 52))
                    font.bold: true
                    width: hero.width - 100
                    elide: Text.ElideRight
                }
                Rectangle {
                    width: cta.implicitWidth + 44
                    height: 43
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
            visible: pageData.people.length > 0
            spacing: 14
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
                            width: 78; height: 78; radius: 39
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
            spacing: 12
            Heading { text: pageData.explore; link: pageData.all; route: "photos" }
            Grid {
                columns: stack.width < 890 ? 2 : 4
                spacing: 16
                Repeater {
                    model: pageData.actions
                    delegate: Item {
                        required property var modelData
                        width: (stack.width - (parent.columns - 1) * 16) / parent.columns
                        height: Math.max(130, Math.min(width * 0.56, 182))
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
        Links { links: pageData.links }
        Column {
            visible: pageData.recent.length > 0
            spacing: 12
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
                        height: width * 0.78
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
        Column {
            spacing: 12
            Heading { text: pageData.organize }
            Links { links: pageData.tools }
        }
        Column {
            visible: pageData.closed.length > 0
            spacing: 12
            Heading { text: pageData.closedTitle }
            Links { links: pageData.closed }
        }
    }
}
