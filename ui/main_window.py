"""
Desktop window (PySide6 / Qt).

Chat with a typing box + mic button + Stop button, live status (listening,
thinking, speaking), model switcher, and tabs for Reminders, Notes & To-dos,
Memory & Contacts, History and Settings. Shortcuts:
  Enter  send          Esc     stop speaking / working
  Ctrl+M talk          Ctrl+N  new chat          Ctrl+L focus input

The assistant works in other threads and reports through events; everything that
touches a widget runs in the GUI thread (see ui.widgets.Bridge).
"""

from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QSplitter, QSystemTrayIcon,
    QTabWidget, QTextBrowser, QToolButton, QVBoxLayout, QWidget,
)

from config.settings import APP_NAME, APP_VERSION, CONFIG_WARNINGS, PROVIDERS, SCREENSHOT_DIR, reload_api_keys
from core.assistant import CONFIRM_SECONDS, Assistant
from core.timeparse import describe, describe_recurrence
from services.email_service import EMAIL_RE
from services.reminders import desktop_notify
from ui.settings_tab import SettingsTab
from ui.theme import PALETTES, stylesheet
from ui.widgets import Bridge, PromptEdit, app_icon, fill_table, make_table, selected_id
from utils.text import md_to_html

STATUS = {                          # state → (text, colour)
    "idle": ("● Idle", "#3a4152"), "listening": ("● Listening…", "#d9405f"), "recognizing": ("● Recognizing…", "#b36b00"),
    "thinking": ("● Thinking…", "#7c5cff"), "speaking": ("● Speaking — Esc to stop", "#0f8f78"),
}
CHIPS = [("What can you do?", "what can you do"), ("☀ Weather", "what's the weather"), ("📰 News", "tell me the news"),
         ("📸 Screenshot", "take a screenshot"), ("💻 System status", "system status"), ("⏰ Reminders", "show my reminders"),
         ("⚖ Compare models", "compare models: explain recursion in one sentence")]


