"""
Natural-language time parsing for reminders, alarms and timers (offline).

Understands e.g.
  "in 10 minutes", "in an hour and a half", "after 2 hrs 15 min", "10 minutes from now",
  "at 5 pm", "at 17:30", "half past 6", "at noon", "tomorrow at 9", "tonight", "in the evening",
  "on friday at 10am", "next week", "in 2 days at 5 pm", "on 25 december", "december 25 at 5pm",
  "on the 25th", "25/12/2026", ISO strings like "2026-12-25 09:00",
  "every day at 8 am", "every 30 minutes", "every weekday at 7", "every monday and thursday at 6 pm",
  "every month on the 5th", "every year on 3 march".

One scanner reads the text once and remembers which parts were about time. parse_when()
uses what it read; strip_time_phrases() removes those same parts, so the two always agree.
"""

from __future__ import annotations

import calendar
import re
from datetime import datetime, timedelta

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAY3 = [d[:3] for d in WEEKDAYS]
_MONTH3 = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_NUM_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "twenty five": 25, "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50, "sixty": 60, "ninety": 90,
    "a couple of": 2, "couple of": 2, "a few": 5, "few": 5,
}
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}

_NUM = r"(?:\d+(?:\.\d+)?|(?:" + "|".join(sorted(map(re.escape, _NUM_WORDS), key=len, reverse=True)) + r")\b)"
_UNIT = (r"(?:(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)\b"
         r"|(?:(?<=\d)|(?<=\d\s))[smhdw](?![a-z]))")        # "1h 30m", "1h30m"
_HALF = r"\s+and\s+a\s+half"
_PIECE = (rf"(?:half\s+(?:an?\s+)?(?:hour|minute|day)\b|(?:an?\s+)?quarter\s+(?:of\s+an?\s+)?hour\b"
          rf"|{_NUM}(?:{_HALF})?[\s-]*{_UNIT}(?:{_HALF}\b)?)")
_DURATION = rf"{_PIECE}(?:(?:\s*,\s*|\s+and\s+|\s*){_PIECE})*"
DURATION = _DURATION            # for other modules that need to spot "5 minutes" or "an hour and a half"

_DAY = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_DAY_SHORT = r"(?:mon|tues?|wed|thur?s?|fri|sat|sun)"
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_HOUR_WORD = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_AMPM = r"(?:a\.?\s?m\b\.?|p\.?\s?m\b\.?)"
_AT = r"(?:at|by|around|before|from|till|until|@)"

DEFAULT_HOUR = {"morning": 9, "noon": 12, "afternoon": 15, "evening": 18, "tonight": 20, "night": 21}


# ------------------------------------------------------------------ durations
def _number(token: str) -> float:
    token = re.sub(r"\s+", " ", token.strip().lower())
    return float(token) if token[:1].isdigit() else float(_NUM_WORDS.get(token, 0))


def parse_duration(text: str) -> int | None:
    """Total seconds in phrases like '1 hour and 30 minutes', 'half an hour', '1.5 hours', '1h 30m'."""
    total = 0.0
    for m in re.finditer(_PIECE, text or "", re.I):
        piece = m.group(0).lower()
        if piece.startswith("half"):
            total += _UNIT_SECONDS[re.search(r"hour|minute|day", piece).group()[0]] / 2
        elif "quarter" in piece:
            total += 900
        else:
            number = re.match(_NUM, piece, re.I).group(0)
            rest = piece[len(number):]
            unit = re.search(r"[a-z]+", re.sub(_HALF, " ", rest)).group()[0]
            total += (_number(number) + (0.5 if "half" in rest else 0)) * _UNIT_SECONDS[unit]
    return int(total) if total > 0 else None


# -------------------------------------------------------------------- scanner
class _Scan:
    """Text that gets used up: every part that was understood is blanked out and its place noted."""

    def __init__(self, text: str):
        self.left = text
        self.spans: list[tuple[int, int]] = []

    def take(self, pattern: str) -> re.Match | None:
        m = re.search(pattern, self.left, re.I)
        if m:
            self.spans.append(m.span())
            self.left = self.left[:m.start()] + " " * (m.end() - m.start()) + self.left[m.end():]
        return m


