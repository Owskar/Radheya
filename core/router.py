"""
Fast offline intent router.

In 'hybrid' mode simple, unambiguous commands ("volume up", "take a screenshot",
"remind me to call mom in 10 minutes") run instantly here without an AI call.
Anything conversational, compound ("open notepad and type hello") or needing
writing ("email Ritesh about tomorrow's meeting") goes to the selected LLM,
which can call the very same tools. In 'rules' mode (no AI) this router is
all there is, so it also has offline fallbacks for e-mail etc.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from config.settings import PROVIDERS
from core.timeparse import DURATION, parse_duration, parse_when, strip_time_phrases
from utils.keys import parse_keys
from utils.units import CURRENCIES, convert

FILLER = re.compile(
    r"^(?:(?:hey|hi|hello|ok|okay|so|um|uh|please|kindly|can you|could you|would you|will you|i want you to|"
    r"i want to|i'd like to|i would like to|just|now|go ahead and|assistant)[\s,]+)+",
    re.I,
)


@dataclass
class Route:
    tool: str
    args: dict
    llm_preferred: bool = False   # use the AI instead when one is available (better wording)


def clean(text: str) -> str:
    t = text.strip()
    t = t.replace("\u2019", "'").replace("\u2018", "'")
    t = FILLER.sub("", t)
    t = re.sub(r"[\s,]+(please|for me|right now)[.!?]*$", "", t, flags=re.I)
    t = t.strip()
    if re.fullmatch(r"(?:what(?:'s| is) )?\d+(?:\.\d+)?!", t, flags=re.I):
        return t                     # "5!" and "what is 5!" are maths, not a shouted sentence
    return t.rstrip(".!?").strip()


def _num(s: str | None) -> int | None:
    if not s:
        return None
    m = re.search(r"\d+", s)
    return int(m.group()) if m else None


def _amount(text: str) -> float:
    return float(text.replace("minus ", "-").replace(",", ""))


def _first(m: re.Match) -> str | None:
    """The one group that matched, in a pattern made of alternatives."""
    return next((g for g in m.groups() if g), None)


def _exact_provider(name: str) -> str | None:
    """'claude', 'local model' → provider. Only whole names: 'the openai website' is not a model."""
    n = re.sub(r"^(the|my) | (model|ai)$", "", name.strip())
    if n in ("auto", "automatic"):
        return "auto"
    if n == "google":
        return "gemini"
    return next((s.name for s in PROVIDERS.values() if n == s.name or n in s.aliases), None)


# "call me later" is not an introduction
_NOT_A_NAME = re.compile(r"\b(later|back|when|at|in|on|if|after|before|tomorrow|today|tonight|now|again|a|an|the|once|"
                         r"maybe|not|never|soon|by|from|for|once|only|crazy|please)\b|\d")
# "forget it" is not about a memory, "close this" not about an app called "this"
_VAGUE = {"it", "that", "this", "them", "about it", "about that", "everything about it", "one", "all", "everything"}
_EXTENSIONS = {"pdf": "pdf", "word": "docx", "doc": "docx", "docx": "docx", "excel": "xlsx", "ppt": "pptx",
               "powerpoint": "pptx", "video": "mp4", "zip": "zip", "text": "txt", "txt": "txt"}
_AMOUNT = r"(?:-|minus )?\d[\d,]*(?:\.\d+)?"
_PERCENT = r"(\d+)(?: ?%| percent)?"


def match(text: str, music_playing: bool = False) -> Route | None:
    """music_playing: the built-in player has a song loaded, so a bare "next" or "pause" is meant for it."""
    raw = clean(text)
    t = raw.lower()
    if not t:
        return None
    compound = bool(re.search(r"\b(and then|then|and also|after that)\b", t)) or (
        " and " in t
        and not re.search(r"\bbetween\s+\d+\s+and\s+\d+\b", t)
        and not re.match(r"^(add contact|remind|send|email|e-mail|mail|whatsapp|note|take a note|search)", t))

    # ------------------------------------------------ music / media
    if re.fullmatch(r"(stop|pause)( the)? (music|song|playback)|(stop|pause)", t) and music_playing:
        return Route("music_control", {"action": "stop" if t.startswith("stop") else "pause"})
    if re.fullmatch(r"(pause)( the)? (music|song|playback)", t):
        return Route("music_control", {"action": "pause"})
    if re.fullmatch(r"stop( the)? (music|song|playback)", t):
        return Route("music_control", {"action": "stop"})
    if re.fullmatch(r"(resume|continue|unpause)( the)? (music|song|playback)", t) or (
            music_playing and t in ("resume", "continue", "unpause", "play")):
        return Route("music_control", {"action": "resume"})
    if re.fullmatch(r"(next|skip)( the| this)? (song|track)|play( the)? next( song| track| one)?", t) or (
            music_playing and t in ("next", "skip")):
        return Route("music_control", {"action": "next"})
    if re.fullmatch(r"(previous|last) (song|track)|play( the)? previous( song| track| one)?", t) or (
            music_playing and t in ("previous", "go back")):
        return Route("music_control", {"action": "previous"})
    if re.fullmatch(r"(what('s| is) playing|which song is this|what song is this|current song)", t):
        return Route("music_control", {"action": "current"})
    m = re.fullmatch(r"play (.+?) on (youtube|yt)", t)
    if m:
        return Route("youtube_play", {"query": m.group(1)})
    m = re.fullmatch(r"(?:play|start)(?: some| my)? (?:music|songs?)(?: by| from| of)? ?(.*)", t)
    if m:
        return Route("play_music", {"query": m.group(1).strip()})
    m = re.fullmatch(r"play (?:the )?(?:song )?(.+)", t)
    if m and not compound:
        return Route("play_music", {"query": m.group(1)}, llm_preferred=True)

    # ------------------------------------------------ assistant / models
    m = re.fullmatch(r"(?:(?:switch|change)(?: back| over)?|go (?:back|over)) to (.+?)(?: mode)?|use (.+?)(?: instead)?", t)
    if m and _exact_provider(_first(m)):
        return Route("switch_model", {"provider": _exact_provider(_first(m))})
    m = re.fullmatch(r"(?:(?:switch|change) to |use |turn on |enable )?(?:the )?(dark|light) (?:mode|theme)", t)
    if m:
        return Route("change_setting", {"key": "theme", "value": m.group(1)})
    m = (re.fullmatch(r"(?:use|switch to|turn on) (fahrenheit|celsius|imperial|metric)(?: units| degrees)?", t)
         or re.fullmatch(r"(?:set|change) (?:the )?(?:weather )?(?:units? )?to (fahrenheit|celsius|imperial|metric)", t))
    if m:
        return Route("change_setting", {"key": "weather_units",
                                        "value": "imperial" if m.group(1) in ("fahrenheit", "imperial") else "metric"})
    m = re.fullmatch(r"ask (claude|gpt|chatgpt|chat gpt|openai|gemini|ollama|local model|qwen|kimi|deepseek|groq|llama)[,:]? (.+)", t)
    if m:
        return Route("ask_model", {"provider": m.group(1), "question": raw[m.start(2):]})
    m = re.fullmatch(r"(?:compare(?: all)?(?: the)? models?|ask (?:all|every|each)(?: the)? models?)[,:]? (.+)", t)
    if m:
        return Route("compare_models", {"question": raw[m.start(1):]})
    if re.fullmatch(r"(which|what) (model|ai|llm|brain) (are you using|is active|are you)|(list|show)( all)?( the)? (models|providers)|model status", t):
        return Route("list_models", {})
    if re.fullmatch(r"(start a |begin a |open a )?(new|fresh) (chat|conversation|topic)|clear (the )?(chat|conversation|context)|reset (the )?conversation", t):
        return Route("new_conversation", {})
    if re.fullmatch(r"(speak|talk) (faster|quicker)|(increase|raise) (your )?(speech|speaking|voice) (speed|rate)", t):
        return Route("adjust_speech", {"action": "faster"})
    if re.fullmatch(r"(speak|talk) (slower|slowly)|(decrease|reduce|lower) (your )?(speech|speaking|voice) (speed|rate)", t):
        return Route("adjust_speech", {"action": "slower"})
    m = re.fullmatch(r"(?:use|switch to) (?:a )?(male|female) voice", t)
    if m:
        return Route("adjust_speech", {"action": m.group(1)})
    if re.fullmatch(r"(mute|disable|turn off) (your )?(voice|speech|replies)|(stop talking|text only) mode|don'?t speak", t):
        return Route("adjust_speech", {"action": "mute"})
    if re.fullmatch(r"(unmute|enable|turn on) (your )?(voice|speech|replies)|(start|resume) (talking|speaking)", t):
        return Route("adjust_speech", {"action": "unmute"})
    m = re.fullmatch(r"set (?:my )?(?:default )?city to (.+)|my city is (.+)", t)
    if m:
        return Route("change_setting", {"key": "default_city", "value": (m.group(1) or m.group(2)).title()})
    m = re.fullmatch(r"(?:set|change) (?:the )?music folder to (.+)", raw, flags=re.I)
    if m:
        return Route("set_music_folder", {"path": m.group(1).strip().strip('"')})
    m = re.fullmatch(r"(?:set|change) (?:the )?wake ?word to (.+)", t)
    if m:
        return Route("change_setting", {"key": "wake_word", "value": m.group(1).strip()})
    m = re.fullmatch(r"(?:call me|my name is) (.+)", t)
    if m and len(m.group(1).split()) <= 3 and not _NOT_A_NAME.search(m.group(1)):
        name = raw[m.start(1):].strip()
        return Route("change_setting", {"key": "user_name", "value": name.title() if name.islower() else name})
    if re.fullmatch(r"(show|open)( my)? settings|what are (my|your) settings", t):
        return Route("show_settings", {})
    if re.fullmatch(r"(help|what can you do|what are your (features|commands|capabilities)|list (your )?commands)", t):
        return Route("assistant_help", {})
    if re.fullmatch(r"(show )?(usage|stats|statistics)( stats)?", t):
        return Route("usage_stats", {})
    m = re.fullmatch(r"read (?:out |aloud )?(?:the |my )?clipboard(?: aloud| out loud)?|read (?:what i )?copied", t)
    if m:
        return Route("read_aloud", {"source": "clipboard"})

    # ------------------------------------------------ reminders / timers
    label = r"(?: (?:for|called|named|labell?ed) (?:the |my )?(?P<label>.+))?"
    m = (re.fullmatch(rf"(?:(?:set|start|create|put|begin|give me)(?: me)? )?(?:an? |the |another )?timer(?: of| for)? (?P<d>{DURATION}){label}", t)
         or re.fullmatch(rf"(?:(?:set|start|create|put|begin|give me)(?: me)? )?(?:an? |another )?(?P<d>{DURATION}) timer{label}", t))
    if m:
        return Route("set_timer", {"duration": m["d"], "label": m["label"] or ""})
    if re.fullmatch(r"(?:how (?:much time|long) (?:is |do i have )?(?:left|remaining)|time (?:left|remaining))(?: (?:on|in|for) (?:the |my )?(?:.+ )?(?:timer|alarm|reminder))?", t):
        return Route("list_reminders", {})
    m = re.fullmatch(r"(?:cancel|delete|remove|stop|clear|turn off) (?:the |my |this )?(?:(?P<name>.+) )?timer", t)
    if m:
        return Route("cancel_reminder", {"which": (m["name"] or "").strip() or "timer"})
    start = r"^(?:remind me|set (?:a |an |the |my )?(?:reminder|alarm)|create (?:a )?reminder|add (?:a )?reminder|wake me(?: up)?|alert me)\b"
    if re.match(start, t):
        due, _rec = parse_when(raw)
        body = re.sub(start + r"\s*(?:(?:to|about|for|that)\b)?\s*", "", raw, flags=re.I)
        what = strip_time_phrases(body) or ("Wake up" if re.search(r"\b(wake|alarm)\b", t) else "Reminder")
        return Route("set_reminder", {"text": what[:1].upper() + what[1:], "when": raw}, llm_preferred=due is None)
    if re.fullmatch(r"(what are|show|list|read)( me)?( all)?( my)?( upcoming)? (reminders|alarms|timers)( for today)?|do i have any (reminders|alarms)|"
                    r"what (reminders|alarms|timers) do i have", t):
        return Route("list_reminders", {})
    m = (re.fullmatch(rf"(?:postpone|delay|push back|push) (?:the |my |this )?(?:reminder|alarm)(?: (?:number |#)?(?P<which>\d+))? by (?P<d>{DURATION})", t)
         or re.fullmatch(rf"(?:postpone|delay|push back|push) (?:the |my |this )?(?P<which>.+?) (?:reminder|alarm) by (?P<d>{DURATION})", t))
    if m:
        which = (m["which"] or "").strip()
        if not which or which.lower() in _VAGUE | {"the", "my", "this", "text"}:
            which = "the"
        return Route("change_reminder", {"which": which, "delay": m["d"]})
    m = (re.fullmatch(r"(?:move|change|reschedule|update|shift) (?:the |my |this )?(?:reminder|alarm)(?: (?:number |#)?(?P<which>\d+))? (?:to|for) (?P<when>.+)", t)
         or re.fullmatch(r"(?:move|change|reschedule|update|shift) (?:the time of )?(?:the |my |this )?(?P<which>.+?) (?:reminder|alarm) (?:to|for) (?P<when>.+)", t))
    if m:
        which = (m["which"] or "").strip()
        if not which or which.lower() in _VAGUE | {"the", "my", "this", "text"}:
            which = "the"
        return Route("change_reminder", {"which": which, "when": m["when"].strip()})
    m = re.fullmatch(r"(?:cancel|delete|remove|stop) (?:the |my )?(?:reminder|alarm)(?: (?:number |#|to |about |for |at )?(.+))?", t)
    if m:
        return Route("cancel_reminder", {"which": m.group(1) or "last"})
    m = re.fullmatch(r"(?:cancel|delete|clear|remove) (?:all )?(?:(?:of )?(?:my|the) )?(?P<kind>reminders|alarms|timers)", t)
    if m:
        return Route("cancel_reminder", {"which": "timers" if m["kind"] == "timers" else "all"})
    m = re.fullmatch(rf"snooze(?: (?:it|reminder))?(?: for)?(?: (?P<d>{DURATION}))?", t)
    if m:
        secs = parse_duration(m["d"] or "")
        return Route("snooze_reminder", {"minutes": max(1, round(secs / 60)) if secs else 10})

    # ------------------------------------------------ notes / todos / memory
    m = re.fullmatch(r"(?:take|make|add|save|write) (?:a )?note(?: that| saying|:)? (.+)|note (?:down|that) (.+)", raw, flags=re.I)
    if m:
        return Route("add_note", {"content": (m.group(1) or m.group(2)).strip()})
    if re.fullmatch(r"(show|read|list|what are)( me)?( all)?( my)? notes", t):
        return Route("list_notes", {})
    m = re.fullmatch(r"find (.+?) in my notes|search my notes for (.+)|find (?:my )?notes about (.+)", raw, flags=re.I)
    if m:
        search = _first(m).strip()
        if search:
            return Route("list_notes", {"search": search})
    m = re.fullmatch(r"(?:delete|remove) (?:the |my )?note(?: (?:number|#))? (\d+)", t)
    if m:
        return Route("delete_note", {"note_id": int(m.group(1))})
    m = (re.fullmatch(r"(?:delete|remove) (?:the |my )?(?:task|to ?-?do)(?: (?:number|#))? (\d+)", t)
         or re.fullmatch(r"(?:delete|remove) (.+?) from (?:my |the )?(?:to ?-?do|task|todo)(?: list)?", raw, flags=re.I))
    if m:
        return Route("delete_todo", {"which": m.group(1).strip()})
    m = re.fullmatch(r"add (.+?) to (?:my |the )?(?:to ?-?do|task|todo)(?: list)?|add (?:a )?(?:task|to ?-?do)[:,]? (.+)", raw, flags=re.I)
    if m:
        return Route("add_todo", {"task": (m.group(1) or m.group(2)).strip()})
    if re.fullmatch(r"(show|read|list|what('s| is)( on)?)( me)?( my)? (to ?-?do|todo|task)s?( list)?|what are my tasks", t):
        return Route("list_todos", {})
    m = re.fullmatch(r"mark (?:the |my )?(?:task |to ?-?do )?(.+?) (?:as )?(?:done|complete|completed|finished)|"
                     r"(?:complete|finish|tick off|check off) (?:the |my )?(?:task|to ?-?do)(?: item)? (.+)|(?:tick|check) off (.+)", t)
    if m and not compound:
        return Route("complete_todo", {"which": re.sub(r"^(number|#)\s*", "", _first(m))}, llm_preferred=_first(m) in _VAGUE)
    m = re.fullmatch(r"(?:remember|don'?t (?:let me )?forget) to (.+)", raw, flags=re.I)
    if m:
        return Route("add_todo", {"task": m.group(1).strip()}, llm_preferred=True)
    m = re.fullmatch(r"remember (?:that )?(.+)", raw, flags=re.I)
    if m:
        return Route("remember", {"fact": m.group(1).strip()}, llm_preferred=True)
    if re.fullmatch(r"what do you (remember|know) about me|(show|list)( my)? memories|what have you remembered", t):
        return Route("recall_memories", {})
    m = re.fullmatch(r"forget (?:that |about )?(.+)", t)
    if m and (m.group(1) in ("everything", "all memories") or m.group(1) not in _VAGUE):
        return Route("forget", {"what": m.group(1)})

    # ------------------------------------------------ contacts / email
    m = re.fullmatch(r"(?:add|save|create)(?: a| new)? contact (.+?)(?: with)?(?: (?:e-?mail|email address|mail) (?:is |id )?(\S+@\S+))?(?: (?:and )?(?:phone|number|mobile)(?: number)? (?:is )?([+\d][\d\s-]{6,}))?", raw, flags=re.I)
    if m and (m.group(2) or m.group(3)):
        return Route("add_contact", {"name": m.group(1).strip(" ,"), "email": m.group(2) or "",
                                     "phone": (m.group(3) or "").replace(" ", "")})
    if re.fullmatch(r"(show|list)( all| my)? contacts", t):
        return Route("list_contacts", {})
    if re.fullmatch(r"(check|read|open)( my)? (e-?mails?|mails?|inbox)|do i have (any )?(new )?(e-?mails?|mails?)|any new (e-?mails?|mails?)", t):
        return Route("check_email", {})
    m = re.fullmatch(r"read (?:e-?mail|mail|message) (?:number )?(\d+)|read the (first|latest|last) (?:e-?mail|mail)", t)
    if m:
        return Route("read_email", {"number": int(m.group(1)) if m.group(1) else 1})
    m = re.fullmatch(r"(?:send|write)(?: an?)? (?:e-?mail|mail) to (.+?)(?: (?:saying|that says|with message|message|that|about) (.+))?", raw, flags=re.I)
    if m:
        body = (m.group(2) or "").strip()
        return Route("send_email", {"to": m.group(1).strip(), "subject": (body[:50] or "Message from my assistant"),
                                    "body": body or "Hello!"}, llm_preferred=True)
    m = re.fullmatch(r"(?:send )?(?:a )?whatsapp(?: message)? to (.+?)(?: saying| that says|:)? (.+)", raw, flags=re.I)
    if m:
        return Route("whatsapp_message", {"to": m.group(1).strip(), "message": m.group(2).strip()}, llm_preferred=True)

    if compound:
        return None  # multi-step → AI

    # ------------------------------------------------ system controls
    if re.fullmatch(r"(take|capture|grab)( a)? (screenshot|screen ?shot|snapshot|screen capture)|screenshot|(capture|grab)( my| the)? screen", t):
        return Route("take_screenshot", {})
    if re.fullmatch(r"(what('s| is) on my screen|describe (my |the )?screen|look at (my |the )?screen|read (my |the )?screen)", t):
        return Route("describe_screen", {})
    sound = r"(?:the |my )?(?:volume|sound)"
    m = re.fullmatch(rf"(?:(?:set|change|turn|put|increase|raise|decrease|lower|reduce|turn (?:up|down)) )?{sound}(?: up| down)?(?: level)?(?: to| at)? {_PERCENT}", t)
    if m and not re.search(r" (up|down) \d", t):
        return Route("volume", {"action": "set", "value": _num(m.group(1))})
    if re.fullmatch(rf"(?:(?:set|turn) )?{sound}(?: up)?(?: to| at)? (?:the )?(?:max|maximum|full)|(?:max|maximum|full) volume", t):
        return Route("volume", {"action": "set", "value": 100})
    m = re.fullmatch(rf"(?:(?:turn|crank) )?{sound} up(?:(?: by)? {_PERCENT})?|(?:(?:turn|crank) up|increase|raise) {sound}(?: level)?(?: by {_PERCENT})?|louder|make it louder", t)
    if m:
        return Route("volume", {"action": "up", "value": _num(_first(m))})
    m = re.fullmatch(rf"(?:turn )?{sound} down(?:(?: by)? {_PERCENT})?|(?:turn down|decrease|lower|reduce) {sound}(?: level)?(?: by {_PERCENT})?|quieter|make it quieter", t)
    if m:
        return Route("volume", {"action": "down", "value": _num(_first(m))})
    if re.fullmatch(r"(mute|silence)( the)?( volume| sound| audio| computer| pc)?", t):
        return Route("volume", {"action": "mute"})
    if re.fullmatch(r"unmute( the)?( volume| sound| audio)?", t):
        return Route("volume", {"action": "unmute"})
    m = re.fullmatch(rf"(?:(?:set|change|increase|raise|decrease|lower|reduce) )?(?:the )?(?:screen )?brightness(?: to| at)? {_PERCENT}", t)
    if m:
        return Route("brightness", {"action": "set", "value": _num(m.group(1))})
    if re.fullmatch(r"(?:(?:(?:set|change) )?(?:the )?(?:screen )?brightness(?: to| at)? (?:the )?(?:max|maximum|full)|(?:full|max|maximum) brightness)", t):
        return Route("brightness", {"action": "set", "value": 100})
    if re.fullmatch(r"(increase|raise|turn up)( the)?( screen)? brightness( up)?|brightness up|brighter", t):
        return Route("brightness", {"action": "up"})
    if re.fullmatch(r"(decrease|lower|reduce|turn down)( the)?( screen)? brightness( down)?|brightness down|dimmer|dim( the)? screen", t):
        return Route("brightness", {"action": "down"})
    if re.fullmatch(r"(lock)( the| my)?( computer| pc| laptop| screen| system)?", t):
        return Route("power", {"action": "lock"})
    if re.fullmatch(r"(show (me )?(the |my )?desktop|minimi[sz]e (all|everything)( the)?( windows)?)", t):
        return Route("press_keys", {"keys": "win+d"})
    m = re.fullmatch(rf"(shut ?down|turn off|power off|restart|reboot|log ?(?:off|out)|sign (?:off|out)|hibernate|(?:go to )?sleep)"
                     rf"(?: (?:the|my|this))?(?: computer| pc| laptop| system)?(?: (?:in|after) ({DURATION}))?", t)
    if m:
        word = m.group(1).replace(" ", "")
        action = {"shutdown": "shutdown", "turnoff": "shutdown", "poweroff": "shutdown", "restart": "restart",
                  "reboot": "restart", "hibernate": "hibernate", "sleep": "sleep", "gotosleep": "sleep"}.get(word, "logoff")
        return Route("power", {"action": action, "delay_seconds": parse_duration(m.group(2) or "") or 30})
    if re.fullmatch(r"(cancel|abort|stop)( the)? (shutdown|restart|reboot)", t):
        return Route("power", {"action": "cancel"})
    if re.fullmatch(r"(system|computer|pc) (status|info|health|report)|how is my (computer|pc|system)( doing)?|(cpu|ram|memory) usage", t):
        return Route("system_status", {"detail": "summary"})
    if re.fullmatch(r"(what('s| is)( my| the)?|check( my| the)?|how much|how('s| is) (my|the)) battery( (level|percentage|status|left))?|battery( status| level)?", t):
        return Route("battery_status", {})
    if re.fullmatch(r"(what('s| is) my )?(ip|ip address)|am i (online|connected)|(check )?(internet|network)( connection| status)?", t):
        return Route("network_info", {})
    if re.fullmatch(r"(show |list )?(running|open) (apps|applications|programs|processes)", t):
        return Route("list_running_apps", {})
    m = re.fullmatch(r"type (?:out )?(?!of\b|\d+ [a-z])(.+)", raw, flags=re.I)      # not "type of ...", "type 2 diabetes"
    if m:
        return Route("type_text", {"text": m.group(1)})
    m = re.fullmatch(r"(?:press|hit) (?:the )?(.+?)(?: key| keys| button)?(?: on (?:the |my )?keyboard)?", t)
    if m and parse_keys(m.group(1)):                                                 # not "press release ..."
        return Route("press_keys", {"keys": m.group(1)})
    m = re.fullmatch(r"copy (.+) to (?:the )?clipboard", raw, flags=re.I)
    if m:
        return Route("clipboard", {"action": "set", "text": m.group(1)})
    if re.fullmatch(r"(what('s| is) (in|on) )?(my |the )?clipboard", t):
        return Route("clipboard", {"action": "get"})

    # ------------------------------------------------ files
    m = re.fullmatch(r"(?:find|search for|locate|where is)(?: my| the| a)? (?:file|document|folder|pdf|photo)s?(?: named| called)? (.+)", t)
    if m:
        return Route("find_files", {"name": m.group(1)})
    m = re.fullmatch(r"(?:find|search for|locate|where is)(?: my| the| a)? (.+?) (pdf|word|docx?|excel|ppt|powerpoint|video|zip|text|txt)?(?: ?(?:files?|documents?))?", t)
    if m and (m.group(2) or re.search(r"(files?|documents?)$", t)):
        return Route("find_files", {"name": m.group(1), "extension": _EXTENSIONS.get(m.group(2) or "", "")})
    if re.fullmatch(r"(show |list )?(my )?(recent|latest|new) (downloads|files|downloaded files)", t):
        return Route("recent_files", {"folder": "Downloads"})
    m = re.fullmatch(r"open (?:file |result )?(?:number |#)?(\d+)|open the (first|second|third) (?:one|file|result)", t)
    if m:
        n = m.group(1) or {"first": "1", "second": "2", "third": "3"}[m.group(2)]
        return Route("open_file", {"path_or_number": n})
    m = re.fullmatch(r"(?:create|make|new)(?: a)?(?: new)? folder(?: named| called)? (.+?)(?: on (?:the |my )?(desktop|documents|downloads))?", t)
    if m:
        return Route("create_folder", {"name": raw[m.start(1):m.end(1)], "location": (m.group(2) or "Desktop").title()})

    # ------------------------------------------------ apps / web
    # "start writing an essay about ..." is a wish, not an app; app names are short
    m = re.fullmatch(r"(?:open|launch|(?:start|run)(?! \w+ing\b| an? ))(?: the| my)? (.+?)(?: app| application| website| site)?", raw, flags=re.I)
    if m and len(m.group(1).split()) <= 6 and m.group(1).lower() not in _VAGUE \
            and not re.match(r"^(file|result|number)\b", m.group(1).lower()):
        name = m.group(1).strip()
        article = re.match(r"^(?:a|an) +(.+)$", name, flags=re.I)
        if article:
            # "open a new tab" / "open a bank account" is a wish, not an app name:
            # let the AI handle it when one is available; offline, drop the article.
            return Route("open_app", {"name": article.group(1).strip()}, llm_preferred=True)
        return Route("open_app", {"name": name})
    m = re.fullmatch(r"(?:force (?:close|quit|stop)|kill|terminate|end)(?: the)? (.+?)(?: app| application| process| task)", t) \
        or re.fullmatch(r"(?:force (?:close|quit|stop)|kill|terminate)(?: the)? (.+)", t)
    if m and len(m.group(1).split()) <= 4 and m.group(1) not in _VAGUE:
        return Route("close_app", {"name": m.group(1), "force": True})
    m = re.fullmatch(r"(?:close|quit|exit)(?: the)? (.+?)(?: app| application| window)?", t)
    if m and len(m.group(1).split()) <= 5 and m.group(1) not in _VAGUE | {"assistant", "yourself", "program", "current", "window"}:
        return Route("close_app", {"name": m.group(1)})
    m = re.fullmatch(r"(?:search|look up|google)(?: for)? (.+?) on (youtube|google|bing|amazon|flipkart|github|wikipedia|stackoverflow|stack overflow|maps|images)", t)
    if m:
        return Route("web_search", {"query": m.group(1), "engine": m.group(2).replace(" ", "")})
    m = re.fullmatch(r"(?:search the web|search online|search|google)(?: for)? (?!my\b)(.+)", t)
    if m:
        return Route("web_search", {"query": m.group(1)})
    m = re.fullmatch(r"(?:go to|visit|browse) (?:the |my )?(.+?)(?: website| site| folder)?", t)
    if m:
        from services.apps import USER_FOLDERS, WEBSITES

        if m.group(1) in WEBSITES or m.group(1) in USER_FOLDERS or re.fullmatch(r"(https?://)?[\w-]+(\.[\w-]+)+(/\S*)?", m.group(1)):
            return Route("open_app", {"name": m.group(1)})

    # ------------------------------------------------ information
    m = re.fullmatch(r"(?:what time is it|what(?:'s| is) the time|time|current time)(?: right now| now)? in (.+?)(?: right now| now)?", t)
    if m:
        from services.info import _zone_for
        place = m.group(1).strip()
        if _zone_for(place):
            return Route("world_time", {"place": place})
    if re.fullmatch(r"(what('s| is) the )?time( is it)?( now)?|what time is it|tell me the time|(what('s| is) )?(the )?(today'?s )?date( today)?|what day is (it|today)( today)?|today'?s date", t):
        return Route("current_datetime", {})
    if re.fullmatch(r"(flip|toss)( a)? coin", t):
        return Route("flip_coin", {})
    m = re.fullmatch(r"(?:roll|throw) (?:(a|one|two|three|four|five|six|seven|eight|nine|ten|\d+) )?(?:dice|die)", t)
    if m:
        numbers = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                   "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
        n = m.group(1) or "a"
        return Route("roll_dice", {"count": numbers.get(n) or int(n)})
    m = re.fullmatch(r"(?:pick|choose|generate|give me|random)"r"(?: a)?(?: random)? number"r"(?: between (\d+) and (\d+))?",t)
    if m:
        lowest = int(m.group(1)) if m.group(1) else 1
        highest = int(m.group(2)) if m.group(2) else 100
        return Route("random_number",{"lowest": lowest, "highest": highest})
    day_words = r"(today|now|tomorrow|this week)"
    m = re.fullmatch(r"(?:how(?:'s| is) the |what(?:'s| is) the )?(weather|temperature|forecast)(?: like)?"
                     rf"(?: (?:for )?{day_words})?(?: (?:in|at|for) ([a-z .'-]+?))?(?: {day_words})?", t)
    if m:
        city, day = (m.group(3) or "").strip(), m.group(2) or m.group(4)
        if re.fullmatch(day_words, city):               # "weather for tomorrow": a day, not a city
            city, day = "", day or city
        days = 3 if (m.group(1) == "forecast" or day in ("tomorrow", "this week")) else 0
        return Route("weather", {"city": city.title(), "days": days})
    m = re.fullmatch(r"(?:will it rain|is it (?:going to )?rain(?:ing)?)(?: (?:in|at) ([a-z .'-]+?))?(?: today| tomorrow)?", t)
    if m:
        return Route("weather", {"city": (m.group(1) or "").title(), "days": 2})
    m = re.fullmatch(r"(?:(?:tell me |read |show |get )?(?:the )?(?:latest |today'?s |top )?(?:news|headlines))(?: (?:about|on|regarding) (.+))?", t)
    if m:
        return Route("news", {"topic": m.group(1) or ""})
    # Do not split a unit at a separator; greediness also allows "in" as a source unit.
    m = re.fullmatch(rf"(?:convert |what(?:'s| is) |how much is )?([$€£₹])? ?({_AMOUNT}) ?([$€£₹])? ?([a-z°/ ]*)(?<![a-z°/])(?:to|in|into) ([a-z°/ ]+)", t)
    if m and (m.group(1) or m.group(3) or m.group(4)):
        amount, source, target = _amount(m.group(2)), (m.group(1) or m.group(3) or m.group(4)).strip(), m.group(5).strip()
        if convert(amount, source, target) is not None:             # first: "10 pounds to kg" is a weight
            return Route("convert_units", {"value": amount, "from_unit": source, "to_unit": target})
        if source in CURRENCIES and target in CURRENCIES and not m.group(2).startswith(("-", "minus ")):
            return Route("convert_currency", {"amount": amount, "from_currency": source, "to_currency": target})
    m = re.fullmatch(rf"how many ([a-z°/ ]+?) in ({_AMOUNT}) ?([a-z°/ ]+)", t)     # the target unit comes first
    if m:
        amount, source, target = _amount(m.group(2)), m.group(3).strip(), m.group(1).strip()
        if convert(amount, source, target) is not None:     # not "how many people in 2 cities"
            return Route("convert_units", {"value": amount, "from_unit": source, "to_unit": target})
    maths = r"plus|minus|times|divided by|multiplied by|percent of|% of|squared|cubed|square root|to the power|raised to|sqrt|mod(?:ulo)?"
    m = re.fullmatch(rf"(?:(?:what(?:'s| is)|calculate|compute|how much is) )?"
                     rf"(?:[\d\s.,+\-*/x×÷()^%!=]+|.*(?:{maths}).*|.*(?:square root|factorial) of \d.*|\d+(?:\.\d+)?\s+factorial)", t)
    is_date_or_phone = re.search(r"\d+[-/]\d+[-/]\d+", t) or re.fullmatch(r"\+?[\d\s-]{8,}", t)
    words = re.sub(r"plus|minus|times|divided|by|multiplied|percent|of|squared|cubed|square|root|what|is|calculate|compute|how|much|sqrt|the|to|power|raised|factorial|modulo|mod", "", t)
    if m and re.search(r"\d", t) and re.search(rf"[+\-*/x×÷^%!=]|{maths}|factorial", t) and not re.search(r"[a-z]{2,}", words) and not is_date_or_phone:
        return Route("calculate", {"expression": t})
    m = re.fullmatch(r"(?:define|meaning of|what(?:'s| is| does) the meaning of|what does (.+?) mean)( .+)?", t)
    if m:
        word = (m.group(1) or m.group(2) or "").strip()
        if word and len(word.split()) <= 2:
            return Route("define_word", {"word": word})
    m = re.fullmatch(r"(?:wikipedia|wiki)(?: search)?(?: for| about)? (.+)|(?:search|look up) (.+?) on wikipedia", t)
    if m:
        return Route("wikipedia", {"topic": m.group(1) or m.group(2)})
    return None
