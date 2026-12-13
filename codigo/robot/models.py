"""Preferencias y reglas comunes a la búsqueda y al reclamo."""

import re
import unicodedata
from dataclasses import dataclass

from .promotion import expired

BASE = "https://store.steampowered.com"


def normalized(title):
    return " ".join(unicodedata.normalize("NFKC", title).casefold().split())


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9]{17}", value) is not None


@dataclass(frozen=True)
class Settings:
    steamid: str = ""
    interval: int = 30
    minimum: int = 0
    f2p: bool = False
    minimum_f2p: int = 85
    exclude: str = ""
    watch: str = ""
    telegram_chat: str = ""
    telegram_games: bool = True
    telegram_external: bool = True
    telegram_acquired: bool = True

    def __post_init__(self):
        if self.steamid != "" and not valid_id(self.steamid):
            raise ValueError("El SteamID64 debe contener 17 cifras.")
        if type(self.interval) is not int or not 5 <= self.interval <= 1440:
            raise ValueError("El intervalo debe estar entre 5 y 1.440 minutos.")
        for score in (self.minimum, self.minimum_f2p):
            if type(score) is not int or not 0 <= score <= 100:
                raise ValueError("La puntuación debe estar entre 0 y 100.")
        if type(self.f2p) is not bool or not isinstance(self.exclude, str):
            raise ValueError("Preferencias de filtrado no válidas.")
        if self.telegram_chat and not re.fullmatch(r"[1-9][0-9]{0,15}", self.telegram_chat):
            raise ValueError("El Chat ID debe ser el número positivo de un chat privado.")
        if self.watch and not re.fullmatch(r"[1-9][0-9]{0,9}", self.watch):
            raise ValueError(
                "Introduce el AppID numérico o un enlace de la tienda de Steam al juego."
            )


@dataclass(frozen=True)
class Game:
    appid: str
    title: str
    kind: str
    score: int | None = None
    expires: str = ""
    reason: str = ""
    image: str = ""
    original_price: str = ""

    @property
    def url(self):
        return f"{BASE}/app/{self.appid}/"

    @property
    def claimable(self):
        return self.kind in ("permanent", "f2p") and not expired(self.expires)

    def exclusion(self, settings):
        if not self.claimable:
            return self.reason or "Promoción caducada o sin verificar"
        title = normalized(self.title)
        for word in settings.exclude.splitlines():
            if word.strip() and normalized(word) in title:
                return "Título excluido"
        if self.kind == "f2p":
            if not settings.f2p:
                return "Free to Play desactivado"
            if self.score is None:
                return "Este juego Free to Play no tiene Metascore publicado en Steam"
            if self.score < settings.minimum_f2p:
                return f"Metascore inferior al mínimo de {settings.minimum_f2p} para Free to Play"
        elif settings.minimum and (self.score is None or self.score < settings.minimum):
            return "Promoción sin nota suficiente"
        return ""
