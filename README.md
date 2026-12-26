# Video Script Download

Windows-App: YouTube-Link einfügen, auswählen, herunterladen.

- **Video** (MP4), auf Wunsch mit zuschaltbaren oder fest eingebrannten Untertiteln
- **Transkript** (.txt), auch mit Zeitangaben
- **Untertitel** (.srt), **Ton** (MP3/M4A) und **Vorschaubild**

## Installieren

1. Unter [Actions](../../actions/workflows/build.yml) den neuesten grünen Lauf öffnen.
2. Unten bei **Artifacts** `VideoScriptDownload-Setup` laden, entpacken und starten.
3. Falls Windows warnt (die App ist nicht signiert): **Weitere Informationen → Trotzdem ausführen**.

Downloads gehen nicht mehr? In der App auf **yt-dlp aktualisieren** klicken.

Playlists, laufende Livestreams und Videos mit Anmeldepflicht werden nicht unterstützt.
Bitte nur Inhalte laden, für die du die Erlaubnis hast.

## Entwicklung

Python 3.11 oder neuer, unter Windows:

```powershell
pip install -r requirements-dev.txt
packaging\fetch_tools.ps1    # yt-dlp, ffmpeg und deno laden
python -m videoscript        # App starten
packaging\build.ps1          # Installer nach dist\ bauen
```

Tests: `python -m pytest` (`yt-dlp` und `ffmpeg` müssen im PATH liegen).
