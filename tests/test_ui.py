import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from videoscript import engine, ui


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    messages = []
    for kind in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, kind, lambda *args: messages.append(args[2]))
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = ui.MainWindow(settings)
    window.messages = messages
    window.folder.setText(str(tmp_path / "ziel"))
    window.show()
    yield window
    window.close()
    app.processEvents()


def wait(window):
    deadline = time.monotonic() + 60
    while window.task and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert window.task is None


def test_invalid_link(window):
    window.url.setText("https://example.com")
    window.analyze()
    assert "kein gültiger Link" in window.status.text()
    assert not window.download_button.isEnabled()


def test_analyze_and_download(window, server, served_info, monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "fetch_info", lambda url, runner: engine.parse_info(served_info))
    monkeypatch.setattr(ui, "_load_thumbnail", lambda url: b"")
    window.url.setText("https://youtu.be/abcdefghijk")
    window.analyze()
    wait(window)
    assert window.title.text().startswith("Test")
    assert [t.code for t in window.options().tracks] == ["de"]
    window.filter.setText("franz")
    assert [i.text() for i in window._items() if not i.isHidden()] == [
        "Französisch – maschinell übersetzt (oft blockiert)"]
    assert window.options().video_subtitles == engine.SUBS_EMBED
    window.download()
    assert window.cancel_button.isEnabled() and not window.download_button.isEnabled()
    wait(window)
    assert {p.suffix for p in (tmp_path / "ziel").iterdir()} == {".txt", ".mp4"}
    assert "Gespeichert" in window.messages[-1]


def test_nothing_selected(window, raw_info):
    window.show_info(engine.parse_info(raw_info))
    for box in window._persisted().values():
        box.setChecked(False)
    window.download()
    assert window.task is None and "mindestens eine" in window.messages[-1]


def test_failure_is_shown_and_unlocks(window, monkeypatch):
    def fail(url, runner):
        raise engine.EngineError("Das Video ist privat.")
    monkeypatch.setattr(engine, "fetch_info", fail)
    window.url.setText("https://youtu.be/abcdefghijk")
    window.analyze()
    wait(window)
    assert window.messages == ["Das Video ist privat."]
    assert window.analyze_button.isEnabled()


def test_video_without_subtitles_can_be_downloaded(window, raw_info):
    del raw_info["subtitles"], raw_info["automatic_captions"]
    window.show_info(engine.parse_info(raw_info))
    options = window.options()
    assert options.video and not options.transcript and not options.needs_subtitles
    assert options.problem() is None
    assert not window.transcript.isEnabled()
