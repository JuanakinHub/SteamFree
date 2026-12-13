"""Un único emisor por sesión. La red y las esperas se ejecutan fuera del hilo gráfico."""

import sqlite3
import time
from itertools import count
from queue import Empty, PriorityQueue
from threading import Event

from .cycle import Report
from .promotion import expired
from .storage import database
from .telegram import Listener, Notice, TelegramError, notifications


class Channel:
    def __init__(self, root, settings, api):
        self.root, self.settings, self.api = root, settings, api
        self.listener = Listener(api) if api.commands else None
        self.stopped = Event()
        self.outbox = PriorityQueue()
        self.sequence = count()

    def reply(self, text):
        self.outbox.put((0, next(self.sequence), Notice("", text)))

    def publish(self, report):
        for item in notifications(report, self.settings):
            priority = 1 if item.key.startswith("confirmed/") else 2
            self.outbox.put((priority, next(self.sequence), item))

    def deliver(self, item):
        if not item.key:
            self.api.send(item.text)
            return True
        with database(self.root, self.settings.steamid) as store:
            if expired(item.expires) or store.notified(self.api.destination, item.key):
                return False
            self.api.send(item.text, item.photo)
            store.mark_notified(self.api.destination, item.key)
            return True

    def run(self, command, status):
        if self.settings.telegram_acquired:
            try:
                with database(self.root, self.settings.steamid) as store:
                    for game in store.pending_confirmations(self.api.destination):
                        self.publish(Report(acquired=game))
            except (sqlite3.Error, TypeError, ValueError):
                status("No se pudieron leer los avisos pendientes.")
        next_poll = next_send = 0
        connected = False
        while not self.stopped.is_set():
            now = time.monotonic()
            if self.listener and now >= next_poll:
                try:
                    for text in self.listener.poll(3 if self.outbox.empty() else 0):
                        if not self.stopped.is_set():
                            command(text)
                    next_poll = time.monotonic() + 0.6
                    if not connected:
                        status("Comandos activos")
                        connected = True
                except TelegramError as error:
                    connected = False
                    status(str(error))
                    next_poll = time.monotonic() + max(error.retry, 10)
            if self.stopped.is_set():
                break
            if time.monotonic() < next_send:
                self.stopped.wait(0.2)
                continue
            try:
                entry = self.outbox.get(timeout=0.25)
            except Empty:
                continue
            if self.stopped.is_set():
                break
            try:
                if not self.deliver(entry[2]):
                    continue
                status("Último mensaje enviado")
            except TelegramError as error:
                status(str(error))
                if error.status == 429:
                    self.outbox.put(entry)
                    next_send = time.monotonic() + max(error.retry, 3)
                    continue
            except sqlite3.Error:
                status("No se pudo consultar o guardar el registro de avisos.")
            next_send = time.monotonic() + 1
