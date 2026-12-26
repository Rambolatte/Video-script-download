import json

from videoscript import subtitles
from videoscript.subtitles import Cue

ROLLING_VTT = """WEBVTT
Kind: captions

00:00:00.000 --> 00:00:02.000 align:start position:0%
 
hallo<00:00:00.500><c> zusammen</c>

00:00:02.000 --> 00:00:02.010 align:start position:0%
hallo zusammen
 

00:00:02.010 --> 00:00:04.000 align:start position:0%
hallo zusammen
wie<00:00:02.500><c> geht's</c>
"""


def test_automatic_vtt_has_no_repeated_lines(tmp_path):
    path = tmp_path / "a.vtt"
    path.write_text(ROLLING_VTT, encoding="utf-8")
    cues = subtitles.load(path, automatic=True)
    assert [cue.text for cue in cues] == ["hallo zusammen", "wie geht's"]
    assert subtitles.to_transcript(cues, False) == "hallo zusammen wie geht's\n"


def test_json3_automatic_clips_overlap(tmp_path):
    path = tmp_path / "a.json3"
    path.write_text(json.dumps({"events": [
        {"tStartMs": 0, "dDurationMs": 9000},
        {"tStartMs": 100, "dDurationMs": 5000, "segs": [{"utf8": "Grüße"}, {"utf8": " <b> & du"}]},
        {"tStartMs": 2000, "dDurationMs": 5000, "aAppend": 1, "segs": [{"utf8": "\n"}]},
        {"tStartMs": 2100, "dDurationMs": 5000, "segs": [{"utf8": "zweite\nZeile"}]},
    ]}), encoding="utf-8")
    assert subtitles.load(path, automatic=True) == [
        Cue(100, 2100, "Grüße <b> & du"), Cue(2100, 7100, "zweite\nZeile")]


def test_manual_repetition_is_kept():
    raw = "1\r\n00:00:01,000 --> 00:00:02,000\r\nNein!\r\n\r\n2\r\n01:00:03,500 --> 01:00:04,000\r\nNein!\r\n"
    cues = subtitles.parse_timed_text(raw)
    assert cues == [Cue(1000, 2000, "Nein!"), Cue(3603500, 3604000, "Nein!")]
    assert subtitles.parse_timed_text(subtitles.to_srt(cues)) == cues


def test_transcript_formats():
    cues = [Cue(0, 1000, "Eins\nzwei."), Cue(1200, 2000, "Drei."), Cue(65000, 66000, "Vier.")]
    assert subtitles.to_transcript(cues, False) == "Eins zwei. Drei.\n\nVier.\n"
    assert subtitles.to_transcript(cues, True) == (
        "[00:00:00] Eins zwei.\n[00:00:01] Drei.\n[00:01:05] Vier.\n")
    assert subtitles.to_transcript([], False) == ""
