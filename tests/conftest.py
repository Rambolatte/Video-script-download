import functools
import http.server
import json
import os
import shutil
import subprocess
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def json3(*texts):
    return json.dumps({"events": [
        {"tStartMs": i * 1000, "dDurationMs": 1000, "segs": [{"utf8": text}]}
        for i, text in enumerate(texts)]})


@pytest.fixture(scope="session")
def server(tmp_path_factory):
    """Lokaler Ersatz für YouTube: getrennte Bild-/Tonspuren, json3-Untertitel, Bild."""
    if not (shutil.which("ffmpeg") and shutil.which("yt-dlp")):
        pytest.skip("ffmpeg und yt-dlp werden benötigt")
    root = tmp_path_factory.mktemp("www")

    def ffmpeg(*args):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *args], cwd=root, check=True)

    for height in (120, 240):
        ffmpeg("-f", "lavfi", "-i", f"color=black:size={height * 16 // 9 // 2 * 2}x{height}:rate=10",
               "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p", f"v{height}.mp4")
    ffmpeg("-f", "lavfi", "-i", "sine=440", "-t", "3", "-c:a", "aac", "a.m4a")
    ffmpeg("-i", "v240.mp4", "-i", "a.m4a", "-c", "copy", "both.mp4")
    ffmpeg("-f", "lavfi", "-i", "color=red:size=320x180", "-frames:v", "1", "thumb.png")
    (root / "de.json3").write_text(json3("Schöne Grüße.", "Zweite Zeile."), encoding="utf-8")
    (root / "en.json3").write_text(json3("Hello there."), encoding="utf-8")

    items = "".join(
        f"<item><title>{title}</title><link>https://www.youtube.com/watch?v={id}</link></item>"
        for title, id in (("Eins", "a" * 11), ("[Private video]", "c" * 11), ("Zwei", "b" * 11)))
    (root / "playlist.xml").write_text(
        '<?xml version="1.0"?><rss version="2.0"><channel><title>Meine Liste</title>'
        f"{items}</channel></rss>")

    seen = {}

    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/limited"):
                self.send_error(429)
            elif self.path.startswith("/forbidden"):
                self.send_error(403)
            elif self.path.startswith("/flaky/"):
                # /flaky/<n>/datei: die ersten n Anfragen werden abgelehnt.
                _, _, count, name = self.path.split("/")
                seen[self.path] = seen.get(self.path, 0) + 1
                if seen[self.path] <= int(count):
                    self.send_error(403)
                else:
                    self.path = f"/{name}"
                    super().do_GET()
            else:
                super().do_GET()

    httpd = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(Handler, directory=root))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


@pytest.fixture
def raw_info():
    return make_info("http://127.0.0.1:9")


@pytest.fixture
def served_info(server):
    return make_info(server)


def make_info(base):
    def sub(name, file, query=""):
        return [{"ext": "json3", "url": f"{base}/{file}{query}", "name": name}]

    def video(height):
        return {"format_id": f"v{height}", "url": f"{base}/v{height}.mp4", "ext": "mp4",
                "vcodec": "avc1.42001e", "acodec": "none", "height": height,
                "width": height * 16 // 9 // 2 * 2, "fps": 10, "protocol": "http"}

    return {
        "id": "abcdefghijk", "title": 'Test: "Größe" / Teil 1?', "channel": "Kanal",
        "duration": 3, "language": "en", "ext": "mp4", "extractor": "youtube",
        "extractor_key": "Youtube", "webpage_url": f"{base}/watch", "thumbnail": f"{base}/thumb.png",
        "thumbnails": [{"url": f"{base}/thumb.png", "id": "0"}],
        "formats": [
            {"format_id": "a", "url": f"{base}/a.m4a", "ext": "m4a", "vcodec": "none",
             "acodec": "mp4a.40.2", "abr": 64, "protocol": "http"},
            video(120), video(240)],
        "subtitles": {"en-GB": sub("English (UK)", "en.json3"), "de": sub("German", "de.json3"),
                      "live_chat": [{"ext": "json", "url": f"{base}/chat"}]},
        "automatic_captions": {
            "en-orig": sub("English (Original)", "en.json3"),
            "en": sub("English", "en.json3"),
            "fr": sub("French", "missing.json3", "?tlang=fr"),
            "de": sub("German", "de.json3", "?tlang=de")},
    }
