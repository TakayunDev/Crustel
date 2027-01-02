# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0
"""Home photo playlists and an independent, user-selected media information source."""
from collections import deque
from datetime import date, timedelta
import json
from pathlib import Path
from random import Random
import base64
import sys

from PySide6.QtCore import QObject, Property, Signal, Slot, QTimer, Qt, QUrl, QProcess, QEvent
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QComboBox, QCheckBox,
                               QLineEdit, QDialogButtonBox, QWidget, QHBoxLayout, QPushButton,
                               QFileDialog, QLabel, QSpinBox, QInputDialog, QScrollArea)

from crustel.core.i18n_manager import t

MODES = ("mix", "year", "past_today", "favorites", "memories", "recent", "person", "world", "tags", "song", "media_song", "random")
DEFAULT_MIX = ("year", "past_today", "favorites", "memories", "recent")
DEFAULTS = dict(mode="mix", mix=list(DEFAULT_MIX), interval=10, autoplay=True, shuffle=True,
                hover=True, person="", world="", tags="", song_title="", fit=True, clock=False, date=True,
                details=True, media=True, monitor="", source="off", media_path="", media_app="",
                manual_title="", manual_artist="", manual_album="")


def tr(key):
    return t("slideshow." + key)


def mode_label(mode):
    return t({"year": "home.year", "favorites": "memory.favorites", "recent": "home.recent",
              "person": "home.people", "world": "home.worlds"}.get(mode, "slideshow." + mode))


def read_settings(prefs):
    try:
        data = json.loads(prefs.value("home/slideshow", "{}"))
        result = dict(DEFAULTS)
        if isinstance(data, dict):
            for key, default in DEFAULTS.items():
                value = data.get(key)
                if type(value) is type(default):
                    result[key] = value
        if result["mode"] not in MODES:
            result["mode"] = "mix"
        result["mix"] = [mode for mode in MODES[1:] if mode in result["mix"]] or list(DEFAULT_MIX)
        result["interval"] = max(3, min(120, result["interval"]))
        if result["source"] not in ("off", "windows", "file", "manual"):
            result["source"] = "off"
        return result
    except (ValueError, TypeError):
        return dict(DEFAULTS)


def make_playlist(recent, info, favorites, today, settings, *, person=(), world=(), tags=(), song=(), media_song=()):
    """Return unique (path, theme) pairs; strict theme selection never silently substitutes."""
    def day(p):
        return info.get(p, (date.min,))[0] or date.min
    same = lambda p: (day(p).month, day(p).day) == (today.month, today.day)
    pools = {
        "year": [p for p in recent if day(p).year == today.year - 1 and same(p)],
        "past_today": [p for p in recent if day(p).year < today.year and same(p)],
        "favorites": [p for p in recent if "photo:" + str(p) in favorites],
        "memories": [p for p in recent if day(p) < today - timedelta(days=30) and day(p) != date.min],
        "recent": [p for p in recent if today - timedelta(days=29) <= day(p) <= today],
        "person": [p for p in recent if p in person], "world": [p for p in recent if p in world],
        "tags": [p for p in recent if p in tags], "song": list(song), "media_song": list(media_song), "random": list(recent),
    }
    mode = settings.get("mode", "mix")
    modes = [m for m in MODES[1:] if m in settings.get("mix", DEFAULT_MIX)] if mode == "mix" else [mode]
    rng = Random(today.isoformat())
    queues = []
    for m in modes:
        paths = pools.get(m, [])
        if m in ("song", "media_song") and settings.get("shuffle"):
            # Preserve relevance bands while varying the order of similarly ranked photos.
            for i in range(1, len(paths), 8):
                band = paths[i:i+8]
                rng.shuffle(band)
                paths[i:i+8] = band
        elif settings.get("shuffle") or m == "random":
            rng.shuffle(paths)
        queues.append((m, deque(paths)))
    result, seen = [], set()
    while queues:
        for m, paths in queues:
            while paths and paths[0] in seen:
                paths.popleft()
            if paths:
                path = paths.popleft()
                result.append((path, m))
                seen.add(path)
        queues = [(m, paths) for m, paths in queues if paths]
    if not result and mode == "mix":
        paths = list(recent)
        if settings.get("shuffle"):
            rng.shuffle(paths)
        result = [(p, "random") for p in paths]
    return result


