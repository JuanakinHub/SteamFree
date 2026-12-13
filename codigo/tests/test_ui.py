"""Pruebas del escritorio con el servidor gráfico virtual de Qt."""

import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QBuffer, QEventLoop, QIODevice, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication
from robot.cycle import Report
from robot.models import Game, Settings
from robot.sources import Listing
from robot.storage import database
from robot.telegram import Telegram
from ui.preferences import Preferences
from ui.window import Window


class DesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.window = Window(self.root)
        self.addCleanup(self.window.close)
        self.window.show()
        self.app.processEvents()

    def test_enable_and_disable_automatic_mode(self):
        self.assertFalse(self.window.login.isEnabled())
        dialog = Preferences(self.window.robot, self.window)
        dialog.steamid.setText("10000000000000001")
        dialog.key.setText("demo")
        dialog.automatic.setChecked(True)
        dialog.save()
        self.window._refresh()
        self.assertTrue(self.window.login.isEnabled())
        self.assertTrue(self.window.robot.automatic)
        dialog = Preferences(self.window.robot, self.window)
        dialog.automatic.setChecked(False)
        dialog.save()
        self.assertFalse(self.window.robot.automatic)

    def test_history_filter(self):
        with database(self.root) as store:
            store.observe(Game("200", "Ejemplo", "permanent"), "ready", "Apto")
        self.window._refresh()
        history = self.window.history
        self.assertTrue(history.open.isEnabled())
        history.filter.setText("Otro juego")
        self.assertFalse(history.open.isEnabled())
        history.filter.setText("200")
        self.assertEqual(history.detail.text(), "Apto")
        history.status.setCurrentIndex(history.status.findData("owned"))
        self.assertEqual(history.table.rowCount(), 0)

    def test_theme_persists_on_restart(self):
        self.assertEqual(self.window.theme.count(), 6)
        for index in range(self.window.theme.count()):
            self.window.theme.setCurrentIndex(index)
        self.window.theme.setCurrentText("Claro")
        other = Window(self.root)
        self.addCleanup(other.close)
        self.assertEqual(other.theme.currentText(), "Claro")

    def test_steam_shortcuts_and_watch_url(self):
        dialog = Preferences(self.window.robot, self.window)
        with patch("ui.preferences.QDesktopServices.openUrl", return_value=True) as open_url:
            dialog.id_link.click()
            dialog.key_link.click()
        self.assertEqual(
            [x.args[0].toString() for x in open_url.call_args_list],
            ["https://store.steampowered.com/account/", "https://steamcommunity.com/dev/apikey"],
        )
        dialog.watch.setText("https://store.steampowered.com/app/570/Dota_2/")
        dialog.save()
        self.assertEqual(self.window.robot.settings.watch, "570")

    def test_profile_photo_and_name_are_specific_to_account(self):
        robot = self.window.robot
        image = QPixmap(32, 32)
        image.fill()
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        self.assertTrue(image.save(buffer, "PNG"))
        robot.configure(Settings(steamid="10000000000000001"), "demo", False)
        with patch(
            "robot.controller.fetch_profile", return_value=("Jugador", bytes(buffer.data()))
        ):
            robot.refresh_profile()
        self.window._refresh()
        self.assertEqual(self.window.display_name.text(), "Jugador")
        self.assertFalse(self.window.avatar.pixmap().isNull())
        robot.configure(Settings(steamid="10000000000000002"), "", False)
        self.window._refresh()
        self.assertEqual(self.window.avatar.text(), "SF")
        self.assertNotEqual(self.window.display_name.text(), "Jugador")
        robot.configure(Settings(steamid="10000000000000001"), "", False)
        self.window._refresh()
        self.assertEqual(self.window.display_name.text(), "Jugador")

    def test_manual_offers_are_displayed_and_filtered(self):
        entries = [
            Listing("A", "DLC", "Manual", "", "https://www.gamerpower.com/prueba"),
            Listing("B", "Juego", "Clave", "", ""),
        ]
        self.window.listings.set_report(Report(listings=entries))
        self.assertTrue(self.window.listings.open.isEnabled())
        self.window.listings.filter.setText("Clave")
        self.assertEqual(self.window.listings.table.rowCount(), 1)
        self.assertFalse(self.window.listings.open.isEnabled())

    def test_scheduling_runs_once_and_can_pause(self):
        with patch.object(self.window.robot, "search", return_value=Report(2, 1)) as search:
            self.window.schedule.click()
            self.window.search()
            loop = QEventLoop()
            self.window.worker.finished.connect(loop.quit)
            QTimer.singleShot(400, loop.quit)
            loop.exec()
            self.app.processEvents()
            self.assertIsNone(self.window.worker)
            search.assert_called_once()
            self.assertTrue(self.window.alarm.isActive())
            self.window.schedule.click()
            self.assertFalse(self.window.alarm.isActive())
            self.assertTrue(self.window.settings.isEnabled())

    def wait_for(self, condition, seconds=4):
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def test_telegram_link_test_and_save(self):
        w = self.window
        dialog = Preferences(w.robot, w)
        tab = dialog.telegram
        tab.enabled.setChecked(True)
        tab.commands.setChecked(True)
        tab.token.setText("12345:solo_pruebas")
        with patch("ui.telegram.detect_chat", return_value="444") as detect:
            tab.detect.click()
            self.wait_for(lambda: tab.job is None)
            detect.assert_called_once_with(tab.token.text(), tab.code)
        self.assertEqual(tab.chat.text(), "444")
        with patch("robot.telegram.Telegram.send") as send:
            tab.test.click()
            self.wait_for(lambda: tab.job is None)
            send.assert_called_once()
        tab.external.setChecked(False)
        dialog.save()
        self.assertTrue(w.robot.telegram.commands)
        self.assertFalse(w.robot.settings.telegram_external)
        reopened = Preferences(w.robot, w)
        reopened.telegram.enabled.setChecked(False)
        reopened.save()
        self.assertIsNone(w.robot.telegram)

    def test_remote_search_is_read_only_even_when_automatic(self):
        w = self.window
        w.robot.configure(Settings(steamid="10000000000000001"), "prueba", True)
        report = Report(1, 1, available=[Game("14", "Oferta", "permanent")])
        with patch("robot.cycle.run", return_value=report) as run:
            self.assertIn("iniciada", w._command("/buscar"))
            self.assertIn("ocupada", w._command("/buscar"))
            self.wait_for(lambda: w.worker is None)
            run.assert_called_once_with(self.root, w.robot.settings, "prueba", automatic=False)
        self.assertTrue(w.robot.automatic)
        self.assertIn("Oferta", w._command("/ofertas"))
        self.assertIn("14/", w._command("/ofertas"))

    def test_remote_history_status_help_and_pause(self):
        w = self.window
        with database(self.root) as store:
            store.observe(Game("20", "Mi juego", "permanent"), "confirmed", "Prueba")
        w._refresh()
        self.assertIn("Mi juego · Añadido", w._command("/historial"))
        self.assertIn("Solo consulta", w._command("/estado"))
        self.assertIn("/buscar", w._command("/start"))
        w.scheduled = True
        w.alarm.start(300000)
        self.assertIn("pausada", w._command("/pausar"))
        self.assertFalse(w.scheduled)
        self.assertFalse(w.alarm.isActive())

    def test_telegram_worker_end_to_end_and_shutdown(self):
        w = self.window
        config = Settings(telegram_chat="444")
        w.robot.configure(config, "", False, Telegram("12345:solo_pruebas", "444", True))
        update = {
            "update_id": 88,
            "message": {
                "text": "/buscar", "date": int(time.time()) + 1,
                "chat": {"type": "private", "id": 444}, "from": {"is_bot": False, "id": 444},
            },
        }
        replies = []

        def fake_api(url, json, **kwargs):
            res = Mock(status_code=200)
            if url.endswith("/getUpdates"):
                result = [update] if json["offset"] == 0 else []
            else:
                replies.append(json["text"])
                result = {}
            res.json.return_value = {"ok": True, "result": result}
            return res

        with (
            patch("requests.post", side_effect=fake_api),
            patch("robot.cycle.run", return_value=Report(2, 1)) as run,
        ):
            w._sync_telegram()
            try:
                self.wait_for(lambda: len(replies) == 2)
                self.assertIn("modo de consulta", replies[0])
                self.assertIn("2 revisados", replies[1])
                run.assert_called_once()
            finally:
                w.close()
                self.wait_for(lambda: w.telegram is None and not w.isVisible())

    def test_changes_stop_the_previous_channel(self):
        w = self.window
        with patch("requests.post", side_effect=AssertionError("Red inesperada")):
            try:
                w.robot.configure(Settings(telegram_chat="111"), "", False, Telegram("11:solo_pruebas", "111"))
                w._sync_telegram()
                old = w.telegram
                w._sync_telegram()
                self.assertIs(old, w.telegram)
                w.robot.configure(Settings(telegram_chat="222"), "", False, Telegram("22:solo_pruebas", "222"))
                w._sync_telegram()
                self.assertTrue(old.channel.stopped.is_set())
                self.wait_for(lambda: w.telegram is not old)
                self.assertEqual(w.telegram.channel.api.chat, "222")
                w.robot.configure(Settings(), "", False)
                w._sync_telegram()
                self.wait_for(lambda: w.telegram is None)
                self.assertFalse(w.tg_status.isVisible())
            finally:
                w.close()
                self.wait_for(lambda: w.telegram is None)
