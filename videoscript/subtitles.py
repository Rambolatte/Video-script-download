"""Untertitel einlesen (json3, VTT, SRT) und als SRT oder Fließtext ausgeben."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Cue:
    start: int  # Millisekunden
    end: int
    text: str


_TIMING = re.compile(
    r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})"
)
_TAG = re.compile(r"</?[a-zA-Z0-9:.][^>]*>")
_PARAGRAPH_GAP_MS = 2500
_PARAGRAPH_CHARS = 500


def _ms(h: str | None, m: str, s: str, frac: str) -> int:
    return ((int(h or 0) * 60 + int(m)) * 60 + int(s)) * 1000 + int(frac)


def _clean_lines(text: str) -> list[str]:
    text = html.unescape(_TAG.sub("", text)).replace("\u200b", "").replace("\xa0", " ")
    return [line for line in (" ".join(raw.split()) for raw in text.splitlines()) if line]


def parse_json3(raw: str) -> list[Cue]:
    cues = []
    for event in json.loads(raw).get("events", []):
        text = "".join(seg.get("utf8", "") for seg in event.get("segs") or [])
        # json3 enthält reinen Text, also keine Tags entfernen.
        lines = [" ".join(line.split()) for line in text.replace("\u200b", "").splitlines()]
        text = "\n".join(line for line in lines if line)
        if text:
            start = int(event.get("tStartMs", 0))
            cues.append(Cue(start, start + int(event.get("dDurationMs", 0)), text))
    return cues


def parse_timed_text(raw: str) -> list[Cue]:
    """Liest VTT und SRT; beide bestehen aus Blöcken mit einer Zeitzeile."""
    cues = []
    for block in re.split(r"\n[ \t]*\n", raw.lstrip("\ufeff").replace("\r\n", "\n")):
        match = _TIMING.search(block)
        if not match:
            continue
        g = match.groups()
        # Der Rest der Zeitzeile enthält bei VTT Positionsangaben.
        text = "\n".join(_clean_lines(block[match.end():].partition("\n")[2]))
        if text:
            cues.append(Cue(_ms(*g[:4]), _ms(*g[4:]), text))
    return cues


def remove_rolling_duplicates(cues: list[Cue]) -> list[Cue]:
    """Automatische VTT-Untertitel wiederholen die vorige Zeile in jedem Block."""
    result: list[Cue] = []
    previous: list[str] = []
    for cue in cues:
        lines = cue.text.split("\n")
        fresh = [line for line in lines if line not in previous]
        previous = lines
        if fresh:
            result.append(Cue(cue.start, cue.end, "\n".join(fresh)))
        elif result:
            result[-1].end = max(result[-1].end, cue.end)
    return result


def clip_overlaps(cues: list[Cue]) -> list[Cue]:
    """Automatische Untertitel bleiben stehen, während die nächste Zeile schon läuft."""
    for current, following in zip(cues, cues[1:]):
        if current.start < following.start < current.end:
            current.end = following.start
    return cues


def load(path: Path, automatic: bool) -> list[Cue]:
    raw = path.read_text(encoding="utf-8")
    if path.suffix == ".json3":
        cues = parse_json3(raw)
    else:
        cues = parse_timed_text(raw)
        if automatic:
            cues = remove_rolling_duplicates(cues)
    cues.sort(key=lambda cue: cue.start)
    return clip_overlaps(cues) if automatic else cues


def _srt_time(ms: int) -> str:
    seconds, ms = divmod(ms, 1000)
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02},{ms:03}"


def to_srt(cues: list[Cue]) -> str:
    return "\n".join(
        f"{i}\n{_srt_time(cue.start)} --> {_srt_time(cue.end)}\n{cue.text}\n"
        for i, cue in enumerate(cues, 1)
    )


def to_transcript(cues: list[Cue], timestamps: bool) -> str:
    if timestamps:
        return "".join(
            f"[{_srt_time(cue.start)[:8]}] {cue.text.replace(chr(10), ' ')}\n" for cue in cues
        )
    paragraphs: list[str] = []
    current: list[str] = []
    length = 0
    last_end = None
    for cue in cues:
        long_enough = length >= _PARAGRAPH_CHARS and current[-1].endswith((".", "!", "?", "…"))
        long_pause = last_end is not None and cue.start - last_end > _PARAGRAPH_GAP_MS
        if current and (long_enough or long_pause):
            paragraphs.append(" ".join(current))
            current, length = [], 0
        text = cue.text.replace("\n", " ")
        current.append(text)
        length += len(text) + 1
        last_end = cue.end
    if current:
        paragraphs.append(" ".join(current))
    return "\n\n".join(paragraphs) + "\n" if paragraphs else ""
