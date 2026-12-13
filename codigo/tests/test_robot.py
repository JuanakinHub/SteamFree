"""Reglas de decisión, persistencia y cancelación, sin conexiones externas."""

import sqlite3
import unittest
from concurrent.futures import CancelledError
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

from robot import cycle
from robot.browser import ClaimResult
from robot.catalog import Catalog, CatalogLimit, library
from robot.controller import Robot
from robot.models import Game, Settings
from robot.profile import fetch_profile
from robot.scan import ScanControl
from robot.sources import Offer, free_page, giveaways
from robot.storage import database

ACCOUNT = "10000000000000001"
CONFIG = Settings(steamid=ACCOUNT)
GAME = Game("14", "Juego de prueba", "permanent", score=81)


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.http = self.enterContext(patch("requests.get"))
        self.http.return_value.status_code = 200
        self.catalog = Catalog(min_interval=0)

    def simulate(self, data):
        self.http.return_value.json.return_value = data

    def test_only_direct_games(self):
        base = {"type": "Game", "title": "Juego (Steam) Giveaway", "description": GAME.url}
        self.simulate(
            [
                base,
                {**base, "type": "DLC"},
                {**base, "title": "Steam Key Giveaway"},
                {**base, "description": "Chance to win"},
                {**base, "end_date": "2000-02-01"},
                {**base, "instructions": GAME.url.replace("14", "12")},
            ]
        )
        entries = giveaways()
        self.assertEqual(len(entries), 5)
        self.assertEqual([x.offer for x in entries if x.offer], [Offer("14", "Juego", "")])
        self.assertCountEqual(
            [x.access for x in entries],
            ["Manual", "Clave", "Sorteo", "Varios juegos", "Comprobar en Steam"],
        )

    def test_no_promotions(self):
        self.http.return_value.status_code = 201
        self.assertEqual(giveaways(), [])

    def test_external_listings_are_never_automatic(self):
        self.simulate(
            [
                {
                    "title": "Juego (Steam) Key Giveaway",
                    "type": "Game",
                    "gamerpower_url": "https://www.gamerpower.com/juego",
                },
                {
                    "title": "DLC",
                    "type": "DLC",
                    "gamerpower_url": "https://www.gamerpower.com.invalid/game",
                },
                {"title": "Beta", "type": "Early Access"},
            ]
        )
        report = cycle.Report()
        self.assertEqual(cycle._gamerpower(report), [])
        self.assertEqual(len(report.listings), 3)
        self.assertEqual(report.listings[0].url, "https://www.gamerpower.com/juego")
        self.assertEqual(report.listings[1].url, "")

    def test_public_page_with_play_game_is_free_to_play(self):
        data = {
            "name": "Demo",
            "type": "game",
            "steam_appid": 14,
            "is_free": True,
            "genres": [{"id": "37"}],
        }
        self.simulate({"14": {"success": True, "data": data}})
        self.http.return_value.text = (
            '<div class="game_area_purchase_game"><h1>Play Demo</h1>'
            "<span>Free To Play</span><button>Play Game</button></div>"
        )
        self.assertEqual(self.catalog.inspect("14").kind, "f2p")

    def test_steam_profile(self):
        player = {
            "steamid": ACCOUNT,
            "personaname": "Demo",
            "avatarfull": "https://avatars.steamstatic.com/photo.jpg",
        }
        response = Mock(status_code=200)
        response.json.return_value = {"response": {"players": [player]}}
        avatar = MagicMock()
        avatar.__enter__.return_value = Mock(status_code=200)
        avatar.__enter__.return_value.iter_content.return_value = [b"im", b"age"]
        self.http.side_effect = [response, avatar]
        self.assertEqual(fetch_profile(ACCOUNT, "demo"), ("Demo", b"image"))
        self.assertNotIn("params", self.http.call_args.kwargs)

    def test_mismatched_profile_and_unknown_image_host(self):
        player = {
            "steamid": ACCOUNT,
            "personaname": "Demo",
            "avatarfull": "https://example.com/image.jpg",
        }
        self.simulate({"response": {"players": [player]}})
        self.assertEqual(fetch_profile(ACCOUNT, "demo"), ("Demo", b""))
        self.http.assert_called_once()
        with self.assertRaises(RuntimeError):
            fetch_profile("10000000000000002", "demo")

    def test_search_rejects_non_unique(self):
        self.simulate({"items": [{"name": "Test", "id": 12}, {"name": "TEST", "id": 13}]})
        self.assertIsNone(self.catalog.search("Test"))

    def test_response_must_match_appid(self):
        self.simulate({"14": {"success": True, "data": {"steam_appid": 15, "name": GAME.title}}})
        with self.assertRaises(RuntimeError):
            self.catalog.inspect("14")

    def test_rejects_invalid_price_or_product(self):
        for price, kind in [
            ({"final": 500}, "game"),
            ({"final": False}, "game"),
            ({"final": 0}, "dlc"),
        ]:
            data = {"name": "Demo", "type": kind, "steam_appid": 14, "price_overview": price}
            self.simulate({"14": {"success": True, "data": data}})
            self.assertFalse(Catalog().inspect("14").claimable)

    def test_next_page_ignores_links_to_other_games(self):
        html = f'<a class="search_result_row" href="{GAME.url}" data-ds-appid="14">A</a>'
        self.simulate({"total_count": 2, "results_html": html + html.replace('="14"', '="25"')})
        self.assertEqual(free_page(self.catalog, 0, 3), (["14"], 2))

    def test_steam_limit_stops_following_requests(self):
        self.http.return_value.status_code = 429
        for _ in range(2):
            with self.assertRaises(CatalogLimit):
                self.catalog.inspect("14")
        self.assertEqual(self.http.call_count, 1)

    def test_library_rejects_missing_incomplete_or_duplicate_data(self):
        for body in [
            {},
            {"game_count": 2, "games": [{"appid": 14}]},
            {"game_count": 2, "games": [{"appid": 14}] * 2},
        ]:
            self.simulate({"response": body})
            with self.assertRaises(RuntimeError):
                library("demo", ACCOUNT)
        self.simulate({"response": {"game_count": 0}})
        self.assertEqual(library("demo", ACCOUNT), set())


class CycleTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.http = self.enterContext(
            patch("requests.get", side_effect=AssertionError("Red inesperada"))
        )
        self.library = self.enterContext(patch("robot.cycle.library", return_value=set()))
        self.offers = self.enterContext(
            patch("robot.cycle._gamerpower", return_value=[Offer("14", GAME.title, "")])
        )
        self.pages = self.enterContext(patch("robot.cycle.free_page", return_value=([], 0)))
        self.catalog = self.enterContext(patch("robot.cycle.Catalog")).return_value
        self.catalog.max_calls = 20
        self.catalog.calls = 0
        self.catalog.inspect.return_value = GAME
        self.claim = self.enterContext(patch("robot.browser.claim"))
        self.store = self.enterContext(database(self.root, ACCOUNT))

    def automatic(self, settings=CONFIG):
        return cycle.run(self.root, settings, "demo", automatic=True)

    def test_preview_by_default(self):
        report = cycle.run(self.root, CONFIG, "demo")
        self.assertEqual(report.eligible, 1)
        self.claim.assert_not_called()

    def test_configuration_after_restart(self):
        robot = Robot(self.root)
        robot.configure(CONFIG, "demo", True)
        reopened = Robot(self.root)
        self.assertEqual(reopened.settings, CONFIG)
        self.assertFalse(reopened.automatic)
        self.assertEqual(reopened.key, "")
        with self.assertRaises(ValueError):
            cycle.run(self.root, CONFIG, automatic=True)

    def test_failed_save_does_not_change_runtime_preferences(self):
        robot = Robot(self.root)
        with (
            patch("robot.storage.Store.save", side_effect=sqlite3.OperationalError),
            self.assertRaises(sqlite3.OperationalError),
        ):
            robot.configure(CONFIG, "demo", True)
        self.assertFalse(robot.automatic)
        self.assertEqual(robot.key, "")
        self.assertEqual(robot.settings, Settings())

    def test_failed_library_blocks_claim(self):
        self.library.side_effect = RuntimeError("Sin biblioteca")
        self.assertTrue(self.automatic().warnings)
        self.claim.assert_not_called()

    def test_already_in_library(self):
        self.library.return_value = {"14"}
        self.assertEqual(self.automatic().eligible, 0)
        self.claim.assert_not_called()
        self.assertEqual(self.store.history()[0]["status"], "owned")

    def test_watch_without_providers(self):
        self.offers.return_value = []
        self.pages.side_effect = RuntimeError("Sin respuesta")
        result = cycle.run(self.root, Settings(watch="14"))
        self.assertEqual((result.eligible, len(result.warnings)), (1, 1))
        self.claim.assert_not_called()

    def test_discount_search_fills_empty_gamerpower_batch(self):
        self.offers.return_value = []
        self.pages.return_value = (["14"], 1)
        report = cycle.run(self.root, CONFIG)
        self.assertEqual(report.eligible, 1)
        self.pages.assert_called_once_with(self.catalog, 0, 3, specials=True)
        self.claim.assert_not_called()

    def test_selects_first_expiry_only(self):
        self.offers.return_value = [Offer("14", "Juego", ""), Offer("15", "Nuevo", "2099-12-01")]
        self.catalog.inspect.side_effect = [
            GAME,
            Game("15", "Nuevo", "permanent", expires="2099-12-01"),
        ]
        self.claim.return_value = ClaimResult.BLOCKED, "Revisa la sesión"
        self.assertEqual(self.automatic().eligible, 2)
        self.claim.assert_called_once()
        self.assertEqual(self.claim.call_args.args[1].appid, "15")

    def test_rotation_and_duplicates(self):
        self.offers.return_value = [Offer(str(i), "", "") for i in [14, 14, 15, 16]]
        self.catalog.inspect.side_effect = lambda aid, *_: Game(aid, "Prueba", "permanent")
        self.assertEqual(cycle.run(self.root, CONFIG).checked, 2)
        self.assertEqual(cycle.run(self.root, CONFIG).checked, 1)
        self.assertEqual(self.store.offset("offers"), 0)

    def test_blocked_game_leaves_room_for_next_offer(self):
        self.offers.return_value = [Offer("14", "", ""), Offer("15", "", "")]
        self.catalog.inspect.side_effect = lambda aid, *_: Game(aid, "Prueba", "permanent")
        self.claim.return_value = ClaimResult.BLOCKED, "Comprueba la cuenta"
        self.automatic()
        self.automatic()
        self.assertEqual([x.args[1].appid for x in self.claim.call_args_list], ["14", "15"])

    def test_uncertain_click_remains_pending(self):
        def attempt(root, game, steamid, reserve):
            self.assertTrue(reserve())
            return ClaimResult.UNCERTAIN, "Revisa las licencias"

        self.claim.side_effect = attempt
        self.automatic()
        self.automatic()
        self.claim.assert_called_once()
        self.assertEqual(self.store.history()[0]["status"], "uncertain")

    def test_f2p_rechecks_first_pending_game(self):
        self.offers.return_value = []
        self.catalog.inspect.side_effect = lambda aid, *_: Game(aid, "Prueba", "f2p", 95)
        self.claim.return_value = ClaimResult.OWNED, "Ya lo tienes"
        config = Settings(steamid=ACCOUNT, f2p=True)
        with patch(
            "robot.cycle.free_page", side_effect=[([], 0), (["14", "15"], 8), ([], 0), (["16"], 8)]
        ):
            self.automatic(config)
            self.automatic(config)
        self.assertEqual([x.args[1].appid for x in self.claim.call_args_list], ["14", "15"])
        self.assertEqual(
            [x.args[0] for x in self.catalog.inspect.call_args_list], ["14", "15", "15", "16"]
        )

    def test_filters(self):
        self.assertTrue(GAME.exclusion(Settings(exclude="irrelevante\nPRUEBA")))
        self.assertTrue(GAME.exclusion(Settings(minimum=82)))
        self.assertFalse(GAME.exclusion(Settings(minimum=81)))
        free = Game("42", "Juego", "f2p", 90)
        self.assertTrue(free.exclusion(Settings()))
        self.assertFalse(free.exclusion(Settings(f2p=True)))
        self.assertTrue(Game("42", "Juego", "f2p").exclusion(Settings(f2p=True, minimum_f2p=0)))
        self.assertFalse(Game("14", "Juego", "permanent", expires="2000-02-01").claimable)

    def test_cancellation_prevents_reservation(self):
        control = ScanControl(Mock())

        def cancel_before_click(root, game, steamid, reserve):
            control.cancel()
            reserve()
            self.fail("Se esperaba cancelación")

        self.claim.side_effect = cancel_before_click
        with control.active(), self.assertRaises(CancelledError):
            self.automatic()
        self.assertEqual(self.store.history()[0]["attempted"], 0)

    def test_interruption_after_reserving_persists_and_is_account_specific(self):
        def crash(root, game, steamid, reserve):
            self.assertTrue(reserve())
            raise RuntimeError("Cierre del proceso")

        self.claim.side_effect = crash
        with self.assertRaises(RuntimeError):
            self.automatic()
        self.assertEqual(self.automatic().eligible, 0)
        self.claim.assert_called_once()
        self.assertEqual(self.store.history()[0]["status"], "uncertain")
        with database(self.root, "10000000000000002") as other:
            self.assertEqual(other.history(), [])
        self.library.return_value = {"14"}
        self.automatic()
        self.assertEqual(self.store.history()[0]["status"], "owned")
        self.claim.assert_called_once()

    def test_atomic_reservation(self):
        self.store.observe(GAME, "ready", "Apto")
        with database(self.root, ACCOUNT) as second:
            self.assertTrue(self.store.reserve(GAME))
            self.assertFalse(second.reserve(GAME))
            self.assertEqual(second.observe(GAME, "ready", "Apto"), "uncertain")


class SizeTest(unittest.TestCase):
    def test_bot_is_within_budget(self):
        root = Path(__file__).resolve().parents[1]
        paths = [*root.glob("*.py"), *(root / "robot").rglob("*.py")]
        self.assertLessEqual(
            sum(len(p.read_text(encoding="utf-8").splitlines()) for p in paths), 2000
        )
