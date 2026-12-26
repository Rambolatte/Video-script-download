import json
import subprocess
import threading
import time

import pytest

from videoscript import engine
from videoscript.engine import Downloader, EngineError, Options, Runner, SubtitleTrack

DE = SubtitleTrack("de", "manual", "German")
EN = SubtitleTrack("en-GB", "manual", "English (UK)")
FR = SubtitleTrack("fr", "translated", "French")


@pytest.mark.parametrize("text", [
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123&index=2",
    "youtu.be/dQw4w9WgXcQ?si=abc", " https://m.youtube.com/shorts/dQw4w9WgXcQ ",
    "https://music.youtube.com/watch?v=dQw4w9WgXcQ", "https://youtube.com/live/dQw4w9WgXcQ?t=3",
])
def test_normalize_url(text):
    assert engine.normalize_url(text) == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize("text", [
    "", "hallo", "https://example.com/watch?v=dQw4w9WgXcQ", "https://youtube.com/watch?v=kurz",
    "https://youtube.com/@kanal", "https://youtube.com/playlist?list=PL1", "http://[kaputt",
    "--exec=calc",
])
def test_normalize_url_rejects(text):
    with pytest.raises(EngineError):
        engine.normalize_url(text)


def test_parse_info(raw_info):
    info = engine.parse_info(raw_info)
    assert [(t.code, t.kind, t.name) for t in info.tracks] == [
        ("de", "manual", "Deutsch"), ("en-GB", "manual", "Englisch (GB)"),
        ("en-orig", "auto", "Englisch"),
        ("de", "translated", "Deutsch"), ("fr", "translated", "Französisch")]
    assert info.qualities == [(240, "240p"), (120, "120p")]
    assert engine.default_track(info).code == "de"
    del raw_info["subtitles"]
    assert engine.default_track(engine.parse_info(raw_info)).code == "en-orig"


def test_safe_filename():
    assert engine.safe_filename('a: "b" / c?') == "a b c"
    assert engine.safe_filename("...") == "Video"
    assert engine.safe_filename("CON") == "_CON"
    assert engine.safe_filename("Ende. ") == "Ende"
    assert len(engine.safe_filename("x" * 500)) == 120


def test_options_problem(tmp_path):
    assert Options(tmp_path).problem()
    assert Options(tmp_path, transcript=True).problem()
    assert Options(tmp_path, [DE, EN], video=True, video_subtitles="burn").problem()
    assert Options(tmp_path, video=True).problem() is None
    assert Options(tmp_path, [DE], srt=True).problem() is None


# ---- mit echtem yt-dlp und ffmpeg gegen den lokalen Server


def probe(path):
    output = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)])
    return json.loads(output)["streams"]


def download(raw, folder, **options):
    log = []
    result = Downloader(engine.parse_info(raw), Options(folder, **options), Runner(log.append)).run()
    assert not list(folder.glob(".laden-*")), "Arbeitsordner wurde nicht entfernt"
    return result, "\n".join(log)


def test_everything_with_embedded_subtitles(served_info, tmp_path):
    result, log = download(
        served_info, tmp_path, tracks=[DE, EN], video=True, video_subtitles="embed",
        audio="mp3", transcript=True, srt=True, thumbnail=True)
    assert result.problems == [], log
    base = "Test Größe Teil 1"
    assert sorted(path.name for path in result.files) == sorted(base + suffix for suffix in (
        ".de.txt", ".de.srt", ".en-GB.txt", ".en-GB.srt", ".mp4", ".mp3", ".jpg"))
    text = (tmp_path / f"{base}.de.txt").read_text(encoding="utf-8-sig")
    assert text == "Schöne Grüße. Zweite Zeile.\n"
    streams = probe(tmp_path / f"{base}.mp4")
    assert [s["codec_name"] for s in streams] == ["h264", "aac", "mov_text", "mov_text"]
    # Je nach ffmpeg-Version "deu" oder "ger": beides steht in ISO 639-2 für Deutsch.
    languages = [s["tags"]["language"] for s in streams[2:]]
    assert languages in (["deu", "eng"], ["ger", "eng"])
    assert streams[0]["height"] == 240
    assert probe(tmp_path / f"{base}.mp3")[0]["codec_name"] == "mp3"


