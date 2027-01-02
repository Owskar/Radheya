"""The desktop window, driven without a screen (Qt's "offscreen" platform)."""

import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (must come first)
from helpers import Recorder, call, make_assistant, says

try:
    from PySide6.QtCore import Qt, QUrl
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError:
    raise unittest.SkipTest("PySide6 is not installed")

from config.settings import SCREENSHOT_DIR
from ui.main_window import MainWindow
from ui.theme import PALETTES
from ui.widgets import SingleInstance

app = QApplication.instance() or QApplication([])


class WindowCase(unittest.TestCase):
    def open(self, *answers, **kw):
        a, script, events = make_assistant(*answers, **kw)
        with mock.patch("services.speech_output.list_system_voices", lambda: ["Microsoft Zira Desktop"]):
            w = MainWindow(a)
        w.show()
        self.addCleanup(w.close)
        self.wait(lambda: w.provider_box.count() > 1)
        return a, w, script

    def wait(self, condition, seconds=8):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return
            time.sleep(0.01)
        self.fail("timed out")

    def ask(self, w, text):
        before = len(w._shown)
        w.prompt.setText(text)
        QTest.keyClick(w.prompt, Qt.Key_Return)
        self.wait(lambda: len(w._shown) >= before + 2 and not w._thinking)


class ChatTests(WindowCase):
    def test_question_and_answer(self):
        a, w, _ = self.open(says("**Hello** `code` <img src=x>"))
        self.ask(w, "hi <b>there</b>")
        text = w.chat.toPlainText()
        self.assertIn("hi <b>there</b>", text)              # shown as typed, not as HTML
        self.assertIn("Hello code <img src=x>", text)
        self.assertEqual(w.conv_title.text(), "hi <b>there</b>")

    def test_confirm_buttons(self):
        a, w, _ = self.open(call("power", action="shutdown"), says("Shutting down."))
        with Recorder("power") as r:
            self.ask(w, "shut down")
            self.assertTrue(w.confirm_bar.isVisible())
            self.assertIn("Should I shut down the computer", w.confirm_label.text())
            yes = [b for b in w.confirm_bar.children() if getattr(b, "text", lambda: "")() == "Yes"][0]
            QTest.mouseClick(yes, Qt.LeftButton)
            self.wait(lambda: r.calls and not w._thinking and not w.confirm_bar.isVisible())
        self.assertEqual(len(r.calls), 1)

    def test_links_never_replace_the_chat(self):
        _, w, _ = self.open(says("See https://example.com"))
        self.ask(w, "link please")
        before = w.chat.toPlainText()
        shot = SCREENSHOT_DIR / "s.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        shot.write_bytes(b"x")
        with mock.patch("ui.main_window.QDesktopServices.openUrl") as opened:
            for url in (QUrl("https://example.com"), QUrl.fromLocalFile(str(shot))):
                w.chat.anchorClicked.emit(url)
            self.assertEqual(opened.call_count, 2)
            for url in (QUrl.fromLocalFile("C:/Windows/System32/calc.exe"), QUrl("ms-settings:"), QUrl("javascript:alert(1)")):
                w.chat.anchorClicked.emit(url)
            self.assertEqual(opened.call_count, 2)          # nothing else may be started from a chat message
        self.assertEqual(w.chat.toPlainText(), before)

    def test_new_and_old_conversation(self):
        a, w, _ = self.open(says("One"), says("Two"))
        self.ask(w, "first chat")
        w.new_chat()
        self.wait(lambda: w.conv_title.text() == "New conversation")
        self.assertNotIn("One", w.chat.toPlainText())
        self.ask(w, "second chat")
        w.tabs.setCurrentIndex(4)
        self.assertEqual(w.conv_list.count(), 2)
        w.conv_list.setCurrentRow(1)
        self.assertIn("first chat", w.hist_view.toPlainText())
        w.continue_conversation()
        self.wait(lambda: w.conv_title.text() == "first chat")
        self.assertIn("One", w.chat.toPlainText())

    def test_deleting_the_open_conversation(self):
        _, w, _ = self.open(says("One"))
        self.ask(w, "first chat")
        w.tabs.setCurrentIndex(4)
        w.conv_list.setCurrentRow(0)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            w.delete_conversation()
        self.wait(lambda: w.conv_title.text() == "New conversation")
        self.assertNotIn("One", w.chat.toPlainText())


    def test_answer_of_a_request_that_starts_a_new_chat_is_shown(self):
        a, w, _ = self.open(call("new_conversation"), says("Paris."))
        w.prompt.setText("start over and tell me the capital of France")
        QTest.keyClick(w.prompt, Qt.Key_Return)
        self.wait(lambda: not a.is_busy and not w._thinking and "Paris." in w.chat.toPlainText())
        self.assertIn("Paris.", w.chat.toPlainText())

    def test_late_answer_is_not_shown_in_another_chat(self):
        a, w, _ = self.open()
        started, release = threading.Event(), threading.Event()

        def slow(messages, tools=None, cancel=None, **_):
            started.set()
            release.wait(5)
            return says("Late answer")

        a.llm.chat = slow
        first = a.memory.conversation_id
        w.prompt.setText("slow question")
        QTest.keyClick(w.prompt, Qt.Key_Return)
        self.wait(started.is_set)
        w.new_chat()
        self.wait(lambda: w.conv_title.text() == "New conversation")
        release.set()
        self.wait(lambda: not a.is_busy and not w._thinking)
        self.assertNotIn("Late answer", w.chat.toPlainText())
        self.assertEqual([m["content"] for m in a.memory.recent_messages(10, first)], ["slow question", "Late answer"])


