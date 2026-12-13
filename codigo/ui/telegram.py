"""Vinculación del chat privado y trabajos de red para Telegram."""

from secrets import randbelow

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from robot.channel import Channel
from robot.telegram import HELP, Telegram, TelegramError, detect_chat

from .widgets import button, check, field, label


class TelegramWorker(QThread):
    received = Signal(str)
    state = Signal(str)

    def __init__(self, parent, robot):
        super().__init__(parent)
        self.channel = Channel(robot.root, robot.settings, robot.telegram)

    def run(self):
        self.channel.run(self.received.emit, self.state.emit)


class CheckChat(QThread):
    def __init__(self, parent, operation):
        super().__init__(parent)
        self.operation = operation
        self.chat = ""
        self.message = ""

    def run(self):
        try:
            self.chat = self.operation()
            self.message = "Chat detectado. Comprueba el destino con un mensaje de prueba." if self.chat else "Mensaje de prueba enviado."
        except (ValueError, TelegramError) as error:
            self.message = str(error)


class TelegramTab(QWidget):
    def __init__(self, robot):
        super().__init__()
        self.robot = robot
        self.job = None
        self.code = str(100000 + randbelow(900000))
        api = robot.telegram
        config = robot.settings
        form = QVBoxLayout(self)
        form.setContentsMargins(18, 16, 18, 16)
        form.setSpacing(9)
        self.enabled = check("Activar Telegram en esta sesión", api is not None)
        form.addWidget(self.enabled)
        self.token = field(api.token if api else "", secret=True)
        self.token.setPlaceholderText("Token de @BotFather · Se olvida al cerrar la aplicación")
        self.chat = field(config.telegram_chat)
        self.chat.setPlaceholderText("Chat ID privado")
        self.detect = button("Detectar chat", lambda: self.start(True))
        self.test = button("Enviar prueba", lambda: self.start(False))
        form.addWidget(self.token)
        row = QHBoxLayout()
        row.addWidget(self.chat, 1)
        row.addWidget(self.detect)
        row.addWidget(self.test)
        form.addLayout(row)
        hint = label(
            f"En tu bot privado escribe /vincular {self.code} y pulsa «Detectar chat», "
            "o introduce tu Chat ID. La prueba envía un mensaje al chat indicado.", "muted"
        )
        hint.setWordWrap(True)
        form.addWidget(hint)
        self.feedback = label("", "section")
        self.feedback.setWordWrap(True)
        form.addWidget(self.feedback)
        form.addWidget(label("Notificaciones", "heading"))
        self.games = check("Juegos que cumplen los filtros", config.telegram_games)
        self.acquired = check("Juegos añadidos con portada, si está disponible", config.telegram_acquired)
        self.external = check("Claves, DLC y acceso anticipado de GamerPower", config.telegram_external)
        self.commands = check("Permitir comandos desde mi chat privado", bool(api and api.commands))
        for item in (self.games, self.acquired, self.external, self.commands):
            form.addWidget(item)
        note = label(
            "/estado   /buscar   /pausar   /historial   /ofertas\n"
            "Las búsquedas desde Telegram siempre son de solo consulta.", "muted"
        )
        note.setWordWrap(True)
        form.addWidget(note)
        form.addStretch()

    def session(self):
        if self.enabled.isChecked():
            return Telegram(self.token.text().strip(), self.chat.text().strip(), self.commands.isChecked())

    def start(self, detect):
        if self.job:
            return
        token, chat = self.token.text().strip(), self.chat.text().strip()
        current = self.robot.telegram
        if detect and current and current.commands and current.token == token:
            self.feedback.setText("Desactiva los comandos y guarda antes de vincular otro chat.")
            return
        code = self.code

        def operation():
            if detect:
                return detect_chat(token, code)
            Telegram(token, chat).send("Prueba de conexión correcta.\n" + HELP)
            return ""

        self.feedback.setText("Consultando Telegram…")
        self.job = CheckChat(self, operation)
        self.job.finished.connect(self.finished)
        self.setEnabled(False)
        self.job.start()

    def finished(self):
        self.setEnabled(True)
        if self.job.chat:
            self.chat.setText(self.job.chat)
        self.feedback.setText(self.job.message)
        self.job.deleteLater()
        self.job = None