class MainWindow(QMainWindow):
    def __init__(self, assistant: Assistant):
        super().__init__()
        self.a = assistant
        self.theme = str(self.a.setting("theme"))
        self.colors = PALETTES[self.theme]
        self.bridge = Bridge()
        self.bridge.event.connect(self.on_event)
        self.a.add_listener(self._forward)
        self._speaking = self._thinking = self._mic_starting = self._greeted = False
        self._listen_state = "idle"
        self._active: str | None = None         # provider in use; found out in the background
        self._shown: list[tuple] = []           # the messages in the chat, to draw them again in another theme

        self.setWindowTitle(f"{self.a.setting('assistant_name')} — {APP_NAME}")
        self.setWindowIcon(app_icon())
        room = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1220, room.width() - 40), min(800, room.height() - 60))
        self.setMinimumSize(860, 560)
        self.setStyleSheet(stylesheet(self.theme))

        root = QWidget(objectName="root")
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._build_sidebar())
        self.tabs = QTabWidget()
        self.settings_tab = SettingsTab(self.a, self.bridge)
        self.settings_tab.saved.connect(self.on_settings_saved)
        self.settings_tab.recheck.connect(self.recheck_providers)
        self._refreshers = []
        for widget, title, refresh in (
                (self._build_chat_tab(), "💬  Chat", lambda: None),
                (self._build_reminders_tab(), "⏰  Reminders", self.refresh_reminders),
                (self._build_notes_tab(), "📝  Notes && To-dos", self.refresh_notes),
                (self._build_memory_tab(), "🧠  Memory && Contacts", self.refresh_memory),
                (self._build_history_tab(), "🕘  History", self.refresh_history),
                (self.settings_tab, "⚙  Settings", self.settings_tab.load)):
            self.tabs.addTab(widget, title)
            self._refreshers.append(refresh)
        self.tabs.currentChanged.connect(lambda _i: self.refresh_data())
        lay.addWidget(self.tabs, 1)
        self.setCentralWidget(root)
        self.statusBar().showMessage("Ready")

        self._shortcuts()
        self._tray()
        self._color_links()
        self.refresh_models()
        self.load_current_conversation()
        for warning in CONFIG_WARNINGS:
            self.add_message("system", f"⚠ Check your .env file: {warning}")
        self._update_status()
        self.prompt.setFocus()
        if self.a.setting("listen_on_start"):
            QTimer.singleShot(800, lambda: self.handsfree.setChecked(True))

    def _forward(self, kind: str, data: dict):
        self.bridge.event.emit(kind, data)      # from any thread

    # =================================================================== UI
    def _build_sidebar(self) -> QWidget:
        side = QFrame(objectName="sidebar")
        side.setFixedWidth(282)
        outer = QVBoxLayout(side)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(18, 18, 18, 14)
        v.setSpacing(7)

        self.brand = QLabel(f"◉ {self.a.setting('assistant_name')}", objectName="brand")
        v.addWidget(self.brand)
        v.addWidget(QLabel("Control your PC by voice,\nwith any AI model", objectName="subtitle"))

        v.addWidget(QLabel("AI MODEL", objectName="section"))
        self.provider_box = QComboBox()
        self.provider_box.currentIndexChanged.connect(self.on_provider_changed)
        v.addWidget(self.provider_box)
        row = QHBoxLayout()
        self.model_box = QComboBox()
        self.model_box.setEditable(True)
        self.model_box.setInsertPolicy(QComboBox.NoInsert)
        self.model_box.lineEdit().editingFinished.connect(self.on_model_edited)
        self.model_box.activated.connect(lambda _i: self.on_model_edited())
        row.addWidget(self.model_box, 1)
        self.fetch_btn = QToolButton(text="⟳")
        self.fetch_btn.setToolTip("Fetch the model list from this provider")
        self.fetch_btn.clicked.connect(self.fetch_models)
        row.addWidget(self.fetch_btn)
        v.addLayout(row)
        self.model_badge = QLabel("Looking for AI models…", objectName="modelBadge")
        self.model_badge.setWordWrap(True)
        v.addWidget(self.model_badge)

        v.addWidget(QLabel("VOICE", objectName="section"))
        self.voice_cb = QCheckBox("Speak replies aloud")
        self.voice_cb.toggled.connect(lambda on: self._set("voice_enabled", on))
        v.addWidget(self.voice_cb)
        self.handsfree = QCheckBox("Hands-free listening")
        self.handsfree.setToolTip("Keep the microphone on. With a wake word set, start commands with it.")
        self.handsfree.toggled.connect(self.on_handsfree)
        v.addWidget(self.handsfree)
        self.wake_edit = QLineEdit(placeholderText="Wake word (optional), e.g. radheya")
        self.wake_edit.editingFinished.connect(lambda: self._set("wake_word", self.wake_edit.text().strip()))
        v.addWidget(self.wake_edit)
        self.tts_box = QComboBox()
        self.tts_box.addItem("Offline voice (pyttsx3)", "pyttsx3")
        self.tts_box.addItem("Natural voice (Edge, online)", "edge")
        self.tts_box.currentIndexChanged.connect(lambda _i: self._set("tts_engine", self.tts_box.currentData()))
        v.addWidget(self.tts_box)

        v.addWidget(QLabel("BEHAVIOUR", objectName="section"))
        self.route_box = QComboBox()
        self.route_box.addItem("Hybrid — instant commands + AI", "hybrid")
        self.route_box.addItem("AI decides everything", "llm")
        self.route_box.addItem("Offline commands only", "rules")
        self.route_box.currentIndexChanged.connect(lambda _i: self._set("routing_mode", self.route_box.currentData()))
        v.addWidget(self.route_box)
        self.confirm_cb = QCheckBox("Confirm e-mails, shutdown, deletes")
        self.confirm_cb.toggled.connect(lambda on: self._set("confirm_sensitive", on))
        v.addWidget(self.confirm_cb)

        v.addSpacing(10)
        new_btn = QPushButton("＋  New chat")
        new_btn.clicked.connect(self.new_chat)
        v.addWidget(new_btn)
        stop_btn = QPushButton("■  Stop speaking  (Esc)", objectName="danger")
        stop_btn.clicked.connect(self.stop_all)
        v.addWidget(stop_btn)
        v.addStretch(1)
        v.addWidget(QLabel(f"v{APP_VERSION} · data stored locally (SQLite)", objectName="muted"))
        for box in (self.provider_box, self.model_box, self.tts_box, self.route_box):
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)    # long names must not widen the sidebar
            box.setMinimumContentsLength(8)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        self._sync_sidebar()
        return side

    def _build_chat_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 12, 18, 14)
        v.setSpacing(8)

        head = QHBoxLayout()
        self.conv_title = QLabel("Conversation", objectName="muted")
        head.addWidget(self.conv_title, 1)
        self.status_pill = QLabel("", objectName="statusPill")
        head.addWidget(self.status_pill)
        v.addLayout(head)

        self.chat = QTextBrowser(objectName="chat")
        self.chat.setOpenLinks(False)           # otherwise a click on a screenshot replaces the whole chat with it
        self.chat.anchorClicked.connect(self.open_link)
        v.addWidget(self.chat, 1)

        self.confirm_bar = QFrame(objectName="confirmBar")
        row = QHBoxLayout(self.confirm_bar)
        row.setContentsMargins(14, 8, 8, 8)
        self.confirm_label = QLabel("", wordWrap=True)
        row.addWidget(self.confirm_label, 1)
        for text, name, answer in (("Yes", "primary", "yes"), ("No", "danger", "no")):
            b = QPushButton(text, objectName=name)
            b.clicked.connect(lambda _=False, a=answer: self.send(a))
            row.addWidget(b)
        self.confirm_bar.hide()
        self._confirm_timer = QTimer(self, singleShot=True, interval=CONFIRM_SECONDS * 1000)
        self._confirm_timer.timeout.connect(self.confirm_bar.hide)
        v.addWidget(self.confirm_bar)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        for label, cmd in CHIPS:
            b = QPushButton(label, objectName="chip")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, c=cmd: self.send(c))
            chips.addWidget(b)
        chips.addStretch(1)
        v.addLayout(chips)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.mic_btn = QPushButton("🎤", objectName="mic")
        self.mic_btn.setToolTip("Talk (Ctrl+M)")
        self.mic_btn.setAccessibleName("Talk")
        self.mic_btn.setProperty("active", False)
        self.mic_btn.clicked.connect(self.talk)
        row.addWidget(self.mic_btn)
        self.prompt = PromptEdit(objectName="prompt")
        self.prompt.setPlaceholderText("Type a command or question…  e.g. “remind me to call mom at 6 pm”, "
                                       "“switch to Gemini”, “email Ritesh about the meeting”")
        self.prompt.returnPressed.connect(lambda: self.send(self.prompt.text()))
        row.addWidget(self.prompt, 1)
        send = QPushButton("Send ➤", objectName="primary")
        send.clicked.connect(lambda: self.send(self.prompt.text()))
        row.addWidget(send)
        stop = QPushButton("■ Stop", objectName="danger")
        stop.setToolTip("Stop speaking / working (Esc)")
        stop.clicked.connect(self.stop_all)
        row.addWidget(stop)
        v.addLayout(row)
        return w

    def _build_reminders_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 14, 18, 14)
        self.rem_edit = QLineEdit(placeholderText="e.g. “pay electricity bill tomorrow at 10 am” or “drink water every 2 hours”")
        v.addLayout(self._entry_row(self.rem_edit, "Add reminder", self.add_reminder_from_tab, "primary"))
        self.rem_table = make_table(["#", "Reminder", "When", "Repeats", "Status"])
        v.addWidget(self.rem_table, 1)
        row = QHBoxLayout()
        self.rem_show_done = QCheckBox("Show completed")
        self.rem_show_done.toggled.connect(lambda _: self.refresh_reminders())
        row.addWidget(self.rem_show_done)
        row.addStretch(1)
        c = QPushButton("Cancel selected", objectName="danger")
        c.clicked.connect(self.cancel_selected_reminder)
        row.addWidget(c)
        v.addLayout(row)
        return w

    @staticmethod
    def _entry_row(edit: QLineEdit, label: str, action, style: str = "") -> QHBoxLayout:
        row = QHBoxLayout()
        edit.returnPressed.connect(action)
        row.addWidget(edit, 1)
        b = QPushButton(label, objectName=style)
        b.clicked.connect(action)
        row.addWidget(b)
        return row

    def _list_box(self, title: str, edit: QLineEdit, add_label: str, add, view: QWidget, delete_label: str, delete) -> QGroupBox:
        box = QGroupBox(title)
        v = QVBoxLayout(box)
        v.addLayout(self._entry_row(edit, add_label, add))
        v.addWidget(view, 1)
        b = QPushButton(delete_label, objectName="danger")
        b.clicked.connect(delete)
        v.addWidget(b)
        return box

    def _build_notes_tab(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(18, 14, 18, 14)
        self.todo_edit = QLineEdit(placeholderText="New task…")
        self.todo_list = QListWidget()
        self.todo_list.itemChanged.connect(self.on_todo_checked)
        h.addWidget(self._list_box("TO-DO LIST", self.todo_edit, "Add", self.add_todo_from_tab, self.todo_list,
                                   "Delete selected", self.delete_selected_todo), 1)
        self.note_edit = QLineEdit(placeholderText="Quick note…")
        self.notes_list = QListWidget()
        self.notes_list.setWordWrap(True)
        h.addWidget(self._list_box("NOTES", self.note_edit, "Save", self.add_note_from_tab, self.notes_list,
                                   "Delete selected", self.delete_selected_note), 1)
        return w

    def _build_memory_tab(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(18, 14, 18, 14)
        self.mem_edit = QLineEdit(placeholderText="e.g. I prefer short answers / My manager is Priya")
        self.mem_list = QListWidget()
        self.mem_list.setWordWrap(True)
        h.addWidget(self._list_box("WHAT I REMEMBER ABOUT YOU", self.mem_edit, "Remember", self.add_memory_from_tab,
                                   self.mem_list, "Forget selected", self.forget_selected), 1)

        box = QGroupBox("CONTACTS (used for e-mail && WhatsApp)")
        v = QVBoxLayout(box)
        form = QHBoxLayout()
        self.c_name = QLineEdit(placeholderText="Name")
        self.c_email = QLineEdit(placeholderText="E-mail")
        self.c_phone = QLineEdit(placeholderText="Phone")
        for e in (self.c_name, self.c_email, self.c_phone):
            e.returnPressed.connect(self.add_contact_from_tab)
            form.addWidget(e)
        b = QPushButton("Save")
        b.clicked.connect(self.add_contact_from_tab)
        form.addWidget(b)
        v.addLayout(form)
        self.contacts_table = make_table(["Name", "E-mail", "Phone"])
        v.addWidget(self.contacts_table, 1)
        d = QPushButton("Delete selected", objectName="danger")
        d.clicked.connect(self.delete_selected_contact)
        v.addWidget(d)
        h.addWidget(box, 1)
        return w

    def _build_history_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(18, 14, 18, 14)
        self.hist_search = QLineEdit(placeholderText="Search all conversations…")
        v.addLayout(self._entry_row(self.hist_search, "Search", self.search_history))
        split = QSplitter()
        self.conv_list = QListWidget()
        self.conv_list.setWordWrap(True)
        self.conv_list.currentItemChanged.connect(self.show_conversation)
        split.addWidget(self.conv_list)
        self.hist_view = QTextBrowser(objectName="chat")
        self.hist_view.setOpenLinks(False)
        self.hist_view.anchorClicked.connect(self.open_link)
        split.addWidget(self.hist_view)
        split.setSizes([320, 700])
        v.addWidget(split, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        for text, name, slot in (("Continue this conversation", "primary", self.continue_conversation),
                                 ("Delete", "danger", self.delete_conversation)):
            b = QPushButton(text, objectName=name)
            b.clicked.connect(slot)
            row.addWidget(b)
        v.addLayout(row)
        return w

    def _shortcuts(self):
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.stop_all)
        QShortcut(QKeySequence("Ctrl+M"), self, activated=self.talk)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self.new_chat)
        QShortcut(QKeySequence("Ctrl+L"), self, activated=lambda: (self.tabs.setCurrentIndex(0), self.prompt.setFocus()))
        QShortcut(QKeySequence("F1"), self, activated=lambda: self.send("what can you do"))

    def _tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray_menu = QMenu()
        for label, fn in [("Show", self.show_in_front), ("Talk", self.talk), ("Stop speaking", self.stop_all),
                          ("Quit", QApplication.quit)]:
            act = QAction(label, self)
            act.triggered.connect(lambda _=False, f=fn: f())
            self.tray_menu.addAction(act)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(lambda r: self.show_in_front() if r == QSystemTrayIcon.Trigger else None)
        self.tray.messageClicked.connect(self.show_in_front)
        self.tray.show()

    def show_in_front(self):
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    # =============================================================== chat
    def _md(self, text: str) -> str:
        c = self.colors
        return md_to_html(text, code_bg=c["code"], code_fg=c["text"], inline_bg=c["border"])

    def _bubble(self, role: str, text: str, meta: str = "", image: str | None = None) -> str:
        c = self.colors
        body = html.escape(text).replace("\n", "<br>") if role in ("user", "voice_review") else self._md(text)
        if image and Path(image).exists():
            url = html.escape(QUrl.fromLocalFile(image).toString(), quote=True)
            body += f'<br><a href="{url}"><img src="{url}" width="460"></a>'
        meta = html.escape(meta)
        if role == "user":
            return (f"<table width='100%' cellspacing='0' cellpadding='0' style='margin-top:10px'><tr>"
                    f"<td width='22%'></td><td align='right'>"
                    f"<table cellpadding='10' style='background:{c['user']};'><tr><td>{body}</td></tr></table>"
                    f"<div style='color:{c['muted']};font-size:8pt'>{meta}</div></td></tr></table>")
        if role in ("system", "voice_review"):
            return f"<p align='center' style='color:{c['muted']};font-size:9pt;margin:8px'>{body}</p>"
        accent = c["warn"] if role == "reminder" else c["accent2"]
        return (f"<table width='100%' cellspacing='0' cellpadding='0' style='margin-top:10px'><tr>"
                f"<td width='3' style='background:{accent}'></td>"
                f"<td><table cellpadding='10' style='background:{c['bot']};'><tr><td>{body}</td></tr></table>"
                f"<div style='color:{c['muted']};font-size:8pt'>&nbsp;{meta}</div></td>"
                f"<td width='14%'></td></tr></table>")

    def add_message(self, role: str, text: str, meta: str = "", image: str | None = None):
        self._shown.append((role, text, meta, image))
        self._draw(role, text, meta, image)

    def _draw(self, *message):
        cur = self.chat.textCursor()
        cur.movePosition(QTextCursor.End)
        self.chat.setTextCursor(cur)
        self.chat.insertHtml(self._bubble(*message))
        self.chat.insertHtml("<p style='font-size:3pt;margin:0'>&nbsp;</p>")
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    def _color_links(self):
        for view in (self.chat, self.hist_view):
            view.document().setDefaultStyleSheet(f"a {{ color: {self.colors['accent2']}; }}")

    def _clear_chat(self):
        self._shown.clear()
        self.chat.clear()

    def open_link(self, url: QUrl):
        """Web links open in the browser and screenshots in the image viewer; nothing else opens."""
        if url.scheme() in ("http", "https"):
            QDesktopServices.openUrl(url)
        elif url.isLocalFile():
            path = Path(url.toLocalFile()).resolve()
            if path.is_file() and path.is_relative_to(SCREENSHOT_DIR.resolve()):
                QDesktopServices.openUrl(url)

    def load_current_conversation(self):
        self._clear_chat()
        self.confirm_bar.hide()
        m = self.a.memory
        messages = m.recent_messages(limit=40)
        conv = m.query("SELECT title FROM conversations WHERE id = ?", (m.conversation_id,))
        self.conv_title.setText(conv[0]["title"] if conv else "New conversation")
        if messages:
            self.add_message("system", "— earlier in this conversation —")
        for msg in messages:
            role = "reminder" if msg["source"] == "reminder" else msg["role"]
            self.add_message(role, msg["content"], msg["created_at"][11:16])

    def _welcome(self, brain: str):
        if self._greeted:
            return
        self._greeted = True
        if self.a.memory.recent_messages(limit=1):
            return
        name = self.a.setting("user_name")
        hello = f"Hi{' ' + name if name else ''}! I'm **{self.a.setting('assistant_name')}**. Type below or press 🎤 and speak.\n"
        if self._active:
            hello += (f"I'm using **{brain}**.\nTry: *“what can you do”*, *“remind me to stretch in 30 minutes”*, "
                      "*“switch to Gemini”*.")
        else:
            hello += ("No AI model is set up yet, so I only understand built-in commands such as *“open notepad”* or "
                      "*“remind me to stretch in 30 minutes”*. For real conversations open **Settings** and add an API key.")
        self.add_message("assistant", hello, "welcome")

    def send(self, text: str):
        text = (text or "").strip()
        if not text:
            return
        self.tabs.setCurrentIndex(0)
        self.prompt.remember(text)
        self.prompt.clear()
        self.a.submit(text, source="text")

    def talk(self):
        self.tabs.setCurrentIndex(0)
        self.a.push_to_talk()

    def stop_all(self):
        self.statusBar().showMessage("Stopped" if self.a.stop_speaking() else "Nothing to stop", 2500)

    def new_chat(self):
        self.a.new_conversation()               # → "conversation_reset"
        self.tabs.setCurrentIndex(0)
        self.prompt.setFocus()

    # ============================================================== events
    def on_event(self, kind: str, d: dict):
        now = datetime.now().strftime("%H:%M")
        # An answer that arrives after another chat was opened is stored in its own chat, not shown here.
        elsewhere = d.get("conversation_id") not in (None, self.a.memory.conversation_id)
        if kind in ("user", "assistant", "voice_review") and elsewhere:
            if kind == "assistant":
                self.refresh_data()
            return
        if kind == "confirm" and d.get("active") and elsewhere:
            return
        if kind == "user":
            self.add_message("user", d["text"], f"{now} · {'🎤 voice' if d.get('source') == 'voice' else '⌨ typed'}")
        elif kind == "voice_review":
            self.add_message("user", d["original"], f"{now} · 🎤 voice (not sent)")
            suggestions = "\n".join(f"{item['heard']} → {item['spelling']}" for item in d["suggestions"])
            self.add_message("voice_review", "Local vocabulary — review only. Type and send manually if desired."
                             + ("\n" + suggestions if suggestions else ""))
        elif kind == "assistant":
            self.add_message("assistant", d.get("text", ""), f"{now} · {d.get('model') or ''}".rstrip(" ·"), d.get("image"))
            if self.conv_title.text() == "New conversation":
                conv = self.a.memory.query("SELECT title FROM conversations WHERE id = ?", (self.a.memory.conversation_id,))
                self.conv_title.setText(conv[0]["title"] if conv else "")
            self.refresh_data()
        elif kind == "thinking":
            self._thinking = bool(d.get("active"))
            self._update_status()
        elif kind == "speaking":
            self._speaking = bool(d.get("active"))
            self._update_status()
        elif kind == "listening":
            self._listen_state = d.get("state", "idle")
            self._update_status()
            self._sync_handsfree()
        elif kind == "tool":
            args = ", ".join(f"{k}: {v}" for k, v in (d.get("args") or {}).items())
            self.statusBar().showMessage(f"⚙ {d.get('name', '').replace('_', ' ')}  {args}"[:200], 6000)
        elif kind == "status":
            self.statusBar().showMessage(d.get("text", ""), 6000)
        elif kind == "error":
            text = d.get("text", "")
            self.statusBar().showMessage("⚠ " + text, 10000)
            if any(word in text.lower() for word in ("microphone", "pyaudio", "speechrecognition")):
                self.add_message("system", f"⚠ {text}. You can still type your commands.")
        elif kind == "reminder":
            self.add_message("reminder", d.get("text", ""), now)
            if self.tray:
                self.tray.showMessage("Reminder", d.get("text", ""), QSystemTrayIcon.Information, 10000)
            else:
                self.bridge.run(lambda: desktop_notify("Reminder", d.get("text", "")))
            QApplication.alert(self, 0)
        elif kind == "confirm":
            self.confirm_bar.setVisible(bool(d.get("active")))
            if d.get("active"):
                self.confirm_label.setText(html.escape(d.get("text", "")))
                self._confirm_timer.start()
            else:
                self._confirm_timer.stop()
        elif kind == "data_changed":
            self.refresh_data()
        elif kind == "settings_changed":
            self._settings_changed()
        elif kind == "conversation_reset":
            self.load_current_conversation()
            if not self._shown:
                self.add_message("system", "New conversation started. Earlier chats are in History.")

    def _update_status(self):
        state = "speaking" if self._speaking else "thinking" if self._thinking else self._listen_state
        text, color = STATUS.get(state, STATUS["idle"])
        self.status_pill.setText(text)
        self.status_pill.setStyleSheet(f"background:{color}; color:white;")
        active = self._listen_state in ("listening", "recognizing")
        if self.mic_btn.property("active") != active:
            self.mic_btn.setProperty("active", active)
            self.mic_btn.style().unpolish(self.mic_btn)
            self.mic_btn.style().polish(self.mic_btn)

    # ============================================================= sidebar
    def _set(self, key, value):
        if value != self.a.setting(key):
            self.a.memory.set_setting(key, value)

    def _sync_sidebar(self):
        widgets = (self.voice_cb, self.confirm_cb, self.tts_box, self.route_box, self.wake_edit)
        for w in widgets:
            w.blockSignals(True)
        self.voice_cb.setChecked(bool(self.a.setting("voice_enabled")))
        self.confirm_cb.setChecked(bool(self.a.setting("confirm_sensitive")))
        self.wake_edit.setText(str(self.a.setting("wake_word") or ""))
        self.tts_box.setCurrentIndex(max(0, self.tts_box.findData(str(self.a.setting("tts_engine")))))
        self.route_box.setCurrentIndex(max(0, self.route_box.findData(str(self.a.setting("routing_mode")))))
        for w in widgets:
            w.blockSignals(False)

    def on_handsfree(self, on: bool):
        if not on:
            self.a.stop_listening()
            return
        self._mic_starting = True               # opening the microphone takes a moment
        self.bridge.run(self.a.start_listening, self._mic_started)

    def _mic_started(self, _result):
        self._mic_starting = False
        if self.a.listener.continuous and not self.handsfree.isChecked():       # switched off again meanwhile
            self.a.stop_listening()
        self._sync_handsfree()
        if self.a.listener.continuous:
            wake = self.a.setting("wake_word")
            self.statusBar().showMessage(f"Hands-free on: say “{wake} …” to give a command" if wake else "Hands-free on: just speak", 6000)

    def _sync_handsfree(self):
        """The checkbox shows what the microphone really does (it may be missing or have been unplugged)."""
        if self._mic_starting:
            return
        self.handsfree.blockSignals(True)
        self.handsfree.setChecked(self.a.listener.continuous)
        self.handsfree.blockSignals(False)

    # -------------------------------------------------------------- models
    def refresh_models(self):
        def look():                             # may have to wait for local servers, so not in the GUI thread
            return self.a.llm.status(), self.a.llm.active_name(), self.a.llm.describe_active()
        self.bridge.run(look, self._apply_models)

    def recheck_providers(self):
        self.statusBar().showMessage("Checking providers…", 4000)
        reload_api_keys()
        self.a.llm.refresh()
        self.refresh_models()

    def _apply_models(self, result):
        if isinstance(result, Exception):
            self.model_badge.setText("Couldn't check the AI models")
            return
        status, self._active, brain = result
        chosen = str(self.a.setting("provider") or "auto")
        self.provider_box.blockSignals(True)
        self.provider_box.clear()
        self.provider_box.addItem("✨ Auto (best available)", "auto")
        for s in status:
            mark = "🟢" if s["available"] else ("🔑" if s["has_key"] is False else "⚪")
            self.provider_box.addItem(f"{mark}  {s['label']}", s["name"])
        self.provider_box.setCurrentIndex(max(0, self.provider_box.findData(chosen)))
        self.provider_box.blockSignals(False)
        self._fill_model_box(self._active)
        self.model_badge.setText(f"Active: {brain}")
        self.settings_tab.show_providers(status)
        self._welcome(brain)

    def _fill_model_box(self, name: str | None, models: list[str] = ()):
        self.model_box.blockSignals(True)
        self.model_box.clear()
        if name in PROVIDERS:
            current = self.a.llm.model_for(name)
            self.model_box.addItems(list(dict.fromkeys([current, *(models or [PROVIDERS[name].default_model])])))
        else:
            self.model_box.addItem("(no model available)")
        self.model_box.setEnabled(name in PROVIDERS)
        self.model_box.blockSignals(False)

    def on_provider_changed(self, _i):
        name = self.provider_box.currentData()
        if name:
            self.a.llm.set_active(name)
            self.refresh_models()
            label = "automatic selection" if name == "auto" else PROVIDERS[name].label
            self.statusBar().showMessage(f"AI model: {label}", 4000)

    def on_model_edited(self):
        name, model = self._active, self.model_box.currentText().strip()
        if name in PROVIDERS and model and model != self.a.llm.model_for(name):
            self.a.memory.set_setting(f"model.{name}", model)
            self.refresh_models()
            self.statusBar().showMessage(f"{PROVIDERS[name].label} will use {model}", 4000)

    def fetch_models(self):
        name = self._active
        if name in PROVIDERS:
            self.statusBar().showMessage(f"Fetching models from {PROVIDERS[name].label}…")
            self.bridge.run(lambda: self.a.llm.list_models(name), lambda models: self._apply_fetched(name, models))

    def _apply_fetched(self, name: str, models):
        if isinstance(models, Exception):
            self.statusBar().showMessage(f"⚠ {models}", 8000)
        elif name == self._active:
            self._fill_model_box(name, models)
            self.statusBar().showMessage(f"{len(models)} models available. Pick one from the list.", 5000)

    # =========================================================== data tabs
    def refresh_data(self):
        """Bring the visible tab up to date; the others follow when they are opened."""
        self._refreshers[self.tabs.currentIndex()]()

    def refresh_reminders(self):
        rows = self.a.memory.list_reminders(include_done=self.rem_show_done.isChecked(), include_failed=True)
        fill_table(self.rem_table, [
            [r["id"], r["text"], describe(datetime.fromisoformat(r["due_at"])), describe_recurrence(r["recurrence"]) or "—", r["status"]]
            for r in rows], [r["id"] for r in rows])

    def refresh_notes(self):
        self.todo_list.blockSignals(True)
        self._fill_list(self.todo_list, [
            (t["id"], ("🔴 " if t["priority"] == "high" else "") + t["task"] + (f"  — due {t['due']}" if t["due"] else ""))
            for t in self.a.memory.list_todos(include_done=True)])
        done = {t["id"] for t in self.a.memory.list_todos(include_done=True) if t["done"]}
        for i in range(self.todo_list.count()):
            it = self.todo_list.item(i)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if it.data(Qt.UserRole) in done else Qt.Unchecked)
            font = it.font()
            font.setStrikeOut(it.data(Qt.UserRole) in done)
            it.setFont(font)
        self.todo_list.blockSignals(False)
        self._fill_list(self.notes_list, [(n["id"], f"{n['content']}\n   {n['created_at'][:16]}") for n in self.a.memory.list_notes()])

    def refresh_memory(self):
        self._fill_list(self.mem_list, [(m["id"], m["fact"]) for m in self.a.memory.list_memories()])
        contacts = self.a.memory.list_contacts()
        fill_table(self.contacts_table, [[c["name"], c["email"], c["phone"]] for c in contacts], [c["id"] for c in contacts])

    def refresh_history(self):
        self.conv_list.blockSignals(True)
        self._fill_list(self.conv_list, [(c["id"], f"{c['title']}\n   {c['updated_at'][:16]} · {c['messages']} messages")
                                         for c in self.a.memory.list_conversations(200)])
        self.conv_list.blockSignals(False)

    @staticmethod
    def _fill_list(view: QListWidget, rows: list[tuple[int, str]]):
        """Show (id, text) rows and keep the selected one selected."""
        selected = view.currentItem().data(Qt.UserRole) if view.currentItem() else None
        view.clear()
        for row_id, text in rows:
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, row_id)
            view.addItem(it)
            if row_id == selected:
                view.setCurrentItem(it)

    @staticmethod
    def _selected(view: QListWidget) -> int | None:
        return view.currentItem().data(Qt.UserRole) if view.currentItem() else None

    def _sure(self, title: str, question: str) -> bool:
        return QMessageBox.question(self, title, question) == QMessageBox.Yes

    def add_reminder_from_tab(self):
        t = self.rem_edit.text().strip()
        if t:
            self.rem_edit.clear()
            self.send(t if t.lower().startswith(("remind", "set")) else "remind me to " + t)

    def cancel_selected_reminder(self):
        rid = selected_id(self.rem_table)
        if rid is not None:
            self.a.memory.cancel_reminder(int(rid))
            self.refresh_reminders()

    def _add_text(self, edit: QLineEdit, save, refresh):
        text = edit.text().strip()
        if text:
            save(text)
            edit.clear()
            refresh()

    def add_todo_from_tab(self):
        self._add_text(self.todo_edit, self.a.memory.add_todo, self.refresh_notes)

    def on_todo_checked(self, item: QListWidgetItem):
        self.a.memory.set_todo_done(item.data(Qt.UserRole), item.checkState() == Qt.Checked)
        QTimer.singleShot(0, self.refresh_notes)

    def delete_selected_todo(self):
        if (tid := self._selected(self.todo_list)) is not None:
            self.a.memory.delete_todo(int(tid))
            self.refresh_notes()

    def add_note_from_tab(self):
        self._add_text(self.note_edit, self.a.memory.add_note, self.refresh_notes)

    def delete_selected_note(self):
        if (nid := self._selected(self.notes_list)) is not None and self._sure("Delete note", "Delete this note?"):
            self.a.memory.delete_note(int(nid))
            self.refresh_notes()

    def add_memory_from_tab(self):
        self._add_text(self.mem_edit, self.a.memory.remember, self.refresh_memory)

    def forget_selected(self):
        if (mid := self._selected(self.mem_list)) is not None:
            self.a.memory.forget(int(mid))
            self.refresh_memory()

    def add_contact_from_tab(self):
        name, email, phone = (e.text().strip() for e in (self.c_name, self.c_email, self.c_phone))
        if not name or not (email or phone):
            self.statusBar().showMessage("⚠ A contact needs a name and an e-mail address or phone number", 6000)
            return
        if email and not EMAIL_RE.match(email):
            self.statusBar().showMessage(f"⚠ “{email}” doesn't look like an e-mail address", 6000)
            return
        self.a.memory.upsert_contact(name, email, phone)
        for e in (self.c_name, self.c_email, self.c_phone):
            e.clear()
        self.refresh_memory()

    def delete_selected_contact(self):
        cid = selected_id(self.contacts_table)
        if cid is not None:
            name = self.contacts_table.item(self.contacts_table.currentRow(), 0).text()
            if self._sure("Delete contact", f"Delete {name}?"):
                self.a.memory.delete_contact(int(cid))
                self.refresh_memory()

    # --------------------------------------------------------------- history
    def show_conversation(self, item, _prev=None):
        if not item:
            self.hist_view.clear()
            return
        c = self.colors
        out = []
        for m in self.a.memory.recent_messages(limit=500, conversation_id=item.data(Qt.UserRole)):
            who = "You" if m["role"] == "user" else html.escape(str(self.a.setting("assistant_name")))
            out.append(f"<p><b style='color:{c['accent'] if m['role'] == 'user' else c['accent2']}'>{who}</b> "
                       f"<span style='color:{c['muted']};font-size:8pt'>{m['created_at'][:16]}</span><br>{self._md(m['content'])}</p>")
        self.hist_view.setHtml("".join(out) or "<p>(empty)</p>")

    def search_history(self):
        q = self.hist_search.text().strip()
        if not q:
            return
        rows = self.a.memory.search_history(q, limit=50)
        self.hist_view.setHtml("".join(
            f"<p><span style='color:{self.colors['muted']};font-size:8pt'>{r['created_at'][:16]} · {html.escape(r['title'])}</span><br>"
            f"<b>{'You' if r['role'] == 'user' else html.escape(str(self.a.setting('assistant_name')))}</b>: {self._md(r['content'])}</p>"
            for r in rows) or f"<p>No results for “{html.escape(q)}”.</p>")

    def continue_conversation(self):
        if (cid := self._selected(self.conv_list)) is not None and self.a.open_conversation(cid):
            self.tabs.setCurrentIndex(0)

    def delete_conversation(self):
        cid = self._selected(self.conv_list)
        if cid is None or not self._sure("Delete", "Delete this conversation permanently?"):
            return
        was_current = cid == self.a.memory.conversation_id
        self.a.memory.delete_conversation(cid)
        self.hist_view.clear()
        if was_current:
            self.a.new_conversation()
        self.refresh_history()

    # -------------------------------------------------------------- settings
    def on_settings_saved(self, _keys: list):
        self._settings_changed()
        self.statusBar().showMessage("Settings saved", 4000)

    def _settings_changed(self):
        """Something was changed by voice, by the AI or in the Settings tab."""
        self._sync_sidebar()
        self.settings_tab.load()
        self.refresh_models()
        name = self.a.setting("assistant_name")
        self.brand.setText(f"◉ {name}")
        self.setWindowTitle(f"{name} — {APP_NAME}")
        theme = str(self.a.setting("theme"))
        if theme != self.theme:
            self.theme, self.colors = theme, PALETTES[theme]
            self.setStyleSheet(stylesheet(theme))
            self._color_links()
            self.chat.clear()
            for message in self._shown:
                self._draw(*message)
            self.show_conversation(self.conv_list.currentItem())
            self._update_status()

    # ----------------------------------------------------------------- close
    def closeEvent(self, e):
        self.a.remove_listener(self._forward)
        if self.tray:
            self.tray.hide()
        super().closeEvent(e)
        QApplication.quit()
