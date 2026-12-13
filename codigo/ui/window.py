"""Ventana principal. El temporizador no solapa búsquedas."""

import sqlite3
from concurrent.futures import CancelledError

from playwright.sync_api import Error as BrowserError
from PySide6.QtCore import QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMessageBox,
    QProgressBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from robot.controller import Robot
from robot.cycle import Report
from robot.scan import ScanControl
from robot.telegram import HELP, brief, offers

from .history import STATUS, History
from .listings import Listings
from .preferences import Preferences
from .telegram import TelegramWorker
from .widgets import THEMES, apply_theme, button, combo, countdown, label


class Worker(QThread):
    progress = Signal(str)

    def __init__(self, parent, operation):
        super().__init__(parent)
        self.operation = operation
        self.control = ScanControl(lambda _, text: self.progress.emit(text))
        self.result = ""

    def run(self):
        try:
            with self.control.active():
                self.result = self.operation()
        except CancelledError:
            self.result = "Búsqueda cancelada."
        except (BrowserError, RuntimeError, sqlite3.Error, ValueError, OSError) as error:
            # Una excepción HTTP puede incluir la clave de la API en su URL.
            self.result = f"Operación interrumpida ({type(error).__name__}). Revisa la instalación y la conexión."


class Window(QWidget):
    def __init__(self, root):
        super().__init__()
        self.robot = Robot(root)
        self.worker = None
        self.telegram = None
        self.last_report = Report()
        self.scheduled = False
        self.quitting = False
        self.task = ""
        self.warnings = []
        self.alarm = QTimer(self)
        self.alarm.setSingleShot(True)
        self.alarm.timeout.connect(self.search)
        self.clock = QTimer(self)
        self.clock.timeout.connect(self._tick)
        self.clock.start(1000)
        self.setWindowTitle("Steam Free · Práctica")
        self.setMinimumSize(900, 590)
        self.resize(1060, 695)
        self.ui_settings = QSettings(str(root / "interfaz.ini"), QSettings.Format.IniFormat)
        current = self.ui_settings.value("tema", "Steam")
        self.theme = combo([(name, name) for name in THEMES], current)
        self.theme.setAccessibleName("Tema")
        self.theme.currentIndexChanged.connect(self._change_theme)
        apply_theme(self.theme.currentData())

        content = QVBoxLayout(self)
        content.setSpacing(16)
        content.setContentsMargins(26, 22, 26, 18)
        header = QHBoxLayout()
        header.setSpacing(12)
        header.addWidget(label("Steam Free", "title"))
        self.mode = label("", "badge")
        header.addWidget(self.mode)
        header.addStretch()
        header.addWidget(label("Tema", "muted"))
        header.addWidget(self.theme)
        header.addSpacing(10)
        self.avatar = label("SF", "avatar")
        self.avatar.setFixedSize(44, 44)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.avatar)
        profile = QVBoxLayout()
        profile.setSpacing(0)
        self.display_name = label("", "section")
        profile.addWidget(self.display_name)
        self.account = label("", "muted")
        profile.addWidget(self.account)
        header.addLayout(profile)
        self.settings = button("Cuenta y filtros", self.preferences)
        header.addWidget(self.settings)
        content.addLayout(header)

        panel = QWidget()
        panel.setObjectName("panel")
        row = QHBoxLayout(panel)
        row.setContentsMargins(20, 15, 20, 15)
        row.setSpacing(10)
        state = QVBoxLayout()
        self.when = label("", "heading")
        self.summary = label("", "muted")
        state.addWidget(self.when)
        state.addWidget(self.summary)
        row.addLayout(state, 1)
        self.pause = button("Cancelar", self.cancel)
        self.schedule = button("", self.toggle)
        self.once = button("Buscar ahora", self.search, True)
        row.addWidget(self.pause)
        row.addWidget(self.schedule)
        row.addWidget(self.once)
        content.addWidget(panel)
        controls = QHBoxLayout()
        self.status = label("Puedes buscar promociones sin configurar una cuenta.", "muted")
        self.status.setWordWrap(True)
        self.details = button("Ver avisos", self.show_warnings)
        self.details.hide()
        controls.addWidget(self.status, 1)
        controls.addWidget(self.details)
        self.login = button("Iniciar sesión", lambda: self.session(True))
        self.verify = button("Comprobar sesión", lambda: self.session(False))
        controls.addWidget(self.login)
        controls.addWidget(self.verify)
        content.addLayout(controls)
        self.tg_status = label("", "muted")
        self.tg_status.setWordWrap(True)
        self.tg_status.hide()
        content.addWidget(self.tg_status)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(4)
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        content.addWidget(self.progress)
        self.history = History()
        self.listings = Listings()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.history, "Juegos en Steam")
        self.tabs.addTab(self.listings, "GamerPower")
        content.addWidget(self.tabs, 1)
        self._refresh()

    def _change_theme(self):
        apply_theme(self.theme.currentData())
        self.ui_settings.setValue("tema", self.theme.currentData())
        self.ui_settings.sync()
        self.history.refresh()

    def _tick(self):
        self.when.setText(
            countdown(self.alarm.remainingTime(), self.scheduled, self.worker is not None)
        )

    def _buttons(self):
        busy = self.worker is not None
        switching = self.telegram is not None and self.telegram.channel.stopped.is_set()
        self.pause.setVisible(busy and self.task in ("search", "remote"))
        self.pause.setEnabled(busy)
        self.progress.setVisible(busy)
        self.once.setEnabled(not busy and not switching)
        self.settings.setEnabled(not busy and not self.scheduled)
        self.schedule.setEnabled(not busy and not switching)
        self.schedule.setText("Pausar" if self.scheduled else "Iniciar robot")
        for control in (self.login, self.verify):
            control.setEnabled(
                bool(self.robot.settings.steamid) and not busy and not self.scheduled
            )
        self._tick()

    def _profile(self):
        steamid = self.robot.settings.steamid
        name, image = self.robot.profile() if steamid else ("", b"")
        self.account.setText(steamid or "Sin cuenta")
        title = name or ("Cuenta de Steam" if steamid else "Invitado")
        self.display_name.setText(
            self.display_name.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, 172)
        )
        self.display_name.setToolTip(title)
        pixmap = QPixmap()
        if image and pixmap.loadFromData(image):
            self.avatar.setPixmap(
                pixmap.scaled(
                    self.avatar.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        else:
            self.avatar.setText(name[:2].upper() if name else "SF")

    def _refresh(self):
        config = self.robot.settings
        self.mode.setText("Reclamo automático" if self.robot.automatic else "Solo consulta")
        self.mode.setStyleSheet("color:#ffc870" if self.robot.automatic else "color:#83d9ff")
        self.summary.setText(
            f"Cada {config.interval} min  ·  "
            + (
                "Hasta 1 reclamo por búsqueda"
                if self.robot.automatic
                else "Sin cambios en tu biblioteca"
            )
        )
        try:
            self._profile()
            self.history.set_records(self.robot.history())
        except sqlite3.Error:
            self.avatar.setText("SF")
            self.account.setText(config.steamid)
            self.display_name.setText("Perfil no disponible")
            self.history.set_records([])
            self.status.setText("No se pudo leer el historial.")
        self._buttons()

    def preferences(self):
        dialog = Preferences(self.robot, self)
        accepted = dialog.exec()
        dialog.deleteLater()
        if accepted:
            self.last_report = Report()
            self._sync_telegram()
            self.status.setText(
                "Preferencias guardadas. Puedes iniciar el robot o hacer una búsqueda."
            )
            self.details.hide()
            self._refresh()
            if self.robot.key:
                self._start(self.robot.refresh_profile, "Cargando perfil de Steam…", task="profile")

    def _sync_telegram(self):
        if self.telegram:
            channel = self.telegram.channel
            if (not channel.stopped.is_set() and channel.settings == self.robot.settings
                    and channel.api == self.robot.telegram):
                return
            channel.stopped.set()
            self.tg_status.setText("Telegram · Cerrando conexión anterior…")
            return
        self.tg_status.setVisible(self.robot.telegram is not None)
        if self.robot.telegram and not self.quitting:
            self.telegram = TelegramWorker(self, self.robot)
            self.telegram.received.connect(self._receive)
            self.telegram.state.connect(self._telegram_status)
            self.telegram.finished.connect(self._telegram_stopped)
            mode = "Conectando comandos…" if self.robot.telegram.commands else "Avisos activos"
            self.tg_status.setText("Telegram · " + mode)
            self.telegram.start()

    def _telegram_stopped(self):
        self.telegram.deleteLater()
        self.telegram = None
        if self.quitting:
            self.close()
        else:
            self._sync_telegram()
            self._buttons()

    def _telegram_status(self, message):
        if self.telegram and self.sender() is self.telegram and not self.telegram.channel.stopped.is_set():
            self.tg_status.setText("Telegram · " + message)

    def _receive(self, command):
        if self.quitting or not self.telegram or self.sender() is not self.telegram:
            return
        channel = self.telegram.channel
        if not channel.stopped.is_set() and channel.api.commands:
            channel.reply(self._command(command))

    def _command(self, command):
        if command == "/estado":
            return f"{self.when.text()} · {self.mode.text()}\n{self.summary.text()}"
        if command == "/historial":
            rows = self.history.records[:10]
            return "\n".join(
                f"{brief(row['title'])} · {STATUS[row['status']]}" for row in rows
            ) or "Todavía no hay juegos en el historial."
        if command == "/ofertas":
            items = offers(self.last_report, self.robot.settings)
            lines = []
            for item in items:
                if len(lines) == 10 or sum(map(len, lines)) + len(item.text) > 3900:
                    lines.append("Más ofertas en la aplicación.")
                    break
                lines.append(item.text)
            return "\n\n".join(lines) or "Sin ofertas vigentes en la última búsqueda. Prueba /buscar."
        if command == "/pausar":
            self.scheduled = False
            self.alarm.stop()
            self._buttons()
            return "Programación pausada." + (" La tarea en curso terminará." if self.worker else "")
        if command == "/buscar":
            if self.worker or QApplication.activeModalWidget():
                return "Aplicación ocupada. Inténtalo cuando termine la tarea o se cierre el diálogo."
            self._start(lambda: self.robot.search(preview=True), "Consulta de Telegram…", "remote")
            return "Búsqueda iniciada en modo de consulta."
        return HELP

    def search(self):
        self._start(self.robot.search, "Preparando la búsqueda…")

    def session(self, prepare):
        text = "Comprobando la sesión de Steam…"
        if prepare:
            text = "Inicia sesión en Chromium y abre Detalles de la cuenta. Tienes tres minutos."
        self._start(lambda: self.robot.session(prepare), text, task="session")

    def _start(self, operation, message, task="search"):
        if self.worker or self.quitting:
            return
        self.alarm.stop()
        self.task = task
        self.status.setText(message)
        self.details.hide()
        self.worker = Worker(self, operation)
        self.worker.progress.connect(self.status.setText)
        self.worker.finished.connect(self._done)
        self._buttons()
        self.worker.start()

    def _done(self):
        result = self.worker.result
        self.worker.deleteLater()
        self.worker = None
        if self.quitting:
            self.close()
            return
        if isinstance(result, Report):
            self.last_report = result
            self.listings.set_report(result)
            self.tabs.setTabText(1, f"GamerPower ({len(result.listings)})")
            if not result.checked and result.listings:
                self.tabs.setCurrentWidget(self.listings)
            elif result.checked:
                self.tabs.setCurrentWidget(self.history)
            text = f"Steam · {result.checked} revisados  ·  {result.eligible} aptos"
            if not result.checked and not self.robot.settings.f2p:
                text += "  ·  Activa Free to Play para ampliar la búsqueda."
            if result.action:
                text += "  ·  " + result.action
            self.status.setText(text)
            self.warnings = result.warnings
            self.details.setText(f"Avisos ({len(self.warnings)})")
            self.details.setVisible(bool(self.warnings))
        else:
            self.status.setText(result)
        if self.telegram and not self.telegram.channel.stopped.is_set():
            if self.task == "remote":
                self.telegram.channel.reply(self.status.text())
            if isinstance(result, Report):
                self.telegram.channel.publish(result)
        if self.scheduled:
            self.alarm.start(self.robot.settings.interval * 60_000)
        self._refresh()

    def show_warnings(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Avisos de la última búsqueda")
        dialog.setTextFormat(self.status.textFormat())
        dialog.setText("\n\n".join(self.warnings))
        dialog.exec()

    def toggle(self):
        self.scheduled = not self.scheduled
        if self.scheduled:
            self.search()
        else:
            self.alarm.stop()
            self._buttons()

    def cancel(self):
        self.scheduled = False
        self.alarm.stop()
        if self.worker:
            self.worker.control.cancel()
            self.status.setText("Esperando a que termine el paso en curso…")
            self.pause.setEnabled(False)

    def closeEvent(self, event):
        self.cancel()
        if self.telegram:
            self.telegram.channel.stopped.set()
        if self.worker or self.telegram:
            self.quitting = True
            self.setEnabled(False)
            self.status.setText("Esperando a que terminen las tareas en curso…")
            if self.worker and self.task == "session":
                self.status.setText("Cierra la ventana de Chromium para terminar la comprobación.")
            event.ignore()
        else:
            event.accept()
