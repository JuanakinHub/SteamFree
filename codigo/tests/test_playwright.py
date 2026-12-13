"""Prueba de integración en Chromium sin red, sin credenciales y con una tienda simulada."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright
from robot import browser, cycle
from robot.catalog import Catalog
from robot.models import Game, Settings
from robot.storage import database

ACCOUNT = "10000000000000001"
GAME = Game("123", "Juego de prueba", "permanent")
PURCHASE = """
    <div class="game_area_purchase_game">
      <h1>Get Juego de prueba</h1>
      Free to keep when you get it before 30 Dec
      <span>-100%</span>
      <span class="discount_final_price">0,00 €</span>
      <button onclick="addGame()">Add to Account</button>
    </div>
"""
FREE = """
    <div class="game_area_purchase_game">
      <h1>Play Juego de prueba</h1>
      <span class="game_purchase_price">Free To Play</span>
      <button onclick="addGame()">Add to Library</button>
    </div>
"""


def page_html(purchase, account=ACCOUNT):
    return f"""
    <html><body>
    <script>
    window.g_steamID = "{account}"
    window.clicks = 0
    function addGame() {{
        window.clicks += 1
        document.querySelector(".game_area_already_owned").textContent =
            "Juego de prueba is already in your Steam library"
    }}
    </script>
    <div class="game_area_already_owned"></div>
    {purchase}
    </body></html>"""


class PlaywrightTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.chromium = engine.chromium.launch(headless=True)
        cls.addClassCleanup(cls.chromium.close)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.html = page_html(PURCHASE)
        context = self.chromium.new_context(offline=True, service_workers="block")
        self.addCleanup(context.close)
        context.route(
            "**/*",
            lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=self.html),
        )
        self.page = context.new_page()
        profile = self.enterContext(patch("robot.browser.browser"))
        profile.return_value.__enter__.return_value = (context, self.page)
        self.http = self.enterContext(patch("requests.get"))
        self.enterContext(patch("robot.cycle.Catalog", side_effect=lambda: Catalog(min_interval=0)))

    def test_from_discovery_to_confirmation_and_second_cycle(self):
        data = {
            "type": "game",
            "name": GAME.title,
            "steam_appid": 123,
            "price_overview": {"initial": 599, "final": 0, "discount_percent": 100},
        }

        def response(body):
            result = Mock(status_code=200)
            result.json.return_value = body
            return result

        owned = response({"response": {"game_count": 0}})
        offers = response(
            [{"title": GAME.title + " (Steam) Giveaway", "type": "Game", "description": GAME.url}]
        )
        details = response({"123": {"success": True, "data": data}})
        specials = response({"total_count": 0, "results_html": ""})
        self.http.side_effect = [
            owned,
            offers,
            details,
            Mock(status_code=200, text=PURCHASE),
            specials,
        ] * 2
        settings = Settings(steamid=ACCOUNT)
        result = cycle.run(self.root, settings, "demo", automatic=True)
        self.assertEqual((result.checked, result.eligible, result.warnings), (1, 1, []))
        self.assertEqual(self.page.evaluate("window.clicks"), 1)
        with database(self.root, ACCOUNT) as store:
            row = store.history()[0]
            self.assertEqual((row["status"], row["attempted"]), ("confirmed", 1))
        second = cycle.run(self.root, settings, "demo", automatic=True)
        self.assertEqual(second.action, "")
        self.assertEqual(second.eligible, 0)
        self.assertEqual(self.page.evaluate("window.clicks"), 1)

    def test_rejects_mismatches_before_reserving(self):
        for html in [
            page_html(PURCHASE, "10000000000000002"),
            page_html(PURCHASE.replace("0,00 €", "9,99 €")),
            page_html(PURCHASE.replace("Juego de prueba", "Otro título")),
            page_html(PURCHASE.replace("Free to keep", "Free weekend")),
            page_html(PURCHASE.replace("<button ", "<button disabled ")),
            page_html(PURCHASE + PURCHASE),
        ]:
            with self.subTest(html=html):
                self.html = html
                reserve = Mock(return_value=True)
                result, _ = browser.claim(self.root, GAME, ACCOUNT, reserve)
                self.assertEqual(result, "blocked")
                reserve.assert_not_called()
                self.assertEqual(self.page.evaluate("window.clicks"), 0)

    def test_reservation_must_succeed_before_click(self):
        reserve = Mock(return_value=False)
        result, _ = browser.claim(self.root, GAME, ACCOUNT, reserve)
        self.assertEqual(result, "blocked")
        reserve.assert_called_once()
        self.assertEqual(self.page.evaluate("window.clicks"), 0)

    def test_play_game_never_acts_as_add_to_library(self):
        self.html = page_html(FREE.replace("Add to Library", "Play Game"))
        reserve = Mock()
        result, _ = browser.claim(self.root, Game("123", GAME.title, "f2p", 99), ACCOUNT, reserve)
        self.assertEqual(result, "blocked")
        reserve.assert_not_called()
        self.assertEqual(self.page.evaluate("window.clicks"), 0)

    def test_price_changes_after_button_selection(self):
        select = browser._purchase_buttons

        def change_price(page, game, free_play):
            selection = select(page, game, free_play)
            self.assertEqual(len(selection), 1)
            page.locator(".discount_final_price").evaluate("el => el.innerText = '12,00 €'")
            return selection

        reserve = Mock()
        with patch("robot.browser._purchase_buttons", side_effect=change_price):
            result, _ = browser.claim(self.root, GAME, ACCOUNT, reserve)
        self.assertEqual(result, "blocked")
        reserve.assert_not_called()
        self.assertEqual(self.page.evaluate("window.clicks"), 0)

    def test_session_preparation_checks_active_account(self):
        self.assertIn("Sesión confirmada", browser.session(self.root, ACCOUNT, prepare=True))
        self.html = page_html(PURCHASE, "10000000000000002")
        self.assertIn("diferente", browser.session(self.root, ACCOUNT))

    def test_free_to_play_add_to_library(self):
        self.html = page_html(FREE)
        game = Game("123", GAME.title, "f2p", 95)
        result, _ = browser.claim(self.root, game, ACCOUNT, lambda: True)
        self.assertEqual(result, "confirmed")
        self.assertEqual(self.page.evaluate("window.clicks"), 1)

    def test_owned_game_is_never_clicked(self):
        self.html = page_html(PURCHASE + "<script>addGame(); window.clicks = 0</script>")
        reserve = Mock()
        result, _ = browser.claim(self.root, GAME, ACCOUNT, reserve)
        self.assertEqual(result, "owned")
        reserve.assert_not_called()
        self.assertEqual(self.page.evaluate("window.clicks"), 0)
