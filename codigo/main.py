"""Inicio de la aplicación de escritorio."""

import os
import sqlite3
import sys
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMessageBox
from ui.window import Window


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Steam Free · Práctica")
    root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SteamFreePractica"
    try:
        root.mkdir(exist_ok=True, parents=True)
        lock = QLockFile(str(root / "application.lock"))
        if not lock.tryLock(0):
            QMessageBox.warning(
                None,
                "Steam Free",
                "No se pudo abrir la carpeta en exclusiva. Comprueba si el bot ya está abierto.",
            )
            return 1
        window = Window(root)
        window.show()
        return app.exec()
    except (OSError, sqlite3.Error, ValueError, TypeError, RuntimeError) as error:
        QMessageBox.critical(
            None,
            "Steam Free",
            f"No se pudo iniciar la aplicación ({type(error).__name__}). Revisa {root}.",
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
