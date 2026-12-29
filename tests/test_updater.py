import hashlib
import io
import tempfile

import pytest

from videoscript import updater
from videoscript.engine import Cancelled, EngineError, Runner


def release(tag="v1.10.0-12", **changes):
    asset = {"name": updater.INSTALLER, "size": 5, "digest": "sha256:ABCD",
             "browser_download_url": f"{updater.DOWNLOAD_PREFIX}{tag}/{updater.INSTALLER}"}
    return {"tag_name": tag, "assets": [{"name": "anderes.zip"}, asset | changes]}


def test_newer_release_is_found():
    update = updater.parse_release(release(), "1.9.3")
    assert (update.version, update.size, update.sha256) == ("1.10.0", 5, "abcd")


@pytest.mark.parametrize("data", [
    release("v1.2.0-99"), release("v1.1.9-3"), release("kaputt"), {},
    release(digest=None), release(digest="md5:00"), release(name="x.exe"),
    release(browser_download_url="https://example.com/VideoScriptDownload-Setup.exe"),
])
def test_everything_else_is_ignored(data):
    assert updater.parse_release(data, "1.2.0") is None


def test_download_checks_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    text = "Installer".encode() * 1000
    monkeypatch.setattr(updater, "_open", lambda url: io.BytesIO(text))
    good = updater.Update("9.0.0", "x", len(text), hashlib.sha256(text).hexdigest())
    steps = []
    path = updater.download(good, Runner(), lambda *step: steps.append(step))
    assert path.read_bytes() == text and path.name == updater.INSTALLER
    assert steps[-1] == ("Version 9.0.0 wird geladen", 100)
    updater.clean_up()
    assert list(tmp_path.iterdir()) == []

    with pytest.raises(EngineError, match="beschädigt"):
        updater.download(updater.Update("9.0.0", "x", len(text), "00"), Runner(), lambda *s: None)
    stopped = Runner()
    stopped.cancel()
    with pytest.raises(Cancelled):
        updater.download(good, stopped, lambda *s: None)
    assert list(tmp_path.iterdir()) == []
