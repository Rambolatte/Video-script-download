import copy
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QMessageBox

from videoscript import engine, ui, updater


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
    window.links.edits()[0].setText("https://example.com")
    window.analyze()
    assert "kein gültiger Link" in window.status.text()
    assert not window.download_button.isEnabled()


def test_analyze_and_download(window, server, served_info, monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "fetch_info", lambda url, runner: engine.parse_info(served_info))
    monkeypatch.setattr(ui, "_load_thumbnail", lambda url: b"")
    window.links.edits()[0].setText("https://youtu.be/abcdefghijk")
    window.analyze()
    wait(window)
    assert window.video_list.item(0).text().startswith("Test")
    assert [t.code for t in window.options(window.videos[0]).tracks] == ["de"]
    window.filter.setText("franz")
    assert [i.text() for i in window._items() if not i.isHidden()] == [
        "Französisch – maschinell übersetzt (oft blockiert)"]
    assert window.options(window.videos[0]).video_subtitles == engine.SUBS_EMBED
    window.download()
    assert window.cancel_button.isEnabled() and not window.download_button.isEnabled()
    wait(window)
    assert {p.suffix for p in (tmp_path / "ziel").iterdir()} == {".txt", ".mp4"}
    assert "Gespeichert" in window.messages[-1]


def test_nothing_selected(window, raw_info):
    window.show_videos([ui.Video.from_info(engine.parse_info(raw_info))])
    for box in window._persisted().values():
        box.setChecked(False)
    window.download()
    assert window.task is None and "mindestens eine" in window.messages[-1]


def test_failure_is_shown_and_unlocks(window, monkeypatch):
    def fail(url, runner):
        raise engine.EngineError("Das Video ist privat.")
    monkeypatch.setattr(engine, "fetch_info", fail)
    window.links.edits()[0].setText("https://youtu.be/abcdefghijk")
    window.analyze()
    wait(window)
    assert window.messages == ["Das Video ist privat."]
    assert window.analyze_button.isEnabled()


def test_video_without_subtitles_can_be_downloaded(window, raw_info):
    del raw_info["subtitles"], raw_info["automatic_captions"]
    window.show_videos([ui.Video.from_info(engine.parse_info(raw_info))])
    options = window.options(window.videos[0])
    assert options.video and not options.transcript and not options.needs_subtitles
    assert options.problem() is None
    assert not window.transcript.isEnabled()


LINKS = ["https://youtu.be/aaaaaaaaaaa", "https://youtu.be/bbbbbbbbbbb",
         "https://youtu.be/ccccccccccc"]


def test_plus_and_minus_manage_link_fields(window):
    window.add_button.click()
    window.add_button.click()
    for edit, link in zip(window.links.edits(), LINKS):
        edit.setText(link)
    assert window.links.links() == LINKS
    window.links._rows[1][2].click()
    assert window.links.links() == [LINKS[0], LINKS[2]]
    window.links.edits()[0].setText(" ".join(LINKS[:2]))
    assert window.links.links() == LINKS


def test_several_videos_with_folders(window, served_info, monkeypatch, tmp_path):
    def fetch(url, runner):
        if url.endswith("bbbbbbbbbbb"):
            raise engine.EngineError("Das Video ist privat.")
        raw = copy.deepcopy(served_info)
        raw["title"] = url[-1].upper()
        if raw["title"] == "C":
            del raw["subtitles"], raw["automatic_captions"]
        return engine.parse_info(raw)

    monkeypatch.setattr(engine, "fetch_info", fetch)
    monkeypatch.setattr(ui, "_load_thumbnail", lambda url: b"")
    # Doppelte Links zählen nur einmal.
    window.links.edits()[0].setText(" ".join([*LINKS, LINKS[0]]))
    window.analyze()
    wait(window)
    assert [video.title for video in window.videos] == ["A", "C"]
    assert "privat" in window.messages[-1]

    window.subfolder.setChecked(True)
    window.download()
    wait(window)
    target = tmp_path / "ziel"
    assert sorted(str(p.relative_to(target).as_posix()) for p in target.rglob("*.*")) == [
        "1 - A/1 - A.de.txt", "1 - A/1 - A.mp4", "2 - C/2 - C.mp4"]
    assert "C: Dieses Video hat keine Untertitel." in window.messages[-1]


def test_languages_belong_to_each_video(window, raw_info):
    other = copy.deepcopy(raw_info)
    other["title"] = "Zweites"
    del other["subtitles"]
    window.show_videos([ui.Video.from_info(engine.parse_info(raw_info)), ui.Video.from_info(engine.parse_info(other))])
    assert [[t.code for t in v.selected] for v in window.videos] == [["de"], ["en-orig"]]

    for item in window._items():
        chosen = item.text().startswith("Französisch")
        item.setCheckState(Qt.CheckState.Checked if chosen else Qt.CheckState.Unchecked)
    assert [[t.code for t in v.selected] for v in window.videos] == [["fr"], ["en-orig"]]
    window.apply_button.click()
    assert [[t.code for t in v.selected] for v in window.videos] == [["fr"], ["fr"]]

    window.video_list.setCurrentRow(1)
    assert "Zweites" in window.language_hint.text()
    window._items()[0].setCheckState(Qt.CheckState.Checked)
    assert len(window.videos[1].selected) == 2 and len(window.videos[0].selected) == 1


