"""Productivity tools: reminders/alarms/timers, notes, to-dos, long-term memory,
contacts and e-mail."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from core.memory import forget_all_requested, matching
from core.timeparse import (describe, describe_recurrence, duration_text, next_occurrence, parse_duration,
                            parse_when, reminder_times, shift_when, start_recurrence)
from core.tools import P, ToolResult, tool
from services.email_service import EMAIL_RE

_TIMER = "Timer finished"
_REPEATS = ["daily", "weekdays", "weekly", "monthly", "yearly", "hourly"]


# ---------------------------------------------------------------- reminders
@tool("set_reminder",
      "Set a reminder / alarm. Give 'when' in natural language ('in 20 minutes', 'tomorrow at 9am', "
      "'every day at 8pm') OR as ISO 'YYYY-MM-DD HH:MM' computed from the current time.",
      {"text": P("string", "What to remind about"), "when": P("string", "When (natural language or ISO)"),
       "repeat": P("string", "Only for reminders that repeat; leave it out otherwise", enum=_REPEATS)},
      ["text", "when"], category="productivity")
def set_reminder(ctx, text: str, when: str, repeat: str = ""):
    now = datetime.now()
    schedules = []
    for phrase in reminder_times(when):
        due, recurrence = parse_when(phrase, now)
        if not due:
            return f"I couldn't understand the time '{when}'. Try 'in 10 minutes' or 'tomorrow at 9 am'."
        if repeat and not recurrence:
            due, recurrence = start_recurrence(due, repeat)
        if due < now - timedelta(minutes=1):
            if not recurrence:
                return f"That time ({due:%d %b %H:%M}) is in the past. When should I remind you?"
            due = next_occurrence(due, recurrence, now)
        if (due, recurrence) not in schedules:
            schedules.append((due, recurrence))

    messages = []
    for due, recurrence in schedules:
        rid = ctx.memory.add_reminder(text.strip() or "Reminder", due, recurrence)
        rep = f", repeating {describe_recurrence(recurrence)}" if recurrence else ""
        messages.append(f"Reminder #{rid} set: '{text}' {describe(due)}{rep}.")
    ctx.emit("data_changed", table="reminders")
    return " ".join(messages)


@tool("set_timer", "Start a countdown timer.",
      {"duration": P("string", "e.g. '5 minutes', '1 hour 30 minutes'"), "label": P("string", "Optional label")},
      ["duration"], category="productivity")
def set_timer(ctx, duration: str, label: str = ""):
    secs = parse_duration(duration) or (int(duration) * 60 if str(duration).isdigit() else None)
    if not secs:
        return f"How long should the timer be? I didn't understand '{duration}'."
    if secs > 30 * 86400:
        return "That's too long for a timer. Set a reminder with a date instead."
    ctx.memory.add_reminder(f"{_TIMER}: {label or duration_text(secs)}", datetime.now() + timedelta(seconds=secs))
    ctx.emit("data_changed", table="reminders")
    return f"Timer set for {duration_text(secs)}{f' ({label})' if label else ''}."


@tool("list_reminders", "List upcoming reminders, alarms and timers.", category="productivity")
def list_reminders(ctx):
    rows = ctx.memory.list_reminders(include_failed=True)
    if not rows:
        return "You have no upcoming reminders."
    lines = []
    for r in rows:
        if r["status"] == "failed":
            lines.append(f"#{r['id']} {r['text']} — delivery failed")
            continue
        due = datetime.fromisoformat(r["due_at"])
        if r["text"].startswith(_TIMER):
            left = duration_text(max(1, round((due - datetime.now()).total_seconds())))
            lines.append(f"#{r['id']} Timer{r['text'][len(_TIMER):]} — {left} left")
            continue
        rep = f" ({describe_recurrence(r['recurrence'])})" if r["recurrence"] else ""
        lines.append(f"#{r['id']} {r['text']} — {describe(due)}{rep}")
    return f"You have {len(rows)} reminder{'s' * (len(rows) != 1)}:\n" + "\n".join(lines)


@tool("cancel_reminder", "Cancel a reminder, alarm or timer.",
      {"which": P("string", "Its number, words from its text, 'timer' (one timer), 'timers' (every timer only), "
                            "'last' (newest) or 'all' (everything)")}, ["which"], category="productivity")
def cancel_reminder(ctx, which: str):
    key = which.strip().lower().lstrip("#")
    # A failed occurrence must not obscure the active series when cancelling by name.
    rows = ctx.memory.list_reminders(include_failed=key.isdigit() or key in ("all", "everything", "timers"))
    if key.isdigit():
        found = [r for r in rows if r["id"] == int(key)]
    elif key in ("all", "everything"):
        found = rows
    elif key in ("last", "it", "that", "latest"):
        found = sorted(rows, key=lambda r: r["id"])[-1:]
    elif key in ("timer", "timers"):
        found = [r for r in rows if r["text"].startswith(_TIMER)]
    else:
        found = matching(rows, "text", key)
    if not found:
        if key == "timers":
            return "You have no timers."
        return f"I found no reminder for '{which}'." if rows else "You have no upcoming reminders."
    if len(found) > 1 and key not in ("all", "everything", "timers"):
        return "Which one should I cancel? " + "; ".join(f"#{r['id']} {r['text']}" for r in found[:6])
    for r in found:
        ctx.memory.update_reminder(r["id"], status="cancelled")
    ctx.emit("data_changed", table="reminders")
    noun = "timers" if key == "timers" else "reminders"
    return f"Cancelled '{found[0]['text']}'." if len(found) == 1 else f"Cancelled {len(found)} {noun}."


@tool("change_reminder", "Move a reminder or alarm to another time (number or words from its text). "
      "For a repeating reminder the next occurrence moves and all later ones follow it; the repeat stays the same.",
      {"which": P("string", "Its number or words from its text"),
       "when": P("string", "New time, e.g. '5 pm', 'tomorrow at 9', 'in 1 hour'"),
       "delay": P("string", "Time to add instead, e.g. '1 hour' (postpone)")}, ["which"], category="productivity")
def change_reminder(ctx, which: str, when: str = "", delay: str = ""):
    rows = ctx.memory.list_reminders()
    key = str(which).strip().lower().lstrip("#")
    if key in ("", "the", "my", "this"):
        found = rows[:1] if len(rows) == 1 else rows
    elif key.isdigit():
        found = [r for r in rows if r["id"] == int(key)]
    else:
        found = matching(rows, "text", key)
    if not found:
        return f"I found no reminder for '{which}'." if rows else "You have no upcoming reminders."
    if len(found) > 1:
        return "Which one should I change? " + "; ".join(f"#{r['id']} {r['text']}" for r in found[:6])
    r = found[0]
    now = datetime.now().replace(microsecond=0)
    current = datetime.fromisoformat(r["due_at"])
    if delay:
        secs = parse_duration(delay)
        if not secs:
            return f"I didn't understand '{delay}'. Try '1 hour' or '30 minutes'."
        new = (current if current > now else now) + timedelta(seconds=secs)
    else:
        new = shift_when(when, current, now)
        if not new:
            return f"I couldn't understand the time '{when}'. Try '5 pm' or 'tomorrow at 9'."
    if new <= now:
        return f"That time ({describe(new, now)}) is in the past. When should I remind you instead?"
    recurrence = r.get("recurrence") or ""
    changes = {"due_at": new.replace(microsecond=0).isoformat(sep=" ")}
    # A time-only edit in a short month must keep the original day.
    if new.date() != current.date() and recurrence.startswith(("monthly:", "months:", "years:")):
        recurrence = f"{recurrence.rsplit(':', 1)[0]}:{new.day}"
        changes["recurrence"] = recurrence
    ctx.memory.update_reminder(r["id"], **changes)
    ctx.emit("data_changed", table="reminders")
    rep = f" ({describe_recurrence(recurrence)})" if recurrence else ""
    return f"Moved reminder #{r['id']} '{r['text']}' to {describe(new, now)}{rep}."


@tool("snooze_reminder", "Snooze the reminder that just went off.",
      {"minutes": P("integer", "Minutes to snooze (default 10)")}, category="productivity")
def snooze_reminder(ctx, minutes: int = 10):
    last = ctx.scheduler.last_fired
    if not last:
        return "No reminder has gone off yet."
    minutes = max(1, min(int(minutes or 10), 7 * 24 * 60))
    ctx.memory.add_reminder(last["text"], datetime.now() + timedelta(minutes=minutes))
    ctx.emit("data_changed", table="reminders")
    return f"Snoozed '{last['text']}' for {duration_text(minutes * 60)}."


# --------------------------------------------------------------------- notes
@tool("add_note", "Save a note.", {"content": P("string", "Note text"), "title": P("string", "Optional title")},
      ["content"], category="productivity")
def add_note(ctx, content: str, title: str = ""):
    nid = ctx.memory.add_note(content, title)
    ctx.emit("data_changed", table="notes")
    return f"Note #{nid} saved."


@tool("list_notes", "Show saved notes, optionally filtered by a word.",
      {"search": P("string", "Optional search text")}, category="productivity")
def list_notes(ctx, search: str = ""):
    notes = ctx.memory.list_notes(search)
    if not notes:
        return "No notes found."
    shown = notes[:15]
    header = "Your notes" if len(notes) <= 15 else f"Your notes ({len(shown)} of {len(notes)} shown)"
    text = header + ":\n" + "\n".join(f"#{n['id']} {n['content'][:120]}" for n in shown)
    if len(notes) > 15:
        text += f"\n{len(notes) - len(shown)} older notes are not shown. Search for a word to find them."
    return text


@tool("delete_note", "Delete a note by number.", {"note_id": P("integer", "Note number")}, ["note_id"], category="productivity")
def delete_note(ctx, note_id: int):
    n = ctx.memory.delete_note(int(note_id))
    ctx.emit("data_changed", table="notes")
    return "Note deleted." if n else f"There's no note #{note_id}."


# --------------------------------------------------------------------- to-dos
@tool("add_todo", "Add a task to the to-do list.",
      {"task": P("string", "Task"), "due": P("string", "Optional due date text"),
       "priority": P("string", "low, normal, high", enum=["low", "normal", "high"])}, ["task"], category="productivity")
def add_todo(ctx, task: str, due: str = "", priority: str = "normal"):
    tid = ctx.memory.add_todo(task, due, priority or "normal")
    ctx.emit("data_changed", table="todos")
    return f"Added to your to-do list (#{tid}): {task}"


@tool("list_todos", "Show the to-do list.", {"include_done": P("boolean", "Include completed tasks")}, category="productivity")
def list_todos(ctx, include_done: bool = False):
    todos = ctx.memory.list_todos(bool(include_done))
    if not todos:
        return "Your to-do list is empty. 🎉"
    lines = [f"#{t['id']} {'✔ ' if t['done'] else ''}{t['task']}"
             f"{' (high priority)' if t['priority'] == 'high' else ''}{' — due ' + t['due'] if t['due'] else ''}"
             for t in todos]
    return f"{len(todos)} task{'s' * (len(todos) != 1)}:\n" + "\n".join(lines)


def _which_one(rows: list[dict], key: str) -> ToolResult:
    choices = "; ".join(f"#{r['id']} {r[key]}" for r in rows[:6])
    return ToolResult(f"Which one do you mean? {choices}", final=True)


@tool("complete_todo", "Mark a to-do as done (number or words from the task).",
      {"which": P("string", "Task number or text")}, ["which"], category="productivity")
def complete_todo(ctx, which: str):
    t = ctx.memory.complete_todo(which)
    if not t:
        found = ctx.memory.match_todos(which)
        return _which_one(found, "task") if len(found) > 1 else f"No open task matches '{which}'."
    ctx.emit("data_changed", table="todos")
    return f"Marked done: {t['task']}"


@tool("delete_todo", "Remove a to-do (number or words).", {"which": P("string", "Task number or text")},
      ["which"], category="productivity")
def delete_todo(ctx, which: str):
    t = ctx.memory.delete_todo(which)
    if not t:
        found = ctx.memory.match_todos(which)
        return _which_one(found, "task") if len(found) > 1 else f"No task matches '{which}'."
    ctx.emit("data_changed", table="todos")
    return f"Removed: {t['task']}"


# -------------------------------------------------------------- long memory
@tool("remember", "Store a long-term fact about the user (preferences, birthdays, projects…) so it's "
      "remembered in every future conversation.",
      {"fact": P("string", "The fact, written in third person e.g. 'User's sister is Priya'")}, ["fact"], category="memory",
      acts=True, summary=lambda a: f"remember this: {a.get('fact')}")
def remember(ctx, fact: str):
    ctx.memory.remember(fact)
    ctx.emit("data_changed", table="memories")
    return f"I'll remember that: {fact}"


@tool("recall_memories", "List everything remembered about the user.", category="memory")
def recall_memories(ctx):
    mems = ctx.memory.list_memories()
    if not mems:
        return "I don't have any saved memories yet. Say 'remember that …'."
    return "Here's what I remember:\n" + "\n".join(f"#{m['id']} {m['fact']}" for m in mems)


@tool("forget", "Delete remembered facts by number, matching words, or 'everything'.",
      {"what": P("string", "Memory id, text, or 'everything'")}, ["what"], category="memory",
      confirm=lambda a: forget_all_requested(str(a.get("what", ""))), acts=True,
      summary=lambda a: "delete ALL saved memories" if forget_all_requested(str(a.get("what", ""))) else f"forget {a.get('what')}")
def forget(ctx, what: str):
    everything = forget_all_requested(what)
    found = ctx.memory.list_memories() if everything else ctx.memory.find_memories(what)
    if len(found) > 1 and not everything:
        return _which_one(found, "fact")
    if not found or not ctx.memory.forget(what if everything else found[0]["id"]):
        return f"I have nothing saved about '{what}'."
    gone = [m["fact"] for m in found]
    ctx.emit("data_changed", table="memories")
    return f"Forgotten: {'; '.join(gone)}" if len(gone) <= 3 else f"Forgot {len(gone)} things."


@tool("search_history", "Search previous conversations for a word or phrase.",
      {"text": P("string", "Text to look for")}, ["text"], category="memory")
def search_history(ctx, text: str):
    rows = ctx.memory.search_history(text)
    if not rows:
        return f"Nothing about '{text}' in our past conversations."
    return ToolResult("Found in earlier chats:\n" + "\n".join(
        f"- [{r['created_at'][:16]}] {r['role']}: {r['content'][:140]}" for r in rows), untrusted=any(r["untrusted"] for r in rows))


# ------------------------------------------------------------------ contacts
@tool("add_contact", "Add or update a contact (name with e-mail and/or phone).",
      {"name": P("string", "Full name"), "email": P("string", "E-mail address"), "phone": P("string", "Phone number"),
       "notes": P("string", "Optional notes")}, ["name"], category="contacts", acts=True,
      summary=lambda a: f"save the contact {a.get('name')} ({', '.join(a[k] for k in ('email', 'phone') if a.get(k))})")
def add_contact(ctx, name: str, email: str = "", phone: str = "", notes: str = ""):
    if not email and not phone:
        return f"What's {name}'s e-mail address or phone number?"
    if email and not EMAIL_RE.match(email):
        return ToolResult(f"'{email}' doesn't look like an e-mail address. Could you spell it?", ok=False)
    if phone and not 5 <= len(re.sub(r"\D", "", phone)) <= 15:
        return ToolResult(f"'{phone}' doesn't look like a phone number.", ok=False)
    name = name.strip().title() if name.islower() else name.strip()
    ctx.memory.upsert_contact(name, email, phone, notes)
    ctx.emit("data_changed", table="contacts")
    bits = ", ".join(b for b in (email, phone) if b)
    return f"Saved contact {name} ({bits})."


@tool("find_contact", "Look up a contact's details.", {"name": P("string", "Name")}, ["name"], category="contacts")
def find_contact(ctx, name: str):
    found = ctx.memory.match_contacts(name)
    if not found:
        return f"No contact called {name}."
    return "\n".join(f"{c['name']}: e-mail {c['email'] or '—'}, phone {c['phone'] or '—'}" for c in found[:5])


@tool("list_contacts", "List all saved contacts.", category="contacts")
def list_contacts(ctx):
    cs = ctx.memory.list_contacts()
    if not cs:
        return "No contacts yet. Say 'add contact Ritesh with email ritesh@example.com'."
    return "\n".join(f"- {c['name']}: {c['email'] or '—'} {c['phone'] or ''}" for c in cs)


def _one_contact(ctx, args: dict) -> "dict | ToolResult":
    found = ctx.memory.match_contacts(args["name"])
    if not found:
        return ToolResult(f"No contact called {args['name']}.", ok=False)
    if len(found) > 1:
        return ToolResult(f"Which one do you mean: {', '.join(c['name'] for c in found[:5])}?", ok=False)
    return {"name": found[0]["name"]}


@tool("delete_contact", "Delete a contact.", {"name": P("string", "Name")}, ["name"], category="contacts",
      confirm=True, acts=True, prepare=_one_contact, summary=lambda a: f"delete the contact {a.get('name')}")
def delete_contact(ctx, name: str):
    n = ctx.memory.delete_contact(name)
    ctx.emit("data_changed", table="contacts")
    return f"Deleted {name}." if n else f"No contact called {name}."


# --------------------------------------------------------------------- email
def _email_summary(a: dict) -> str:
    return "send this e-mail:\n" + a.get("_preview", f"To {a.get('to')}: {a.get('subject')}")


def _email_ready(ctx, args: dict) -> "dict | ToolResult":
    """Find out what will really be sent, and to whom, before asking the user."""
    files = []
    for a in args.get("attachments") or []:
        if re.search(r"\b(latest|last|the)\b.*screenshot|^screenshot$", str(a), re.I):
            from services.system import latest_screenshot

            a = latest_screenshot()
            if not a:
                return ToolResult("There is no screenshot yet. Say 'take a screenshot' first.", ok=False)
        files.append(str(a))
    if files and not ctx.desktop:
        return ToolResult("I can only attach files in the desktop app.", ok=False)
    problem = ctx.email.check(args["to"], args.get("cc", ""), files)
    if problem:
        return ToolResult(problem, ok=False)
    args = {**args, "attachments": files}
    args["_preview"] = ctx.email.preview(args["to"], args["subject"], args["body"], args.get("cc", ""), files)
    people = [re.sub(r"\s*<.*", "", label) for label in ctx.email.resolve(args["to"]).labels]
    args["_speak"] = f"It's to {' and '.join(people)}, about {args['subject']}."
    return args


@tool("send_email",
      "Send an e-mail. 'to' may be contact names or addresses (comma separated). Write a complete, polite subject "
      "and body yourself from the user's intent; sign with the user's name if known.",
      {"to": P("string", "Recipient name(s) or address(es)"), "subject": P("string", "Subject line"),
       "body": P("string", "Full e-mail body"), "cc": P("string", "Optional CC"),
       "attachments": P("array", "File paths to attach; use 'latest screenshot' for the last screenshot")},
      ["to", "subject", "body"], category="communication", confirm=True, acts=True, prepare=_email_ready,
      summary=_email_summary)
def send_email(ctx, to: str, subject: str, body: str, cc: str = "", attachments: list | None = None):
    return ctx.email.send(to, subject, body, cc, attachments)


@tool("check_email", "Check the inbox: count and list the latest (unread) e-mails.",
      {"limit": P("integer", "How many to list"), "unread_only": P("boolean", "Only unread (default true)"),
       "search": P("string", "Optional text/sender to search for")}, category="communication", untrusted=True)
def check_email(ctx, limit: int = 5, unread_only: bool = True, search: str = ""):
    return ctx.email.check_inbox(limit, unread_only, search)


@tool("read_email", "Read the full text of e-mail number N from the last inbox check.",
      {"number": P("integer", "1 = newest")}, category="communication", untrusted=True)
def read_email(ctx, number: int = 1):
    return ctx.email.read(number)
