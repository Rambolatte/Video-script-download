"""Download-Ablauf: steuert yt-dlp und ffmpeg als eigene Prozesse.

yt-dlp läuft bewusst als separates Programm und nicht als Python-Import. So kann es
sich selbst aktualisieren (nötig, weil YouTube sich oft ändert) und sauber abgebrochen
werden.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import subtitles

WINDOWS = sys.platform == "win32"

SUBS_NONE, SUBS_EMBED, SUBS_BURN = "none", "embed", "burn"

# Code -> (deutscher Name, ISO 639-2 für die Sprachkennung im MP4)
LANGUAGES = {
    "ar": ("Arabisch", "ara"), "bg": ("Bulgarisch", "bul"), "cs": ("Tschechisch", "ces"),
    "da": ("Dänisch", "dan"), "de": ("Deutsch", "deu"), "el": ("Griechisch", "ell"),
    "en": ("Englisch", "eng"), "es": ("Spanisch", "spa"), "fa": ("Persisch", "fas"),
    "fi": ("Finnisch", "fin"), "fr": ("Französisch", "fra"), "he": ("Hebräisch", "heb"),
    "hi": ("Hindi", "hin"), "hr": ("Kroatisch", "hrv"), "hu": ("Ungarisch", "hun"),
    "id": ("Indonesisch", "ind"), "it": ("Italienisch", "ita"), "iw": ("Hebräisch", "heb"),
    "ja": ("Japanisch", "jpn"), "ko": ("Koreanisch", "kor"), "ku": ("Kurdisch", "kur"),
    "nl": ("Niederländisch", "nld"), "no": ("Norwegisch", "nor"), "pl": ("Polnisch", "pol"),
    "pt": ("Portugiesisch", "por"), "ro": ("Rumänisch", "ron"), "ru": ("Russisch", "rus"),
    "sk": ("Slowakisch", "slk"), "sq": ("Albanisch", "sqi"), "sr": ("Serbisch", "srp"),
    "sv": ("Schwedisch", "swe"), "tr": ("Türkisch", "tur"), "uk": ("Ukrainisch", "ukr"),
    "vi": ("Vietnamesisch", "vie"), "zh": ("Chinesisch", "zho"),
}


class EngineError(Exception):
    """Fehler mit einer Meldung, die so angezeigt werden kann."""


class RateLimited(EngineError):
    """YouTube antwortet mit HTTP 429."""


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------- Werkzeuge


def tools_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "tools"
    return Path(__file__).resolve().parent.parent / "tools"


def find_tool(name: str) -> str | None:
    bundled = tools_dir() / (f"{name}.exe" if WINDOWS else name)
    return str(bundled) if bundled.is_file() else shutil.which(name)


def require_tool(name: str) -> str:
    path = find_tool(name)
    if not path:
        raise EngineError(f"„{name}“ wurde nicht gefunden. Bitte die App neu installieren.")
    return path


def ytdlp_command(*args: str) -> list[str]:
    command = [require_tool("yt-dlp"), "--ignore-config", "--encoding", "utf-8",
               "--color", "never", "--no-playlist"]
    if ffmpeg := find_tool("ffmpeg"):
        command += ["--ffmpeg-location", ffmpeg]
    for runtime in ("deno", "node"):
        if path := find_tool(runtime):
            command += ["--js-runtimes", f"{runtime}:{path}"]
            break
    return command + list(args)


class Runner:
    """Führt Prozesse nacheinander aus; `cancel` beendet den laufenden samt Kindern."""

    def __init__(self, log: Callable[[str], None] = lambda line: None):
        self.log = log
        self._process: subprocess.Popen | None = None
        self._cancelled = False
        self._lock = threading.Lock()

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            process = self._process
            if process is None or process.poll() is not None:
                return
            if WINDOWS:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                               capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                os.killpg(process.pid, signal.SIGKILL)

    def check(self) -> None:
        if self._cancelled:
            raise Cancelled

    def _start(self, command: list[str], cwd: Path | None, stderr: int) -> subprocess.Popen:
        with self._lock:
            self.check()
            options = ({"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS
                       else {"start_new_session": True})
            try:
                self._process = subprocess.Popen(
                    command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=stderr, text=True, encoding="utf-8", errors="replace", **options)
            except OSError as error:
                raise EngineError(f"{Path(command[0]).name} ließ sich nicht starten: {error}")
            return self._process

    def _finish(self, process: subprocess.Popen, output: list[str]) -> None:
        self.check()
        if process.returncode:
            errors = [line for line in output if line.startswith("ERROR:")]
            message = (errors or output or ["Unbekannter Fehler"])[-1]
            # yt-dlp meldet 429 zunächst als Warnung und kann danach an etwas anderem scheitern.
            limited = any("error 429" in line.lower() for line in output)
            kind = RateLimited if limited else EngineError
            raise kind(explain_error(message))

    def capture(self, command: list[str]) -> str:
        """Gibt stdout zurück, stderr landet im Protokoll."""
        process = self._start(command, None, subprocess.PIPE)
        stdout, stderr = process.communicate()
        lines = [line for line in stderr.splitlines() if line.strip()]
        for line in lines:
            self.log(line)
        self._finish(process, lines)
        return stdout

    def stream(self, command: list[str], cwd: Path,
               on_line: Callable[[str], bool] = lambda line: False) -> None:
        """Reicht jede Zeile an `on_line`; unbehandelte Zeilen landen im Protokoll."""
        process = self._start(command, cwd, subprocess.STDOUT)
        tail: list[str] = []
        for line in process.stdout:
            line = line.rstrip()
            if line and not on_line(line):
                self.log(line)
                tail = [*tail[-30:], line]
        process.wait()
        self._finish(process, tail)


_ERRORS = [
    ("not a bot", "YouTube verlangt gerade eine Anmeldung („kein Bot“-Prüfung). Das passiert oft "
                  "bei VPNs oder vielen Downloads. Bitte VPN ausschalten oder später probieren."),
    ("confirm your age", "Das Video hat eine Altersbeschränkung und braucht eine Anmeldung."),
    ("private video", "Das Video ist privat."),
    ("members-only", "Das Video ist nur für Kanalmitglieder."),
    ("video unavailable", "Das Video ist nicht verfügbar."),
    ("premieres in", "Das Video wurde noch nicht veröffentlicht."),
    ("live event will begin", "Der Livestream hat noch nicht begonnen."),
    ("error 429", "YouTube hat zu viele Anfragen gemeldet (Fehler 429). Bitte später probieren."),
    ("getaddrinfo", "Keine Internetverbindung."),
    ("failed to resolve", "Keine Internetverbindung."),
    ("no space left", "Auf dem Laufwerk ist kein Platz mehr."),
    ("403", "YouTube hat den Download abgelehnt (Fehler 403). Meist hilft „yt-dlp aktualisieren“."),
]


def explain_error(message: str) -> str:
    lowered = message.lower().replace("’", "'")
    for needle, explanation in _ERRORS:
        if needle in lowered:
            return explanation
    return message.removeprefix("ERROR:").strip()


# --------------------------------------------------------------------------- Videodaten


def normalize_url(text: str) -> str:
    """Prüft den Link und reduziert ihn auf das einzelne Video."""
    text = text.strip()
    if text and "://" not in text:
        text = "https://" + text
    try:
        parts = urllib.parse.urlsplit(text)
        host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
    except ValueError:
        parts, host = None, ""
    video_id = None
    if host == "youtu.be":
        video_id = parts.path.strip("/").split("/")[0]
    elif host in ("youtube.com", "music.youtube.com", "youtube-nocookie.com"):
        segments = parts.path.strip("/").split("/")
        if segments[0] == "watch":
            video_id = urllib.parse.parse_qs(parts.query).get("v", [""])[0]
        elif segments[0] in ("shorts", "live", "embed", "v") and len(segments) > 1:
            video_id = segments[1]
        elif segments[0] == "playlist":
            raise EngineError("Das ist eine Playlist. Bitte den Link eines einzelnen Videos nehmen.")
    if not video_id or not re.fullmatch(r"[\w-]{11}", video_id, re.ASCII):
        raise EngineError("Das ist kein gültiger Link zu einem YouTube-Video.")
    return f"https://www.youtube.com/watch?v={video_id}"


KIND_LABELS = {"auto": "automatisch erkannt", "translated": "maschinell übersetzt"}


@dataclass(frozen=True)
class SubtitleTrack:
    code: str
    kind: str  # "manual", "auto" (Spracherkennung) oder "translated" (maschinell übersetzt)
    fallback_name: str = ""

    @property
    def language(self) -> str:
        return self.code.split("-")[0].lower()

    @property
    def region(self) -> str:
        rest = self.code.removesuffix("-orig").partition("-")[2]
        return rest if re.fullmatch(r"[A-Z]{2}|[A-Z][a-z]{3}", rest) else ""

    @property
    def name(self) -> str:
        known = LANGUAGES.get(self.language)
        if not known:
            return self.fallback_name.removesuffix(" (Original)") or self.code
        return f"{known[0]} ({self.region})" if self.region else known[0]

    @property
    def label(self) -> str:
        """Name samt Herkunft, um Spuren derselben Sprache zu unterscheiden."""
        kind = KIND_LABELS.get(self.kind)
        return f"{self.name} – {kind}" if kind else self.name

    @property
    def iso639_2(self) -> str:
        return LANGUAGES.get(self.language, ("", "und"))[1]

    @property
    def file_tag(self) -> str:
        """Kennung im Dateinamen, eindeutig je Spur."""
        code = self.code.removesuffix("-orig")
        return code if self.kind == "manual" else f"{code}.auto"


@dataclass
class VideoInfo:
    title: str
    channel: str
    duration: int
    thumbnail: str
    qualities: list[tuple[int, str]]  # (Auflösung, Beschriftung), beste zuerst
    tracks: list[SubtitleTrack]
    raw: dict = field(repr=False)


def _tracks(info: dict) -> list[SubtitleTrack]:
    def name(formats: list[dict]) -> str:
        return (formats[0].get("name") or "") if formats else ""

    manual = [SubtitleTrack(code, "manual", name(formats))
              for code, formats in (info.get("subtitles") or {}).items()
              if formats and code != "live_chat"]
    captions = info.get("automatic_captions") or {}
    automatic = []
    for code, formats in captions.items():
        if not formats or f"{code}-orig" in captions:
            continue  # dieselbe Spur gibt es zusätzlich als "-orig"
        translated = "tlang=" in (formats[0].get("url") or "")
        automatic.append(
            SubtitleTrack(code, "translated" if translated else "auto", name(formats)))
    order = {"manual": 0, "auto": 1, "translated": 2}
    # Deutsch und Englisch stehen in jeder Gruppe oben.
    first = {"de": 0, "en": 1}
    return sorted(manual + automatic, key=lambda t: (
        order[t.kind], first.get(t.language, 2), t.name.lower(), t.code))


def _qualities(info: dict) -> list[tuple[int, str]]:
    labels: dict[int, str] = {}
    for fmt in info.get("formats") or []:
        sides = [side for side in (fmt.get("width"), fmt.get("height")) if side]
        if not sides or fmt.get("vcodec") == "none":
            continue
        # Wie yt-dlp: die kürzere Seite zählt, damit Hochkant-Videos stimmen.
        note = re.match(r"\d+p", fmt.get("format_note") or "")
        labels[min(sides)] = note.group() if note else f"{min(sides)}p"
    return sorted(labels.items(), reverse=True)


def parse_info(info: dict) -> VideoInfo:
    if info.get("_type") == "playlist":
        raise EngineError("Das ist eine Playlist. Bitte den Link eines einzelnen Videos nehmen.")
    if info.get("live_status") in ("is_live", "is_upcoming"):
        raise EngineError("Laufende oder geplante Livestreams werden nicht unterstützt.")
    video_id = info.get("id") or ""
    return VideoInfo(
        title=info.get("title") or video_id or "Video",
        channel=info.get("channel") or info.get("uploader") or "",
        duration=int(info.get("duration") or 0),
        thumbnail=(f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"
                   if info.get("extractor_key") == "Youtube" else info.get("thumbnail") or ""),
        qualities=_qualities(info),
        tracks=_tracks(info),
        raw=info,
    )


def fetch_info(url: str, runner: Runner) -> VideoInfo:
    output = runner.capture(ytdlp_command("--dump-single-json", "--", url))
    try:
        return parse_info(json.loads(output))
    except json.JSONDecodeError:
        raise EngineError("yt-dlp hat keine lesbaren Videodaten geliefert.")


def original_track(info: VideoInfo) -> SubtitleTrack | None:
    """Untertitel in der Originalsprache, echte vor automatisch erkannten."""
    original = (info.raw.get("language") or "").split("-")[0].lower()
    manual = [t for t in info.tracks if t.kind == "manual"]
    for candidates in (
        [t for t in manual if t.language == original],
        [t for t in info.tracks if t.kind == "auto"],
        manual,
    ):
        if candidates:
            return candidates[0]
    return None


def default_track(info: VideoInfo) -> SubtitleTrack | None:
    """Echte deutsche Untertitel, sonst die Originalsprache."""
    german = (t for t in info.tracks if t.kind == "manual" and t.language == "de")
    return next(german, None) or original_track(info)


# --------------------------------------------------------------------------- Download


@dataclass
class Options:
    output_dir: Path
    tracks: list[SubtitleTrack] = field(default_factory=list)
    video: bool = False
    quality: int | None = None  # None = beste
    video_subtitles: str = SUBS_NONE
    audio: str | None = None  # "mp3" oder "m4a"
    transcript: bool = False
    timestamps: bool = False
    srt: bool = False
    thumbnail: bool = False
    subfolder: bool = False  # eigener Ordner mit dem Namen des Videos

    def problem(self) -> str | None:
        """Meldung, falls die Auswahl nicht ausführbar ist."""
        if not (self.video or self.audio or self.transcript or self.srt or self.thumbnail):
            return "Bitte mindestens eine Sache zum Herunterladen auswählen."
        if not self.tracks:
            if self.transcript or self.srt:
                return "Für Transkript oder Untertitel-Datei bitte eine Sprache auswählen."
            if self.video and self.video_subtitles != SUBS_NONE:
                return "Für Untertitel im Video bitte eine Sprache auswählen."
        if self.video and self.video_subtitles == SUBS_BURN and len(self.tracks) > 1:
            return "Fest eingebrannt werden kann nur eine Sprache. Bitte genau eine auswählen."
        return None

    @property
    def needs_subtitles(self) -> bool:
        return (self.transcript or self.srt
                or (self.video and self.video_subtitles != SUBS_NONE))


@dataclass
class Result:
    files: list[Path] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


_RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?")


def safe_filename(title: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title)
    name = " ".join(name.split())[:120].strip(" .")
    if not name:
        return "Video"
    return f"_{name}" if _RESERVED.fullmatch(name) else name


def _unique(path: Path, suffix: str) -> Path:
    candidate = path.with_name(path.name + suffix)
    number = 2
    while candidate.exists():
        candidate = path.with_name(f"{path.name} ({number}){suffix}")
        number += 1
    return candidate


class Downloader:
    def __init__(self, info: VideoInfo, options: Options, runner: Runner,
                 progress: Callable[[str, float | None], None] = lambda text, percent: None):
        self.info = info
        self.options = options
        self.runner = runner
        self.progress = progress
        self.result = Result()

    def run(self) -> Result:
        options = self.options
        if problem := options.problem():
            raise EngineError(problem)
        try:
            options.output_dir.mkdir(parents=True, exist_ok=True)
            # Im Zielordner, damit große Videos am Ende nur umbenannt werden müssen.
            self.tmp = Path(tempfile.mkdtemp(prefix=".laden-", dir=options.output_dir))
        except OSError as error:
            raise EngineError(f"In den Zielordner kann nicht geschrieben werden: {error}")
        try:
            (self.tmp / "info.json").write_text(json.dumps(self.info.raw), encoding="utf-8")
            self._run_steps()
        except OSError as error:
            raise EngineError(f"Fehler beim Schreiben der Dateien: {error}")
        finally:
            shutil.rmtree(self.tmp, ignore_errors=True)
        return self.result

    def _run_steps(self) -> None:
        options = self.options
        # Ein fehlgeschlagener Teil (z. B. eine Sprache) soll die übrigen nicht verhindern.
        cues = self._load_tracks() if options.needs_subtitles else {}
        for track, track_cues in cues.items():
            if options.transcript:
                text = subtitles.to_transcript(track_cues, options.timestamps)
                self._save_text(text, f".{track.file_tag}.txt")
            if options.srt:
                self._save_text(subtitles.to_srt(track_cues), f".{track.file_tag}.srt")
        if options.thumbnail:
            self._attempt("Vorschaubild", self._thumbnail)
        if options.audio:
            self._attempt("Audio", self._audio)
        if options.video:
            self._attempt("Video", self._video, cues)

    def _attempt(self, label: str, step: Callable, *args):
        self.runner.check()
        try:
            return step(*args)
        except EngineError as error:
            self.runner.log(f"{label}: {error}")
            self.result.problems.append(f"{label}: {error}")
            return None

    # -- einzelne Teile

    def _ytdlp(self, label: str, *args: str) -> None:
        self.progress(label, None)

        def on_line(line: str) -> bool:
            if not line.startswith("@@"):
                return False
            percent, speed, eta = (part.strip() for part in line[2:].split("|"))
            try:
                value = float(percent.rstrip("%"))
            except ValueError:
                value = None
            details = "".join(
                f" · {text}" for text in (speed, f"noch {eta}")
                if "Unknown" not in text and "NA" not in text and "N/A" not in text)
            self.progress(label + details, value)
            return True

        self.runner.stream(ytdlp_command(
            "--load-info-json", "info.json", "--newline", "--no-mtime", "--progress-template",
            "download:@@%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s",
            *args), self.tmp, on_line)

    def _expect(self, name: str) -> Path:
        path = self.tmp / name
        if not path.is_file():
            raise EngineError("Es wurde keine Datei geliefert.")
        return path

    def _load_tracks(self) -> dict[SubtitleTrack, list[subtitles.Cue]]:
        """Lädt die gewählten Spuren.

        Maschinell übersetzte Spuren beantwortet YouTube oft mit Fehler 429, alle anderen
        sind davon nicht betroffen (https://github.com/yt-dlp/yt-dlp/issues/13831). Dann
        springt die Originalsprache ein, statt dass gar kein Text gespeichert wird.
        """
        cues = {}
        blocked = []
        for track in self.options.tracks:
            if track.kind == "translated" and blocked:
                blocked.append(track)  # weitere Anfragen würden die Sperre nur verlängern
                continue
            try:
                self.runner.check()
                cues[track] = self._load_track(track)
            except EngineError as error:
                self.runner.log(f"Untertitel {track.label}: {error}")
                if track.kind == "translated" and isinstance(error, RateLimited):
                    blocked.append(track)
                else:
                    self.result.problems.append(f"Untertitel {track.label}: {error}")
        if blocked:
            message = (f"Untertitel {', '.join(track.name for track in blocked)}: YouTube blockiert "
                       "maschinell übersetzte Untertitel gerade (Fehler 429).")
            original = original_track(self.info)
            if original and original not in self.options.tracks:
                loaded = self._attempt(f"Untertitel {original.label}", self._load_track, original)
                if loaded:
                    cues[original] = loaded
                    message += f" Stattdessen wurde die Originalsprache verwendet: {original.label}."
            self.result.problems.append(message)
        return cues

    def _load_track(self, track: SubtitleTrack) -> list[subtitles.Cue]:
        automatic = track.kind != "manual"
        stem = "sub-auto" if automatic else "sub"
        self._ytdlp(
            f"Untertitel laden: {track.name}", "--skip-download",
            "--write-auto-subs" if automatic else "--write-subs",
            "--no-write-subs" if automatic else "--no-write-auto-subs",
            "--sub-langs", re.escape(track.code), "--sub-format", "json3/vtt/srt",
            "--output", f"{stem}.%(ext)s")
        for extension in ("json3", "vtt", "srt"):
            path = self.tmp / f"{stem}.{track.code}.{extension}"
            if path.is_file():
                cues = subtitles.load(path, automatic)
                if cues:
                    return cues
        raise EngineError("Für diese Sprache kam kein Text zurück.")

    def _thumbnail(self) -> None:
        self._ytdlp("Vorschaubild laden", "--skip-download", "--write-thumbnail",
                    "--convert-thumbnails", "jpg", "--output", "thumb.%(ext)s")
        self._save(self._expect("thumb.jpg"), ".jpg")

    def _audio(self) -> None:
        audio = self.options.audio
        self._ytdlp("Audio laden", "--format", "ba/b", "--format-sort",
                    "acodec:aac" if audio == "m4a" else "abr", "--extract-audio",
                    "--audio-format", audio, "--audio-quality", "0",
                    "--output", "audio.%(ext)s")
        self._save(self._expect(f"audio.{audio}"), f".{audio}")

    def _video(self, cues: dict[SubtitleTrack, list[subtitles.Cue]]) -> None:
        quality = self.options.quality
        # H.264/AAC bevorzugen: das spielt jeder Windows-Player ohne Zusatz-Codecs.
        resolution = f"res:{quality}" if quality else "res"
        self._ytdlp("Video laden", "--format", "bv*+ba/b",
                    "--format-sort", f"{resolution},fps,vcodec:h264,acodec:aac",
                    "--merge-output-format", "mp4", "--remux-video", "mp4",
                    "--output", "video.%(ext)s")
        source = self._expect("video.mp4")
        mode = self.options.video_subtitles
        if cues and mode == SUBS_EMBED:
            source = self._finish_with_subtitles("einbetten", self._embed, source, cues)
        elif cues and mode == SUBS_BURN:
            source = self._finish_with_subtitles("einbrennen", self._burn, source, cues)
        self._save(source, ".mp4")

    def _finish_with_subtitles(self, verb: str, step: Callable, source: Path, cues) -> Path:
        # Scheitert nur dieser Schritt, bleibt wenigstens das geladene Video erhalten.
        return self._attempt(f"Untertitel {verb}", step, source, cues) or source

    def _embed(self, source: Path, cues) -> Path:
        self.progress("Untertitel einbetten", None)
        inputs, options = [], []
        for i, (track, track_cues) in enumerate(cues.items()):
            path = self.tmp / f"embed{i}.srt"
            path.write_text(subtitles.to_srt(track_cues), encoding="utf-8")
            inputs += ["-i", path.name]
            options += ["-map", f"{i + 1}:0", f"-metadata:s:s:{i}", f"language={track.iso639_2}",
                        f"-metadata:s:s:{i}", f"handler_name={track.name}",
                        f"-disposition:s:{i}", "default" if i == 0 else "0"]
        return self._ffmpeg(
            "-i", source.name, *inputs, "-map", "0:v", "-map", "0:a?", *options,
            "-c", "copy", "-c:s", "mov_text", output="with-subtitles.mp4")

    def _burn(self, source: Path, cues) -> Path:
        label = "Untertitel einbrennen (dauert länger)"
        self.progress(label, None)
        (track_cues,) = cues.values()
        # Relativer Name im Arbeitsordner: erspart das Maskieren von Windows-Pfaden im Filter.
        (self.tmp / "burn.srt").write_text(subtitles.to_srt(track_cues), encoding="utf-8")

        def on_line(line: str) -> bool:
            key, separator, value = line.partition("=")
            if not separator or not re.fullmatch(r"[a-z_0-9]+", key):
                return False
            if key == "out_time_us" and value.isdigit() and self.info.duration:
                self.progress(label, min(100.0, int(value) / self.info.duration / 10_000))
            return True

        return self._ffmpeg(
            "-progress", "pipe:1", "-i", source.name, "-map", "0:v:0", "-map", "0:a?",
            "-vf", "subtitles=burn.srt", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
            "-pix_fmt", "yuv420p", "-c:a", "copy", output="with-subtitles.mp4", on_line=on_line)

    def _ffmpeg(self, *args: str, output: str, on_line=lambda line: False) -> Path:
        self.runner.stream(
            [require_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostats", "-y", *args,
             "-movflags", "+faststart", output], self.tmp, on_line)
        return self.tmp / output

    # -- Ablegen

    def _target(self, suffix: str) -> Path:
        name = safe_filename(self.info.title)
        folder = self.options.output_dir
        if self.options.subfolder:
            # Erst hier anlegen, damit nach einem Fehlschlag kein leerer Ordner bleibt.
            folder /= name
            folder.mkdir(exist_ok=True)
        return _unique(folder / name, suffix)

    def _save(self, source: Path, suffix: str) -> None:
        target = self._target(suffix)
        source.rename(target)
        self.result.files.append(target)

    def _save_text(self, text: str, suffix: str) -> None:
        target = self._target(suffix)
        # BOM, damit auch ältere Windows-Programme Umlaute richtig anzeigen.
        target.write_text(text, encoding="utf-8-sig")
        self.result.files.append(target)


def download_all(jobs: list[tuple[VideoInfo, Options]], runner: Runner,
                 progress: Callable[[str, float | None], None] = lambda text, percent: None
                 ) -> Result:
    """Lädt mehrere Videos nacheinander; Fehler bei einem halten die übrigen nicht auf.

    Bewusst nicht parallel: viele gleichzeitige Anfragen beantwortet YouTube mit Sperren.
    """
    total = Result()
    for number, (info, options) in enumerate(jobs, 1):
        prefix, title = "", ""
        if len(jobs) > 1:
            prefix, title = f"Video {number} von {len(jobs)} · ", f"{info.title}: "
        downloader = Downloader(info, options, runner, lambda text, percent, prefix=prefix:
                                progress(prefix + text, percent))
        try:
            downloader.run()
        except EngineError as error:
            downloader.result.problems.append(str(error))
        total.files += downloader.result.files
        total.problems += [title + problem for problem in downloader.result.problems]
    return total


def update_ytdlp(runner: Runner) -> str:
    """Aktualisiert die mitgelieferte yt-dlp.exe und gibt die letzte Meldung zurück."""
    output = runner.capture([require_tool("yt-dlp"), "--ignore-config", "-U"])
    lines = [line for line in output.splitlines() if line.strip()]
    for line in lines:
        runner.log(line)
    return lines[-1] if lines else "yt-dlp ist aktuell."
