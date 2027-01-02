"""
Radheya: control your PC by voice, with any AI model
================================================

    python main.py            desktop app (chat box + voice)
    python main.py --cli      terminal mode (type commands; add --voice to hear replies)
    python main.py --serve    web version for the browser or phone (this is what Docker runs)
    python main.py --check    diagnose settings, microphone, voices and AI providers
"""

from __future__ import annotations

import argparse
import multiprocessing
import os
import sys
import threading

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "hide")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def run_gui() -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:
        print(f"The desktop window can't start ({e}). Run:  pip install -r requirements.txt\n(or use  python main.py --cli)")
        return 1
    from config.settings import APP_NAME, DATA_DIR, IS_WINDOWS
    from utils.logger import get_logger

    log = get_logger("main")
    sys.excepthook = lambda *error: log.critical("Unexpected error", exc_info=error)      # keep running, but leave a trace
    if IS_WINDOWS:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("radheya.assistant")  # own taskbar icon, not Python's

    from core.assistant import Assistant
    from ui.main_window import MainWindow
    from ui.widgets import SingleInstance, app_icon

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(app_icon())
    instance = SingleInstance(str(DATA_DIR))
    if not instance.is_first():
        print("The assistant is already running; its window is now in front.")
        return 0
    assistant = Assistant()
    win = MainWindow(assistant)
    instance.activated.connect(win.show_in_front)
    win.show()
    assistant.start()                       # from now on reminders fire, so the window has to be there
    try:
        return app.exec()
    finally:
        assistant.shutdown()


def run_cli(voice: bool) -> int:
    from core.assistant import Assistant
    from services.reminders import desktop_notify

    def printer(kind, data):
        if kind == "user" and data.get("source") == "voice":
            print(f"🎤 {data['text']}")
        elif kind == "voice_review":
            print(f"🎤 {data['original']} (not sent)")
            for item in data["suggestions"]:
                print(f"   {item['heard']} → {item['spelling']}")
            print("Local vocabulary — review only. Type and submit manually if desired.")
        elif kind == "assistant":
            model = f"  [{data.get('model')}]" if data.get("model") else ""
            print(f"\n🤖 {data.get('text', '')}{model}\n")
            if data.get("image"):
                print(f"   (image: {data['image']})")
        elif kind in ("status", "error"):
            print(f"   · {data.get('text', '')}")
        elif kind == "tool":
            print(f"   ⚙ {data.get('name')} {data.get('args') or ''}")
        elif kind == "reminder":
            print(f"\n🔔 {data.get('text')}\n> ", end="", flush=True)
            desktop_notify("Reminder", data.get("text", ""))

    a = Assistant(on_event=printer, enable_audio=voice)
    print(f"{a.setting('assistant_name')} ready — brain: {a.llm.describe_active()}")
    print("Type a command ('listen' to speak, 'exit' to quit; Ctrl+C stops a running answer).\n")
    a.start()
    try:
        while True:
            try:
                text = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if text.lower() in ("exit", "quit", "bye"):
                break
            if text.lower() == "listen":
                a.push_to_talk()
                continue
            turn = threading.Thread(target=a.handle, args=(text,), daemon=True)
            turn.start()
            while turn.is_alive():
                try:
                    turn.join(0.2)
                except KeyboardInterrupt:
                    a.stop_speaking()
    finally:
        a.shutdown()
    print("Goodbye!")
    return 0


def run_check() -> int:
    from config.settings import APP_VERSION, CONFIG_WARNINGS, DB_PATH, EMAIL_ADDRESS, EMAIL_APP_PASSWORD, ENV_FILE
    from core.memory import Memory
    from llm import LLMManager

    print(f"Version {APP_VERSION}, Python {sys.version.split()[0]}\nData: {DB_PATH}")
    print("\n== Settings (.env) ==")
    print("✓ found" if ENV_FILE.exists() else "✗ no .env file; copy .env.example to .env")
    print("\n".join(f"✗ {w}" for w in CONFIG_WARNINGS) or "✓ no mistakes found")
    print("✓ e-mail is set up" if EMAIL_ADDRESS and EMAIL_APP_PASSWORD else "· e-mail is not set up (optional)")

    print("\n== Microphone ==")
    from services.voice_input import Listener
    ok, why = Listener.available()
    print(("✓ " if ok else "✗ ") + why)
    print("\n== Text-to-speech voices ==")
    from services.speech_output import list_system_voices
    print("\n".join(f"  - {v}" for v in list_system_voices()) or "  ✗ pyttsx3 found no voices")

    print("\n== AI providers ==")
    mgr = LLMManager(Memory())
    for s in mgr.status():
        key = "local" if s["has_key"] is None else "key ✓" if s["has_key"] else "no key"
        print(f"  {'✓' if s['available'] else '·'} {s['label']:<38} {s['model']:<28} {key}")
    print(f"\nActive: {mgr.describe_active()}")
    if not mgr.has_any():
        print("✗ No AI model is set up. Add an API key to .env, or install Ollama for a free local model.")
        return 1
    try:
        r = mgr.ask("Reply with exactly: OK")
        print(f"✓ Test question → {r.text!r} ({r.provider}/{r.model})")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"✗ Test question failed: {e}")
        return 1