def _add_months(day: datetime, months: int, wanted: int | None = None) -> datetime:
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return day.replace(year=year, month=month, day=min(wanted or day.day, calendar.monthrange(year, month)[1]))


def _date(now: datetime, day: int, month: int | None = None, year: int | None = None) -> datetime | None:
    """The next such date. None when it does not exist (31 February)."""
    if year is not None and year < 100:
        year += 2000
    try:
        if month is None:                       # "on the 25th"
            for add in range(12):
                candidate = _add_months(now.replace(day=1), add)
                if day <= calendar.monthrange(candidate.year, candidate.month)[1]:
                    candidate = candidate.replace(day=day)
                    if candidate.date() >= now.date():
                        return candidate
            return None
        if year is not None:
            return now.replace(year=year, month=month, day=day)
        for y in range(now.year, now.year + 9):      # up to the next leap year
            if day <= calendar.monthrange(y, month)[1]:
                candidate = now.replace(year=y, month=month, day=day)
                if candidate.date() >= now.date():
                    return candidate
    except ValueError:
        pass
    return None


def _recurrence(s: _Scan) -> tuple[str, str]:
    """(recurrence, part of the day)"""
    m = s.take(r"\b(?:every|each)\s+(?:single\s+)?(day|morning|afternoon|evening|night)\b")
    if m:
        part = m.group(1).lower()
        return "daily", "" if part == "day" else part
    if s.take(r"\b(?:every|each)\s+other\s+day\b"):
        return "every:172800", ""
    if s.take(r"\b(?:(?:every|each)\s+|on\s+)?(?:week\s?days|working\s+days)\b|\b(?:every|each)\s+(?:week\s?day|working\s+day)\b"
              r"|\bmonday\s+(?:to|through)\s+friday\b"):
        return "weekdays", ""
    if s.take(r"\b(?:every|each)\s+weekend\b|\bon\s+weekends\b"):
        return "days:5,6", ""
    m = s.take(rf"\b(?:every|each)\s+((?:{_DAY}|{_DAY_SHORT})(?:\s*(?:,|and|&)\s*(?:and\s+|every\s+)?(?:{_DAY}|{_DAY_SHORT}))*)\b"
               rf"|\bon\s+({_DAY}s(?:\s*(?:,|and|&)\s*(?:and\s+)?{_DAY}s)*)\b")
    if m:
        days = sorted({_DAY3.index(d[:3]) for d in re.findall(rf"{_DAY}|{_DAY_SHORT}", (m.group(1) or m.group(2)).lower())})
        return ("weekly", f"day:{days[0]}") if len(days) == 1 else ("days:" + ",".join(map(str, days)), "")
    m = s.take(r"\b(?:every|each)\s+([1-9]\d{0,2})\s+(month|year)s?\b(?!\s+(?:on|from|starting)\b)")
    if m:
        count, unit = int(m[1]), m[2].lower()
        if count <= (120 if unit == "month" else 10):
            return f"{unit}s:{count}", ""
    m = s.take(r"\b(?:every|each)\s+(?:month\s+on\s+(?:the\s+)?)?([1-9]|[12]\d|3[01])(?:st|nd|rd|th)\b"
               rf"(?!\s+(?:and|of|hours?|days?|weeks?|months?|years?|{_DAY}|{_DAY_SHORT}|{_MONTH})\b)")
    if m:
        return f"monthly:{m[1]}", ""
    for word, name in (("hour", "hourly"), ("week", "weekly"), ("month", "monthly"), ("year", "yearly")):
        if s.take(rf"\b(?:every|each)\s+{word}\b"):
            return name, ""
    m = s.take(rf"\bevery\s+({_DURATION})")
    if m:
        secs = parse_duration(m.group(1))
        if secs and secs >= 60:
            return f"every:{secs}", ""
    # "take vitamins daily at 8" repeats, "send the weekly report at 5" does not
    m = s.take(r"(?<!\bthe\s)(?<!\bmy\s)(?<!\bour\s)(?<!\ba\s)(?<!\bthis\s)\b(daily|everyday|hourly|weekly|monthly|yearly|annually)\b"
               r"(?=\s*(?:$|[,.;]|\d|(?:at|on|from|in|for|to|by|starting)\b))")
    if m:
        return {"everyday": "daily", "annually": "yearly"}.get(m.group(1).lower(), m.group(1).lower()), ""
    return "", ""


