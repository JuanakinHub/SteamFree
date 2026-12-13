"""Telegram opcional. El token solo vive en la sesión de escritorio."""

import re
import time
from dataclasses import dataclass, field

import requests

from .models import normalized
from .promotion import expired

HELP = (
    "Steam Free\n/estado · Estado de la aplicación\n/buscar · Consultar sin reclamar"
    "\n/pausar · Pausar futuras búsquedas\n/historial · Últimos juegos"
    "\n/ofertas · Ofertas de la última búsqueda"
)


class TelegramError(RuntimeError):
    def __init__(self, status=0, retry=0):
        self.status = status
        self.retry = retry if type(retry) is int and retry > 0 else 0
        super().__init__({
            400: "Comprueba el Chat ID y pulsa Iniciar en el chat del bot.",
            401: "Token de Telegram incorrecto.",
            403: "El bot no tiene permiso para escribir en el chat.",
            404: "Revisa el token del bot.",
            409: "Otro programa o webhook está recibiendo los comandos del bot.",
            429: "Telegram pide una pausa antes de continuar.",
        }.get(status, "Conexión con Telegram sin confirmar."))


def private_sender(message):
    chat, author = message.get("chat"), message.get("from")
    if not isinstance(chat, dict) or not isinstance(author, dict):
        return None
    if chat.get("type") != "private" or author.get("is_bot") is not False:
        return None
    uid = chat.get("id")
    if type(uid) is int and uid > 0 and author.get("id") == uid:
        if not any(k in message for k in ("forward_origin", "forward_date", "via_bot")):
            return str(uid)


@dataclass(frozen=True)
class Telegram:
    token: str = field(repr=False)
    chat: str
    commands: bool = False

    def __post_init__(self):
        if not re.fullmatch(r"[0-9]+:[\w-]{10,}", self.token, re.ASCII):
            raise ValueError("Revisa el token que te ha dado BotFather.")
        if not re.fullmatch(r"[1-9][0-9]{0,15}", self.chat):
            raise ValueError("Introduce o detecta el Chat ID de tu chat privado.")

    @property
    def destination(self):
        return self.token.split(":")[0] + "/" + self.chat

    def call(self, method, **params):
        try:
            response = requests.post(
                f"https://api.telegram.org/bot{self.token}/{method}", json=params,
                allow_redirects=False, timeout=(4, 5 + params.get("timeout", 0)),
            )
            data = response.json()
            if response.status_code == 200 and data.get("ok") is True:
                return data["result"]
            retry = data.get("parameters", {}).get("retry_after")
            raise TelegramError(response.status_code, retry)
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            # La excepción original puede incluir el token en la URL.
            raise TelegramError() from None

    def send(self, text, photo=""):
        if re.fullmatch(r"https://(?:shared|cdn)(?:\.(?:fastly|akamai|cloudflare))?\.steamstatic\.com/\S+", photo):
            try:
                self.call("sendPhoto", chat_id=self.chat, photo=photo, caption=text[:1024])
                return
            except TelegramError as error:
                if error.status != 400:
                    raise
        self.call("sendMessage", chat_id=self.chat, text=text[:4000],
                  link_preview_options={"is_disabled": True})

    def updates(self, offset, timeout):
        data = self.call("getUpdates", offset=offset, timeout=timeout, allowed_updates=["message"])
        if not isinstance(data, list):
            raise TelegramError()
        for item in data:
            if isinstance(item, dict) and type(item.get("update_id")) is int:
                msg = item.get("message")
                yield item["update_id"], msg if isinstance(msg, dict) else {}


def detect_chat(token, code):
    # No se elige el último remitente sin comprobar el código de vinculación.
    api = Telegram(token, "1")
    for _, message in api.updates(0, 0):
        if message.get("text") == f"/vincular {code}" and (chat := private_sender(message)):
            return chat
    raise ValueError("No se encontró el código. Envíalo en tu chat privado y vuelve a intentarlo.")


class Listener:
    def __init__(self, api):
        self.api = api
        self.start = time.time()
        self.offset = 0

    def poll(self, timeout=3):
        for uid, message in self.api.updates(self.offset, timeout):
            if uid < self.offset:
                continue
            self.offset = uid + 1
            date, text = message.get("date"), message.get("text")
            if type(date) is not int or not self.start <= date <= time.time() + 5:
                continue
            if time.time() - date > 60 or private_sender(message) != self.api.chat:
                continue
            if isinstance(text, str) and text.startswith("/"):
                yield text.strip().lower()


@dataclass(frozen=True)
class Notice:
    key: str
    text: str
    photo: str = ""
    expires: str = ""


def brief(text):
    return " ".join(text.split())[:130]


def end_label(date):
    return f"\nFin anunciado · {brief(date)}" if date not in ("", "N/A", "—") else ""


def game_text(game):
    score = game.score if game.score is not None else "sin nota"
    return f"{brief(game.title)}\nMetascore · {score}"


def offers(report, settings, *, alerts=False):
    if not alerts or settings.telegram_games:
        for game in report.available:
            if not game.claimable:
                continue
            kind = "Free to Play" if game.kind == "f2p" else "Promoción gratuita"
            yield Notice(
                f"{game.kind}/{game.appid}/{game.expires}",
                f"{kind} · {game_text(game)}{end_label(game.expires)}\n{game.url}",
                expires=game.expires,
            )
    if alerts and not settings.telegram_external:
        return
    excluded = [normalized(word) for word in settings.exclude.splitlines() if word.strip()]
    for item in report.listings:
        if item.offer or not item.url or expired(item.expires):
            continue
        if not re.fullmatch(r"https://(?:www\.)?gamerpower\.com/[a-zA-Z0-9_-]+/?", item.url):
            continue
        if any(word in normalized(item.title) for word in excluded):
            continue
        if alerts and item.access != "Clave" and item.category not in ("DLC", "Acceso anticipado"):
            continue
        yield Notice(
            f"manual/{item.url}/{item.expires}",
            f"GamerPower · {item.category} · {item.access}\n{brief(item.title)}"
            f"{end_label(item.expires)}\nRevisión manual · {item.url}",
            expires=item.expires,
        )


def notifications(report, settings):
    game = report.acquired
    if game and settings.telegram_acquired:
        price = f"\nPrecio original · {brief(game.original_price)}" if game.original_price else ""
        yield Notice(
            f"confirmed/{game.appid}",
            f"Añadido a la biblioteca · {game_text(game)}{price}\nPrecio final · 0 €\n{game.url}",
            game.image,
        )
    yield from offers(report, settings, alerts=True)
