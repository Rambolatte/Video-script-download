# Video Script Download

Windows-App: YouTube-Link einfügen, auswählen, herunterladen.

- **Video** als MP4 in wählbarer Qualität
  - ohne Untertitel, mit **zuschaltbaren** Untertiteln (mehrere Sprachen) oder mit
    **fest ins Bild eingebrannten** Untertiteln (eine Sprache)
- **Transkript** als Textdatei, auf Wunsch mit Zeitangaben
- **Untertitel-Datei** (.srt)
- **Ton** als MP3 oder M4A
- **Vorschaubild**

Bei den Sprachen stehen echte Untertitel oben, danach die automatisch erkannten und die
von YouTube maschinell übersetzten.

## Installieren

1. Auf GitHub unter **Actions** den neuesten erfolgreichen Lauf von „Windows-App bauen“ öffnen.
2. Unten bei **Artifacts** `VideoScriptDownload-Setup` herunterladen und entpacken.
3. `VideoScriptDownload-Setup.exe` starten. Admin-Rechte sind nicht nötig.

Der Installer ist nicht signiert. Windows zeigt deshalb eventuell „Der Computer wurde durch
Windows geschützt“ an; dann **Weitere Informationen → Trotzdem ausführen** wählen.

## Wenn Downloads nicht mehr funktionieren

YouTube ändert sich häufig. Meist hilft der Knopf **yt-dlp aktualisieren** in der App. Unter
**Protokoll** stehen die genauen Meldungen.

Nicht unterstützt: Playlists, laufende Livestreams und Videos, die eine Anmeldung brauchen.

Bitte nur Inhalte herunterladen, für die du die Erlaubnis hast. Die Nutzungsbedingungen von
YouTube und das Urheberrecht gelten auch hier.

## Entwicklung

Benötigt Python 3.11 oder neuer.

```powershell
pip install -r requirements-dev.txt
packaging\fetch_tools.ps1        # yt-dlp, ffmpeg und deno nach tools\ laden
python -m videoscript            # App starten
python -m pytest                 # Tests (yt-dlp und ffmpeg müssen im PATH liegen)
python -m pytest -m youtube      # zusätzlich ein Test gegen das echte YouTube
packaging\build.ps1              # App und Installer nach dist\ bauen
```

| Datei | Inhalt |
| --- | --- |
| `videoscript/ui.py` | Oberfläche (PySide6) |
| `videoscript/engine.py` | Ablauf, Aufrufe von yt-dlp und ffmpeg |
| `videoscript/subtitles.py` | Untertitel lesen, SRT und Transkript schreiben |
