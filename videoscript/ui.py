"""Oberfläche (PySide6)."""

from __future__ import annotations

import threading
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QSettings, QSize, QStandardPaths, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from . import APP_NAME, engine
from .engine import Cancelled, EngineError, Options, Runner, SubtitleTrack, VideoInfo

CHECK_ICON = Path(__file__).with_name("assets") / "check.svg"

STYLE = """
QWidget { font-size: 10pt; }
QLineEdit, QComboBox, QPushButton { padding: 6px 10px; }
QGroupBox { font-weight: 600; margin-top: 14px; padding: 12px 8px 8px 8px;
            border: 1px solid palette(mid); border-radius: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; }
QScrollArea#links { border: none; }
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

THUMB_SIZE = QSize(112, 63)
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
    """Ein gefundenes Video und die dafür angekreuzten Sprachen."""

    info: VideoInfo
    thumbnail: bytes = b""
    selected: list[SubtitleTrack] = field(default_factory=list)

    @property
    def summary(self) -> str:
        info = self.info
        parts = [info.channel, _duration(info.duration) if info.duration else ""]
        if info.tracks:
            languages = ", ".join(track.label for track in self.selected)
            parts.append(f"Sprache: {languages or 'keine'}")
        else:
            parts.append("keine Untertitel vorhanden")
        return f"{info.title}\n{' · '.join(part for part in parts if part)}"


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
        self.setWindowTitle(APP_NAME)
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

        self.video_list = QListWidget(objectName="videos")
        self.video_list.setIconSize(THUMB_SIZE)
        self.video_list.setSpacing(3)
        self.video_list.currentRowChanged.connect(self._show_languages)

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
        layout.addLayout(url_row)
        layout.addWidget(self.video_list)
        layout.addLayout(columns, 1)
        layout.addLayout(folder_row)
        layout.addWidget(self.subfolder)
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
        self.languages.itemChanged.connect(self._languages_changed)
        self.language_hint = QLabel(wordWrap=True)
        self.language_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.language_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.apply_button = QPushButton("Sprachwahl für alle Videos übernehmen")
        self.apply_button.clicked.connect(self.apply_languages_to_all)
        group = QGroupBox("Sprache für Transkript und Untertitel")
        layout = QVBoxLayout(group)
        layout.addWidget(self.language_hint)
        layout.addWidget(self.filter)
        layout.addWidget(self.languages, 1)
        layout.addWidget(self.apply_button)
        return group

    # -- Einstellungen

    def _persisted(self) -> dict[str, QCheckBox]:
        return {"video": self.video, "audio": self.audio, "transcript": self.transcript,
                "timestamps": self.timestamps, "srt": self.srt, "thumbnail": self.thumbnail,
                "subfolder": self.subfolder}

    def _restore(self) -> None:
        downloads = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation) or str(Path.home())
        self.folder.setText(str(self.settings.value("folder", downloads)))
        for name, box in self._persisted().items():
            default = name in ("video", "transcript")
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
        has_subtitles = any(video.info.tracks for video in self.videos)
        for widget in (self.links, self.add_button, self.analyze_button, self.update_button,
                       self.folder_button, self.subfolder):
            widget.setEnabled(not busy)
        self.video_list.setVisible(loaded)
        self.video_list.setFixedHeight(min(len(self.videos), 2) * (THUMB_SIZE.height() + 12) + 8)
        self.apply_button.setVisible(len(self.videos) > 1)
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
        urls = []
        for link in links:
            try:
                url = engine.normalize_url(link)
            except EngineError as error:
                self.status.setText(f"{link}: {error}")
                return
            if url not in urls:
                urls.append(url)

        def work(task: Task) -> tuple[list[Video], list[str]]:
            videos, problems = [], []
            for number, url in enumerate(urls, 1):
                if len(urls) > 1:
                    task.progress.emit(f"Video {number} von {len(urls)} wird gesucht …", None)
                try:
                    info = engine.fetch_info(url, task.runner)
                except EngineError as error:
                    if len(urls) == 1:
                        raise
                    problems.append(f"{url}: {error}")
                else:
                    videos.append(Video(info, _load_thumbnail(info.thumbnail)))
            if not videos:
                raise EngineError(_shorten(problems))
            return videos, problems

        self.videos = []
        self._start("Video wird gesucht …", work, lambda result: self.show_videos(*result))

    def show_videos(self, videos: list[Video], problems: list[str] | None = None) -> None:
        self.videos = videos
        for video in videos:
            track = engine.default_track(video.info)
            video.selected = [track] if track else []

        self.quality.clear()
        self.quality.addItem("Beste Qualität", None)
        # Hat ein Video die gewählte Auflösung nicht, nimmt yt-dlp dort die nächstkleinere.
        qualities = {res: label for video in videos for res, label in video.info.qualities}
        for resolution, label in sorted(qualities.items(), reverse=True):
            self.quality.addItem(label, resolution)

        self.video_list.clear()
        for video in videos:
            pixmap = QPixmap()
            pixmap.loadFromData(video.thumbnail)
            item = QListWidgetItem(video.summary)
            item.setToolTip(video.info.title)
            if not pixmap.isNull():
                icon = QIcon(pixmap)
                icon.addPixmap(pixmap, QIcon.Mode.Selected)  # sonst wird das Bild eingefärbt
                item.setIcon(icon)
            item.setSizeHint(QSize(0, THUMB_SIZE.height() + 6))
            self.video_list.addItem(item)
        self.video_list.setCurrentRow(0)
        self.status.setText("Auswahl treffen und „Herunterladen“ klicken.")
        self._refresh()
        if problems:
            QMessageBox.warning(self, APP_NAME,
                                f"Diese Links konnten nicht geladen werden:\n{_shorten(problems)}")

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
        for track in video.info.tracks if video else []:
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
        if video and not video.info.tracks:
            hint = "Dieses Video hat keine Untertitel."
        elif video and len(self.videos) > 1:
            hint = f"Für: {video.info.title}"
        self.language_hint.setText(hint)
        self.language_hint.setVisible(bool(hint))

    def _items(self) -> list[QListWidgetItem]:
        return [self.languages.item(row) for row in range(self.languages.count())]

    def _languages_changed(self) -> None:
        if video := self._current():
            video.selected = [item.data(Qt.ItemDataRole.UserRole) for item in self._items()
                              if item.checkState() == Qt.CheckState.Checked]
            self._update_summaries()

    def _update_summaries(self) -> None:
        for row, video in enumerate(self.videos):
            self.video_list.item(row).setText(video.summary)

    def apply_languages_to_all(self) -> None:
        current = self._current()
        if not current:
            return
        wanted = {(track.language, track.kind) for track in current.selected}
        missing = []
        for video in self.videos:
            if video is current:
                continue
            matches = [t for t in video.info.tracks if (t.language, t.kind) in wanted]
            if matches or not wanted:
                video.selected = matches
            else:
                missing.append(video.info.title)
        self._update_summaries()
        self.status.setText(
            f"Diese Sprache gibt es dort nicht, Auswahl bleibt: {', '.join(missing)}"
            if missing else "Sprachwahl für alle Videos übernommen.")

    def _apply_filter(self, text: str) -> None:
        for item in self._items():
            item.setHidden(text.strip().lower() not in item.text().lower())

    # -- Herunterladen

    def options(self, video: Video) -> Options:
        # Ohne Untertitel zählen die zugehörigen Häkchen für dieses Video nicht.
        has_subtitles = bool(video.info.tracks)
        return Options(
            output_dir=Path(self.folder.text()),
            subfolder=self.subfolder.isChecked(),
            tracks=video.selected,
            video=self.video.isChecked(),
            quality=self.quality.currentData(),
            video_subtitles=(self.video_subs.currentData() if has_subtitles
                             else engine.SUBS_NONE),
            audio=self.audio_format.currentData() if self.audio.isChecked() else None,
            transcript=self.transcript.isChecked() and has_subtitles,
            timestamps=self.timestamps.isChecked(),
            srt=self.srt.isChecked() and has_subtitles,
            thumbnail=self.thumbnail.isChecked(),
        )

    def download(self) -> None:
        if self.task or not self.videos:
            return
        wants_text = self.transcript.isChecked() or self.srt.isChecked()
        jobs, skipped = [], []
        for row, video in enumerate(self.videos):
            options = self.options(video)
            if len(self.videos) > 1 and wants_text and not video.info.tracks:
                skipped.append(f"{video.info.title}: Dieses Video hat keine Untertitel.")
                if not (options.video or options.audio or options.thumbnail):
                    continue
            if problem := options.problem():
                if len(self.videos) > 1 and not video.selected:
                    self.video_list.setCurrentRow(row)
                    problem = f"{video.info.title}:\n{problem}"
                QMessageBox.information(self, APP_NAME, problem)
                return
            jobs.append((video.info, options))
        self._store()

        def work(task: Task) -> engine.Result:
            result = engine.download_all(jobs, task.runner, task.progress.emit)
            result.problems = skipped + result.problems
            return result

        self._start("Download startet …", work, self._show_result)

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