def _day(s: _Scan, now: datetime) -> tuple[datetime | None, str, str]:
    """Return (day, kind, part). An impossible date has day=None. An omitted day has kind=''."""
    # A date in what should be remembered ("pack for tomorrow") only counts if there is no better one.
    for before in (r"(?<!\bfor\s)(?<!\babout\s)(?<!\bof\s)(?<!\bthe\s)", r"(?<!\babout\s)(?:\bfor\s+)?"):
        if s.take(before + r"\b(?:the\s+)?day\s+after\s+tomorrow\b(?!')"):
            return now + timedelta(days=2), "date", ""
        if s.take(before + r"\b(?:tomorrow|tomorow|tommorow|tommorrow|tmrw)\b(?!')"):
            return now + timedelta(days=1), "date", ""
        if s.take(before + r"\btonight\b(?!')"):
            return now, "today", "tonight"
        m = s.take(before + r"\bthis\s+(morning|afternoon|evening)\b(?!')")
        if m:
            return now, "today", m.group(1).lower()
        if s.take(before + r"\btoday\b(?!')"):
            return now, "today", ""
        m = (s.take(before + rf"\b(?:on\s+)?(?:the\s+)?(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m>{_MONTH})\b(?:,?\s+(?P<y>20\d\d))?")
             or s.take(before + rf"\b(?:on\s+)?(?P<m>{_MONTH})\s+(?:the\s+)?(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\b"
                                rf"(?!\s*(?::|{_AMPM}|{_UNIT}))(?:,?\s+(?P<y>20\d\d))?"))
        if m:
            day = _date(now, int(m["d"]), _MONTH3.index(m["m"][:3].lower()) + 1, int(m["y"]) if m["y"] else None)
            return day, "date", ""
        m = s.take(before + r"\b(?:on\s+)?(\d{1,2})([/.-])(\d{1,2})\2(\d{4}|\d{2})\b") or s.take(r"\bon\s+(\d{1,2})(/)(\d{1,2})\b")
        if m:                                               # day/month, or month/day when only that is possible
            d, mo = int(m.group(1)), int(m.group(3))
            if mo > 12 >= d:
                d, mo = mo, d
            year = int(m.group(4)) if m.re.groups >= 4 and m.group(4) else None
            day = _date(now, d, mo, year) if 1 <= mo <= 12 else None
            return day, "date", ""
        m = s.take(r"\bon\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b(?!\s+(?:floor|page|anniversary)\b)")
        if m:
            return _date(now, int(m.group(1))), "date", ""
        m = s.take(before + rf"\b(?:(?:on|by|this|next|coming)\s+)*({_DAY})\b(?!'|s\b)"
                            rf"|\b(?:on|next)\s+({_DAY_SHORT})\b(?!')")
        if m:
            delta = (_DAY3.index((m.group(1) or m.group(2))[:3].lower()) - now.weekday()) % 7
            if delta == 0 and "next" in m.group(0).lower():
                delta = 7
            return now + timedelta(days=delta), "weekday", ""
        if s.take(before + r"\bnext\s+week\b(?!')"):
            return now + timedelta(days=7), "date", ""
        if s.take(before + r"\bnext\s+month\b(?!')"):
            return _add_months(now, 1), "date", ""
        if s.take(before + r"\b(?:(?:on|at|over)\s+)?(?:the|this|next)\s+weekend\b(?!')"):
            return now + timedelta(days=(5 - now.weekday()) % 7), "weekday", ""
    return now, "", ""


