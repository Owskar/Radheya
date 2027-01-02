"""Export and import of the user's data: one versioned JSON file, checked before anything changes."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import helpers  # noqa: F401  (keeps tests away from real data)
from core.backup import TABLES, apply_import, collect, load_export, plan_import, validate, write_export
from core.memory import Memory


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.m = Memory(":memory:")
        self.m.add_note("Take the medicine", "Health")
        self.m.add_todo("Pay electricity bill", due="2026-12-31", priority="high")
        done = self.m.add_todo("Buy milk")
        self.m.set_todo_done(done, True)
        self.due = (datetime.now().replace(hour=10, minute=0, second=0, microsecond=0) + timedelta(days=2))
        self.m.add_reminder("Call mom", self.due, recurrence="weekly")
        self.m.upsert_contact("Ritesh Kumar", email="ritesh@example.com", phone="9876543210")
        self.m.remember("User likes tea", "general")
        self.m.set_setting("theme", "dark")
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_export_writes_json_and_markdown_without_secrets(self):
        path = self.dir / "backup.json"
        counts = write_export(self.m, path)
        self.assertEqual(counts, {"notes": 1, "todos": 2, "reminders": 1, "contacts": 1, "memories": 1})
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        self.assertEqual(data["version"], 1)
        self.assertNotIn("theme", text.lower())
        self.assertNotIn("dark", text)
        self.assertNotIn("settings", data)
        for table in TABLES:
            self.assertIn(table, data)
        self.assertIn("Take the medicine", (self.dir / "notes.md").read_text(encoding="utf-8"))
        self.assertIn("- [x] Buy milk", (self.dir / "todos.md").read_text(encoding="utf-8"))

    def test_import_into_empty_database_copies_everything(self):
        data = collect(self.m)
        empty = Memory(":memory:")
        plan = plan_import(empty, data)
        self.assertEqual({k: len(plan["new"][k]) for k in TABLES},
                         {"notes": 1, "todos": 2, "reminders": 1, "contacts": 1, "memories": 1})
        added = apply_import(empty, plan)
        self.assertEqual(added, {"notes": 1, "todos": 2, "reminders": 1, "contacts": 1, "memories": 1})
        again = collect(empty)
        self.assertEqual(again["notes"], data["notes"])
        self.assertEqual(again["todos"], data["todos"])
        self.assertEqual(again["reminders"], data["reminders"])
        self.assertEqual(again["contacts"], data["contacts"])
        self.assertEqual(again["memories"], data["memories"])
        self.assertEqual(empty.get_setting("theme"), "dark")       # settings are not imported either
        self.assertIn("Pay electricity bill", empty.list_todos(include_done=False)[0]["task"])

    def test_second_import_skips_existing_items_and_never_overwrites(self):
        data = collect(self.m)
        plan = plan_import(self.m, data)
        self.assertEqual({k: len(plan["new"][k]) for k in TABLES},
                         {k: 0 for k in TABLES})
        self.assertEqual(plan["skipped"], {k: len(data[k]) for k in TABLES})
        # A different email for an existing contact name is not overwritten
        changed = json.loads(json.dumps(data))
        changed["contacts"][0]["email"] = "new@example.com"
        changed["notes"].append({"title": "Second", "content": "New note", "created_at": ""})
        plan = plan_import(self.m, changed)
        self.assertEqual(len(plan["new"]["contacts"]), 0)
        self.assertEqual(len(plan["new"]["notes"]), 1)
        apply_import(self.m, plan)
        self.assertEqual(self.m.list_contacts()[0]["email"], "ritesh@example.com")
        self.assertEqual(len(self.m.list_notes()), 2)

    def _write(self, name, data):
        path = self.dir / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_export_refuses_to_overwrite_existing_files(self):
        path = self.dir / "backup.json"
        write_export(self.m, path)
        (self.dir / "notes.md").write_text("my own notes", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            write_export(self.m, path)
        self.assertEqual((self.dir / "notes.md").read_text(encoding="utf-8"), "my own notes")
        write_export(self.m, path, overwrite=True)
        self.assertIn("Take the medicine", (self.dir / "notes.md").read_text(encoding="utf-8"))

    def test_valid_recurrences_pass_and_damaged_ones_fail(self):
        from core.backup import valid_recurrence
        for ok in ("", "daily", "weekly", "hourly", "weekdays", "monthly", "yearly", "days:5,6",
                   "monthly:31", "yearly:29", "every:90", "months:3:31", "years:2:29"):
            self.assertTrue(valid_recurrence(ok), ok)
        for bad in ("every:abc", "every:0", "days:9", "monthly:0", "daily:2", "weekends",
                    "months:0:15", "years:2", "months:3:32", "years:2:0", "months:3:1:1"):
            self.assertFalse(valid_recurrence(bad), bad)

    def test_damaged_or_unknown_files_change_nothing(self):
        bad_json = self.dir / "bad.json"
        bad_json.write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_export(bad_json)
        bad_version = self.dir / "v9.json"
        bad_version.write_text(json.dumps({"version": 99, "notes": []}), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_export(bad_version)
        self.assertNotEqual(validate({"version": 1, "notes": "oops"}), "")
        self.assertNotEqual(validate({"version": 1, "notes": [{"title": "no content"}]}), "")
        self.assertNotEqual(validate({"version": 1, "reminders": [{"text": "x", "due_at": "soon"}]}), "")
        with self.assertRaises(ValueError):
            load_export(self.dir / "missing.json")
        bad_repeat = collect(self.m)
        bad_repeat["reminders"][0]["recurrence"] = "every:abc"
        self.assertNotEqual(validate(bad_repeat), "")
        with self.assertRaises(ValueError):
            load_export(self._write("bad-repeat.json", bad_repeat))
        before = collect(self.m)
        self.assertEqual(plan_import(self.m, before)["new"]["notes"], [])

    def test_damaged_values_are_refused(self):
        tz = {"version": 1, "reminders": [{"text": "x", "due_at": "2026-01-01T09:00:00+05:30"}]}
        self.assertNotEqual(validate(tz), "")
        huge = {"version": 1, "reminders": [{"text": "x", "due_at": "2026-01-01 09:00:00", "recurrence": "every:999999999999999999999"}]}
        self.assertNotEqual(validate(huge), "")
        self.assertEqual(validate({"version": 1, "reminders": [{"text": "x", "due_at": "2026-01-01T09:00:00", "recurrence": "every:60"}]}), "")
        null_email = {"version": 1, "contacts": [{"name": "Asha", "email": None}]}
        self.assertNotEqual(validate(null_email), "")
        with self.assertRaises(ValueError):
            load_export(self._write("null-email.json", null_email))
        before = collect(self.m)
        self.assertEqual(plan_import(self.m, before)["new"]["notes"], [])


if __name__ == "__main__":
    unittest.main()
