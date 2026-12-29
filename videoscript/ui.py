"""Oberfläche (PySide6)."""

from __future__ import annotations

import threading
import urllib.request
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QSettings, QSize, QStandardPaths, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from . import APP_NAME, __version__, engine, updater
from .engine import (
    BotCheck, Cancelled, EngineError, Job, Options, PlaylistEntry, Runner, SubtitleTrack,
    VideoInfo, Wish,
)

CHECK_ICON = Path(__file__).with_name("assets") / "check.svg"

STYLE = """
QWidget { font-size: 10pt; }
QLineEdit, QComboBox, QPushButton { padding: 6px 10px; }
QGroupBox { font-weight: 600; margin-top: 14px; padding: 12px 8px 8px 8px;
            border: 1px solid palette(mid); border-radius: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; }
QScrollArea#links { border: none; }
QFrame#banner { background: #1f6f3a; border-radius: 8px; }
QFrame#banner QLabel { color: white; font-weight: 600; }
QListWidget#videos { border: 1px solid palette(mid); border-radius: 8px; }
QPushButton#small { font-size: 13pt; font-weight: 600; padding: 2px 0; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator, QListWidget::indicator {
    width: 16px; height: 16px; border: 2px solid #8a8a8a; border-radius: 4px;
    background: transparent; }
QCheckBox::indicator:hover, QListWidget::indicator:hover { border-color: #2ea44f; }
QCheckBox::indicator:checked, QListWidget::indicator:checked {
    background: #2ea44f; border-color: #2ea44f; image: url("CHECK_ICON"); }
QCheckBox::indicator:disabled { border-color: #6a6a6a; }
QCheckBox::indicator:checked:disabled { background: #7d8a80; border-color: #7d8a80; }
QPushButton#primary { background: #c4302b; color: white; border: none; border-radius: 6px;
                      padding: 8px 20px; font-weight: 600; }
QPushButton#primary:hover { background: #a92722; }
QPushButton#primary:disabled { background: palette(mid); color: palette(dark); }
""".replace("CHECK_ICON", CHECK_ICON.as_posix())

THUMB_SIZE, SMALL_THUMB_SIZE = QSize(112, 63), QSize(71, 40)
COMPACT_FROM = 4  # ab so vielen Videos wird die Liste kleiner und lässt sich ausdehnen
# Zur Auswahl, solange die Videos einer Playlist noch nicht einzeln abgefragt sind.
COMMON_QUALITIES = {height: f"{height}p" for height in (2160, 1440, 1080, 720, 480, 360)}
LINK_ROW_HEIGHT = 34

class Task(QObject):
    """Führt eine Funktion in einem Thread aus; die Signale kommen im UI-Thread an."""

    log = Signal(str)
    progress = Signal(str, object)
    done = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, parent: QObject, work: Callable[["Task"], object]):
        super().__init__(parent)
        self.runner = Runner(self.log.emit)
        self._work = work
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.runner.cancel()
        self._thread.join(timeout=10)

    def _run(self) -> None:
        try:
            result = self._work(self)
        except Cancelled:
            self.cancelled.emit()
        except EngineError as error:
            self.failed.emit(str(error))
        except Exception as error:  # noqa: BLE001 - sonst bliebe die Oberfläche gesperrt
            self.failed.emit(f"Unerwarteter Fehler: {type(error).__name__}: {error}")
        else:
            self.done.emit(result)


def _load_thumbnail(url: str) -> bytes:
    if not url.startswith("https://"):
        return b""
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.read(5_000_000)
    except OSError:
        return b""