def _clock(s: _Scan) -> tuple[int, int, bool] | None:
    """(hour, minute, certain). 'at 5' is not certain: it can be morning or afternoon."""
    m = s.take(rf"\b(?:{_AT}\s+)?(noon|midday|midnight)\b")
    if m:
        return (24, 0, True) if m.group(1).lower() == "midnight" else (12, 0, True)
    m = s.take(rf"\b(?:{_AT}\s+)?(half|quarter)\s+(past|to)\s+(\d{{1,2}}|{_HOUR_WORD})\b(?:\s*({_AMPM}))?")
    if m:
        hour = int(_number(m.group(3)))
        minute = 30 if m.group(1).lower() == "half" else 15
        if m.group(2).lower() == "to":
            hour, minute = (hour - 1) or 12, 60 - minute
        return _with_ampm(hour, minute, m.group(4), "")
    not_a_time = rf"(?!\s*(?:{_UNIT}|%|percent\b|st\b|nd\b|rd\b|th\b|/|\d|[:.]\d))"
    for pattern in (
        rf"\b{_AT}\s*(\d{{1,2}})(?:[:.]([0-5]\d))?(?:\s*({_AMPM})|\s*o'?\s?clock\b)?{not_a_time}",
        rf"\b(\d{{1,2}})(?:[:.]([0-5]\d))?\s*({_AMPM})",
        r"\b(\d{1,2})(?:[:.]([0-5]\d))?()(?=\s+(?:in\s+the\s+(?:morning|afternoon|evening)|at\s+night)\b)",
        r"\b(\d{1,2}):([0-5]\d)()\b",
        r"\b(\d{1,2})()()\s*o'?\s?clock\b",
        rf"\b{_AT}\s+({_HOUR_WORD})(?:\s+(thirty|fifteen|forty\s+five))?(?:\s*({_AMPM}))?\b{not_a_time}",
    ):
        for m in re.finditer(pattern, s.left, re.I):
            minute = m.group(2) or "0"
            minute = int(minute) if minute.isdigit() else int(_number(minute))
            found = _with_ampm(int(_number(m.group(1))), minute, m.group(3), m.group(1))
            if found:
                s.take(re.escape(m.group(0)))
                return found
    return None


def _with_ampm(hour: int, minute: int, ampm: str | None, written: str) -> tuple[int, int, bool] | None:
    if hour > 23 or minute > 59:
        return None
    if ampm:
        if hour > 12:
            return hour, minute, True              # "17:30 pm"
        return hour % 12 + (12 if ampm.lower().startswith("p") else 0), minute, True
    return hour, minute, hour > 12 or hour == 0 or written.startswith("0")


