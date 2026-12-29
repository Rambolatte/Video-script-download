"""Kompletter Durchlauf mit dem ersten YouTube-Video (19 Sekunden)."""

import pytest

from videoscript import engine
from videoscript.engine import Downloader, Options, Runner


@pytest.mark.youtube
def test_real_video(tmp_path):
    info = engine.fetch_info(engine.parse_link("https://youtu.be/jNQXAC9IVRw").video, Runner(print))
    assert info.title == "Me at the zoo"
    track = engine.default_track(info)
    assert track
    result = Downloader(info, Options(tmp_path, [track], video=True, video_subtitles="embed",
                                      transcript=True), Runner(print)).run()
    assert result.problems == []
    text = next(tmp_path.glob("*.txt")).read_text(encoding="utf-8-sig")
    assert "elephant" in text.lower()
