"""Preferencias y estado mínimo por cuenta y AppID."""

import json
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import asdict

from .models import Game, Settings


@contextmanager
def database(root, steamid=""):
    with closing(sqlite3.connect(root / "practica.sqlite3")) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS preferences (
                name TEXT PRIMARY KEY, value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS profiles (
                account TEXT PRIMARY KEY, name TEXT NOT NULL, avatar BLOB
            );
            CREATE TABLE IF NOT EXISTS telegram_sent (
                account TEXT, destination TEXT, event TEXT,
                PRIMARY KEY(account, destination, event)
            );
            CREATE TABLE IF NOT EXISTS telegram_pending (
                account TEXT, destination TEXT, event TEXT, game TEXT,
                PRIMARY KEY(account, destination, event)
            );
            CREATE TABLE IF NOT EXISTS games (
                account TEXT, appid TEXT, title TEXT, kind TEXT, score INTEGER,
                expires TEXT, status TEXT, reason TEXT, updated INTEGER,
                attempted INTEGER NOT NULL DEFAULT 0, retry_after INTEGER DEFAULT 0,
                PRIMARY KEY(account, appid)
            );
        """)
        yield Store(db, steamid)


class Store:
    def __init__(self, db, steamid):
        self.db = db
        self.account = steamid

    def _value(self, name, default):
        row = self.db.execute("SELECT value FROM preferences WHERE name=?", (name,)).fetchone()
        return json.loads(row[0]) if row else default

    def _set(self, name, value):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO preferences VALUES (?, ?)", (name, json.dumps(value))
            )

    def settings(self):
        return Settings(**self._value("settings", {}))

    def profile(self):
        row = self.db.execute(
            "SELECT name,avatar FROM profiles WHERE account=?", (self.account,)
        ).fetchone()
        return (row["name"], row["avatar"] or b"") if row else ("", b"")

    def save_profile(self, name, image):
        with self.db:
            self.db.execute(
                """INSERT INTO profiles VALUES (?,?,?)
                ON CONFLICT(account) DO UPDATE SET name=excluded.name,
                avatar=COALESCE(excluded.avatar, profiles.avatar)""",
                (self.account, name, image or None),
            )

    def save(self, settings):
        # La clave y la autorización del reclamo solo existen durante esta ejecución.
        self._set("settings", asdict(settings))

    def offset(self, source):
        return self._value(f"{self.account}/{source}", 0)

    def advance(self, source, start, count, total):
        end = start + count
        self._set(f"{self.account}/{source}", end if end < total else 0)

    def history(self):
        return self.db.execute(
            "SELECT * FROM games WHERE account=? ORDER BY updated DESC, title LIMIT 500",
            (self.account,),
        ).fetchall()

    def notified(self, destination, event):
        return self.db.execute(
            "SELECT 1 FROM telegram_sent WHERE account=? AND destination=? AND event=?",
            (self.account, destination, event),
        ).fetchone() is not None

    def mark_notified(self, destination, event):
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO telegram_sent VALUES (?, ?, ?)",
                (self.account, destination, event),
            )
            self.db.execute(
                "DELETE FROM telegram_pending WHERE account=? AND destination=? AND event=?",
                (self.account, destination, event),
            )

    def remember_confirmation(self, destination, game):
        event = f"confirmed/{game.appid}"
        if not self.notified(destination, event):
            with self.db:
                self.db.execute(
                    "INSERT OR IGNORE INTO telegram_pending VALUES (?, ?, ?, ?)",
                    (self.account, destination, event, json.dumps(asdict(game))),
                )

    def pending_confirmations(self, destination):
        rows = self.db.execute(
            "SELECT game FROM telegram_pending WHERE account=? AND destination=?",
            (self.account, destination),
        )
        return [Game(**json.loads(row[0])) for row in rows]

    def reconcile(self, owned):
        # Una lectura posterior de la biblioteca puede resolver un intento sin confirmar.
        rows = self.db.execute(
            "SELECT appid FROM games WHERE account=? AND status IN ('uncertain','ready','blocked')",
            (self.account,),
        )
        matches = [(self.account, r[0]) for r in rows if r[0] in owned]
        with self.db:
            self.db.executemany(
                """UPDATE games SET status='owned', reason='Propiedad verificada en la biblioteca',
                updated=unixepoch() WHERE account=? AND appid=?""",
                matches,
            )

    def waiting_f2p(self):
        return self.db.execute(
            """SELECT appid FROM games WHERE account=? AND kind='f2p'
            AND attempted=0 AND status IN ('ready','blocked') AND retry_after<=unixepoch()
            ORDER BY updated, appid LIMIT 1""",
            (self.account,),
        ).fetchone()

    def observe(self, game, status, reason):
        """Actualiza el resultado sin sobrescribir una adquisición ni un intento pendiente."""
        with self.db:
            self.db.execute(
                """INSERT INTO games
                (account,appid,title,kind,score,expires,status,reason,updated)
                VALUES (?,?,?,?,?,?,?,?,unixepoch())
                ON CONFLICT(account,appid) DO UPDATE SET
                    title=excluded.title,kind=excluded.kind,score=excluded.score,
                    expires=excluded.expires,status=excluded.status,reason=excluded.reason,
                    updated=excluded.updated
                WHERE games.attempted=0 AND games.status!='owned'
                AND (games.retry_after<=unixepoch() OR excluded.status!='ready')""",
                (
                    self.account,
                    game.appid,
                    game.title,
                    game.kind,
                    game.score,
                    game.expires,
                    status,
                    reason,
                ),
            )
        return self.db.execute(
            "SELECT status FROM games WHERE account=? AND appid=?", (self.account, game.appid)
        ).fetchone()[0]

    def reserve(self, game):
        """Confirma en disco la reserva antes de autorizar un único clic."""
        if not game.claimable or not self.account:
            return False
        with self.db:
            cursor = self.db.execute(
                """UPDATE games SET attempted=1, status='uncertain', updated=unixepoch(),
                reason='Intento registrado. Comprueba el juego en Steam.'
                WHERE account=? AND appid=? AND status='ready' AND attempted=0
                AND retry_after<=unixepoch()""",
                (self.account, game.appid),
            )
        return cursor.rowcount == 1

    def finish(self, game, result, reason, interval):
        # Un bloqueo previo al clic deja pasar otro candidato en el siguiente ciclo.
        retry = int(time.time()) + 2 * interval * 60 if result == "blocked" else 0
        with self.db:
            self.db.execute(
                """UPDATE games SET status=?,reason=?,updated=unixepoch(),retry_after=?
                WHERE account=? AND appid=? AND
                ((attempted=1 AND status='uncertain' AND ? IN ('uncertain','confirmed'))
                OR (attempted=0 AND status='ready' AND ? IN ('blocked','owned')))""",
                (result, reason, retry, self.account, game.appid, result, result),
            )
