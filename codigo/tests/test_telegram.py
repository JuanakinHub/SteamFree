"""Pruebas con Bot API, cuenta, juegos y chats simulados. No se envían mensajes reales."""

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import requests
from robot import cycle
from robot.browser import ClaimResult
from robot.catalog import Catalog
from robot.channel import Channel
from robot.controller import Robot
from robot.models import Game, Settings
from robot.sources import Listing, Offer
from robot.telegram import Telegram, TelegramError, detect_chat, notifications, offers

TOKEN = "123456:solo_para_pruebas"
CHAT = "12345"
STEAM = "10000000000000001"
PHOTO = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/14/header.jpg"
GAME = Game("14", "Ejemplo", "permanent", 88, image=PHOTO, original_price="5,99 €")
DLC = Listing("Extra", "DLC", "Manual", "", "https://www.gamerpower.com/extra")
KEY = Listing("Clave", "Juego", "Clave", "", "https://www.gamerpower.com/clave")


def response(result=None, code=200):
    reply = Mock(status_code=code)
    reply.json.return_value = {"ok": code == 200, "result": result}
    return reply


def update(uid, text="/buscar", sender=12345, **extra):
    return {
        "update_id": uid,
        "message": {
            "date": 1234,
            "chat": {"id": sender, "type": "private"},
            "from": {"id": sender, "is_bot": False},
            "text": text,
            **extra,
        },
    }


class TelegramTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.post = self.enterContext(patch("requests.post", return_value=response({})))
        self.api = Telegram(TOKEN, CHAT, True)
        self.settings = Settings(steamid=STEAM, telegram_chat=CHAT)
        self.channel = Channel(self.root, self.settings, self.api)

    def test_secret_only_in_memory_and_no_automatic_restart(self):
        robot = Robot(self.root)
        robot.configure(self.settings, "", False, self.api)
        restored = Robot(self.root)
        self.assertIsNone(restored.telegram)
        self.assertEqual(restored.settings, self.settings)
        self.assertNotIn(TOKEN, repr(self.api))
        self.assertNotIn(TOKEN.encode(), (self.root / "practica.sqlite3").read_bytes())
        for token, chat in [("", CHAT), (TOKEN, "-999"), (TOKEN, ""), ("bad/url", CHAT)]:
            with self.assertRaises(ValueError):
                Telegram(token, chat)
        self.post.assert_not_called()

    def test_network_errors_do_not_expose_token_or_repeat_photo(self):
        for error in [requests.Timeout(TOKEN), ValueError(TOKEN)]:
            self.post.reset_mock()
            self.post.side_effect = error
            with self.assertRaises(TelegramError) as caught:
                self.api.send("Prueba", PHOTO)
            self.assertNotIn(TOKEN, str(caught.exception))
            self.post.assert_called_once()

    def test_photo_rejected_falls_back_to_text(self):
        self.post.side_effect = [response(code=400), response({})]
        self.api.send("Prueba", PHOTO)
        photo, text = self.post.call_args_list
        self.assertTrue(photo.args[0].endswith("/sendPhoto"))
        self.assertEqual(photo.kwargs["json"]["photo"], PHOTO)
        self.assertFalse(photo.kwargs["allow_redirects"])
        self.assertTrue(text.args[0].endswith("/sendMessage"))
        self.assertEqual(text.kwargs["json"]["chat_id"], CHAT)

    def test_external_image_is_never_used(self):
        self.api.send("Mensaje", "https://cdn.steamstatic.com.invalid/file")
        self.assertTrue(self.post.call_args.args[0].endswith("/sendMessage"))

    def test_link_requires_exact_code_in_private_chat(self):
        self.post.return_value = response([
            update(1, "/vincular 555555", 999),
            update(2, "/vincular 123456", 999, chat={"type": "group", "id": 999}),
            update(3, "/vincular 123456"),
        ])
        self.assertEqual(detect_chat(TOKEN, "123456"), CHAT)
        with self.assertRaises(ValueError):
            detect_chat(TOKEN, "222222")

    @patch("robot.telegram.time.time", return_value=1234)
    def test_commands_require_recent_original_private_message_and_advance_offset(self, clock):
        self.channel = Channel(self.root, self.settings, self.api)
        incoming = [
            update(1, sender=444), update(2, chat={"id": 12345, "type": "group"}),
            update(3, **{"from": {"id": 99, "is_bot": False}}),
            update(4, date=1233), update(5, forward_origin={}), update(6, text="hola"),
            update(7, **{"from": {"id": 12345, "is_bot": True}}),
            {"update_id": 8, "edited_message": update(18)["message"]},
            update(9, text="/ESTADO"), update(9, text="/buscar"), update(10, text="/pausar"),
        ]
        self.post.return_value = response(incoming)
        self.assertEqual(list(self.channel.listener.poll()), ["/estado", "/pausar"])
        self.assertEqual(list(self.channel.listener.poll()), [])
        self.assertEqual(self.post.call_args.kwargs["json"]["offset"], 11)
        clock.return_value = 1400
        self.post.return_value = response([update(11)])
        self.assertEqual(list(self.channel.listener.poll()), [])

    def test_no_commands_when_disabled_and_no_idle_network(self):
        channel = Channel(self.root, self.settings, replace(self.api, commands=False))
        self.assertIsNone(channel.listener)
        channel.reply("Prueba")
        channel.run(self.fail, lambda status: channel.stopped.set())
        self.post.assert_called_once()
        self.assertTrue(self.post.call_args.args[0].endswith("/sendMessage"))

    def test_deduplication_across_restart_is_scoped_to_account_chat_and_event(self):
        report = cycle.Report(available=[GAME])
        item = next(notifications(report, self.settings))
        self.assertTrue(self.channel.deliver(item))
        again = Channel(self.root, self.settings, self.api)
        self.assertFalse(again.deliver(item))
        other = Channel(self.root, replace(self.settings, steamid=""), self.api)
        self.assertTrue(other.deliver(item))
        self.assertTrue(Channel(self.root, self.settings, replace(self.api, chat="777")).deliver(item))
        confirmed = next(notifications(cycle.Report(acquired=GAME), self.settings))
        self.assertTrue(again.deliver(confirmed))
        self.assertIn("5,99 €", self.post.call_args.kwargs["json"]["caption"])
        self.assertEqual(self.post.call_count, 4)

    def test_failed_notice_is_not_marked_and_expired_notice_is_skipped(self):
        item = next(notifications(cycle.Report(listings=[KEY]), self.settings))
        self.post.return_value = response(code=403)
        with self.assertRaises(TelegramError):
            self.channel.deliver(item)
        self.post.return_value = response({})
        self.assertTrue(self.channel.deliver(item))
        self.assertFalse(self.channel.deliver(replace(item, key="viejo", expires="2000-01-01")))
        self.assertEqual(self.post.call_count, 2)

    def test_rate_limit_keeps_notice_queued(self):
        self.post.return_value = response(code=429)
        self.channel.listener = None
        self.channel.publish(cycle.Report(available=[GAME]))
        self.channel.run(self.fail, lambda text: self.channel.stopped.set())
        self.assertEqual(self.channel.outbox.qsize(), 1)

    def test_confirmation_survives_closing_before_delivery_and_keeps_destination(self):
        api = replace(self.api, commands=False)
        robot = Robot(self.root)
        robot.configure(self.settings, "demo", True, api)
        with patch("robot.cycle.run", return_value=cycle.Report(acquired=GAME)):
            robot.search()
        resumed = Channel(self.root, self.settings, api)
        resumed.run(self.fail, lambda message: resumed.stopped.set())
        self.post.assert_called_once()
        self.assertIn("Ejemplo", self.post.call_args.kwargs["json"]["caption"])
        with cycle.database(self.root, STEAM) as store:
            self.assertEqual(store.pending_confirmations(api.destination), [])
            self.assertTrue(store.notified(api.destination, "confirmed/14"))

    def test_undelivered_confirmation_is_bound_to_account_and_destination(self):
        with cycle.database(self.root, STEAM) as store:
            store.remember_confirmation(self.api.destination, GAME)
            self.assertEqual(store.pending_confirmations(self.api.destination), [GAME])
            self.assertEqual(store.pending_confirmations("otro"), [])
        with cycle.database(self.root) as store:
            self.assertEqual(store.pending_confirmations(self.api.destination), [])

    def test_notifications_respect_filters_and_distinguish_manual_offers(self):
        invalid = replace(KEY, url="https://www.gamerpower.com.invalid/game")
        expired = replace(KEY, expires="2000-01-01")
        early = replace(DLC, category="Acceso anticipado", title="Beta", url=KEY.url+"2")
        report = cycle.Report(available=[GAME], listings=[DLC, KEY, invalid, expired, early])
        items = list(notifications(report, self.settings))
        self.assertEqual(len(items), 4)
        self.assertIn(GAME.url, items[0].text)
        self.assertTrue(all("Revisión manual" in item.text for item in items[1:]))
        self.assertEqual(len(list(notifications(report, replace(self.settings, exclude="extra")))), 3)
        mute = replace(self.settings, telegram_external=False, telegram_games=False, telegram_acquired=False)
        self.assertEqual(list(notifications(report, mute)), [])
        self.assertEqual(len(list(offers(report, mute))), 4)
        self.assertEqual(list(notifications(cycle.Report(acquired=GAME), mute)), [])

    def test_catalog_retains_cover_and_original_price(self):
        details = {
            "steam_appid": 14, "type": "game", "name": GAME.title, "header_image": PHOTO,
            "price_overview": {"initial_formatted": GAME.original_price, "final": 0},
        }
        html = '<div class="game_area_purchase_game"><h1>Ejemplo</h1>Free to keep when you get it before 30 Dec -100% 0,00 €</div>'
        meta = Mock(status_code=200)
        meta.json.return_value = {"14": {"success": True, "data": details}}
        with patch("requests.get", side_effect=[meta, Mock(status_code=200, text=html)]):
            game = Catalog(min_interval=0).inspect("14", expires="2099-12-01")
        self.assertEqual((game.image, game.original_price, game.expires), (PHOTO, "5,99 €", "2099-12-01"))

    def test_only_confirmed_acquisition_generates_cover(self):
        def simulate(root, game, account, reserve):
            if result != ClaimResult.BLOCKED:
                self.assertTrue(reserve())
            return result, "Fin"

        with (
            patch("robot.cycle.library", return_value=set()),
            patch("robot.cycle._offers", return_value=[Offer("14", "", "")]),
            patch("robot.cycle.Catalog") as catalog,
            patch("robot.browser.claim", side_effect=simulate),
        ):
            catalog.return_value.inspect.return_value = GAME
            for result in (ClaimResult.UNCERTAIN, ClaimResult.CONFIRMED, ClaimResult.BLOCKED):
                with TemporaryDirectory() as folder:
                    report = cycle.run(Path(folder), self.settings, "demo", automatic=True)
                    items = list(notifications(report, self.settings))
                    self.assertFalse(report.available)
                    if result == ClaimResult.CONFIRMED:
                        self.assertEqual([item.photo for item in items], [PHOTO])
                    else:
                        self.assertEqual(items, [])
