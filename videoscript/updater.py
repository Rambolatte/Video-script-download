"""Sucht auf GitHub nach einer neuen Version und startet deren Installer."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import __version__
from .engine import EngineError, Runner

REPOSITORY = "Rambolatte/Video-script-download"
LATEST_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{REPOSITORY}/releases/download/"
INSTALLER = "VideoScriptDownload-Setup.exe"
_TEMP_PREFIX = "videoscript-update-"


@dataclass(frozen=True)
class Update:
    version: str
    url: str
    size: int
    sha256: str


def supported() -> bool:
    """Nur die installierte Windows-App kann sich aktualisieren."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def _numbers(version: str) -> tuple[int, ...]:
    # Release-Namen haben die Form v1.2.0-9, hinten steht die Nummer des Builds.
    match = re.match(r"v?(\d+)\.(\d+)\.(\d+)", version)
    return tuple(int(part) for part in match.groups()) if match else ()


def parse_release(release: dict, current: str = __version__) -> Update | None:
    tag = release.get("tag_name") or ""
    if _numbers(tag) <= _numbers(current):
        return None
    for asset in release.get("assets") or []:
        algorithm, _, digest = (asset.get("digest") or "").partition(":")
        url = asset.get("browser_download_url") or ""
        if (asset.get("name") == INSTALLER and algorithm == "sha256" and digest
                and url.startswith(DOWNLOAD_PREFIX)):
            version = ".".join(map(str, _numbers(tag)))
            return Update(version, url, int(asset.get("size") or 0), digest.lower())
    return None


def _open(url: str):
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": "VideoScriptDownload"}), timeout=20)


def check() -> Update | None:
    try:
        with _open(LATEST_URL) as response:
            return parse_release(json.load(response))
    except (OSError, ValueError) as error:
        raise EngineError(f"Suche nach Updates fehlgeschlagen: {error}")


def clean_up() -> None:
    """Entfernt Installer früherer Updates."""
    for folder in Path(tempfile.gettempdir()).glob(f"{_TEMP_PREFIX}*"):
        shutil.rmtree(folder, ignore_errors=True)


def download(update: Update, runner: Runner,
             progress: Callable[[str, float | None], None]) -> Path:
    label = f"Version {update.version} wird geladen"
    folder = Path(tempfile.mkdtemp(prefix=_TEMP_PREFIX))
    target = folder / INSTALLER
    digest, received, shown = hashlib.sha256(), 0, -1
    try:
        with _open(update.url) as response, target.open("wb") as file:
            while chunk := response.read(256 * 1024):
                runner.check()
                file.write(chunk)
                digest.update(chunk)
                received += len(chunk)
                percent = min(100, received * 100 // update.size) if update.size else None
                if percent != shown:
                    progress(label, percent)
                    shown = percent
        if digest.hexdigest() != update.sha256:
            raise EngineError("Das Update ist beschädigt angekommen. Bitte noch einmal versuchen.")
    except BaseException as error:
        shutil.rmtree(folder, ignore_errors=True)
        if isinstance(error, OSError):
            raise EngineError(f"Das Update konnte nicht geladen werden: {error}")
        raise
    return target


def launch(installer: Path) -> None:
    """Startet den Installer. Er wartet auf das Ende der App und öffnet sie danach wieder."""
    try:
        subprocess.Popen(
            [str(installer), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/UPDATE=1"],
            cwd=installer.parent, close_fds=True)
    except OSError as error:
        raise EngineError(f"Der Installer ließ sich nicht starten: {error}")