def _duration(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def _shorten(lines: list[str], limit: int = 12) -> str:
    shown = [f"• {line}" for line in lines[:limit]]
    if len(lines) > limit:
        shown.append(f"… und {len(lines) - limit} weitere")
    return "\n".join(shown)


@dataclass
class Video:
    """Ein Eintrag der Videoliste.

    Videos aus Playlists haben zunächst keine `info`; sie wird erst beim Herunterladen
    oder auf Wunsch geholt. Bis dahin beschreibt `wish` die gewünschten Sprachen.
    """

    url: str
    title: str
    channel: str = ""
    duration: int = 0
    playlist: str = ""
    number: int = 0  # Platz in der Playlist oder unter den einzelnen Links, 0 = ohne
    info: VideoInfo | None = None
    thumbnail: bytes = b""
    selected: list[SubtitleTrack] = field(default_factory=list)
    wish: Wish = frozenset()
    included: bool = True

    @classmethod
    def from_info(cls, info: VideoInfo, url: str = "") -> Video:
        video = cls(url, info.title)
        video.set_info(info)
        return video

    @classmethod
    def from_entry(cls, entry: PlaylistEntry, playlist: str) -> Video:
        return cls(entry.url, entry.title, entry.channel, entry.duration, playlist, entry.position)

    def set_info(self, info: VideoInfo) -> None:
        self.info = info
        self.title, self.channel, self.duration = info.title, info.channel, info.duration
        self.selected = engine.match_tracks(info, self.wish)
        if not self.selected and (track := engine.default_track(info)):
            self.selected = [track]

    @property
    def may_have_subtitles(self) -> bool:
        return self.info is None or bool(self.info.tracks)

    @property
    def wish_labels(self) -> list[str]:
        return sorted(SubtitleTrack(code, kind).label for code, kind in self.wish)

    @property
    def summary(self) -> str:
        parts = [self.channel, _duration(self.duration) if self.duration else ""]
        if self.info is None:
            parts.append(f"Sprache: {', '.join(self.wish_labels) or 'automatisch'}")
        elif self.info.tracks:
            labels = [track.label for track in self.selected]
            parts.append(f"Sprache: {', '.join(labels) or 'keine'}")
        else:
            parts.append("keine Untertitel vorhanden")
        number = f"{self.number}. " if self.number else ""
        return f"{number}{self.title}\n{' · '.join(part for part in parts if part)}"


class LinkFields(QScrollArea):
    """Eingabefelder für Links; ab dem fünften Feld wird gescrollt."""

    submitted = Signal()

    def __init__(self):
        super().__init__(objectName="links", widgetResizable=True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self._layout = QVBoxLayout(content)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self.setWidget(content)
        self._rows: list[tuple[QWidget, QLineEdit, QPushButton]] = []
        self.add()

    def add(self) -> QLineEdit:
        row = QWidget()
        edit = QLineEdit(placeholderText="YouTube-Link hier einfügen …", clearButtonEnabled=True)
        edit.returnPressed.connect(self.submitted)
        remove = QPushButton("−", objectName="small", toolTip="Dieses Feld entfernen")
        edit.setFixedHeight(LINK_ROW_HEIGHT)
        remove.setFixedSize(LINK_ROW_HEIGHT, LINK_ROW_HEIGHT)
        remove.clicked.connect(lambda: self._remove(row))
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(edit, 1)
        layout.addWidget(remove)
        self._layout.addWidget(row)
        self._rows.append((row, edit, remove))
        self._update()
        edit.setFocus()
        return edit

    def _remove(self, row: QWidget) -> None:
        self._rows = [entry for entry in self._rows if entry[0] is not row]
        self._layout.removeWidget(row)
        row.hide()
        row.deleteLater()
        self._update()

    def _update(self) -> None:
        for _, _, remove in self._rows:
            remove.setVisible(len(self._rows) > 1)
        visible = min(len(self._rows), 4)
        self.setFixedHeight(visible * LINK_ROW_HEIGHT + (visible - 1) * self._layout.spacing())

    def edits(self) -> list[QLineEdit]:
        return [edit for _, edit, _ in self._rows]

    def links(self) -> list[str]:
        """Alle Links; in einem Feld dürfen auch mehrere hintereinander stehen."""
        return [link for edit in self.edits() for link in edit.text().split()]


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        self.settings = settings or QSettings(APP_NAME, APP_NAME)
        self.videos: list[Video] = []
        self.task: Task | None = None
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setStyleSheet(STYLE)
        self.resize(900, 780)
        self._build()
        self._restore()
        self._refresh()

    # -- Aufbau

    def _build(self) -> None:
        self.links = LinkFields()
        self.links.submitted.connect(self.analyze)
        self.add_button = QPushButton("+", objectName="small", toolTip="Weiteren Link hinzufügen")
        self.add_button.setFixedSize(40, LINK_ROW_HEIGHT)
        self.add_button.clicked.connect(self.links.add)
        self.analyze_button = QPushButton("Video laden", objectName="primary")
        self.analyze_button.setFixedHeight(LINK_ROW_HEIGHT)
        self.analyze_button.clicked.connect(self.analyze)
        url_row = QHBoxLayout()
        url_row.addWidget(self.links, 1)
        url_row.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignTop)
        url_row.addWidget(self.analyze_button, 0, Qt.AlignmentFlag.AlignTop)

        self.available_update: updater.Update | None = None
        self.banner = QFrame(objectName="banner")
        self.banner.hide()
        self.banner_text = QLabel()
        self.install_button = QPushButton("Jetzt aktualisieren")
        self.install_button.clicked.connect(self.install_update)
        later_button = QPushButton("Später")
        later_button.clicked.connect(self.banner.hide)
        banner_layout = QHBoxLayout(self.banner)
        banner_layout.addWidget(self.banner_text, 1)
        banner_layout.addWidget(later_button)
        banner_layout.addWidget(self.install_button)

        self.video_list = QListWidget(objectName="videos")
        self.video_list.setSpacing(3)
        self.video_list.currentRowChanged.connect(self._show_languages)
        self.video_list.itemChanged.connect(self._videos_changed)
        self.video_count = QLabel()
        all_button, none_button = QPushButton("Alle"), QPushButton("Keine")
        all_button.clicked.connect(lambda: self._include_all(True))
        none_button.clicked.connect(lambda: self._include_all(False))
        self.count_row = QWidget()
        count_layout = QHBoxLayout(self.count_row)
        count_layout.setContentsMargins(0, 0, 0, 0)
        count_layout.addWidget(self.video_count, 1)
        count_layout.addWidget(all_button)
        count_layout.addWidget(none_button)

        self.folder = QLineEdit(readOnly=True)
        self.folder_button = QPushButton("Ändern …")
        self.folder_button.clicked.connect(self.choose_folder)
        open_button = QPushButton("Ordner öffnen")
        open_button.clicked.connect(self.open_folder)
        folder_row = QHBoxLayout()
        folder_row.addWidget(QLabel("Speichern in:"))
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(self.folder_button)
        folder_row.addWidget(open_button)
        self.subfolder = QCheckBox("Für jedes Video einen eigenen Ordner anlegen")
        self.numbered = QCheckBox("Bei mehreren Videos nummerieren (1, 2, 3 …)")
        self.numbered.setToolTip("Setzt den Platz in der Playlist vor jeden Dateinamen, "
                                 "damit die Reihenfolge erhalten bleibt.")
        naming_row = QHBoxLayout()
        naming_row.addWidget(self.subfolder)
        naming_row.addSpacing(20)
        naming_row.addWidget(self.numbered)
        naming_row.addStretch()

        self.status = QLabel(wordWrap=True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.download_button = QPushButton("Herunterladen", objectName="primary")
        self.download_button.clicked.connect(self.download)
        self.cancel_button = QPushButton("Abbrechen")
        self.cancel_button.clicked.connect(self.cancel)
        self.update_button = QPushButton("yt-dlp aktualisieren")
        self.update_button.setToolTip("Hilft meistens, wenn Downloads plötzlich nicht mehr gehen.")
        self.update_button.clicked.connect(self.update_ytdlp)
        self.log_button = QPushButton("Protokoll", checkable=True)
        self.log = QPlainTextEdit(readOnly=True, maximumBlockCount=2000)
        self.log.setFixedHeight(120)
        self.log.hide()
        self.log_button.toggled.connect(self.log.setVisible)
        buttons = QHBoxLayout()
        buttons.addWidget(self.update_button)
        buttons.addWidget(self.log_button)
        buttons.addStretch()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.download_button)

        self.content_box = self._build_content()
        self.language_box = self._build_languages()
        columns = QHBoxLayout()
        columns.addWidget(self.content_box, 1)
        columns.addWidget(self.language_box, 1)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        self.main_layout = layout
        layout.addWidget(self.banner)
        layout.addLayout(url_row)
        layout.addWidget(self.count_row)
        layout.addWidget(self.video_list)
        layout.addLayout(columns, 1)
        layout.addLayout(folder_row)
        layout.addLayout(naming_row)
        layout.addWidget(self.status)
        layout.addWidget(self.bar)
        layout.addWidget(self.log)
        layout.addLayout(buttons)
        self.setCentralWidget(central)

    def _build_content(self) -> QGroupBox:
        self.video = QCheckBox("Video (MP4)")
        self.quality = QComboBox()
        self.video_subs = QComboBox()
        self.video_subs.addItem("Keine Untertitel im Video", engine.SUBS_NONE)
        self.video_subs.addItem("Untertitel zuschaltbar", engine.SUBS_EMBED)
        self.video_subs.addItem("Untertitel fest im Bild", engine.SUBS_BURN)
        self.video_subs.setToolTip(
            "Zuschaltbar: im Player ein- und ausschaltbar (z. B. VLC), mehrere Sprachen möglich.\n"
            "Fest im Bild: überall sichtbar, aber nur eine Sprache und dauert länger.")
        self.audio = QCheckBox("Ton (Audiodatei)")
        self.audio_format = QComboBox()
        self.audio_format.addItem("MP3", "mp3")
        self.audio_format.addItem("M4A", "m4a")
        self.transcript = QCheckBox("Transkript als Text (.txt)")
        self.timestamps = QCheckBox("mit Zeitangaben")
        self.srt = QCheckBox("Untertitel-Datei (.srt)")
        self.thumbnail = QCheckBox("Vorschaubild (.jpg)")
        for box in (self.video, self.audio, self.transcript):
            box.toggled.connect(self._refresh)

        group = QGroupBox("Was möchtest du herunterladen?")
        grid = QGridLayout(group)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        for row, widgets in enumerate([
            (self.video, self.quality), (None, self.video_subs), (self.audio, self.audio_format),
            (self.transcript, self.timestamps), (self.srt, None), (self.thumbnail, None),
        ]):
            for column, widget in enumerate(widgets):
                if widget:
                    grid.addWidget(widget, row, column)
        grid.setRowStretch(6, 1)
        return group

    def _build_languages(self) -> QGroupBox:
        self.filter = QLineEdit(placeholderText="Sprache suchen …", clearButtonEnabled=True)
        self.filter.textChanged.connect(self._apply_filter)
        self.languages = QListWidget()
        self.languages.setMinimumHeight(60)
        self.languages.itemChanged.connect(self._languages_changed)
        self.language_hint = QLabel(wordWrap=True)
        self.language_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.language_hint.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.language_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.apply_button = QPushButton("Sprachwahl für alle Videos übernehmen")
        self.apply_button.clicked.connect(self.apply_languages_to_all)
        self.load_button = QPushButton("Sprachen dieses Videos laden")
        self.load_button.clicked.connect(self.load_languages)
        group = QGroupBox("Sprache für Transkript und Untertitel")
        layout = QVBoxLayout(group)
        layout.addWidget(self.language_hint)
        layout.addWidget(self.filter)
        layout.addWidget(self.languages, 1)
        layout.addWidget(self.load_button)
        layout.addWidget(self.apply_button)
        return group

    # -- Einstellungen

    def _persisted(self) -> dict[str, QCheckBox]:
        return {"video": self.video, "audio": self.audio, "transcript": self.transcript,
                "timestamps": self.timestamps, "srt": self.srt, "thumbnail": self.thumbnail,
                "subfolder": self.subfolder, "numbered": self.numbered}

    def _restore(self) -> None:
        downloads = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation) or str(Path.home())
        self.folder.setText(str(self.settings.value("folder", downloads)))
        for name, box in self._persisted().items():
            default = name in ("video", "transcript", "numbered")
            box.setChecked(self.settings.value(name, default, type=bool))
        for name, combo, default in (("video_subs", self.video_subs, engine.SUBS_EMBED),
                                     ("audio_format", self.audio_format, "mp3")):
            index = combo.findData(self.settings.value(name, default))
            combo.setCurrentIndex(max(index, 0))

    def _store(self) -> None:
        self.settings.setValue("folder", self.folder.text())
        for name, box in self._persisted().items():
            self.settings.setValue(name, box.isChecked())
        self.settings.setValue("video_subs", self.video_subs.currentData())
        self.settings.setValue("audio_format", self.audio_format.currentData())

    # -- Zustand

    def _refresh(self) -> None:
        busy, loaded = self.task is not None, bool(self.videos)
        many, compact = len(self.videos) > 1, len(self.videos) >= COMPACT_FROM
        has_subtitles = self._subtitles_possible()
        for widget in (self.links, self.add_button, self.analyze_button, self.update_button,
                       self.folder_button, self.subfolder, self.numbered):
            widget.setEnabled(not busy)
        self.install_button.setEnabled(not busy)
        self.count_row.setVisible(many)
        self.count_row.setEnabled(not busy)
        self.video_list.setVisible(loaded)
        self.video_list.setEnabled(not busy)
        if compact:
            self.video_list.setMinimumHeight(3 * (SMALL_THUMB_SIZE.height() + 12) + 8)
            self.video_list.setMaximumHeight(16777215)
        else:
            self.video_list.setFixedHeight(
                min(len(self.videos), 2) * (THUMB_SIZE.height() + 12) + 8)
        self.main_layout.setStretchFactor(self.video_list, 1 if compact else 0)
        self.apply_button.setVisible(many)
        self.content_box.setEnabled(loaded and not busy)
        self.language_box.setEnabled(loaded and not busy and has_subtitles)
        self.download_button.setEnabled(loaded and not busy)
        self.cancel_button.setEnabled(busy)
        self.bar.setVisible(busy)
        self.quality.setEnabled(self.video.isChecked())
        self.video_subs.setEnabled(self.video.isChecked() and has_subtitles)
        self.audio_format.setEnabled(self.audio.isChecked())
        self.transcript.setEnabled(has_subtitles)
        self.srt.setEnabled(has_subtitles)
        self.timestamps.setEnabled(self.transcript.isChecked() and has_subtitles)

    def _subtitles_possible(self) -> bool:
        return any(video.may_have_subtitles for video in self.videos)

    def _start(self, text: str, work: Callable[[Task], object],
               done: Callable[[object], None]) -> None:
        self._show_progress(text, None)
        self.task = task = Task(self, work)
        task.log.connect(self.log.appendPlainText)
        task.progress.connect(self._show_progress)

        def finish(status: str = "") -> None:
            self.task = None
            task.deleteLater()
            self.status.setText(status)
            self._refresh()

        def on_done(result: object) -> None:
            finish()
            done(result)

        def on_failed(message: str) -> None:
            finish(message)
            QMessageBox.warning(self, APP_NAME, message)

        task.done.connect(on_done)
        task.failed.connect(on_failed)
        task.cancelled.connect(lambda: finish("Abgebrochen."))
        self._refresh()
        task.start()

    def _show_progress(self, text: str, percent: float | None) -> None:
        self.status.setText(text)
        self.bar.setRange(0, 0 if percent is None else 100)
        self.bar.setValue(int(percent or 0))

    # -- Aktionen

    def analyze(self) -> None:
        if self.task:
            return
        links = self.links.links()
        if not links:
            self.status.setText("Bitte zuerst einen YouTube-Link einfügen.")
            return
        parsed = []
        for text in links:
            try:
                parsed.append(engine.parse_link(text))
            except EngineError as error:
                self.status.setText(f"{text}: {error}")
                return
        if any(link.video and link.playlist for link in parsed):
            whole = self._ask_for_playlist()
            if whole is None:
                return
            parsed = [replace(link, **({"video": ""} if whole else {"playlist": ""}))
                      if link.video and link.playlist else link for link in parsed]
        parsed = list(dict.fromkeys(parsed))

        self.videos = []
        self._start("Video wird gesucht …", lambda task: self._find_videos(task, parsed),
                    lambda result: self.show_videos(*result))

    def _ask_for_playlist(self) -> bool | None:
        """Der Link zeigt auf ein Video innerhalb einer Playlist. None = abgebrochen."""
        box = QMessageBox(QMessageBox.Icon.Question, APP_NAME,
                          "Dieser Link gehört zu einer Playlist. Was möchtest du laden?",
                          parent=self)
        whole = box.addButton("Ganze Playlist", QMessageBox.ButtonRole.AcceptRole)
        single = box.addButton("Nur dieses Video", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return {whole: True, single: False}.get(box.clickedButton())

    @staticmethod
    def _find_videos(task: Task, links: list[engine.Link]) -> tuple[list[Video], list[str]]:
        """Läuft im Hintergrund-Thread."""
        videos: dict[str, Video] = {}
        problems = []

        def load_info(video: Video) -> None:
            video.set_info(engine.fetch_info(video.url, task.runner))
            video.thumbnail = _load_thumbnail(video.info.thumbnail)

        for number, link in enumerate(links, 1):
            if len(links) > 1:
                task.progress.emit(f"Link {number} von {len(links)} wird geprüft …", None)
            try:
                if link.playlist:
                    task.progress.emit("Playlist wird gelesen …", None)
                    playlist = engine.fetch_playlist(link.playlist, task.runner)
                    for entry in playlist.entries:
                        videos.setdefault(entry.url, Video.from_entry(entry, playlist.title))
                    if playlist.unavailable:
                        problems.append(f"{playlist.title}: {playlist.unavailable} Video(s) sind "
                                        "privat oder gelöscht und fehlen in der Liste.")
                elif link.video not in videos:
                    video = Video(link.video, link.video)
                    load_info(video)
                    videos[link.video] = video
            except EngineError as error:
                if len(links) == 1:
                    raise
                problems.append(f"{link.playlist or link.video}: {error}")
                if isinstance(error, BotCheck):
                    break
        if not videos:
            raise EngineError(_shorten(problems))
        # Das erste Video ist gleich markiert, seine Sprachen sollen schon da sein.
        first = next(iter(videos.values()))
        if first.info is None:
            task.progress.emit("Sprachen des ersten Videos werden geladen …", None)
            try:
                load_info(first)
            except EngineError as error:
                task.log.emit(f"{first.title}: {error}")
        return list(videos.values()), problems

    def show_videos(self, videos: list[Video], problems: list[str] | None = None) -> None:
        self.videos = videos
        single = [video for video in videos if not video.playlist]
        if len(single) > 1:
            for number, video in enumerate(single, 1):
                video.number = number

        self.quality.clear()
        self.quality.addItem("Beste Qualität", None)
        # Hat ein Video die gewählte Auflösung nicht, nimmt yt-dlp dort die nächstkleinere.
        qualities = {res: label for video in videos if video.info
                     for res, label in video.info.qualities}
        if any(video.info is None for video in videos):
            qualities = COMMON_QUALITIES | qualities
        for resolution, label in sorted(qualities.items(), reverse=True):
            self.quality.addItem(label, resolution)

        compact = len(videos) >= COMPACT_FROM
        self._thumb_size = SMALL_THUMB_SIZE if compact else THUMB_SIZE
        self.video_list.blockSignals(True)
        self.video_list.clear()
        self.video_list.setIconSize(self._thumb_size)
        for video in videos:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, self._thumb_size.height() + 6))
            if len(videos) > 1:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
            self.video_list.addItem(item)
        self.video_list.blockSignals(False)
        self._update_summaries()
        for row in range(len(videos)):
            self._update_icon(row)
        self.video_list.setCurrentRow(0)
        self.status.setText("Auswahl treffen und „Herunterladen“ klicken.")
        self._refresh()
        if problems:
            QMessageBox.warning(self, APP_NAME,
                                f"Nicht alles wurde gefunden:\n{_shorten(problems)}")

    def _update_icon(self, row: int) -> None:
        pixmap = QPixmap()
        pixmap.loadFromData(self.videos[row].thumbnail)
        if pixmap.isNull():
            pixmap = QPixmap(self._thumb_size)
            pixmap.fill(QColor(128, 128, 128, 60))
        icon = QIcon(pixmap)
        icon.addPixmap(pixmap, QIcon.Mode.Selected)  # sonst wird das Bild eingefärbt
        self.video_list.item(row).setIcon(icon)

    def _videos_changed(self) -> None:
        if len(self.videos) > 1:
            for row, video in enumerate(self.videos):
                video.included = (
                    self.video_list.item(row).checkState() == Qt.CheckState.Checked)
        self._update_count()

    def _include_all(self, included: bool) -> None:
        self.video_list.blockSignals(True)
        for row in range(len(self.videos)):
            self.video_list.item(row).setCheckState(
                Qt.CheckState.Checked if included else Qt.CheckState.Unchecked)
        self.video_list.blockSignals(False)
        self._videos_changed()

    def _update_count(self) -> None:
        count = sum(video.included for video in self.videos)
        self.video_count.setText(f"{count} von {len(self.videos)} Videos ausgewählt")

    # -- Sprachen

    def _current(self) -> Video | None:
        row = self.video_list.currentRow()
        return self.videos[row] if 0 <= row < len(self.videos) else None

    def _show_languages(self) -> None:
        """Zeigt die Sprachen des in der Liste markierten Videos."""
        video = self._current()
        self.filter.clear()
        self.languages.blockSignals(True)
        self.languages.clear()
        for track in video.info.tracks if video and video.info else []:
            item = QListWidgetItem(track.label)
            if track.kind == "translated":
                item.setText(f"{track.label} (oft blockiert)")
                item.setToolTip("YouTube blockiert übersetzte Untertitel oft (Fehler 429).\n"
                                "Dann wird die Originalsprache verwendet.")
            item.setData(Qt.ItemDataRole.UserRole, track)
            item.setSizeHint(QSize(0, 26))
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if track in video.selected
                               else Qt.CheckState.Unchecked)
            self.languages.addItem(item)
        self.languages.blockSignals(False)
        hint = ""
        if video and video.info is None:
            fallback = "deutsche Untertitel, falls vorhanden, sonst die Originalsprache."
            hint = f"Für: {video.title}\n" + (
                f"Übernommen: {', '.join(video.wish_labels)}. Fehlt das hier: {fallback}"
                if video.wish else f"Automatisch: {fallback}")
        elif video and not video.info.tracks:
            hint = "Dieses Video hat keine Untertitel."
        elif video and len(self.videos) > 1:
            hint = f"Für: {video.title}"
        self.language_hint.setText(hint)
        self.language_hint.setVisible(bool(hint))
        missing = bool(video) and video.info is None
        self.load_button.setVisible(missing)
        self.languages.setVisible(not missing)
        self.filter.setVisible(not missing)
        self.apply_button.setEnabled(not missing)

    def load_languages(self) -> None:
        video = self._current()
        if self.task or not video or video.info:
            return
        row = self.video_list.currentRow()

        def work(task: Task) -> tuple[VideoInfo, bytes]:
            info = engine.fetch_info(video.url, task.runner)
            return info, _load_thumbnail(info.thumbnail)

        def done(result: tuple[VideoInfo, bytes]) -> None:
            info, video.thumbnail = result
            video.set_info(info)
            self._update_icon(row)
            self._update_summaries()
            self._show_languages()

        self._start("Sprachen werden geladen …", work, done)

    def _items(self) -> list[QListWidgetItem]:
        return [self.languages.item(row) for row in range(self.languages.count())]

    def _languages_changed(self) -> None:
        if video := self._current():
            video.selected = [item.data(Qt.ItemDataRole.UserRole) for item in self._items()
                              if item.checkState() == Qt.CheckState.Checked]
            self._update_summaries()

    def _update_summaries(self) -> None:
        self.video_list.blockSignals(True)
        for row, video in enumerate(self.videos):
            self.video_list.item(row).setText(video.summary)
            self.video_list.item(row).setToolTip(video.title)
        self.video_list.blockSignals(False)
        self._update_count()

    def apply_languages_to_all(self) -> None:
        current = self._current()
        if not current or not current.info:
            return
        wish = frozenset((track.language, track.kind) for track in current.selected)
        if not wish:
            self.status.setText("Bitte zuerst eine Sprache ankreuzen.")
            return
        missing = []
        for video in self.videos:
            if video is current:
                continue
            if video.info is None:
                video.wish = wish  # wird beim Herunterladen berücksichtigt
            elif matches := engine.match_tracks(video.info, wish):
                video.selected = matches
            else:
                missing.append(video.title)
        self._update_summaries()
        self.status.setText(
            f"Diese Sprache gibt es dort nicht, Auswahl bleibt: {', '.join(missing)}"
            if missing else "Sprachwahl für alle Videos übernommen.")

    def _apply_filter(self, text: str) -> None:
        for item in self._items():
            item.setHidden(text.strip().lower() not in item.text().lower())

    # -- Herunterladen

    def _prefix(self, video: Video) -> str:
        """Etwa "07 - "; mit führenden Nullen, damit jedes Programm richtig sortiert."""
        if not self.numbered.isChecked() or not video.number:
            return ""
        highest = max(v.number for v in self.videos if v.playlist == video.playlist)
        return f"{video.number:0{len(str(highest))}} - "

    def options(self, video: Video) -> Options:
        # Hat kein Video Untertitel, sind diese Felder gesperrt und ihre Häkchen zählen nicht.
        possible = self._subtitles_possible()
        return Options(
            output_dir=Path(self.folder.text()),
            subfolder=self.subfolder.isChecked(),
            playlist=video.playlist,
            prefix=self._prefix(video),
            tracks=video.selected,
            video=self.video.isChecked(),
            quality=self.quality.currentData(),
            video_subtitles=self.video_subs.currentData() if possible else engine.SUBS_NONE,
            audio=self.audio_format.currentData() if self.audio.isChecked() else None,
            transcript=self.transcript.isChecked() and possible,
            timestamps=self.timestamps.isChecked(),
            srt=self.srt.isChecked() and possible,
            thumbnail=self.thumbnail.isChecked(),
        )

    @staticmethod
    def _problem(video: Video, options: Options) -> str | None:
        if video.info is None and options.has_content:
            # Die Spuren stehen noch nicht fest, prüfbar ist nur der Wunsch.
            if not video.wish:
                return None
            options = replace(options, tracks=[SubtitleTrack(*wish) for wish in video.wish])
        elif video.info and not video.info.tracks and options.has_content:
            return None
        return options.problem()

    def download(self) -> None:
        if self.task or not self.videos:
            return
        jobs = []
        for row, video in enumerate(self.videos):
            if not video.included:
                continue
            options = self.options(video)
            if problem := self._problem(video, options):
                if len(self.videos) > 1 and options.has_content:
                    self.video_list.setCurrentRow(row)
                    problem = f"{video.title}:\n{problem}"
                QMessageBox.information(self, APP_NAME, problem)
                return
            jobs.append(Job(video.url, video.title, options, video.info, video.wish))
        if not jobs:
            QMessageBox.information(self, APP_NAME, "Bitte mindestens ein Video ankreuzen.")
            return
        self._store()
        self._start("Download startet …", lambda task: engine.download_all(
            jobs, task.runner, task.progress.emit), self._show_result)

    def _show_result(self, result: engine.Result) -> None:
        files = _shorten([path.name for path in result.files])
        self.status.setText(f"Fertig – {len(result.files)} Datei(en) gespeichert."
                            if result.files else "Es wurde nichts gespeichert.")
        if result.problems:
            text = f"Nicht alles hat geklappt:\n{_shorten(result.problems)}"
            QMessageBox.warning(self, APP_NAME,
                                f"{text}\n\nGespeichert:\n{files}" if files else text)
        else:
            QMessageBox.information(self, APP_NAME, f"Gespeichert:\n{files}")

    def cancel(self) -> None:
        if self.task:
            self.status.setText("Wird abgebrochen …")
            self.task.runner.cancel()

    def update_ytdlp(self) -> None:
        if not self.task:
            self._start("yt-dlp wird aktualisiert …",
                        lambda task: engine.update_ytdlp(task.runner), self.status.setText)

    # -- Neue Version der App

    def check_for_update(self) -> None:
        """Sucht im Hintergrund; ohne Internet passiert einfach nichts."""
        if not updater.supported():
            return

        def work(task: Task) -> updater.Update | None:
            updater.clean_up()
            return updater.check()

        self._update_task = Task(self, work)
        self._update_task.done.connect(self.offer_update)
        self._update_task.failed.connect(self.log.appendPlainText)
        self._update_task.start()

    def offer_update(self, update: updater.Update | None) -> None:
        self.available_update = update
        if update:
            self.banner_text.setText(
                f"Version {update.version} ist verfügbar (installiert ist {__version__}).")
            self.banner.show()

    def install_update(self) -> None:
        update = self.available_update
        if not self.task and update:
            self._start("Update wird geladen …", lambda task: updater.download(
                update, task.runner, task.progress.emit), self._run_installer)

    def _run_installer(self, installer: Path) -> None:
        try:
            updater.launch(installer)
        except EngineError as error:
            QMessageBox.warning(self, APP_NAME, str(error))
        else:
            self.close()

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Zielordner wählen", self.folder.text())
        if folder:
            self.folder.setText(str(Path(folder)))

    def open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder.text()))

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt-Name
        self._store()
        if self.task:
            self.task.stop()
        super().closeEvent(event)