def run_export(path: str) -> int:
    from pathlib import Path

    from core.backup import PLAIN_WARNING, export_targets, write_export
    from core.memory import Memory

    existing = [p.name for p in export_targets(path) if p.exists()]
    if existing:
        print("These files already exist and would be overwritten: " + ", ".join(existing))
        try:
            overwrite = input("Overwrite them? Type yes to continue: ").strip().lower() in ("yes", "y")
        except EOFError:
            overwrite = False
        if not overwrite:
            print("Cancelled; nothing was changed.")
            return 1
    counts = write_export(Memory(), path, overwrite=True)
    print(f"Exported to {Path(path)}: " + ", ".join(f"{n} {k}" for k, n in counts.items()) + ".")
    print(f"Also wrote notes.md and todos.md next to it. {PLAIN_WARNING}")
    return 0


def _item_line(table: str, row: dict) -> str:
    if table == "notes":
        return f"note: {row.get('title') or 'Untitled'} - {row.get('content', '')[:60]}"
    if table == "todos":
        mark = "done" if row.get("done") else "open"
        due = f", due {row['due']}" if row.get("due") else ""
        return f"to-do ({mark}{due}): {row.get('task', '')[:60]}"
    if table == "reminders":
        rep = f", repeats {row['recurrence']}" if row.get("recurrence") else ""
        return f"reminder: {row.get('text', '')[:60]} at {row.get('due_at', '')}{rep}"
    if table == "contacts":
        return f"contact: {row.get('name', '')}"
    return f"memory: {row.get('fact', '')[:60]}"


def run_import(path: str) -> int:
    from core.backup import PLAIN_WARNING, apply_import, load_export, plan_import, TABLES
    from core.memory import Memory

    try:
        data = load_export(path)
    except ValueError as e:
        print(f"✗ {e}")
        return 1
    memory = Memory()
    plan = plan_import(memory, data)
    total = sum(len(plan["new"][k]) for k in TABLES)
    for table in TABLES:
        rows = plan["new"][table]
        print(f"  {len(rows)} {table} to add" + (f" ({plan['skipped'][table]} already present, skipped)" if plan["skipped"][table] else ""))
        for row in rows:
            print(f"    - {_item_line(table, row)}")
    if not total:
        print("Nothing new to add; nothing was changed.")
        return 0
    print(PLAIN_WARNING)
    try:
        answer = input("Add these items now? Type yes to continue: ").strip().lower()
    except EOFError:
        answer = ""
    if answer not in ("yes", "y"):
        print("Cancelled; nothing was changed.")
        return 0
    added = apply_import(memory, plan)
    print("Added: " + ", ".join(f"{n} {k}" for k, n in added.items()) + ".")
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):         # an old console code page must not crash on "₹" or "नमस्ते"
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Radheya: control your PC by voice, with any AI model")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cli", action="store_true", help="terminal mode")
    mode.add_argument("--serve", action="store_true", help="web version: use the assistant in a browser")
    mode.add_argument("--check", action="store_true", help="run diagnostics")
    mode.add_argument("--export", nargs="?", const=os.path.join("backup", "radheya-backup.json"), metavar="FILE",
                      help="export notes, to-dos, reminders, contacts and memories to a JSON file (default: backup/radheya-backup.json)")
    mode.add_argument("--import", dest="import_file", metavar="FILE",
                      help="import a Radheya backup after showing what will be added and asking")
    parser.add_argument("--voice", action="store_true", help="speak replies in terminal mode")
    parser.add_argument("--host", help="address for --serve (default 127.0.0.1 = this PC only)")
    parser.add_argument("--port", type=int, help="port for --serve (default 8080)")
    parser.add_argument("--pc-control", action="store_true", help="let the web version control this PC")
    args = parser.parse_args()
    if args.check:
        return run_check()
    if args.export is not None:
        return run_export(args.export)
    if args.import_file:
        return run_import(args.import_file)
    if args.cli:
        return run_cli(args.voice)
    if args.serve:
        try:
            from server.app import serve
        except ImportError as e:
            print(f"The web version needs extra packages ({e}). Run:  pip install -r requirements-server.txt")
            return 1
        return serve(host=args.host, port=args.port, pc_control=args.pc_control or None)
    return run_gui()


if __name__ == "__main__":
    multiprocessing.freeze_support()   # needed for the speech worker process on Windows
    sys.exit(main())
