"""Export and import the user's own data (notes, to-dos, reminders, contacts, memories).

The export is one JSON file with a version number. API keys, e-mail passwords and the
web sign-in token live in settings/.env and are never included. The file is plain text
and not encrypted: whoever has it can read the user's personal data.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

VERSION = 1
MAX_REPEAT_SECONDS = 10 * 365 * 86400        # "every:" up to ten years
TABLES = ("notes", "todos", "reminders", "contacts", "memories")
NOTE_FIELDS = ("title", "content", "created_at")
TODO_FIELDS = ("task", "due", "priority", "done", "done_at", "created_at")
REMINDER_FIELDS = ("text", "due_at", "recurrence", "created_at")
CONTACT_FIELDS = ("name", "email", "phone", "notes", "created_at")
MEMORY_FIELDS = ("fact", "category", "created_at")
PLAIN_WARNING = "This file contains your personal data in plain text. It is not encrypted; keep it somewhere safe."


def collect(memory) -> dict:
    """Everything worth moving to another computer, and nothing secret."""
    return {
        "version": VERSION,
        "exported_at": datetime.now().replace(microsecond=0).isoformat(sep=" "),
        "notes": [{k: n.get(k, "") for k in NOTE_FIELDS} for n in reversed(memory.list_notes())],
        "todos": [{k: t.get(k, "") for k in TODO_FIELDS} for t in memory.list_todos(include_done=True)],
        "reminders": [{k: r.get(k, "") for k in REMINDER_FIELDS} for r in memory.list_reminders()],
        "contacts": [{k: c.get(k, "") for k in CONTACT_FIELDS} for c in memory.list_contacts()],
        "memories": [{k: m.get(k, "") for k in MEMORY_FIELDS} for m in memory.list_memories()],
    }


def _notes_markdown(data: dict) -> str:
    parts = [f"# Notes\n"]
    for n in data.get("notes", []):
        parts.append(f"\n## {n.get('title') or 'Untitled'}\n\n{n.get('content', '')}\n")
    return "".join(parts)


def _todos_markdown(data: dict) -> str:
    lines = ["# To-dos\n"]
    for t in data.get("todos", []):
        mark = "x" if t.get("done") else " "
        due = f" (due {t['due']})" if t.get("due") else ""
        lines.append(f"- [{mark}] {t.get('task', '')}{due}\n")
    return "".join(lines)


def export_targets(json_path: str | Path, markdown: bool = True) -> list[Path]:
    """The files an export writes; the caller can ask before overwriting any of them."""
    path = Path(json_path)
    return [path] + ([path.with_name("notes.md"), path.with_name("todos.md")] if markdown else [])


def write_export(memory, json_path: str | Path, markdown: bool = True, overwrite: bool = False) -> dict:
    """Write the JSON export (and readable notes/todos Markdown next to it). Returns item counts.
    Raises FileExistsError when a target exists and overwrite is false."""
    path = Path(json_path)
    existing = [p for p in export_targets(path, markdown) if p.exists()]
    if existing and not overwrite:
        raise FileExistsError(", ".join(p.name for p in existing))
    data = collect(memory)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if markdown:
        path.with_name("notes.md").write_text(_notes_markdown(data), encoding="utf-8")
        path.with_name("todos.md").write_text(_todos_markdown(data), encoding="utf-8")
    return {key: len(data[key]) for key in TABLES}


def valid_recurrence(value) -> bool:
    """True for the repeat values the scheduler understands: '', daily, weekly, hourly, weekdays,
    monthly, yearly, day:0-6, days:0-6,..., monthly:1-31, yearly:1-31,
    months:<count>:<day>, years:<count>:<day>, every:<seconds>=60."""
    if value in ("", "daily", "weekly", "hourly", "weekdays", "monthly", "yearly"):
        return True
    if not isinstance(value, str):
        return False
    if value.startswith("day:"):
        return value[4:] in tuple("0123456")
    if value.startswith("days:"):
        parts = value[5:].split(",")
        return bool(parts) and all(p in tuple("0123456") for p in parts)
    if value.startswith(("months:", "years:")):
        unit, _, rest = value.partition(":")
        count, _, day = rest.partition(":")
        return (count.isdecimal() and len(count) <= 3 and 1 <= int(count) <= (120 if unit == "months" else 10)
                and day.isdecimal() and len(day) <= 2 and 1 <= int(day) <= 31)
    if value.startswith("monthly:"):
        rest = value[8:]
        return rest.isdigit() and 1 <= int(rest) <= 31
    if value.startswith("yearly:"):
        rest = value[7:]
        return rest.isdigit() and 1 <= int(rest) <= 31
    if value.startswith("every:"):
        rest = value[6:]
        return rest.isdigit() and 60 <= int(rest) <= MAX_REPEAT_SECONDS
    return False


def validate(data) -> str:
    """Return '' when `data` looks like a supported backup, otherwise a readable problem."""
    if not isinstance(data, dict):
        return "That file is not a Radheya backup."
    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        return "That file has no backup version number."
    if version != VERSION:
        return f"Unsupported backup version {version}; this app reads version {VERSION}."
    for table in TABLES:
        rows = data.get(table, [])
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            return f"The '{table}' section is damaged."
    required = {"notes": ("content",), "todos": ("task",), "reminders": ("text", "due_at"),
                "contacts": ("name",), "memories": ("fact",)}
    for table, fields in required.items():
        for row in data.get(table, []):
            if any(not isinstance(row.get(f), str) or not row.get(f).strip() for f in fields):
                return f"A '{table}' entry is missing its required text."
    text_fields = {
        "notes": ("title", "content", "created_at"),
        "todos": ("task", "due", "priority", "done_at", "created_at"),
        "reminders": ("text", "due_at", "recurrence", "created_at"),
        "contacts": ("name", "email", "phone", "notes", "created_at"),
        "memories": ("fact", "category", "created_at"),
    }
    for table, fields in text_fields.items():
        for row in data.get(table, []):
            for field in fields:
                value = row.get(field, "")
                if value is not None and not isinstance(value, str):
                    return f"A '{table}' entry has a damaged '{field}' value."
    for row in data.get("contacts", []):
        for field in ("email", "phone", "notes"):
            if field in row and not isinstance(row[field], str):
                return f"A 'contacts' entry has a damaged '{field}' value."
    for row in data.get("todos", []):
        done = row.get("done", False)
        if not isinstance(done, (bool, int)):
            return "A to-do in the file has a damaged 'done' value."
    for row in data.get("reminders", []):
        try:
            due = datetime.fromisoformat(str(row.get("due_at", "")))
        except ValueError:
            return "A reminder in the file has an invalid date."
        if due.tzinfo is not None and due.utcoffset() is not None:
            return "A reminder in the file has a date with a time zone; use local time without an offset."
        recurrence = row.get("recurrence", "")
        if not valid_recurrence(recurrence):
            return f"A reminder in the file has an invalid repeat setting '{recurrence}'."
    return ""


def _key(table: str, row: dict) -> tuple:
    if table == "notes":
        return (str(row.get("title", "")), str(row.get("content", "")))
    if table == "todos":
        return (str(row.get("task", "")), str(row.get("due", "")), str(row.get("priority", "normal")), bool(row.get("done")))
    if table == "reminders":
        return (str(row.get("text", "")), str(row.get("due_at", "")), str(row.get("recurrence", "")))
    if table == "contacts":
        return str(row.get("name", "")).strip().lower(),
    return str(row.get("fact", "")).strip().lower(),


def _existing(memory, table: str) -> set:
    if table == "notes":
        rows = memory.list_notes()
    elif table == "todos":
        rows = memory.list_todos(include_done=True)
    elif table == "reminders":
        rows = memory.list_reminders()
    elif table == "contacts":
        rows = memory.list_contacts()
    else:
        rows = memory.list_memories()
    return {_key(table, row) for row in rows}


def plan_import(memory, data: dict) -> dict:
    """What would be added, without changing anything. Existing items are never overwritten or duplicated."""
    plan = {"new": {}, "skipped": {}}
    for table in TABLES:
        have = _existing(memory, table)
        fresh = []
        skipped = 0
        for row in data.get(table, []):
            key = _key(table, row)
            if key in have:
                skipped += 1
                continue
            have.add(key)
            fresh.append({k: row.get(k, "") for k in {"notes": NOTE_FIELDS, "todos": TODO_FIELDS, "reminders": REMINDER_FIELDS,
                                                      "contacts": CONTACT_FIELDS, "memories": MEMORY_FIELDS}[table]})
        plan["new"][table] = fresh
        plan["skipped"][table] = skipped
    return plan


def apply_import(memory, plan: dict) -> dict:
    """Add the planned items. Returns how many were added per table."""
    added = {}
    for table in TABLES:
        rows = plan["new"].get(table, [])
        for row in rows:
            if table == "notes":
                memory.add_note(row.get("content", ""), row.get("title", ""))
            elif table == "todos":
                tid = memory.add_todo(row.get("task", ""), row.get("due", ""), row.get("priority") or "normal")
                if row.get("done"):
                    memory.set_todo_done(tid, True)
            elif table == "reminders":
                memory.add_reminder(row.get("text", ""), datetime.fromisoformat(row["due_at"]), row.get("recurrence", ""))
            elif table == "contacts":
                memory.upsert_contact(row.get("name", ""), row.get("email", ""), row.get("phone", ""), row.get("notes", ""))
            elif table == "memories":
                memory.remember(row.get("fact", ""), row.get("category") or "general")
        added[table] = len(rows)
    return added


def load_export(path: str | Path) -> dict:
    """Read a backup file and check it. Raises ValueError with a readable message when it is unusable."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"Could not read the backup: {e}") from e
    except json.JSONDecodeError:
        raise ValueError("That file is not valid JSON; nothing was changed.") from None
    problem = validate(data)
    if problem:
        raise ValueError(problem)
    return data