def _read(text: str, now: datetime) -> tuple[datetime | None, str, list[tuple[int, int]]]:
    """(first due time, recurrence, the parts of the text that were about time)"""
    s = _Scan(text)
    iso = s.take(r"\b(\d{4})-(\d{1,2})-(\d{1,2})(?:[t\s,]+(?:at\s+)?(\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?)?\b")
    recurrence, part = _recurrence(s)
    if recurrence == "hourly" or recurrence.startswith("every:"):
        step = 3600 if recurrence == "hourly" else int(recurrence.split(":")[1])
        return now + timedelta(seconds=step), recurrence, s.spans

    day, kind = now, ""
    if recurrence.startswith("monthly:") and not iso:
        day, kind = _add_months(now, 0, int(recurrence.split(":")[1])), "date"
    elif recurrence.startswith(("months:", "years:")) and not iso:
        # Anchor the day before the very first step can shorten it in February.
        recurrence = recurrence_for_date(now, recurrence)
        day, kind = _step(now, recurrence), "offset"
    if part.startswith("day:"):
        day, kind, part = now + timedelta(days=(int(part[4:]) - now.weekday()) % 7), "weekday", ""

    # ---- an exact wait: "in 10 minutes" needs nothing else
    if iso:
        try:
            day, kind = now.replace(year=int(iso[1]), month=int(iso[2]), day=int(iso[3])), "date"
            if iso[4]:
                due = day.replace(hour=int(iso[4]), minute=int(iso[5]), second=0)
                return due, recurrence_for_date(due, recurrence), s.spans
        except ValueError:
            return None, "", []
    elif not recurrence:
        m = (s.take(rf"\b(?:in|after|within)\s+(?:about\s+|around\s+|another\s+|exactly\s+)?({_DURATION})")
             or s.take(rf"\b({_DURATION})\s+(?:from\s+now|later|from\s+today)\b")
             or (s.take(_DURATION) if re.fullmatch(rf"\W*(?:for\s+)?{_DURATION}\W*", text, re.I) else None)
             or (s.take(rf"(?:for\s+)?({_DURATION})") if re.search(r"\btimer\b", text, re.I) else None))
        if m:
            secs = parse_duration(m.group(0)) or 0
            if secs % 86400 or not re.search(r"day|week", m.group(0), re.I):
                return now + timedelta(seconds=secs), "", s.spans
            day, kind = now + timedelta(seconds=secs), "offset"
        else:
            m = s.take(rf"\b(?:in|after)\s+({_NUM})\s+(month|year)s?\b")
            if m:
                months = int(_number(m.group(1))) * (12 if m.group(2).lower() == "year" else 1)
                day, kind = _add_months(now, months), "offset"

    # ---- which day, what time
    if not kind:
        day, kind, day_part = _day(s, now)
        if day is None:
            return None, "", []
        part = part or day_part
    clock = _clock(s)
    m = s.take(r"\b(?:in|during)\s+(?:the\s+)?(?:early\s+|late\s+)?(morning|afternoon|evening|night)\b(?!')|\bat\s+(night)\b")
    if not m and kind:                      # "tomorrow evening", "friday night"
        end = s.spans[-1 if clock is None else 0][1]
        m = re.match(r"\s+(morning|afternoon|evening|night)()\b(?!')", s.left[end:], re.I)
        if m:
            s.spans.append((end + m.start(), end + m.end()))
    if m:
        part = part or (m.group(1) or m.group(2)).lower()
    if not (clock or kind or part or recurrence):
        m = re.fullmatch(r"\W*(?:the\s+)?(morning|afternoon|evening|night)\W*", s.left, re.I)
        if not m:
            return None, "", []
        part = m.group(1).lower()

    if clock:
        hour, minute, certain = clock
        due = _place(day, hour, minute, certain, kind, part, bool(recurrence),
                     bool(re.search(r"\b(wake|alarm)\b", text, re.I)), now)
    elif part:
        due = day.replace(hour=DEFAULT_HOUR[part], minute=0, second=0)
        if kind == "today" and due <= now < day.replace(hour=23, minute=0, second=0) and part != "morning":
            due = now + timedelta(minutes=30)               # "this evening", said in the evening
    elif kind == "offset":
        due = day                                           # "in 2 days" = this time of day
    elif kind == "today":
        due = None                                          # "today" alone doesn't say when
    elif kind:
        due = day.replace(hour=9, minute=0, second=0)
    else:                                                   # "every day" without a time
        due = _step(now, recurrence)

    if due and recurrence:
        recurrence = recurrence_for_date(due, recurrence)
    if due and due <= now and kind != "today":              # that moment has passed: take the next one
        if recurrence:
            due = next_occurrence(due, recurrence, now)
        elif kind == "weekday":
            due += timedelta(days=7)
        elif not kind:
            due += timedelta(days=1)
    if due and recurrence:
        due, recurrence = start_recurrence(due, recurrence)
    return due, recurrence if due else "", s.spans


def _place(day: datetime, hour: int, minute: int, certain: bool, kind: str, part: str, repeats: bool,
           wake_up: bool, now: datetime) -> datetime:
    """Put a clock time on a day, deciding between morning and afternoon when it wasn't said."""
    if hour == 24:                                          # midnight = the end of that day
        return day.replace(hour=0, minute=0, second=0) + timedelta(days=1)
    if not certain:
        if part in ("tonight", "night") and (hour == 12 or hour <= 4):
            return day.replace(hour=hour % 12, minute=minute, second=0) + timedelta(days=1)
        if part in ("afternoon", "evening", "night", "tonight"):
            hour = hour % 12 + 12
        elif part == "morning" or (wake_up and 4 <= hour <= 11):
            hour %= 12
        elif kind in ("", "today") and not repeats:         # "at 5" = the next time a clock shows 5
            options = [day.replace(hour=h, minute=minute, second=0) for h in (hour % 12, hour % 12 + 12)]
            return next((o for o in options if o > now), options[0 if not kind else 1])
        elif 1 <= hour <= 6:                                # "tomorrow at 5" rarely means 5 in the morning
            hour += 12
    return day.replace(hour=hour, minute=minute, second=0)