class VoiceControlsTests(WindowCase):
    def test_handsfree_goes_off_without_a_microphone(self):
        a, w, _ = self.open()
        with mock.patch.object(type(a.listener), "available", staticmethod(lambda: (False, "No microphone found"))):
            w.handsfree.setChecked(True)
            self.wait(lambda: not w.handsfree.isChecked())
        self.wait(lambda: "No microphone found" in w.chat.toPlainText())

    def test_handsfree_on_and_off(self):
        a, w, _ = self.open()

        def capture(stop, phrases):
            a.listener.on_state("listening")
            stop.wait(10)
            phrases.put(None)

        with mock.patch.object(type(a.listener), "available", staticmethod(lambda: (True, "mic"))), \
                mock.patch.object(a.listener, "_capture_loop", capture):
            w.handsfree.setChecked(True)
            self.wait(lambda: "Listening" in w.status_pill.text())
            self.assertTrue(w.handsfree.isChecked())
            self.assertTrue(w.mic_btn.property("active"))
            w.handsfree.setChecked(False)
            self.wait(lambda: "Idle" in w.status_pill.text())
            self.assertFalse(a.listener.continuous)


class LocalVocabularyUITests(WindowCase):
    def setUp(self):
        import tempfile
        self.local = tempfile.TemporaryDirectory()
        self.addCleanup(self.local.cleanup)

    def open_local(self, *answers):
        a, w, script = self.open(*answers)
        a.vocabulary_path = Path(self.local.name) / "words.json"
        return a, w, script

    def save_words(self, w, text, accepted=True):
        with mock.patch("ui.settings_tab.QInputDialog.getMultiLineText", return_value=(text, accepted)):
            w.settings_tab.edit_vocabulary()

    def test_explicit_save_then_review_without_dispatch(self):
        a, w, script = self.open_local()
        self.save_words(w, '{"Blue Moon":["Blue Mohn"]}')
        self.assertIn("saved", w.settings_tab.message.text())
        a._on_voice_text("Open Blue Mohn.", False)
        self.wait(lambda: "Blue Mohn → Blue Moon" in w.chat.toPlainText())
        self.assertIn("Open Blue Mohn.", w.chat.toPlainText())
        self.assertIn("not sent", w.chat.toPlainText())
        self.assertFalse(script.requests)
        self.assertFalse(a.memory.recent_messages(10))
        self.assertEqual(w.prompt.text(), "")

    def test_saved_yes_alias_cannot_confirm_pending(self):
        a, w, script = self.open_local(call("power", action="shutdown"), says("Not used"))
        self.save_words(w, '{"yes":["yess"]}')
        with Recorder("power") as r:
            self.ask(w, "shut down")
            self.assertTrue(a.pending)
            a._on_voice_text("yess", False)
            self.wait(lambda: "yess → yes" in w.chat.toPlainText())
            self.assertTrue(a.pending)
            self.assertEqual(r.calls, [])

    def test_confirmed_name_and_typed_input_unchanged(self):
        a, w, script = self.open_local(says("OK"), says("OK"))
        self.save_words(w, '{"Blue Moon":["Blue Mohn"]}')
        a._on_voice_text("Blue Moon question", False)
        self.wait(lambda: len(script.requests) == 1 and not a.is_busy and "Blue Moon question" in w.chat.toPlainText() and "OK" in w.chat.toPlainText())
        self.assertIn("Blue Moon question", w.chat.toPlainText())
        self.ask(w, "Blue Mohn typed")
        self.assertEqual(len(script.requests), 2)
        self.assertNotIn("Blue Mohn → Blue Moon", w.chat.toPlainText())

    def test_invalid_or_cancelled_edit_never_replaces_file(self):
        a, w, _ = self.open_local()
        self.save_words(w, '{"Blue Moon":["Blue Mohn"]}')
        saved = a.vocabulary_path.read_bytes()
        self.save_words(w, '{"x": 1}')
        self.assertEqual(a.vocabulary_path.read_bytes(), saved)
        self.assertIn("Invalid", w.settings_tab.message.text())
        self.save_words(w, '{}', accepted=False)
        self.assertEqual(a.vocabulary_path.read_bytes(), saved)

    def test_invalid_file_shows_original_without_dispatch(self):
        a, w, script = self.open_local()
        a.vocabulary_path.write_text("invalid", encoding="utf-8")
        a._on_voice_text("Blue Mohn", False)
        self.wait(lambda: "Blue Mohn" in w.chat.toPlainText())
        self.assertFalse(script.requests)
        self.assertEqual(a.vocabulary_path.read_text(), "invalid")

    def test_literal_stop_still_works_with_invalid_file(self):
        a, w, script = self.open_local()
        a.vocabulary_path.write_text("invalid", encoding="utf-8")
        with mock.patch.object(a.speaker, "stop", return_value=True) as stopped:
            a._on_voice_text("stop", False)
            self.wait(lambda: "Nothing to stop" in w.statusBar().currentMessage())
        self.assertFalse(script.requests)

    def test_suggestion_text_is_not_rendered_as_link(self):
        a, w, script = self.open_local()
        self.save_words(w, '{"https://example.test":["wrong name"]}')
        a._on_voice_text("wrong name", False)
        self.wait(lambda: "wrong name → https://example.test" in w.chat.toPlainText())
        self.assertNotIn('href="https://example.test"', w.chat.toHtml())
        self.assertFalse(script.requests)


