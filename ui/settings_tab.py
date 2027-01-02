"""The Settings tab: a fitting control for every setting, checked before anything is saved."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from config.settings import (DEFAULT_SETTINGS, ENV_FILE, PROVIDERS, SETTING_CHOICES, SETTING_RANGES, USER_EDITABLE_SETTINGS,
                             coerce_setting)
from ui.widgets import fill_table, make_table
from utils.local_vocabulary import LocalVocabulary

# (the AI provider is chosen in the sidebar)
GROUPS = (
    ("GENERAL", {
        "assistant_name": "Assistant's name", "user_name": "Your name", "default_city": "Your city",
        "weather_units": "Weather units", "news_country": "News country", "whatsapp_country_code": "WhatsApp country code", "music_dir": "Music folder", "theme": "Theme",
        "confirm_sensitive": "Ask before e-mails, shutdown and deleting"}),
    ("AI", {
        "routing_mode": "Who decides", "fallback_order": "If one fails, try", "history_turns": "Messages of context"}),
    ("SPEAKING", {
        "voice_enabled": "Speak replies aloud", "tts_engine": "Voice engine", "tts_voice": "Offline voice",
        "edge_voice": "Natural voice", "tts_rate": "Words per minute", "tts_volume": "Volume",
        "max_spoken_chars": "Read at most"}),
    ("LISTENING", {
        "stt_engine": "Speech recognition", "stt_language": "Your language", "wake_word": "Wake word",
        "follow_up_seconds": "No wake word for", "listen_on_start": "Listen as soon as the app opens"}),
)
CHOICE_LABELS = {
    "hybrid": "Hybrid: instant commands + AI", "llm": "AI decides everything", "rules": "Offline commands only",
    "pyttsx3": "Offline (Windows voices)", "edge": "Natural (Microsoft Edge, online)",
    "google": "Google (online)", "whisper_local": "Whisper (offline, needs faster-whisper)",
    "dark": "Dark", "light": "Light",
    "metric": "Metric (°C, km/h)", "imperial": "Imperial (°F, mph)",
}
# Editable lists: other values can be typed as well.
SUGGESTIONS = {
    "stt_language": {"en-IN": "English (India)", "hi-IN": "Hindi", "mr-IN": "Marathi", "en-US": "English (US)",
                     "en-GB": "English (UK)", "gu-IN": "Gujarati", "ta-IN": "Tamil", "te-IN": "Telugu", "bn-IN": "Bengali"},
    "edge_voice": {"en-IN-NeerjaNeural": "English (India), female", "en-IN-PrabhatNeural": "English (India), male",
                   "hi-IN-SwaraNeural": "Hindi, female", "hi-IN-MadhurNeural": "Hindi, male",
                   "mr-IN-AarohiNeural": "Marathi, female", "mr-IN-ManoharNeural": "Marathi, male",
                   "en-US-AriaNeural": "English (US), female", "en-US-GuyNeural": "English (US), male",
                   "en-GB-SoniaNeural": "English (UK), female", "en-GB-RyanNeural": "English (UK), male"},
    "news_country": {"in": "India", "us": "United States", "gb": "United Kingdom", "au": "Australia", "ca": "Canada"},
    "tts_voice": {"female": "", "male": ""},
}
SUFFIX = {"history_turns": " messages", "max_spoken_chars": " characters", "follow_up_seconds": " seconds", "tts_volume": " %"}
STEP = {"tts_rate": 10, "tts_volume": 5, "max_spoken_chars": 100, "follow_up_seconds": 5}


class SettingsTab(QWidget):
    saved = Signal(list)                    # the names of the changed settings
    recheck = Signal()

    def __init__(self, assistant, bridge):
        super().__init__()
        self.a = assistant
        self.edits: dict[str, QWidget] = {}
        self.dirty: set[str] = set()        # edited, but not saved yet
        self._loading = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 14)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        inner = QWidget()
        column = QVBoxLayout(inner)
        for title, keys in GROUPS:
            box = QGroupBox(title)
            form = QFormLayout(box)
            form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
            for key, label in keys.items():
                self._add_row(form, key, label)
            column.addWidget(box)
        vocabulary_button = QPushButton("Edit local vocabulary…")
        vocabulary_button.setToolTip("Optional word list; suggestions are displayed only and never sent automatically.")
        vocabulary_button.clicked.connect(self.edit_vocabulary)
        column.addWidget(vocabulary_button)
        column.addWidget(self._providers_box())
        column.addStretch(1)
        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)

        row = QHBoxLayout()
        self.message = QLabel("", objectName="muted", wordWrap=True)
        row.addWidget(self.message, 1)
        for text, name, slot in (("▶ Test voice", "", self.test_voice), ("Undo changes", "", self.undo),
                                 ("Save settings", "primary", self.save)):
            button = QPushButton(text, objectName=name)
            button.clicked.connect(slot)
            row.addWidget(button)
        outer.addLayout(row)
        self.load()

        from services.speech_output import list_system_voices
        bridge.run(list_system_voices, self._add_voices)

    def edit_vocabulary(self):
        path = self.a.vocabulary_path
        try:
            initial = LocalVocabulary.load(path).to_json()
        except (OSError, ValueError):
            self.message.setText("Cannot read local vocabulary; existing file was not changed.")
            return
        text, accepted = QInputDialog.getMultiLineText(
            self, "Local vocabulary",
            'Confirmed spelling and mishearings (JSON), e.g. {"Blue Moon": ["Blue Mohn"]}:',
            initial)
        if not accepted:
            return
        try:
            LocalVocabulary.from_json(text).save(path)
        except (OSError, ValueError):
            self.message.setText("Invalid local vocabulary or save failed; existing file was not changed.")
            return
        self.message.setText("Local vocabulary saved.")

    # ------------------------------------------------------------ building
    def _add_row(self, form: QFormLayout, key: str, label: str):
        default = DEFAULT_SETTINGS[key]
        if isinstance(default, bool):
            w = QCheckBox(label)
            w.toggled.connect(lambda _on, k=key: self._edited(k))
            label = ""
        elif key in SETTING_CHOICES:
            w = QComboBox()
            for choice in SETTING_CHOICES[key]:
                w.addItem(CHOICE_LABELS.get(choice, choice), choice)
            w.currentIndexChanged.connect(lambda _i, k=key: self._edited(k))
        elif key in SUGGESTIONS:
            w = QComboBox(editable=True, insertPolicy=QComboBox.NoInsert)
            for value, meaning in SUGGESTIONS[key].items():
                w.addItem(f"{value}  –  {meaning}" if meaning else value, value)
            w.currentTextChanged.connect(lambda _t, k=key: self._edited(k))
        elif isinstance(default, (int, float)):
            w = QSpinBox()
            lo, hi = SETTING_RANGES[key]
            w.setRange(0 if key == "tts_volume" else int(lo), 100 if key == "tts_volume" else int(hi))
            w.setSingleStep(STEP.get(key, 1))
            w.setSuffix(SUFFIX.get(key, ""))
            w.valueChanged.connect(lambda _v, k=key: self._edited(k))
        else:
            w = QLineEdit(placeholderText=USER_EDITABLE_SETTINGS[key])
            w.textEdited.connect(lambda _t, k=key: self._edited(k))
        w.setToolTip(USER_EDITABLE_SETTINGS[key])
        if isinstance(w, (QComboBox, QSpinBox)):        # scrolling the page must not change values
            w.setFocusPolicy(Qt.StrongFocus)
            w.installEventFilter(self)
        self.edits[key] = w
        if key == "music_dir":
            row = QHBoxLayout()
            row.addWidget(w, 1)
            browse = QPushButton("Browse…")
            browse.clicked.connect(self._browse_music)
            row.addWidget(browse)
            form.addRow(label, row)
        else:
            form.addRow(label, w)

    def _providers_box(self) -> QGroupBox:
        box = QGroupBox("AI PROVIDERS  (keys are read from the .env file and never stored in the database)")
        v = QVBoxLayout(box)
        self.providers_table = make_table(["Provider", "Model", "Key / server", "Status"])
        self.providers_table.setMinimumHeight(330)
        v.addWidget(self.providers_table)
        v.addWidget(QLabel(
            "Add a key such as GEMINI_API_KEY, OPENAI_API_KEY or ANTHROPIC_API_KEY to <b>.env</b>, save the file and press "
            "<b>Re-check providers</b>. For a free local model install <b>Ollama</b> and run <code>ollama pull qwen3</code>. "
            "Changes to e-mail or other lines in .env need a restart.", objectName="muted", wordWrap=True))
        row = QHBoxLayout()
        for text, slot in (("Open .env", self.open_env), ("Re-check providers", self.recheck.emit)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        return box

    def _add_voices(self, names):
        if not isinstance(names, list):
            return
        box: QComboBox = self.edits["tts_voice"]
        self._loading = True
        text = box.currentText()
        for name in names:
            if box.findData(name) < 0:
                box.addItem(name, name)
        box.setEditText(text)
        self._loading = False

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Wheel and not watched.hasFocus():
            event.ignore()
            return True
        return super().eventFilter(watched, event)

    # -------------------------------------------------------------- values
    def _edited(self, key: str):
        if not self._loading:
            self.dirty.add(key)
            self.message.setText("You have unsaved changes.")

    def _value(self, key: str):
        w = self.edits[key]
        if isinstance(w, QCheckBox):
            return w.isChecked()
        if isinstance(w, QSpinBox):
            return w.value() / 100 if key == "tts_volume" else w.value()
        if isinstance(w, QComboBox):
            i = w.findText(w.currentText())
            return w.itemData(i) if i >= 0 else w.currentText().strip()
        return w.text().strip()

    def _show(self, key: str, value):
        w = self.edits[key]
        if isinstance(w, QCheckBox):
            w.setChecked(bool(value))
        elif isinstance(w, QSpinBox):
            w.setValue(round(value * 100) if key == "tts_volume" else int(value))
        elif isinstance(w, QComboBox):
            i = w.findData(value)
            if i >= 0:
                w.setCurrentIndex(i)
            elif w.isEditable():
                w.setEditText(str(value))
        elif w.text() != str(value):
            w.setText(str(value))

    def load(self):
        """Show the stored values, except where the user is in the middle of a change."""
        self._loading = True
        for key in self.edits:
            if key not in self.dirty:
                self._show(key, self.a.setting(key))
        self._loading = False

    def undo(self):
        self.dirty.clear()
        self.load()
        self.message.setText("Changes undone.")

    def save(self) -> bool:
        problems, changed = [], []
        labels = {k: v for _, keys in GROUPS for k, v in keys.items()}
        for key in sorted(self.dirty):
            try:
                value = coerce_setting(key, self._value(key))
                if key == "music_dir" and value and not Path(value).expanduser().is_dir():
                    raise ValueError("this folder doesn't exist")
            except ValueError as e:
                problems.append(f"{labels[key]}: {e}")
                continue
            self.dirty.discard(key)
            if value != self.a.setting(key):
                self.a.memory.set_setting(key, value)
                changed.append(key)
        self.load()
        self.message.setText("⚠ " + "; ".join(problems) if problems else "Saved.")
        if changed:
            self.saved.emit(changed)
        return not problems

    # ------------------------------------------------------------- buttons
    def test_voice(self):
        if self.save():
            if self.a.setting("voice_enabled"):
                self.a.say(f"Hello, I'm {self.a.setting('assistant_name')}. This is how I sound.")
            else:
                self.message.setText("Turn on “Speak replies aloud” first.")

    def _browse_music(self):
        folder = QFileDialog.getExistingDirectory(self, "Music folder", self.edits["music_dir"].text())
        if folder:
            self.edits["music_dir"].setText(str(Path(folder)))
            self._edited("music_dir")

    def open_env(self):
        if not ENV_FILE.exists():
            example = ENV_FILE.with_name(".env.example")
            ENV_FILE.write_text(example.read_text(encoding="utf-8") if example.exists() else "", encoding="utf-8")
        # .env has no file type, so Windows would only ask which app to use.
        from config.settings import IS_WINDOWS
        if IS_WINDOWS:
            import subprocess
            subprocess.Popen(["notepad.exe", str(ENV_FILE)])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(ENV_FILE)))

    def show_providers(self, status: list[dict]):
        rows = []
        for s in status:
            spec = PROVIDERS[s["name"]]
            key = "runs on this PC" if s["has_key"] is None else "✓ key set" if s["has_key"] else f"missing {spec.key_env}"
            rows.append([s["label"], s["model"], key, "available" if s["available"] else "not running" if s["local"] else "not set up"])
        fill_table(self.providers_table, rows)