# --------------------------------------------------------------------- public
def recurrence_for_date(due: datetime, recurrence: str) -> str:
    """Remember the requested day even when a shorter month forces an earlier date."""
    if recurrence.startswith(("months:", "years:")) and recurrence.count(":") == 1:
        return f"{recurrence}:{due.day}"
    if recurrence == "monthly" and due.day > 28:
        return f"monthly:{due.day}"
    if recurrence == "yearly" and due.month == 2 and due.day == 29:
        return "yearly:29"
    return recurrence


def parse_when(text: str, now: datetime | None = None) -> tuple[datetime | None, str]:
    """Return (first due datetime, recurrence). recurrence is '' when it happens once."""
    due, recurrence, _ = _read(text or "", (now or datetime.now()).replace(microsecond=0))
    return due, recurrence


def shift_when(when: str, base: datetime, now: datetime | None = None) -> datetime | None:
    """New due time for a reminder moved from `base`: a time alone keeps the base's day,
    a day alone keeps the base's time, and a full date+time replaces both."""
    now = (now or datetime.now()).replace(microsecond=0)
    base = base.replace(microsecond=0)
    text = (when or "").strip()
    if not text:
        return None
    due, _rec = parse_when(text, now)
    if due is None:
        return None
    s = _Scan(text)
    day, kind, part = _day(s, now)
    clock = _clock(s)
    if day is None:
        return None
    part_said = bool(part) or bool(re.search(r"\b(morning|afternoon|evening|night|tonight|noon|midday|midnight)\b", text, re.I))
    if clock and not kind:
        return base.replace(hour=due.hour, minute=due.minute, second=0)
    if kind and not clock:
        if part_said:
            return due
        return day.replace(hour=base.hour, minute=base.minute, second=0)
    return due


_CLOCK_TIME = rf"(?:\b(?:0?[1-9]|1[0-2])(?::[0-5]\d)?\s*{_AMPM}|\b(?:[01]?\d|2[0-3]):[0-5]\d\b)"
_CLOCK_PAIR = re.compile(rf"({_CLOCK_TIME})\s+and\s+(?:at\s+)?({_CLOCK_TIME})", re.I)


def reminder_times(text: str) -> tuple[str, ...]:
    """Give each explicit clock its own copy of the shared task and date."""
    pair = _CLOCK_PAIR.search(text)
    if not pair or re.search(r"\bbetween\s*$", text[:pair.start()], re.I):
        return (text,)
    first, second = (text[:pair.start()] + clock + text[pair.end():] for clock in pair.groups())
    # If an earlier clock schedules both copies, the pair belongs to the task.
    now = datetime.now()
    if parse_when(first, now) == parse_when(second, now):
        return (text,)
    return first, second


def strip_time_phrases(text: str) -> str:
    """Remove the time part from 'call mom in 10 minutes' → 'call mom'."""
    text = reminder_times(text)[0]
    _, _, spans = _read(text, datetime.now().replace(microsecond=0))
    out, pos = [], 0
    for start, end in sorted(spans):
        if start >= pos:
            out.append(text[pos:start])
        pos = max(pos, end)
    t = re.sub(r"\s+", " ", " ".join(out + [text[pos:]])).strip(" ,.-")
    t = re.sub(r"^(?:to|that|about|for|and)\s+", "", t, flags=re.I)
    return re.sub(r"\s+(?:to|at|on|for|by|and)$", "", t, flags=re.I).strip(" ,.-")


