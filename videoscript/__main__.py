from __future__ import annotations

import sys
from pathlib import Path


def self_test(report: Path) -> int:
    """Prüft im fertigen Paket, ob Oberfläche und mitgelieferte Programme starten."""
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication

    from videoscript import engine, ui, updater

    lines, failed = [], False
    try:
        app = QApplication([])
        ui.MainWindow()
        app.processEvents()
        if QPixmap(str(ui.CHECK_ICON)).isNull():
            raise RuntimeError(f"Häkchen-Bild fehlt im Paket: {ui.CHECK_ICON}")
        lines.append("Oberfläche: OK")
        for name, flag in (("yt-dlp", "--version"), ("ffmpeg", "-version"),
                           ("ffprobe", "-version"), ("deno", "--version")):
            path = engine.require_tool(name)
            if Path(path).parent != engine.tools_dir():
                raise RuntimeError(f"{name} ist nicht im Paket, gefunden: {path}")
            output = engine.Runner().capture([path, flag])
            lines.append(f"{name}: {output.splitlines()[0]}")
        # Schon der Import prüft, ob die Bibliothek im Paket ist, auch wenn das Netz fehlt.
        from curl_cffi.requests.exceptions import CertificateVerifyError

        try:
            status, _ = engine.http3_get("https://www.youtube.com/generate_204")
            lines.append(f"HTTP/3: Status {status}")
        except CertificateVerifyError:
            raise
        except OSError as error:
            lines.append(f"HTTP/3: {error}")
        try:
            lines.append(f"Update-Suche: {updater.check() or 'keine neuere Version'}")
        except engine.EngineError as error:  # Netzfehler sagen nichts über das Paket aus
            lines.append(f"Update-Suche: {error}")
    except Exception as error:  # noqa: BLE001 - alles gehört in den Bericht
        lines.append(f"FEHLER: {type(error).__name__}: {error}")
        failed = True
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return int(failed)


def mark_as_running() -> object:
    """Daran erkennt der Installer beim Update, ob die App noch läuft (siehe installer.iss)."""
    if sys.platform != "win32":
        return None
    import ctypes

    return ctypes.windll.kernel32.CreateMutexW(None, False, "VideoScriptDownloadRunning")


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        return self_test(Path(sys.argv[2]))

    from PySide6.QtWidgets import QApplication

    from videoscript.ui import MainWindow

    mark_as_running()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    window.check_for_update()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