def test_missing_language_names_the_video(window, raw_info):
    videos = [ui.Video.from_info(engine.parse_info(raw_info)), ui.Video.from_info(engine.parse_info(raw_info))]
    window.show_videos(videos)
    videos[1].selected = []
    window.download()
    assert window.task is None
    assert window.video_list.currentRow() == 1 and "Sprache" in window.messages[-1]


def test_checked_boxes_look_different(window, raw_info):
    window.show_videos([ui.Video.from_info(engine.parse_info(raw_info))])
    QApplication.processEvents()

    def colors(checked):
        window.srt.setChecked(checked)
        image = window.srt.grab().toImage()
        side = window.srt.height()
        return {image.pixelColor(x, y).name() for x in range(side) for y in range(side)}

    green = QColor("#2ea44f").name()
    assert green in colors(True) and green not in colors(False)
    assert "#ffffff" in colors(True), "Häkchen fehlt"


def playlist_window(window, monkeypatch, served_info, link):
    entries = [engine.PlaylistEntry(
        f"https://www.youtube.com/watch?v={c * 11}", c, "Kanal", 60, n)
        for n, c in enumerate("ABCDE", 1)]
    fetched = []

    def fetch(url, runner):
        fetched.append(url[-1])
        raw = copy.deepcopy(served_info)
        raw["title"] = url[-1]
        return engine.parse_info(raw)

    monkeypatch.setattr(engine, "fetch_info", fetch)
    monkeypatch.setattr(engine, "fetch_playlist",
                        lambda url, runner: engine.Playlist("Liste", entries, unavailable=2))
    monkeypatch.setattr(ui, "_load_thumbnail", lambda url: b"")
    window.links.edits()[0].setText(link)
    window.analyze()
    wait(window)
    return fetched


def test_playlist(window, monkeypatch, served_info, tmp_path):
    fetched = playlist_window(window, monkeypatch, served_info,
                              "https://www.youtube.com/playlist?list=PL123")
    assert fetched == ["A"], "nur das erste Video wird vorab abgefragt"
    assert "2 Video(s)" in window.messages[-1]
    assert "automatisch" in window.video_list.item(1).text()
    assert window.quality.findData(1080) > 0

    # Englisch (automatisch) für alle, danach nur B und C herunterladen.
    for item in window._items():
        item.setCheckState(Qt.CheckState.Checked if "erkannt" in item.text()
                           else Qt.CheckState.Unchecked)
    window.apply_button.click()
    window._include_all(False)
    window.download()
    assert "mindestens ein Video" in window.messages[-1]
    for row in (1, 2):
        window.video_list.item(row).setCheckState(Qt.CheckState.Checked)
    assert window.video_count.text() == "2 von 5 Videos ausgewählt"

    window.video_list.setCurrentRow(1)
    assert window.load_button.isVisible() and not window.languages.isVisible()
    window.load_button.click()
    wait(window)
    assert window.languages.isVisible()
    assert [t.code for t in window.videos[1].selected] == ["en-orig"]

    window.video.setChecked(False)
    window.download()
    wait(window)
    assert fetched == ["A", "B", "C"]
    target = tmp_path / "ziel"
    assert sorted(p.relative_to(target).as_posix() for p in target.rglob("*.txt")) == [
        "Liste/2 - B.en.auto.txt", "Liste/3 - C.en.auto.txt"]


def test_numbers_keep_the_playlist_order(window, raw_info):
    entries = [ui.Video.from_entry(engine.PlaylistEntry(str(n), f"Folge {n}", position=n), "P")
               for n in (1, 2, 12)]
    window.show_videos([*entries, ui.Video.from_info(engine.parse_info(raw_info))])
    prefixes = [window.options(video).prefix for video in window.videos]
    assert prefixes == ["01 - ", "02 - ", "12 - ", ""], "ein einzelnes Video braucht keine Nummer"
    assert window.video_list.item(2).text().startswith("12. Folge 12")
    window.numbered.setChecked(False)
    assert window.options(window.videos[0]).prefix == ""


@pytest.mark.parametrize("answer, titles", [(True, "ABCDE"), (False, "A"), (None, "")])
def test_link_with_video_and_playlist_asks(window, monkeypatch, served_info, answer, titles):
    monkeypatch.setattr(ui.MainWindow, "_ask_for_playlist", lambda self: answer)
    playlist_window(window, monkeypatch, served_info,
                    "https://www.youtube.com/watch?v=AAAAAAAAAAA&list=PL123")
    assert "".join(video.title for video in window.videos) == titles


def test_update_is_offered_and_installed(window, monkeypatch, tmp_path):
    update = updater.Update("9.0.0", "https://example.invalid", 1, "00")
    launched = []
    monkeypatch.setattr(updater, "download", lambda u, runner, progress: tmp_path / "setup.exe")
    monkeypatch.setattr(updater, "launch", launched.append)
    window.offer_update(None)
    assert not window.banner.isVisible()
    window.offer_update(update)
    assert window.banner.isVisible() and "9.0.0" in window.banner_text.text()
    window.install_button.click()
    wait(window)
    assert launched == [tmp_path / "setup.exe"] and not window.isVisible()
