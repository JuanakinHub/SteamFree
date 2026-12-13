"""Operaciones del bot disponibles desde el escritorio."""

import sqlite3

from . import browser, cycle
from .profile import fetch_profile
from .storage import database


class Robot:
    def __init__(self, root):
        self.root = root
        with database(root) as store:
            self.settings = store.settings()
        self.key = ""
        self.automatic = False
        self.telegram = None

    def configure(self, settings, key, automatic, telegram=None):
        key = key.strip()
        if key and not settings.steamid:
            raise ValueError("Indica el SteamID64 para consultar la biblioteca.")
        if automatic and not (key and settings.steamid):
            raise ValueError("El reclamo automático requiere SteamID64 y clave de API.")
        with database(self.root) as store:
            store.save(settings)
        self.settings = settings
        self.key = key
        self.automatic = automatic
        self.telegram = telegram

    def search(self, *, preview=False):
        report = cycle.run(self.root, self.settings, self.key, automatic=self.automatic and not preview)
        if report.acquired and self.telegram and self.settings.telegram_acquired:
            try:
                with database(self.root, self.settings.steamid) as store:
                    store.remember_confirmation(self.telegram.destination, report.acquired)
            except sqlite3.Error:
                report.warnings.append("No se pudo guardar el aviso pendiente de Telegram.")
        return report

    def session(self, prepare):
        return browser.session(self.root, self.settings.steamid, prepare)

    def profile(self):
        with database(self.root, self.settings.steamid) as store:
            return store.profile()

    def refresh_profile(self):
        steamid = self.settings.steamid
        try:
            name, image = fetch_profile(steamid, self.key)
        except RuntimeError:
            return (
                "Se guardaron los ajustes. Revisa el SteamID64 y la clave si el perfil no aparece."
            )
        with database(self.root, steamid) as store:
            store.save_profile(name, image)
        if not image:
            return "Nombre actualizado. No se pudo descargar la foto de Steam."
        return "Perfil de Steam actualizado."

    def history(self):
        with database(self.root, self.settings.steamid) as store:
            return store.history()
