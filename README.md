# Video Script Download

Windows-App: YouTube-Link einfügen, auswählen, herunterladen.

- **Video** (MP4), auf Wunsch mit zuschaltbaren oder fest eingebrannten Untertiteln
- **Transkript** (.txt), auch mit Zeitangaben
- **Mehrere Videos** auf einmal: mit **+** weitere Links hinzufügen
- **Ganze Playlists**, mit Auswahl der einzelnen Videos und nummerierten Dateien
- **Eigener Ordner** je Video, wenn gewünscht
- **Untertitel** (.srt), **Ton** (MP3/M4A) und **Vorschaubild**

## Installieren

### [⬇ Download für Windows (.exe)](https://github.com/Rambolatte/Video-script-download/releases/latest/download/VideoScriptDownload-Setup.exe)

Datei herunterladen und starten. Falls Windows warnt (die App ist nicht signiert):
**Weitere Informationen → Trotzdem ausführen**.

Gibt es eine neue Version, zeigt die App das beim Start an und aktualisiert sich auf Knopfdruck.

Maschinell übersetzte Untertitel blockiert YouTube manchmal (Fehler 429). Die App nimmt dann die
Originalsprache.

Downloads gehen nicht mehr? In der App auf **yt-dlp aktualisieren** klicken.

Laufende Livestreams und Videos mit Anmeldepflicht werden nicht unterstützt.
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
