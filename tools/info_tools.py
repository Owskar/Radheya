"""Information tools: time, weather, news, web, knowledge, maths, currency."""

from __future__ import annotations

import random
from datetime import datetime
from urllib.parse import urlsplit

from core.timeparse import parse_when
from core.tools import P, ToolResult, tool
from services import info
from services.web import PageError


def show(ctx, url: str, label: str, doing: str = "Opening") -> ToolResult:
    """Open the page here, or (web version) hand the link to the person's own browser."""
    if ctx.open_url(url, label):
        return ToolResult(f"{doing} {label}.")
    return ToolResult(f"Tap the button to open {label}: {url}", speak=f"Tap the button to open {label}.")


@tool("current_datetime", "Current local date, time and day of the week.", category="info")
def current_datetime(ctx):
    now = datetime.now()
    return f"It's {now.strftime('%I:%M %p').lstrip('0')} on {now.strftime('%A, %d %B %Y')}."


@tool("world_time", "Current time and weekday in a city, country or time zone, e.g. 'London' or 'Asia/Tokyo'.",
      {"place": P("string", "City, country or time zone")}, ["place"], category="info")
def world_time(ctx, place: str):
    return info.world_time(place)


@tool("flip_coin", "Flip a coin and return the result.", category="info")
def flip_coin(ctx):
    result = random.choice(["heads", "tails"])
    return f"It's {result}!"


@tool("roll_dice", "Rolls one or more dice and returns the result.",
      {"count": P("integer", "How many dice (1-10)")}, category="info")
def roll_dice(ctx, count: int = 1):
    if count < 1 or count > 10:
        return "I can roll between 1 and 10 dice at once."
    rolls = [random.randint(1, 6) for _ in range(count)]
    if count == 1:
        return f"You rolled a {rolls[0]}!"
    return f"You rolled {', '.join(str(r) for r in rolls)}. Total: {sum(rolls)}."


@tool("weather", "Current weather or a forecast for a city (default city if omitted).",
      {"city": P("string", "City name"), "days": P("integer", "0 = now, 1-3 = forecast days")}, category="info")
def weather(ctx, city: str = "", days: int = 0):
    city = city or str(ctx.setting("default_city") or "")
    if not city and not ctx.desktop:                 # the server's own location would be wrong
        return "Which city? You can also say 'set my city to Pune'."
    return info.weather(city, days, str(ctx.setting("weather_units") or "metric"))


def _current_time() -> datetime:
    return datetime.now()


@tool("days_until", "How many calendar days are left until a date or weekday.",
      {"when": P("string", "Date or day, e.g. '25 December' or 'Friday'")}, ["when"], category="info")
def days_until(ctx, when: str):
    now = _current_time()
    due, _ = parse_when(when, now)
    if due is None:
        return ToolResult(f"I couldn't find a date in '{when}'.", ok=False)
    today = now.date()
    days = (due.date() - today).days
    label = f"{due.strftime('%A')}, {due.strftime('%d %B %Y')}"
    if days < 0:
        return f"{label} was {-days} day{'s' if -days != 1 else ''} ago."
    if days == 0:
        return f"{label} is today."
    return f"{days} day{'s' if days != 1 else ''} until {label}."


@tool("news", "Latest headlines, or news about a topic.",
      {"topic": P("string", "Optional topic, e.g. 'cricket', 'AI'"), "count": P("integer", "How many (1-10)")},
      category="info", untrusted=True)
def news(ctx, topic: str = "", count: int = 5):
    return info.news(topic, str(ctx.setting("news_country") or "in"), count)


@tool("web_search", "Open a web search in the browser.",
      {"query": P("string", "What to search"),
       "engine": P("string", "Default google", enum=list(info.SEARCH_ENGINES))},
      ["query"], category="web")
def web_search(ctx, query: str, engine: str = "google"):
    return show(ctx, *info.web_search(query, engine))


@tool("youtube_play", "Find a video/song on YouTube and start playing it.",
      {"query": P("string", "Video or song name")}, ["query"], category="web", untrusted=True)
def youtube_play(ctx, query: str):
    return show(ctx, *info.youtube_video(query), doing="Playing")


@tool("open_url", "Open a web address in the browser.", {"url": P("string", "Web address")}, ["url"], category="web",
      acts=True, summary=lambda a: f"open {a.get('url')}")
def open_url(ctx, url: str):
    address = info.web_address(url)
    if not address:
        return ToolResult(f"'{url}' isn't a web address.", ok=False)
    return show(ctx, address, urlsplit(address).hostname or address)


@tool("read_webpage", "Download the text of a web page or online PDF so you can summarise it or answer questions about it.",
      {"url": P("string", "Page address")}, ["url"], category="web", untrusted=True,
      summary=lambda a: f"open {a.get('url')} to read it")
def read_webpage(ctx, url: str):
    try:
        return info.fetch_page(url)
    except PageError as e:
        return ToolResult(str(e), ok=False)


@tool("wikipedia", "Short Wikipedia summary of a topic.",
      {"topic": P("string", "Topic"), "sentences": P("integer", "Number of sentences")}, ["topic"], category="info",
      untrusted=True)
def wikipedia(ctx, topic: str, sentences: int = 3):
    return info.wikipedia(topic, sentences)


@tool("define_word", "Dictionary definition of an English word.", {"word": P("string", "Word")}, ["word"], category="info")
def define_word(ctx, word: str):
    return info.define(word)


@tool("calculate", "Evaluate a maths expression exactly (+ - * / ** %, sqrt, log, factorial, 'x% of y'; sin/cos/tan "
      "use radians, so write sin(radians(30))).",
      {"expression": P("string", "Expression, e.g. '15% of 2400' or 'sqrt(2)*10'")}, ["expression"], category="info")
def calculate(ctx, expression: str):
    return info.calculate(expression)


@tool("convert_currency", "Convert money between currencies using live rates.",
      {"amount": P("number", "Amount"), "from_currency": P("string", "e.g. USD"), "to_currency": P("string", "e.g. INR")},
      ["amount", "from_currency", "to_currency"], category="info")
def convert_currency(ctx, amount: float, from_currency: str, to_currency: str):
    return info.convert_currency(amount, from_currency, to_currency)


@tool("convert_units", "Convert length, weight, volume, area, speed, time, data size or temperature.",
      {"value": P("number", "Amount"), "from_unit": P("string", "e.g. lbs"), "to_unit": P("string", "e.g. kg")},
      ["value", "from_unit", "to_unit"], category="info")
def convert_units(ctx, value: float, from_unit: str, to_unit: str):
    return info.convert_units(value, from_unit, to_unit)


@tool("whatsapp_message", "Open WhatsApp with a message ready for a contact or phone number.",
      {"to": P("string", "Contact name or phone number"), "message": P("string", "Message text")},
      ["to"], category="communication", acts=True, summary=lambda a: f"open WhatsApp with a message to {a.get('to')}")
def whatsapp_message(ctx, to: str, message: str = ""):
    phone = to
    if sum(ch.isdigit() for ch in to) < 7:
        found = ctx.memory.match_contacts(to)
        if len(found) > 1:
            return f"Which {to} do you mean: {', '.join(c['name'] for c in found[:5])}?"
        if not found or not found[0].get("phone"):
            return f"I don't have a phone number for {to}. Say 'add contact {to} with phone 98xxxxxxxx'."
        phone = found[0]["phone"]
    result = show(ctx, *info.whatsapp(phone, message, ctx.setting("whatsapp_country_code")))
    result.text += " Press send in WhatsApp when it looks right."
    return result