def test_quality_burn_in_and_no_overwrite(served_info, tmp_path):
    (tmp_path / "Test Größe Teil 1.mp4").write_text("vorhanden")
    result, log = download(served_info, tmp_path, tracks=[DE], video=True, quality=120,
                           video_subtitles="burn")
    assert result.problems == [], log
    (path,) = result.files
    assert path.name == "Test Größe Teil 1 (2).mp4"
    streams = probe(path)
    assert [s["codec_type"] for s in streams] == ["video", "audio"]
    assert streams[0]["height"] == 120
    # Das Testbild ist schwarz: helle Pixel können nur vom Untertitel stammen.
    frame = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", "0.5", "-i", str(path),
                                     "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"])
    assert max(frame) > 150


def test_failed_language_does_not_stop_the_rest(served_info, tmp_path):
    result, _ = download(served_info, tmp_path, tracks=[FR, DE], video=True,
                         video_subtitles="embed", transcript=True)
    assert [path.suffix for path in result.files] == [".txt", ".mp4"]
    assert len(result.problems) == 1 and "Französisch" in result.problems[0]


def limit_translations(raw):
    for code in ("fr", "de"):
        for entry in raw["automatic_captions"][code]:
            entry["url"] = entry["url"].rsplit("/", 1)[0] + f"/limited?tlang={code}"


def test_blocked_translation_falls_back_to_original(served_info, tmp_path):
    limit_translations(served_info)
    del served_info["subtitles"]
    result, log = download(served_info, tmp_path, transcript=True, video=True,
                           video_subtitles="burn", tracks=[SubtitleTrack("de", "translated")])
    assert [p.name.partition(".")[2] for p in result.files] == ["en.auto.txt", "mp4"], log
    assert result.files[0].read_text(encoding="utf-8-sig") == "Hello there.\n"
    (problem,) = result.problems
    assert "Deutsch" in problem and "429" in problem
    assert "Englisch – automatisch erkannt" in problem


def test_blocked_translations_keep_other_choices(served_info, tmp_path):
    limit_translations(served_info)
    result, log = download(served_info, tmp_path, srt=True,
                           tracks=[SubtitleTrack("de", "translated"), FR, EN])
    assert [p.name.partition(".")[2] for p in result.files] == ["en-GB.srt"], log
    (problem,) = result.problems
    assert "Deutsch, Französisch" in problem and "Stattdessen" not in problem


def test_manual_and_automatic_track_of_same_language(served_info, tmp_path):
    result, _ = download(served_info, tmp_path, srt=True,
                         tracks=[DE, SubtitleTrack("de", "translated"),
                                 SubtitleTrack("en-orig", "auto")])
    assert [p.name.partition(".")[2] for p in result.files] == [
        "de.srt", "de.auto.srt", "en.auto.srt"]


def test_fetch_info(server):
    info = engine.fetch_info(f"{server}/both.mp4", Runner())
    assert info.title == "both"


def test_fetch_info_error(server):
    with pytest.raises(EngineError):
        engine.fetch_info(f"{server}/fehlt.mp4", Runner())


def test_cancel_kills_process(tmp_path):
    runner = Runner()
    threading.Timer(0.5, runner.cancel).start()
    started = time.monotonic()
    with pytest.raises(engine.Cancelled):
        runner.stream(["ffmpeg", "-loglevel", "error", "-re", "-f", "lavfi", "-i", "sine",
                       "-t", "30", "-f", "null", "-"], tmp_path)
    assert time.monotonic() - started < 10


def test_subfolder_only_when_something_was_saved(served_info, tmp_path):
    result, _ = download(served_info, tmp_path, subfolder=True, tracks=[DE], transcript=True)
    folder = tmp_path / "Test Größe Teil 1"
    assert result.files == [folder / "Test Größe Teil 1.de.txt"]

    served_info["title"] = "Anderes"
    result, _ = download(served_info, tmp_path, subfolder=True, transcript=True,
                         tracks=[SubtitleTrack("xx", "manual")])
    assert result.problems and list(tmp_path.iterdir()) == [folder]


def test_download_all_continues_after_failure(served_info, tmp_path):
    info = engine.parse_info(served_info)
    blocker = tmp_path / "datei"
    blocker.write_text("")
    steps = []
    result = engine.download_all(
        [(info, Options(blocker / "x", [DE], transcript=True)),
         (info, Options(tmp_path, [DE], transcript=True))],
        Runner(), lambda text, percent: steps.append(text))
    assert len(result.files) == 1 and len(result.problems) == 1
    assert result.problems[0].startswith(info.title)
    assert steps[-1].startswith("Video 2 von 2 · ")