class SettingsTests(WindowCase):
    def test_every_setting_has_a_control_that_shows_its_value(self):
        a, w, _ = self.open()
        from config.settings import USER_EDITABLE_SETTINGS
        self.assertEqual(set(w.settings_tab.edits), set(USER_EDITABLE_SETTINGS) - {"provider"})
        for key in w.settings_tab.edits:
            self.assertEqual(w.settings_tab._value(key), a.setting(key), key)

    def test_edits_survive_a_refresh_and_are_checked(self):
        a, w, _ = self.open()
        tab = w.settings_tab
        w.tabs.setCurrentIndex(5)
        QTest.keyClicks(tab.edits["default_city"], "Pune")
        w.bridge.event.emit("data_changed", {})             # e.g. a reminder fired: this used to wipe the edit
        app.processEvents()
        self.assertEqual(tab.edits["default_city"].text(), "Pune")
        tab.edits["tts_volume"].setValue(40)
        tab.edits["music_dir"].setText("Z:/does/not/exist")
        tab._edited("music_dir")
        self.assertFalse(tab.save())
        self.assertIn("Music folder", tab.message.text())
        self.assertEqual((a.setting("default_city"), a.setting("tts_volume")), ("Pune", 0.4))       # the good ones are saved
        self.assertEqual(tab.dirty, {"music_dir"})
        tab.undo()
        self.assertEqual(tab.edits["music_dir"].text(), str(a.setting("music_dir")))

    def test_theme_changes_the_messages_too(self):
        a, w, _ = self.open(says("Hello"))
        self.ask(w, "hi")
        a.memory.set_setting("theme", "light")
        w.bridge.event.emit("settings_changed", {})
        app.processEvents()
        self.assertIn(PALETTES["light"]["user"], w.chat.toHtml())
        self.assertNotIn(PALETTES["dark"]["user"], w.chat.toHtml())

    def test_wheel_does_not_change_values(self):
        _, w, _ = self.open()
        w.tabs.setCurrentIndex(5)
        box = w.settings_tab.edits["tts_rate"]
        before = box.value()
        QTest.mouseMove(box)
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        app.sendEvent(box, QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120), Qt.NoButton,
                                       Qt.NoModifier, Qt.NoScrollPhase, False))
        self.assertEqual(box.value(), before)

    def test_model_check_does_not_block_the_window(self):
        a, w, _ = self.open()
        gui = threading.get_ident()
        used = []
        real = a.llm.status
        a.llm.status = lambda: used.append(threading.get_ident()) or real()
        w.refresh_models()
        self.wait(lambda: used)
        self.assertNotIn(gui, used)


