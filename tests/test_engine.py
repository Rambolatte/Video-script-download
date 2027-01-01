import copy
import json
import subprocess
import threading
import time

import pytest

from videoscript import engine
from videoscript.engine import Downloader, EngineError, Job, Options, Runner, SubtitleTrack

DE = SubtitleTrack("de", "manual", "German")
EN = SubtitleTrack("en-GB", "manual", "English (UK)")
FR = SubtitleTrack("fr", "translated", "French")


VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
PLAYLIST = "https://www.youtube.com/playlist?list=PL123"


@pytest.mark.parametrize("text, video, playlist", [
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123&index=2", VIDEO, PLAYLIST),
    ("https://youtube.com/playlist?list=PL123&si=x", "", PLAYLIST),
    ("https://music.youtube.com/playlist?list=PL123", "", PLAYLIST),
    ("https://youtu.be/dQw4w9WgXcQ?list=PL123", VIDEO, PLAYLIST),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ", VIDEO, ""),
    ("youtu.be/dQw4w9WgXcQ?si=abc", VIDEO, ""),
    (" https://m.youtube.com/shorts/dQw4w9WgXcQ ", VIDEO, ""),
    ("https://music.youtube.com/watch?v=dQw4w9WgXcQ", VIDEO, ""),
    ("https://youtube.com/live/dQw4w9WgXcQ?t=3", VIDEO, ""),
])
def test_parse_link(text, video, playlist):
    assert engine.parse_link(text) == engine.Link(video, playlist)


@pytest.mark.parametrize("text", [
    "", "hallo", "https://example.com/watch?v=dQw4w9WgXcQ", "https://youtube.com/watch?v=kurz",
    "https://youtube.com/@kanal", "https://youtube.com/playlist", "http://[kaputt",
    "--exec=calc", "https://youtube.com/playlist?list=RDabc", "https://example.com/?list=PL123",
])
def test_parse_link_rejects(text):
    with pytest.raises(EngineError):
        engine.parse_link(text)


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


def test_playlist_folder_and_path_length(served_info, tmp_path):
    served_info["title"] = "x" * 200
    result, _ = download(served_info, tmp_path, subfolder=True, playlist="Meine: Liste", prefix="07 - ",
                         tracks=[DE], srt=True)
    (path,) = result.files
    folder, sub, name = path.relative_to(tmp_path).parts
    assert sub.startswith("07 - x") and name.startswith("07 - x")
    assert (folder, len(sub), len(name)) == ("Meine Liste", 60, 80 + len(".de.srt"))


def test_download_all_continues_after_failure(served_info, tmp_path):
    info = engine.parse_info(served_info)
    blocker = tmp_path / "datei"
    blocker.write_text("")
    steps = []
    result = engine.download_all(
        [Job("", "Eins", Options(blocker / "x", [DE], transcript=True), info),
         Job("", "Zwei", Options(tmp_path, [DE], transcript=True), info)],
        Runner(), lambda text, percent: steps.append(text))
    assert len(result.files) == 1 and len(result.problems) == 1
    assert result.problems[0].startswith("Eins: ")
    assert steps[-1].startswith("Video 2 von 2 · ")


def test_jobs_without_info_are_resolved_late(served_info, tmp_path, monkeypatch):
    def fetch(url, runner):
        raw = copy.deepcopy(served_info)
        raw["title"] = url
        if url == "ohne":
            del raw["subtitles"], raw["automatic_captions"]
        if url == "kaputt":
            raise EngineError("Das Video ist privat.")
        return engine.parse_info(raw)

    monkeypatch.setattr(engine, "fetch_info", fetch)
    options = Options(tmp_path, transcript=True)
    result = engine.download_all([
        Job("auto", "auto", options),
        Job("wunsch", "wunsch", options, wish=frozenset({("en", "auto")})),
        Job("fehlt", "fehlt", options, wish=frozenset({("ja", "manual")})),
        Job("kaputt", "kaputt", options), Job("ohne", "ohne", options)], Runner())
    assert [p.name for p in result.files] == ["auto.de.txt", "wunsch.en.auto.txt", "fehlt.de.txt"]
    assert [p.partition(":")[0] for p in result.problems] == ["fehlt", "kaputt", "ohne"]
    assert "Stattdessen wurde Deutsch" in result.problems[0]


def test_bot_check_stops_the_queue(tmp_path, monkeypatch):
    calls = []

    def fetch(url, runner):
        calls.append(url)
        raise engine.BotCheck("gesperrt")

    monkeypatch.setattr(engine, "fetch_info", fetch)
    result = engine.download_all(
        [Job(url, url, Options(tmp_path, transcript=True)) for url in "abc"], Runner())
    assert calls == ["a"]
    assert "übrigen 2 Videos" in result.problems[-1]


def test_blocked_translations_are_requested_once_per_queue(served_info, tmp_path):
    limit_translations(served_info)
    info = engine.parse_info(served_info)
    log = []
    options = Options(tmp_path, [SubtitleTrack("de", "translated")], transcript=True)
    result = engine.download_all([Job("", t, options, info) for t in "ab"], Runner(log.append))
    assert len(result.files) == 2 and len(result.problems) == 2
    assert sum("429" in line and "WARNING" in line for line in log) == 1


