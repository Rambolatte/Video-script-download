"""Oberfläche (PySide6)."""

from __future__ import annotations

import threading
import urllib.request
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QSettings, QStandardPaths, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from . import APP_NAME, engine
from .engine import Cancelled, Downloader, EngineError, Options, Runner

STYLE = """
QWidget { font-size: 10pt; }
QLineEdit, QComboBox, QPushButton { padding: 6px 10px; }
QGroupBox { font-weight: 600; margin-top: 14px; padding: 12px 8px 8px 8px;
            border: 1px solid palette(mid); border-radius: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; }
QFrame#card { border: 1px solid palette(mid); border-radius: 8px; }
QLabel#title { font-size: 13pt; font-weight: 600; }
QPushButton#primary { background: #c4302b; color: white; border: none; border-radius: 6px;
                      padding: 8px 20px; font-weight: 600; }
QPushButton#primary:hover { background: #a92722; }
QPushButton#primary:disabled { background: palette(mid); color: palette(dark); }
"""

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


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        self.settings = settings or QSettings(APP_NAME, APP_NAME)
        self.info: engine.VideoInfo | None = None
        self.task: Task | None = None
        self.setWindowTitle(APP_NAME)
        self.setStyleSheet(STYLE)
        self.resize(900, 760)
        self._build()
        self._restore()
        self._refresh()

    # -- Aufbau

    def _build(self) -> None:
        self.url = QLineEdit(placeholderText="YouTube-Link hier einfügen …", clearButtonEnabled=True)
        self.url.returnPressed.connect(self.analyze)
        self.analyze_button = QPushButton("Video laden", objectName="primary")
        self.analyze_button.clicked.connect(self.analyze)
        url_row = QHBoxLayout()
        url_row.addWidget(self.url, 1)
        url_row.addWidget(self.analyze_button)

        self.thumb = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.thumb.setFixedSize(160, 90)
        self.title = QLabel(objectName="title", wordWrap=True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.details = QLabel()
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        card_text = QVBoxLayout()
        card_text.addStretch()
        card_text.addWidget(self.title)
        card_text.addWidget(self.details)
        card_text.addStretch()
        self.card = QFrame(objectName="card")
        card_layout = QHBoxLayout(self.card)
        card_layout.addWidget(self.thumb)
        card_layout.addLayout(card_text, 1)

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
        layout.addWidget(self.card)
        layout.addLayout(columns, 1)
        layout.addLayout(folder_row)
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
        self.languages.itemChanged.connect(self._show_selected_languages)
        self.selected_languages = QLabel(wordWrap=True)
        self.selected_languages.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        group = QGroupBox("Sprache für Transkript und Untertitel")
        layout = QVBoxLayout(group)
        layout.addWidget(self.filter)
        layout.addWidget(self.languages, 1)
        layout.addWidget(self.selected_languages)
        return group

    # -- Einstellungen

    def _persisted(self) -> dict[str, QCheckBox]:
        return {"video": self.video, "audio": self.audio, "transcript": self.transcript,
                "timestamps": self.timestamps, "srt": self.srt, "thumbnail": self.thumbnail}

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
        busy, loaded = self.task is not None, self.info is not None
        has_subtitles = self.languages.count() > 0
        for widget in (self.url, self.analyze_button, self.update_button, self.folder_button):
            widget.setEnabled(not busy)
        self.card.setVisible(loaded)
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
        try:
            url = engine.normalize_url(self.url.text())
        except EngineError as error:
            self.status.setText(str(error))
            return

        def work(task: Task):
            info = engine.fetch_info(url, task.runner)
            return info, _load_thumbnail(info.thumbnail)

        self.info = None
        self._start("Video wird gesucht …", work, lambda result: self.show_info(*result))

    def show_info(self, info: engine.VideoInfo, thumbnail: bytes = b"") -> None:
        self.info = info
        self.title.setText(info.title)
        self.details.setText(" · ".join(
            part for part in (info.channel, _duration(info.duration) if info.duration else "")
            if part))
        pixmap = QPixmap()
        pixmap.loadFromData(thumbnail)
        self.thumb.setPixmap(pixmap if pixmap.isNull() else pixmap.scaled(
            self.thumb.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        self.thumb.setVisible(not pixmap.isNull())

        self.quality.clear()
        self.quality.addItem("Beste Qualität", None)
        for resolution, label in info.qualities:
            self.quality.addItem(label, resolution)

        self.filter.clear()
        self.languages.clear()
        preselected = engine.default_track(info)
        for track in info.tracks:
            item = QListWidgetItem(track.label)
            if track.kind == "translated":
                item.setText(f"{track.label} (oft blockiert)")
                item.setToolTip("YouTube blockiert übersetzte Untertitel oft (Fehler 429).\n"
                                "Dann wird die Originalsprache verwendet.")
            item.setData(Qt.ItemDataRole.UserRole, track)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if track == preselected
                               else Qt.CheckState.Unchecked)
            self.languages.addItem(item)
        self._show_selected_languages()
        self.status.setText("Auswahl treffen und „Herunterladen“ klicken.")
        self._refresh()

    def _items(self) -> list[QListWidgetItem]:
        return [self.languages.item(row) for row in range(self.languages.count())]

    def _checked_items(self) -> list[QListWidgetItem]:
        return [item for item in self._items() if item.checkState() == Qt.CheckState.Checked]

    def _show_selected_languages(self) -> None:
        names = ", ".join(item.text() for item in self._checked_items())
        if not self.languages.count():
            self.selected_languages.setText("Dieses Video hat keine Untertitel.")
        else:
            self.selected_languages.setText(f"Ausgewählt: {names or 'keine'}")

    def _apply_filter(self, text: str) -> None:
        for item in self._items():
            item.setHidden(text.strip().lower() not in item.text().lower())

    def options(self) -> Options:
        # Ohne Untertitel sind diese Felder gesperrt, ihre Häkchen zählen dann nicht.
        has_subtitles = self.languages.count() > 0
        return Options(
            output_dir=Path(self.folder.text()),
            tracks=[item.data(Qt.ItemDataRole.UserRole) for item in self._checked_items()],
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
        if self.task or not self.info:
            return
        info, options = self.info, self.options()
        if problem := options.problem():
            QMessageBox.information(self, APP_NAME, problem)
            return
        self._store()
        self._start("Download startet …", lambda task: Downloader(
            info, options, task.runner, task.progress.emit).run(), self._show_result)

    def _show_result(self, result: engine.Result) -> None:
        files = "\n".join(f"• {path.name}" for path in result.files)
        self.status.setText(f"Fertig – {len(result.files)} Datei(en) gespeichert."
                            if result.files else "Es wurde nichts gespeichert.")
        if result.problems:
            problems = "\n".join(f"• {problem}" for problem in result.problems)
            text = f"Nicht alles hat geklappt:\n{problems}"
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