class DataTests(WindowCase):
    def test_failed_reminder_is_visible_and_can_be_dismissed(self):
        a, w, _ = self.open()
        rid = a.memory.add_reminder("test", datetime.now() + timedelta(hours=2))
        a.memory.update_reminder(rid, status="failed")
        w.tabs.setCurrentIndex(1)
        self.assertEqual(w.rem_table.rowCount(), 1)
        self.assertEqual(w.rem_table.item(0, 4).text(), "failed")
        w.rem_table.selectRow(0)
        w.cancel_selected_reminder()
        self.assertEqual(w.rem_table.rowCount(), 0)

    def test_lists(self):
        a, w, _ = self.open()
        a.memory.add_reminder("Call mom", datetime.now() + timedelta(hours=2), "daily")
        w.tabs.setCurrentIndex(1)
        self.assertEqual([w.rem_table.item(0, c).text() for c in (1, 3, 4)], ["Call mom", "every day", "pending"])
        w.rem_table.selectRow(0)
        w.cancel_selected_reminder()
        self.assertEqual(a.memory.list_reminders(), [])

        w.tabs.setCurrentIndex(2)
        w.todo_edit.setText("Buy milk")
        w.add_todo_from_tab()
        w.todo_list.item(0).setCheckState(Qt.Checked)
        self.wait(lambda: not a.memory.list_todos())
        self.assertTrue(w.todo_list.item(0).font().strikeOut())

        w.tabs.setCurrentIndex(3)
        w.c_name.setText("Priya")
        w.c_email.setText("not an address")
        w.add_contact_from_tab()
        self.assertEqual(a.memory.list_contacts(), [])
        w.c_email.setText("priya@example.com")
        w.add_contact_from_tab()
        self.assertEqual(w.contacts_table.item(0, 1).text(), "priya@example.com")
        w.contacts_table.selectRow(0)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            w.delete_selected_contact()
        self.assertEqual(a.memory.list_contacts(), [])

    def test_missed_reminder_at_start(self):
        a, w, _ = self.open()
        a.memory.add_reminder("Pay the bill", datetime.now() - timedelta(hours=1))
        with mock.patch("ui.main_window.desktop_notify") as notify:
            a.start()
            self.wait(lambda: "Pay the bill" in w.chat.toPlainText())
            if not w.tray:
                self.wait(lambda: notify.called)
        a.shutdown()


class InstanceTests(unittest.TestCase):
    def test_second_start_wakes_the_first(self):
        first, woken = SingleInstance("test-folder"), []
        first.activated.connect(lambda: woken.append(1))
        self.assertTrue(first.is_first())
        result = []
        t = threading.Thread(target=lambda: result.append(SingleInstance("test-folder").is_first()))
        t.start()
        end = time.time() + 5
        while (t.is_alive() or not woken) and time.time() < end:
            app.processEvents()
        self.assertEqual((result, woken), ([False], [1]))
        self.assertTrue(SingleInstance("other-folder").is_first())


if __name__ == "__main__":
    unittest.main()