def read_media_file(path):
    """A local UTF-8 JSON object or title / artist / album on separate lines."""
    with Path(path).open(encoding="utf-8-sig") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("Media file too large")
    try:
        data = json.loads(raw)
    except ValueError:
        data = dict(zip(("title", "artist", "album"), raw.splitlines()[:3]))
    return normalize_media(data, Path(path).parent)


def normalize_media(data, base=None):
    if not isinstance(data, dict) or data.get("playing") is False:
        return {}
    result = {key: str(data.get(key) or "")[:300] for key in ("title", "artist", "album", "app")}
    art = data.get("artwork")
    if isinstance(art, str) and art and base is not None:
        path = base / art
        if path.is_file():
            result["artwork"] = QUrl.fromLocalFile(str(path.resolve())).toString()
    return result if result["title"] else {}


# Windows' documented global media transport session API; reads metadata only.
# No audio capture, Spotify API, playback controls, or music-driven image changes.
WINDOWS_MEDIA = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Await($op, $type) { $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $task.Wait(); $task.Result }
$manager = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$wanted = $env:CRUSTEL_MEDIA_APP
$session = if ($wanted) { $manager.GetSessions() | Where-Object { $_.SourceAppUserModelId -eq $wanted } | Select-Object -First 1 } else { $manager.GetCurrentSession() }
if ($null -eq $session) { '{}'; exit }
$props = Await ($session.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType=WindowsRuntime])
@{ title=$props.Title; artist=$props.Artist; album=$props.AlbumTitle; app=$session.SourceAppUserModelId; playing=($session.GetPlaybackInfo().PlaybackStatus.ToString() -eq 'Playing') } | ConvertTo-Json -Compress
'''


class Slideshow(QObject):
    changed = Signal()
    mediaChanged = Signal()

    def __init__(self, library, recent):
        super().__init__(library)
        self.library = library
        self.settings = read_settings(library.host.preferences)
        self.items = []
        self.index = 0
        self.recent = recent
        self.hovered = False
        self.suspended = False
        self.hero_visible = True
        self.fullscreen = None
        self.media = {}
        self.media_error = False
        self.song_estimates = {}
        self.ranking_cache = {}
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.step(1))
        self.media_timer = QTimer(self)
        self.media_timer.setInterval(5000)
        self.media_timer.timeout.connect(self.poll_media)
        self.process = QProcess(self)
        self.process.finished.connect(self.media_finished)
        self.process.errorOccurred.connect(lambda *_: self.set_media({}, True))
        self.media_timeout = QTimer(self)
        self.media_timeout.setSingleShot(True)
        self.media_timeout.timeout.connect(self.process.kill)
        self.rebuild(recent)
        self.start_media()

    def refresh_timer(self):
        owner = self.parent()
        visible = not isinstance(owner, QWidget) or owner.isVisible()
        if (len(self.items) > 1 and self.settings["autoplay"] and not self.suspended
                and ((visible and self.hero_visible) or self.fullscreen) and not (self.hovered and self.settings["hover"] and not self.fullscreen)):
            self.timer.start(max(1, int(self.settings["interval"])) * 1000)
        else:
            self.timer.stop()

    def rebuild(self, recent=None, reset=False):
        from crustel.ui.home import Page
        previous = self.items[self.index][0] if self.items else None
        if recent is not None:
            if recent != self.recent:
                self.ranking_cache.clear()
            self.recent = recent
        lib = self.library.viewer.collection
        person = self.settings["person"]
        members = self.library.members(int(person)) if str(person).isdigit() else []
        person_paths = set(self.library.paths(members))
        world_paths = set(lib.worlds.get(self.settings["world"], []))
        tag_paths = set(self.library.matching(Page("results", query=self.settings["tags"]), self.recent)) if self.settings["tags"].strip() else set()
        song_paths, media_paths = [], []
        self.song_estimates = {}
        mode = self.settings["mode"]
        modes = self.settings["mix"] if mode == "mix" else [mode]
        from crustel.analysis.title_mood import rank_photos
        viewer = self.library.viewer
        for theme, song_title in (("song", self.settings["song_title"]), ("media_song", self.media.get("title", ""))):
            if theme in modes and song_title:
                key = (song_title, id(viewer._tag_index), len(viewer._tag_index), self.library.tag_revision, len(lib.info))
                if key not in self.ranking_cache:
                    if len(self.ranking_cache) >= 8:
                        self.ranking_cache.clear()
                    self.ranking_cache[key] = rank_photos(song_title, self.recent, viewer._tag_index, viewer.tag_names.terms, lib.info, with_quality=True)
                ranked, estimated = self.ranking_cache[key]
                self.song_estimates[theme] = estimated
                if theme == "song":
                    song_paths = ranked
                else:
                    media_paths = ranked
        settings = self.settings
        if mode == "media_song" and not self.media.get("title"):
            # No active media session: ordinary memories keep playing.
            settings = {**settings, "mode": "mix", "mix": list(DEFAULT_MIX)}
        new = make_playlist(self.recent, lib.info, lib.favorites, date.today(), settings,
                            person=person_paths, world=world_paths, tags=tag_paths, song=song_paths, media_song=media_paths)
        if new != self.items or reset:
            self.items = new
            self.index = next((i for i, x in enumerate(new) if x[0] == previous), 0) if not reset else 0
        self.changed.emit()
        self.refresh_timer()

    def save(self):
        self.library.host.preferences.setValue("home/slideshow", json.dumps(self.settings, ensure_ascii=False))

    def photo_data(self, index):
        if not self.items:
            return {"url": "", "label": mode_label(self.settings["mode"]), "date": "", "detail": "", "favorite": False}
        path, mode = self.items[index % len(self.items)]
        lib = self.library.viewer.collection
        info = lib.info.get(path, ())
        world = info[2] or (lib.world_name(info[1]) if info[1] in lib.worlds else "") if info else ""
        people = []
        if self.settings["details"]:
            # Use the currently indexed face groups, without opening/decoding photos.
            albums = self.library.pane.face_groups
            faces = getattr(albums, "faces", {})
            people = list(dict.fromkeys(self.library.pane.face_title(f.group) for f in faces.get(path, ()) if f.group in albums))
        label = self.settings["song_title"] if mode == "song" else self.media.get("title", "") if mode == "media_song" else mode_label(mode)
        if self.song_estimates.get(mode):
            people.insert(0, tr("song_estimate"))
        return dict(url=QUrl.fromLocalFile(str(path.absolute())).toString(), label=label,
                    date=str(info[0]) if info else path.name, detail=" · ".join(filter(None, [world, *people])),
                    favorite="photo:" + str(path) in lib.favorites)

    @Property('QVariantMap', notify=changed)
    def state(self):
        return dict(photo=self.photo_data(self.index), next=QUrl.fromLocalFile(str(self.items[(self.index + 1) % len(self.items)][0].absolute())).toString() if self.items else "",
                    index=self.index + 1 if self.items else 0, count=len(self.items),
                    mode=mode_label(self.settings["mode"]), playing=self.settings["autoplay"],
                    shuffle=self.settings["shuffle"], fit=self.settings["fit"], date=self.settings["date"],
                    clock=self.settings["clock"], details=self.settings["details"], media=self.settings["media"],
                    labels={k: tr(k) for k in ("empty", "mode", "previous", "next", "play", "pause", "shuffle", "favorite", "fullscreen", "window_fullscreen", "exit_fullscreen", "settings", "open", "media_unavailable", "song")})

    @Property('QVariantMap', notify=mediaChanged)
    def mediaInfo(self):
        return {**self.media, "error": self.media_error}

    @Slot(int)
    def step(self, direction):
        if self.items:
            self.index = (self.index + direction) % len(self.items)
            self.changed.emit()
        self.refresh_timer()

    @Slot(bool)
    def set_hero_visible(self, visible):
        self.hero_visible = visible
        self.refresh_timer()

    @Slot(bool)
    def hover(self, hovered):
        self.hovered = hovered
        self.refresh_timer()

    @Slot()
    def play(self):
        self.settings["autoplay"] = not self.settings["autoplay"]
        self.save()
        self.changed.emit()
        self.refresh_timer()

    @Slot()
    def shuffle(self):
        self.settings["shuffle"] = not self.settings["shuffle"]
        self.save()
        self.rebuild()

    @Slot()
    def favorite(self):
        if self.items:
            self.library.viewer._toggle_favorite_key("photo:" + str(self.items[self.index][0]))
            self.rebuild()

    @Slot(int)
    def open_photo(self, mode):
        from crustel.ui.home import Page
        if self.items:
            path = self.items[self.index][0]
            if self.fullscreen:
                self.fullscreen.close()
            self.library.quick_action({"slide": Page("photo", [p for p, _ in self.items], photo=path)}, "slide", mode)

    @Slot()
    def choose_mode(self):
        from crustel.ui.popup_menu import popup_menu
        menu = popup_menu(self.fullscreen or self.parent())
        for mode in MODES:
            action = menu.addAction(mode_label(mode), lambda checked=False, m=mode: self.set_mode(m))
            action.setCheckable(True)
            action.setChecked(mode == self.settings["mode"])
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(QCursor.pos())

    def set_mode(self, mode):
        if mode == "song":
            QTimer.singleShot(0, self, self.song_prompt)
            return
        self.settings["mode"] = mode
        if mode == "media_song" and self.settings["source"] == "off":
            self.settings["source"] = "windows"
            self.start_media()
        self.save()
        self.rebuild(reset=True)
        if mode in ("person", "world", "tags") and not self.settings[mode]:
            QTimer.singleShot(0, self, self.configure)

    @Slot()
    def song_prompt(self):
        self.suspended = True
        self.refresh_timer()
        try:
            title, accepted = QInputDialog.getText(self.fullscreen or self.parent(), tr("song"),
                                                  tr("song_prompt"), text=self.media.get("title") or self.settings["song_title"])
            if accepted and title.strip():
                self.settings["song_title"] = title.strip()
                self.settings["mode"] = "song"
                self.save()
                self.rebuild(reset=True)
        finally:
            self.suspended = False
            self.refresh_timer()

    @Slot()
    def configure(self):
        self.suspended = True
        self.refresh_timer()
        try:
            dialog = SlideshowSettings(self)
            if dialog.exec():
                self.settings = dialog.values()
                if self.settings["mode"] == "media_song" and self.settings["source"] == "off":
                    self.settings["source"] = "windows"
                self.save()
                self.rebuild(reset=True)
                self.start_media()
            dialog.deleteLater()
        finally:
            self.suspended = False
            self.refresh_timer()

    @Slot()
    def toggle_window(self):
        if isinstance(self.fullscreen, WindowSlideshow):
            self.fullscreen.close()
            return
        if self.fullscreen:
            self.fullscreen.close()
        view = WindowSlideshow(self)
        self.fullscreen = view
        view.closed.connect(self.fullscreen_closed)
        view.show()
        view.raise_()
        view.quick.setFocus()
        self.refresh_timer()

    @Slot()
    def begin_window_move(self):
        if isinstance(self.fullscreen, WindowSlideshow):
            self.fullscreen.begin_move()

    @Slot()
    def update_window_move(self):
        if isinstance(self.fullscreen, WindowSlideshow):
            self.fullscreen.update_move()

    @Slot()
    def end_window_move(self):
        if isinstance(self.fullscreen, WindowSlideshow):
            self.fullscreen.end_move()

    @Slot()
    def toggle_fullscreen(self):
        if isinstance(self.fullscreen, FullscreenSlideshow):
            self.fullscreen.close()
            return
        if self.fullscreen:
            self.fullscreen.close()
        dialog = FullscreenSlideshow(self)
        self.fullscreen = dialog
        dialog.finished.connect(self.fullscreen_closed)
        screens = QGuiApplication.screens()
        screen = next((s for s in screens if s.name() == self.settings["monitor"]), self.library.screen())
        dialog.winId()
        if screen:
            dialog.windowHandle().setScreen(screen)
            dialog.setGeometry(screen.geometry())
        dialog.showFullScreen()
        self.refresh_timer()

    def fullscreen_closed(self):
        self.fullscreen = None
        self.hovered = False
        self.refresh_timer()

    def set_media(self, data, error=False):
        if data != self.media or error != self.media_error:
            title_changed = self.media.get("title", "") != data.get("title", "")
            self.media, self.media_error = data, error
            self.mediaChanged.emit()
            mode = self.settings["mode"]
            if title_changed and (mode == "media_song" or mode == "mix" and "media_song" in self.settings["mix"]):
                self.rebuild(reset=mode == "media_song")

    def start_media(self):
        self.media_timer.stop()
        if self.process.state() != QProcess.NotRunning:
            self.process.kill()
        self.set_media({})
        self.poll_media()
        if self.settings["source"] in ("file", "windows"):
            self.media_timer.start()

    def poll_media(self):
        source = self.settings["source"]
        if source == "manual":
            self.set_media(normalize_media({k: self.settings["manual_" + k] for k in ("title", "artist", "album")}))
        elif source == "file":
            try:
                self.set_media(read_media_file(self.settings["media_path"]))
            except (OSError, ValueError):
                self.set_media({}, True)
        elif source == "windows" and sys.platform == "win32":
            if self.process.state() == QProcess.NotRunning:
                from PySide6.QtCore import QProcessEnvironment
                env = QProcessEnvironment.systemEnvironment()
                env.insert("CRUSTEL_MEDIA_APP", self.settings["media_app"])
                self.process.setProcessEnvironment(env)
                encoded = base64.b64encode(WINDOWS_MEDIA.encode("utf-16-le")).decode("ascii")
                self.process.start("powershell.exe", ["-NoProfile", "-NonInteractive", "-EncodedCommand", encoded])
                self.media_timeout.start(4500)
        else:
            self.set_media({}, source == "windows")

    def media_finished(self, code, status):
        self.media_timeout.stop()
        raw = bytes(self.process.readAllStandardOutput())
        self.process.readAllStandardError()
        if self.settings["source"] != "windows":
            return
        try:
            if code != 0 or status != QProcess.NormalExit:
                raise ValueError("Media query failed")
            self.set_media(normalize_media(json.loads(raw.decode("utf-8-sig"))))
        except (ValueError, UnicodeError):
            self.set_media({}, True)

    def dispose(self):
        self.timer.stop()
        self.media_timer.stop()
        self.media_timeout.stop()
        if self.fullscreen:
            self.fullscreen.close()
        if self.process.state() != QProcess.NotRunning:
            self.process.kill()
            self.process.waitForFinished(1000)


class FullscreenSlideshow(QDialog):
    def __init__(self, player):
        super().__init__(player.library.window(), Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowModality(Qt.ApplicationModal)
        self.setObjectName("fullscreenSlideshow")
        self.setWindowTitle(tr("fullscreen"))
        from crustel.ui.quick_library import QML_DIR
        view = QQuickWidget(self)
        view.setResizeMode(QQuickWidget.SizeRootObjectToView)
        view.rootContext().setContextProperty("slideshow", player)
        view.setSource(QUrl.fromLocalFile(str(QML_DIR / "SlideshowView.qml")))
        if view.rootObject():
            view.rootObject().setProperty("full", True)
        view.setFocusPolicy(Qt.StrongFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(view)
        view.setFocus()


class WindowSlideshow(QWidget):
    """Cover the existing library widget, while allowing its window to move."""
    closed = Signal()

    def __init__(self, player):
        super().__init__(player.library)
        self.setObjectName("windowSlideshow")
        self.move_origin = None
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setGeometry(player.library.rect())
        player.library.installEventFilter(self)
        from crustel.ui.quick_library import QML_DIR
        self.quick = QQuickWidget(self)
        self.quick.setResizeMode(QQuickWidget.SizeRootObjectToView)
        self.quick.rootContext().setContextProperty("slideshow", player)
        self.quick.setSource(QUrl.fromLocalFile(str(QML_DIR / "SlideshowView.qml")))
        if self.quick.rootObject():
            self.quick.rootObject().setProperty("full", True)
            self.quick.rootObject().setProperty("windowMode", True)
        self.quick.setFocusPolicy(Qt.StrongFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.quick)

    def begin_move(self):
        self.move_origin = None
        owner = self.window()
        if owner.isFullScreen():
            return
        if hasattr(owner, "enable_snap"):
            owner.enable_snap()
        handle = owner.windowHandle()
        if handle is not None and handle.startSystemMove():
            return
        # Some Qt platforms don't support system move. Use global coordinates
        # so the drag doesn't jump or oscillate as the window itself moves.
        if not owner.isMaximized():
            self.move_origin = (QCursor.pos(), owner.pos())

    def update_move(self):
        if self.move_origin is not None:
            cursor, position = self.move_origin
            self.window().move(position + QCursor.pos() - cursor)

    def end_move(self):
        self.move_origin = None

    def eventFilter(self, obj, event):
        if obj is self.parent() and event.type() == QEvent.Resize:
            self.setGeometry(obj.rect())
            self.raise_()
        return super().eventFilter(obj, event)

    def closeEvent(self, event):
        self.parent().removeEventFilter(self)
        super().closeEvent(event)
        self.closed.emit()


class SlideshowSettings(QDialog):
    def __init__(self, player):
        super().__init__(player.fullscreen or player.parent())
        self.setWindowTitle(tr("settings"))
        self.setObjectName("slideshowSettings")
        self.resize(570, 600)
        self.original = player.settings
        self.controls = {}
        self.setModal(True)
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        content = QWidget()
        form = QFormLayout(content)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

        def combo(key, options):
            widget = QComboBox()
            for value, label in options:
                widget.addItem(label, value)
            widget.setCurrentIndex(max(0, widget.findData(self.original[key])))
            self.controls[key] = widget
            form.addRow(tr(key), widget)
            return widget

        def edit(key):
            widget = QLineEdit(str(self.original[key]))
            self.controls[key] = widget
            form.addRow(tr(key), widget)
            return widget

        combo("mode", [(m, mode_label(m)) for m in MODES])
        mix_box = QWidget()
        mix_layout = QVBoxLayout(mix_box)
        mix_layout.setContentsMargins(0, 0, 0, 0)
        self.mix = {}
        for i in range(0, len(MODES) - 1, 3):
            line = QHBoxLayout()
            for mode in MODES[1:][i:i+3]:
                check = QCheckBox(mode_label(mode))
                check.setChecked(mode in self.original["mix"])
                self.mix[mode] = check
                line.addWidget(check)
            mix_layout.addLayout(line)
        form.addRow(tr("mix"), mix_box)
        person_opts = [("", tr("none"))] + [(str(ids[0]), player.library.pane.face_title(ids[0])) for ids in player.library.people()]
        combo("person", person_opts)
        lib = player.library.viewer.collection
        combo("world", [("", tr("none"))] + [(w, lib.world_name(w)) for w in lib.worlds])
        edit("tags").setPlaceholderText(tr("tag_hint"))
        edit("song_title").setPlaceholderText(tr("song_prompt"))
        interval = QSpinBox()
        interval.setRange(3, 120)
        interval.setValue(int(self.original["interval"]))
        interval.setSuffix(" s")
        self.controls["interval"] = interval
        form.addRow(tr("interval"), interval)
        for key in ("autoplay", "shuffle", "hover", "fit", "clock", "date", "details", "media"):
            control = QCheckBox(tr(key))
            control.setChecked(bool(self.original[key]))
            self.controls[key] = control
            # Compact two-column pairs.
            if key in ("autoplay", "hover", "clock", "details"):
                pair = QWidget()
                row = QHBoxLayout(pair)
                row.setContentsMargins(0, 0, 0, 0)
                form.addRow(pair)
            row.addWidget(control)
        combo("monitor", [("", tr("current_monitor"))] + [(s.name(), s.name()) for s in QGuiApplication.screens()])
        source = combo("source", [("off", tr("none")), ("windows", tr("windows")), ("file", tr("file")), ("manual", tr("manual"))])
        media_file = QWidget()
        file_row = QHBoxLayout(media_file)
        file_row.setContentsMargins(0, 0, 0, 0)
        file = QLineEdit(self.original["media_path"])
        self.controls["media_path"] = file
        browse = QPushButton(t("common.browse"))
        def browse_file():
            name, _ = QFileDialog.getOpenFileName(self, tr("media_path"), file.text(), "JSON / Text (*.json *.txt);;All files (*)")
            if name:
                file.setText(name)
        browse.clicked.connect(browse_file)
        file_row.addWidget(file, 1)
        file_row.addWidget(browse)
        form.addRow(tr("media_path"), media_file)
        app = edit("media_app")
        app.setPlaceholderText(tr("media_app_hint"))
        for key in ("manual_title", "manual_artist", "manual_album"):
            edit(key)
        hint = QLabel(tr("media_hint"))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        def source_changed():
            value = source.currentData()
            for widget, visible in ((media_file, value == "file"), (app, value == "windows"),
                                    *[(self.controls[k], value == "manual") for k in ("manual_title", "manual_artist", "manual_album")]):
                widget.setVisible(visible)
                form.labelForField(widget).setVisible(visible)
        source.currentIndexChanged.connect(source_changed)
        source_changed()
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText(t("common.save"))
        buttons.button(QDialogButtonBox.Cancel).setText(t("common.cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self):
        data = dict(self.original)
        for key, widget in self.controls.items():
            data[key] = (widget.currentData() if isinstance(widget, QComboBox) else
                         widget.isChecked() if isinstance(widget, QCheckBox) else
                         widget.value() if isinstance(widget, QSpinBox) else widget.text().strip())
        data["mix"] = [mode for mode, check in self.mix.items() if check.isChecked()] or list(DEFAULT_MIX)
        return data