def test_long_queue_pauses_and_can_be_cancelled(tmp_path, monkeypatch):
    def fetch(url, runner):
        raise EngineError("egal")

    monkeypatch.setattr(engine, "fetch_info", fetch)
    runner = Runner()
    threading.Timer(0.3, runner.cancel).start()
    started = time.monotonic()
    with pytest.raises(engine.Cancelled):
        engine.download_all([Job("", str(i), Options(tmp_path, video=True)) for i in range(11)],
                            runner)
    assert time.monotonic() - started < 3


def test_fetch_playlist(server):
    playlist = engine.fetch_playlist(f"{server}/playlist.xml", Runner())
    assert playlist.title == "Meine Liste"
    assert [(e.url[-11:], e.title, e.position) for e in playlist.entries] == [
        ("aaaaaaaaaaa", "Eins", 1), ("bbbbbbbbbbb", "Zwei", 3)]
    assert playlist.unavailable == 1


def forbid_media(raw, webpage):
    base = raw["webpage_url"].rsplit("/", 1)[0]
    for fmt in raw["formats"]:
        fmt["url"] = f"{base}/forbidden/{fmt['format_id']}"
    raw["webpage_url"] = f"{base}/{webpage}"


def test_forbidden_media_is_retried(served_info, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "_RETRY_SECONDS", 0)
    # Der erste Versuch samt yt-dlps eigener Wiederholung scheitert, der zweite klappt.
    forbid_media(served_info, "flaky/1/both.mp4")
    result, log = download(served_info, tmp_path, video=True)
    assert result.problems == [], log
    assert [s["codec_type"] for s in probe(result.files[0])] == ["video", "audio"]
    assert "403" in log


def test_forbidden_media_gives_up(served_info, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "_RETRY_SECONDS", 0)
    forbid_media(served_info, "forbidden/watch")
    steps = []
    options = Options(tmp_path, [DE], transcript=True, audio="mp3")
    result = Downloader(engine.parse_info(served_info), options, Runner(),
                        lambda text, percent: steps.append(text)).run()
    assert [path.suffix for path in result.files] == [".txt"]
    assert len(result.problems) == 1 and "403" in result.problems[0]
    assert [text for text in steps if "Versuch" in text] == [
        "YouTube hat abgelehnt, Versuch 2 von 3 folgt",
        "YouTube hat abgelehnt, Versuch 3 von 3 folgt"]


@pytest.mark.parametrize("code, kind, tag", [
    ("tr-KZrcWfPZoKc", "manual", "tr"), ("pt-BR", "manual", "pt-BR"), ("es-419", "manual", "es-419"),
    ("zh-Hans", "translated", "zh-Hans.auto"), ("en-orig", "auto", "en.auto"),
])
def test_file_tag(code, kind, tag):
    assert SubtitleTrack(code, kind).file_tag == tag


def translate_german(raw, tmp_path, monkeypatch, answer):
    """Lädt die deutsche Übersetzung mit einer vorgegebenen Antwort über HTTP/3."""
    limit_translations(raw)
    url = raw["automatic_captions"]["de"][0]["url"]
    monkeypatch.setattr(engine, "_TIMEDTEXT", url.partition("?")[0])
    requested = []

    def get(address, headers):
        requested.append(address)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(engine, "http3_get", get)
    result, log = download(raw, tmp_path, transcript=True,
                           tracks=[SubtitleTrack("de", "translated")])
    assert requested == [url]
    return result, log


def test_translation_over_http3(served_info, tmp_path, monkeypatch):
    text = json.dumps({"events": [{"tStartMs": 0, "dDurationMs": 9, "segs": [{"utf8": "Hallo"}]}]})
    result, log = translate_german(served_info, tmp_path, monkeypatch, (200, text))
    assert result.problems == [], log
    assert result.files[0].name.endswith(".de.auto.txt")
    assert result.files[0].read_text(encoding="utf-8-sig") == "Hallo\n"


@pytest.mark.parametrize("answer", [(429, ""), (403, ""), (200, ""), (200, "<html>"),
                                    OSError("kein UDP")])
def test_translation_falls_back_without_http3(served_info, tmp_path, monkeypatch, answer):
    # Danach versucht es yt-dlp (außer bei 429) und zuletzt hilft die Originalsprache.
    result, _ = translate_german(served_info, tmp_path, monkeypatch, answer)
    assert [path.name.partition(".")[2] for path in result.files] == ["en-GB.txt"]
    assert "Stattdessen" in result.problems[0]


def test_http3_uses_its_own_certificates(monkeypatch):
    import certifi
    from curl_cffi import requests

    class Response:
        status_code, text = 200, "ok"

    calls = []
    monkeypatch.setattr(requests, "get", lambda url, **options: calls.append(options) or Response)
    assert engine.http3_get("https://example.com") == (200, "ok")
    assert calls[0]["verify"] == certifi.where() and calls[0]["http_version"] == "v3only"
    assert "impersonate" not in calls[0]