def _step(due: datetime, recurrence: str) -> datetime:
    if recurrence.startswith("every:"):
        return due + timedelta(seconds=max(60, int(recurrence.split(":", 1)[1])))
    if recurrence == "hourly":
        return due + timedelta(hours=1)
    if recurrence == "weekly":
        return due + timedelta(weeks=1)
    period, _, wanted = recurrence.partition(":")
    if period in ("months", "years"):
        count, anchor = wanted.split(":")
        return _add_months(due, int(count) * (12 if period == "years" else 1), int(anchor))
    if period in ("monthly", "yearly"):
        months = 1 if period == "monthly" else 12
        return _add_months(due, months, int(wanted) if wanted else None)
    return due + timedelta(days=1)                          # daily, weekdays, days:...


def _first_match(due: datetime, recurrence: str) -> datetime:
    """Move forward to a day on which this reminder is allowed to go off."""
    allowed = {0, 1, 2, 3, 4} if recurrence == "weekdays" else (
        {int(d) for d in recurrence[5:].split(",")} if recurrence.startswith("days:") else None)
    while allowed and due.weekday() not in allowed:
        due += timedelta(days=1)
    return due


def start_recurrence(due: datetime, recurrence: str) -> tuple[datetime, str]:
    """Choose the first allowed date and remember the intended day for shorter months."""
    due = _first_match(due, recurrence)
    return due, recurrence_for_date(due, recurrence)


def next_occurrence(due: datetime, recurrence: str, now: datetime | None = None) -> datetime | None:
    if not recurrence:
        return None
    now = now or datetime.now()
    if recurrence.startswith("every:") or recurrence == "hourly":     # may be thousands of steps behind
        step = _step(due, recurrence) - due
        return due + step * max(1, (now - due) // step + 1)
    nxt = _first_match(_step(due, recurrence), recurrence)
    while nxt <= now:
        nxt = _first_match(_step(nxt, recurrence), recurrence)
    return nxt


def duration_text(secs: int) -> str:
    """90 → '1 minute 30 seconds'"""
    parts = []
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute"), (1, "second")):
        n, secs = divmod(int(secs), size)
        if n:
            parts.append(f"{n} {unit}{'s' * (n != 1)}")
    return " ".join(parts) or "0 seconds"


def describe_recurrence(recurrence: str) -> str:
    """'every 2 hours', 'every weekday', 'every Monday and Thursday' ... or '' for a one-off."""
    if not recurrence:
        return ""
    if recurrence.startswith("every:"):
        secs = int(recurrence.split(":")[1])
        for size, unit in ((604800, "week"), (86400, "day"), (3600, "hour"), (60, "minute")):
            if secs % size == 0:
                n = secs // size
                return f"every {unit}" if n == 1 else f"every {n} {unit}s"
        return f"every {round(secs / 60)} minutes"
    if recurrence.startswith("days:"):
        names = [WEEKDAYS[int(d)].capitalize() for d in recurrence[5:].split(",")]
        return "every " + ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1]
    if recurrence.startswith(("months:", "years:")):
        unit, count, _ = recurrence.split(":")
        return f"every {unit[:-1]}" if count == "1" else f"every {count} {unit}"
    if recurrence.startswith("monthly:"):
        day = int(recurrence.split(":")[1])
        suffix = "th" if 11 <= day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
        return f"every month on the {day}{suffix}"
    recurrence = recurrence.partition(":")[0]
    return {"daily": "every day", "weekly": "every week", "hourly": "every hour", "weekdays": "every weekday",
            "monthly": "every month", "yearly": "every year"}.get(recurrence, recurrence)


def describe(due: datetime, now: datetime | None = None) -> str:
    """Friendly description: 'today at 5:30 PM', 'tomorrow at 9:00 AM', 'in 10 minutes'."""
    now = now or datetime.now()
    secs = (due - now).total_seconds()
    clock = due.strftime("%I:%M %p").lstrip("0")
    if 0 < secs < 3600:
        mins = max(1, round(secs / 60))
        return f"in {mins} minute{'s' if mins != 1 else ''} ({clock})"
    days = (due.date() - now.date()).days
    if days == 0:
        return f"today at {clock}"
    if days == 1:
        return f"tomorrow at {clock}"
    if 1 < days < 7:
        return f"on {due.strftime('%A')} at {clock}"
    return f"on {due.day} {due.strftime('%b %Y')} at {clock}"
