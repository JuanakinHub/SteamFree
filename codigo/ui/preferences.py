"""Edición de preferencias con confirmación explícita de las acciones en Steam."""

import sqlite3

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QMessageBox,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from robot.catalog import app_id
from robot.models import Settings

from .telegram import TelegramTab
from .widgets import button, check, field, label, score_slider


def description(text):
    item = label(text, "muted")
    item.setWordWrap(True)
    return item


def account_link(text, url):
    def open_page():
        if not QDesktopServices.openUrl(QUrl(url)):
            QMessageBox.warning(None, "Steam", f"Abre esta dirección en tu navegador\n{url}")

    return button(text, open_page)


class Preferences(QDialog):
    def __init__(self, robot, parent):
        super().__init__(parent)
        self.robot = robot
        self.setWindowTitle("Cuenta y filtros")
        self.setMinimumWidth(570)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(16)
        layout.addWidget(label("Cuenta y filtros", "title"))
        tabs = QTabWidget()
        tabs.addTab(self._account(), "Cuenta de Steam")
        tabs.addTab(self._rules(), "Búsqueda y filtros")
        self.telegram = TelegramTab(robot)
        tabs.addTab(self.telegram, "Telegram")
        layout.addWidget(tabs)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(button("Cancelar", self.reject))
        save = button("Guardar cambios", self.save, True)
        save.setDefault(True)
        actions.addWidget(save)
        layout.addLayout(actions)

    def _account(self):
        page = QWidget()
        form = QVBoxLayout(page)
        form.setContentsMargins(18, 18, 18, 18)
        form.setSpacing(11)
        form.addWidget(label("SteamID64", "section"))
        self.steamid = field(self.robot.settings.steamid)
        self.steamid.setPlaceholderText("Las 17 cifras de tu cuenta")
        id_row = QHBoxLayout()
        id_row.addWidget(self.steamid)
        self.id_link = account_link("Ver SteamID64", "https://store.steampowered.com/account/")
        id_row.addWidget(self.id_link)
        form.addLayout(id_row)
        form.addWidget(label("Steam Web API Key", "section"))
        self.key = field(self.robot.key, secret=True)
        self.key.setPlaceholderText("Opcional para la consulta de ofertas")
        key_row = QHBoxLayout()
        key_row.addWidget(self.key)
        self.key_link = account_link("Obtener API Key", "https://steamcommunity.com/dev/apikey")
        key_row.addWidget(self.key_link)
        form.addLayout(key_row)
        form.addWidget(
            description(
                "Al guardar, Steam proporciona tu nombre y foto. Se conservan por cuenta junto con el historial. La clave permite consultar la biblioteca y se olvida al cerrar la aplicación."
            )
        )
        form.addSpacing(10)
        self.automatic = check("Activar reclamo automático con Playwright", self.robot.automatic)
        form.addWidget(self.automatic)
        form.addWidget(
            description(
                "Con esta opción, cada búsqueda podrá añadir un juego gratuito a tu cuenta. Al reiniciar volverás al modo de consulta."
            )
        )
        form.addWidget(
            description(
                "Tras guardar, pulsa «Iniciar sesión» en la ventana principal. Inicia sesión en Steam y abre Detalles de la cuenta en Chromium."
            )
        )
        form.addStretch()
        return page

    def _rules(self):
        page = QWidget()
        config = self.robot.settings
        form = QFormLayout(page)
        form.setContentsMargins(18, 18, 18, 18)
        form.setVerticalSpacing(11)
        self.interval = QSpinBox()
        self.interval.setRange(5, 1440)
        self.interval.setValue(config.interval)
        self.interval.setSuffix(" min")
        form.addRow("Buscar cada", self.interval)
        self.watch = field(config.watch)
        self.watch.setPlaceholderText("AppID o enlace de Steam")
        form.addRow("Juego adicional", self.watch)
        form.addRow(
            description("Opcional. Se revisa en cada búsqueda. En /app/570/ el AppID es 570.")
        )
        minimum, self.minimum = score_slider(config.minimum)
        form.addRow("Nota de promociones", minimum)
        form.addRow(
            description(
                "El valor 0 admite promociones sin Metascore. Los juegos Free to Play siempre requieren una nota publicada."
            )
        )
        self.f2p = check("Incluir juegos Free to Play", config.f2p)
        form.addRow(self.f2p)
        free, self.free_score = score_slider(config.minimum_f2p)
        self.f2p.toggled.connect(free.setEnabled)
        free.setEnabled(config.f2p)
        form.addRow("Nota de Free to Play", free)
        self.exclude = QTextEdit()
        self.exclude.setAcceptRichText(False)
        self.exclude.setPlainText(config.exclude)
        self.exclude.setPlaceholderText("Fragmentos del título, uno por línea")
        self.exclude.setFixedHeight(74)
        form.addRow("Excluir", self.exclude)
        return page

    def reject(self):
        if not self.telegram.job:
            super().reject()

    def save(self):
        if self.telegram.job:
            return
        try:
            settings = Settings(
                steamid=self.steamid.text().strip(),
                interval=self.interval.value(),
                watch=app_id(self.watch.text()) or self.watch.text().strip(),
                minimum=self.minimum.value(),
                f2p=self.f2p.isChecked(),
                minimum_f2p=self.free_score.value(),
                exclude=self.exclude.toPlainText().strip(),
                telegram_chat=self.telegram.chat.text().strip(),
                telegram_games=self.telegram.games.isChecked(),
                telegram_acquired=self.telegram.acquired.isChecked(),
                telegram_external=self.telegram.external.isChecked(),
            )
            self.robot.configure(
                settings, self.key.text(), self.automatic.isChecked(), self.telegram.session()
            )
        except ValueError as error:
            QMessageBox.warning(self, "Revisa los valores", str(error))
            return
        except (OSError, sqlite3.Error):
            QMessageBox.warning(self, "Preferencias", "No se pudieron guardar los cambios.")
            return
        self.accept()
