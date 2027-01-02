"""Understanding language and storing things: times, commands, short answers, maths, the database."""

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import helpers  # noqa: F401  (must come first)
from core import router
from core.memory import ERROR_SOURCE, Memory
from core.timeparse import describe_recurrence, duration_text, next_occurrence, parse_duration, parse_when, strip_time_phrases
from core.tools import registry
from services import info
from tools.info_tools import flip_coin, roll_dice, random_number
from utils.keys import parse_keys
from utils.text import clean_for_speech, is_stop_command, md_to_html, strip_wake_word, yes_or_no
from utils.units import convert


class TimeParseTests(unittest.TestCase):
    now = datetime(2026, 12, 10, 10, 0)   # a Thursday

    def check(self, text, expected, rec=""):
        due, r = parse_when(text, self.now)
        self.assertEqual(due, expected, text)
        self.assertEqual(r, rec, text)

    def test_relative(self):
        self.check("in 10 minutes", datetime(2026, 12, 10, 10, 10))
        self.check("In 30 minutes", datetime(2026, 12, 10, 10, 30))
        self.check("In 2 hours", datetime(2026, 12, 10, 12, 0))
        self.check("in half an hour", datetime(2026, 12, 10, 10, 30))
        self.check("after 2 hrs 15 min", datetime(2026, 12, 10, 12, 15))
        self.check("in an hour and a half", datetime(2026, 12, 10, 11, 30))

    def test_clock_and_days(self):
        self.check("at 5 pm", datetime(2026, 12, 10, 17, 0))
        self.check("at 9 am", datetime(2026, 12, 11, 9, 0))          # already past → tomorrow
        self.check("tomorrow at 9", datetime(2026, 12, 11, 9, 0))
        self.check("Tomorrow at 9 AM", datetime(2026, 12, 11, 9, 0))
        self.check("on friday at 10am", datetime(2026, 12, 11, 10, 0))
        self.check("at 7 in the evening", datetime(2026, 12, 10, 19, 0))
        self.check("2027-01-05 14:30", datetime(2027, 1, 5, 14, 30))
        self.check("on 25 december at 8 am", datetime(2026, 12, 25, 8, 0))

    def test_recurring(self):
        self.check("every day at 8 am", datetime(2026, 12, 11, 8, 0), "daily")
        self.check("every 30 minutes", datetime(2026, 12, 10, 10, 30), "every:1800")
        self.check("every monday at 9 am", datetime(2026, 12, 14, 9, 0), "weekly")
        self.check("Every weekday at 7 AM", datetime(2026, 12, 11, 7, 0), "weekdays")

    def test_weekday_at_the_exact_time_on_friday_skips_the_weekend(self):
        friday = datetime(2026, 12, 11, 7, 0)
        monday = datetime(2026, 12, 14, 7, 0)
        self.assertEqual(parse_when("Every weekday at 7 AM", friday), (monday, "weekdays"))

    def test_incomplete_duration_and_invalid_clock(self):
        for text in ("In 30", "at 25:00", "at 7:90"):
            self.assertEqual(parse_when(text, self.now), (None, ""), text)

    def test_not_a_time(self):
        for text in ("hello", "call 5 people", "", "buy 2 kg rice"):
            self.assertIsNone(parse_when(text, self.now)[0], text)

    def test_strip(self):
        self.assertEqual(strip_time_phrases("call mom in 10 minutes"), "call mom")
        self.assertEqual(strip_time_phrases("submit the report tomorrow at 5 pm"), "submit the report")

    def test_durations(self):
        for text, secs in {"5 minutes": 300, "1h30m": 5400, "an hour and a half": 5400, "90 sec": 90, "2 hours 5 min": 7500}.items():
            self.assertEqual(parse_duration(text), secs, text)
        self.assertEqual(duration_text(5400), "1 hour 30 minutes")

    def test_impossible_dates_do_not_fall_back_to_the_clock(self):
        for text in ("on 31 February 2027 at 9 AM", "February 31, 2027 at 9 AM", "31/02/2027 9 AM",
                     "2027-02-31 09:00", "on 32nd at 9 AM", "every day on 31 February 2027 at 9 AM"):
            with self.subTest(text=text):
                self.check(text, None)

    def test_ordinals_in_reminder_text_are_not_dates(self):
        for task in ("remind me to meet Ravi on the 45th floor", "check the note on the 25th page",
                     "call them on the 10th anniversary"):
            with self.subTest(task=task):
                text = task + " at 5 pm"
                self.check(text, datetime(2026, 12, 10, 17, 0))
                self.assertEqual(strip_time_phrases(text), task)

    def test_valid_dates_still_use_the_clock(self):
        for text in ("on 28 February 2027 at 9 AM", "28/02/2027 9 AM", "02/28/2027 9 AM"):
            self.check(text, datetime(2027, 2, 28, 9, 0))
        self.check("on 29 February at 9 AM", datetime(2028, 2, 29, 9, 0))
        self.check("on the 31st at 9 AM", datetime(2026, 12, 31, 9, 0))

    def test_calendar_intervals_keep_the_original_day(self):
        from core.backup import valid_recurrence

        for text, start, first, second in (
            ("every 3 months", datetime(2026, 11, 30, 12), datetime(2027, 2, 28, 12), datetime(2027, 5, 30, 12)),
            ("every 2 years", datetime(2028, 2, 29, 8), datetime(2030, 2, 28, 8), datetime(2032, 2, 29, 8)),
        ):
            due, repeat = parse_when(text, start)
            self.assertEqual(due, first)
            self.assertTrue(valid_recurrence(repeat))
            self.assertEqual(describe_recurrence(repeat), text)
            self.assertEqual(next_occurrence(due, repeat, due), second)
        self.assertEqual(strip_time_phrases("every 3 months to change the filter"), "change the filter")

    def test_calendar_repeats_leave_longer_phrases_intact(self):
        march = datetime(2027, 3, 15, 9)
        self.check("every 2nd day to water plants", None)
        self.check("every 2nd monday to clean", datetime(2026, 12, 14, 9))
        self.check("every 15th of march to celebrate", march)
        self.check("every 1st and 15th to pay", None)
        for word in ("starting", "from", "on"):
            self.check(f"every 3 months {word} 15 march to pay", march)

    def test_monthly_ordinals(self):
        self.assertEqual(parse_when("every 15th at 4 pm", self.now)[0], datetime(2026, 12, 15, 16))
        due, repeat = parse_when("every 31st", datetime(2027, 2, 4))
        self.assertEqual(due, datetime(2027, 2, 28, 9))
        self.assertEqual(next_occurrence(due, repeat, due), datetime(2027, 3, 31, 9))
        self.assertEqual(describe_recurrence(repeat), "every month on the 31st")

    def test_yearly_reminder_returns_to_leap_day(self):
        due, recurrence = parse_when("every year on 29 February at 9 AM", self.now)
        self.check("2028-02-29 09:00 yearly", due, recurrence)
        self.assertEqual(describe_recurrence(recurrence), "every year")
        for year, day in enumerate((29, 28, 28, 28, 29, 28), start=2028):
            self.assertEqual(due, datetime(year, 2, day, 9, 0))
            due = next_occurrence(due, recurrence, due)

    def test_leap_day_is_remembered_before_catching_up(self):
        due, recurrence = parse_when("on 29 February 2028 at 9 AM every year", datetime(2030, 1, 1))
        self.assertEqual(due, datetime(2030, 2, 28, 9, 0))
        self.assertEqual(next_occurrence(due, recurrence, datetime(2032, 1, 1)), datetime(2032, 2, 29, 9, 0))

    def test_plain_yearly_keeps_february_28(self):
        due = datetime(2031, 2, 28, 9, 0)
        self.assertEqual(next_occurrence(due, "yearly", due), datetime(2032, 2, 28, 9, 0))

    def test_repeating(self):
        due = datetime(2026, 12, 31, 9, 0)
        self.assertEqual(next_occurrence(due, "daily", datetime(2027, 1, 5, 10, 0)), datetime(2027, 1, 6, 9, 0))
        february = next_occurrence(datetime(2027, 1, 31, 9, 0), "monthly:31", datetime(2027, 1, 31, 9, 0))
        self.assertEqual(february, datetime(2027, 2, 28, 9, 0))
        self.assertEqual(next_occurrence(february, "monthly:31", february), datetime(2027, 3, 31, 9, 0))   # back to the 31st
        self.assertEqual(next_occurrence(datetime(2027, 1, 1, 9, 0), "weekdays", datetime(2027, 1, 1, 9, 0)), datetime(2027, 1, 4, 9, 0))
        self.assertEqual(describe_recurrence("every:7200"), "every 2 hours")


class RouterTests(unittest.TestCase):
    cases = {
        "open notepad": "open_app", "close chrome": "close_app", "volume up": "volume",
        "take a screenshot": "take_screenshot", "remind me to call mom in 10 minutes": "set_reminder",
        "set a timer for 5 minutes": "set_timer", "weather in pune": "weather", "news about cricket": "news",
        "what is 15% of 2400": "calculate", "switch to claude": "switch_model", "ask gemini what is AI": "ask_model",
        "compare models: hi": "compare_models", "check my email": "check_email", "play music": "play_music",
        "lock the computer": "power", "add milk to my to-do list": "add_todo", "what time is it": "current_datetime",
        "new chat": "new_conversation", "speak faster": "adjust_speech", "10 lbs to kgs": "convert_units",
        "100 usd to inr": "convert_currency", "show desktop": "press_keys", "press ctrl shift t": "press_keys",
        "what's the battery": "battery_status", "find my resume pdf": "find_files", "cancel the timer": "cancel_reminder",
        "remember to buy milk": "add_todo", "force close chrome": "close_app", "open resume.pdf": "open_app",
        "flip a coin": "flip_coin", "roll a dice": "roll_dice", "roll two dice": "roll_dice",
        "random number": "random_number",
        "pick a number": "random_number",
        "pick a number between 1 and 10": "random_number",
    }

    def test_routes(self):
        for text, tool in self.cases.items():
            r = router.match(text)
            self.assertIsNotNone(r, text)
            self.assertEqual(r.tool, tool, text)
            t = registry.tools[r.tool]
            self.assertTrue(registry.clean_args(t, r.args) is not None, text)      # the tool accepts these arguments
            self.assertLessEqual(set(r.args), set(t.parameters["properties"]), text)

    def test_reminder_text_is_not_cut_mid_word(self):
        # "tomorrow", "tonight" and "today" all start with "to". Only a
        # whole "to"/"about"/"for"/"that" after "remind me" may be removed.
        for text, saved in (
            ("remind me tomorrow to pay the bill at 5", "Pay the bill"),
            ("remind me tonight to lock the door", "Lock the door"),
            ("remind me today at 11 pm to call dad", "Call dad"),
            ("remind me to call mom at 5 pm", "Call mom"),
        ):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual(route.tool, "set_reminder")
                self.assertEqual(route.args["text"], saved)

    def test_two_daily_clocks_share_the_task(self):
        from unittest.mock import Mock
        from tools.productivity_tools import set_reminder

        for request, task, hours in (
            ("remind me every day at 8 am and 8 pm to take medicine", "Take medicine", [8, 20]),
            ("remind me to stretch daily at 09:00 and 17:00", "Stretch", [9, 17]),
            ("remind me to call mom and dad at 5 pm", "Call mom and dad", [17]),
            ("remind me at 6 pm to book the 7 pm and 9 pm shows", "Book the 7 pm and 9 pm shows", [18]),
            ("remind me at 5 pm that shops open at 9 am and 6 pm", "Shops open at 9 am and 6 pm", [17]),
        ):
            with self.subTest(request=request):
                route = router.match(request)
                self.assertEqual(route.args["text"], task)
                ctx = Mock()
                set_reminder(ctx, **route.args)
                saved = [call.args for call in ctx.memory.add_reminder.call_args_list]
                self.assertEqual([(label, due.hour, repeat) for label, due, repeat in saved],
                                 [(task, hour, "daily" if len(hours) == 2 else "") for hour in hours])

    def test_negative_unit_conversions(self):
        for text, value in (
            ("Convert -40 c to f", -40.0),
            ("Convert minus 40 c to f", -40.0),
            ("How many f in -2.5 c?", -2.5),
            ("How many f in minus 2.5 c?", -2.5),
        ):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual(route.tool, "convert_units")
                self.assertEqual(route.args, {"value": value, "from_unit": "c", "to_unit": "f"})
        self.assertIsNone(router.match("convert -40 usd to inr"))
        self.assertIsNone(router.match("convert minus -40 c to f"))

    def test_currency_sign_after_the_amount(self):
        for text, sign, target in (("100€ to inr", "€", "inr"), ("100 € to usd", "€", "usd"),
                                   ("100$ to inr", "$", "inr"), ("100 $ to usd", "$", "usd"),
                                   ("100£ to inr", "£", "inr"), ("100₹ to usd", "₹", "usd"),
                                   ("€100 to inr", "€", "inr")):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual(route.tool, "convert_currency")
                self.assertEqual(route.args, {"amount": 100.0, "from_currency": sign, "to_currency": target})
                self.assertIsNotNone(registry.clean_args(registry.tools[route.tool], route.args))
        self.assertEqual(router.match("10 lbs to kgs").tool, "convert_units")
        self.assertIsNone(router.match("100€ to kg"))

    def test_weather_day_is_not_a_city(self):
        for text, expected in (
            ("weather for tomorrow", {"city": "", "days": 3}),
            ("weather for today", {"city": "", "days": 0}),
            ("weather for now", {"city": "", "days": 0}),
            ("weather for this week", {"city": "", "days": 3}),
            ("weather tomorrow in Pune", {"city": "Pune", "days": 3}),
            ("weather in Pune tomorrow", {"city": "Pune", "days": 3}),
            ("weather in Pune", {"city": "Pune", "days": 0}),
            ("what's the weather like in New York this week", {"city": "New York", "days": 3}),
        ):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual(route.tool, "weather")
                self.assertEqual(route.args, expected)

    def test_time_unit_routes(self):
        for text, args in (
            ("convert 3 hours to minutes", {"value": 3.0, "from_unit": "hours", "to_unit": "minutes"}),
            ("90 sec to min", {"value": 90.0, "from_unit": "sec", "to_unit": "min"}),
            ("5 m to cm", {"value": 5.0, "from_unit": "m", "to_unit": "cm"}),
        ):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual(route.tool, "convert_units")
                self.assertEqual(route.args, args)
                self.assertIsNotNone(registry.clean_args(registry.tools[route.tool], route.args))
        self.assertIsNone(router.match("3 hours to km"))
        self.assertEqual(registry.tools["convert_units"].func(None, 3, "hours", "minutes"),
                         "3 hours = 180 minutes")

    def test_conversion_separator_is_a_complete_word(self):
        for text, value, source, target, output in (
            ("90 min to hours", 90, "min", "hours", "90 min = 1.5 hours"),
            ("90min to hours", 90, "min", "hours", "90 min = 1.5 hours"),
            ("90 minutes to hours", 90, "minutes", "hours", "90 minutes = 1.5 hours"),
            ("10 min to seconds", 10, "min", "seconds", "10 min = 600 seconds"),
            ("30 min in hours", 30, "min", "hours", "30 min = 0.5 hours"),
            ("90 min into hours", 90, "min", "hours", "90 min = 1.5 hours"),
            ("5 inch to cm", 5, "inch", "cm", "5 inch = 12.7 cm"),
            ("5 in to cm", 5, "in", "cm", "5 in = 12.7 cm"),
            ("10 kg in lbs", 10, "kg", "lbs", "10 kg = 22.0462 lbs"),
        ):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual(route.tool, "convert_units")
                self.assertEqual(route.args, {"value": value, "from_unit": source, "to_unit": target})
                self.assertIsNotNone(registry.clean_args(registry.tools[route.tool], route.args))
                self.assertEqual(registry.tools[route.tool].func(None, **route.args), output)
        self.assertIsNone(router.match("90 minto hours"))

    def test_speed_unit_routes(self):
        for text, expected_args, output in (
            ("10 mph to kmh", {"value": 10.0, "from_unit": "mph", "to_unit": "kmh"}, "10 mph = 16.0934 kmh"),
            ("5 m/s to kmph", {"value": 5.0, "from_unit": "m/s", "to_unit": "kmph"}, "5 m/s = 18 kmph"),
            ("10 knots to kmph", {"value": 10.0, "from_unit": "knots", "to_unit": "kmph"}, "10 knots = 18.52 kmph"),
            ("how many metres per second in 36 kmh", {"value": 36.0, "from_unit": "kmh",
                                                     "to_unit": "metres per second"}, "36 kmh = 10 metres per second"),
        ):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual(route.tool, "convert_units")
                self.assertEqual(route.args, expected_args)
                self.assertIsNotNone(registry.clean_args(registry.tools[route.tool], route.args))
                result = registry.tools[route.tool].func(None, **route.args)
                self.assertEqual(result, output)
        self.assertIsNone(router.match("5 m/s to cm"))

    def test_maths_commands_without_ai(self):
        for text, answer in (("sqrt 16", "4"), ("5!", "120"), ("what is 5!", "120"),
                             ("10 mod 3", "1"), ("3 + 4 =", "7")):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual(route.tool, "calculate")
                self.assertFalse(route.llm_preferred)
                self.assertTrue(info.calculate(**route.args).endswith(f"= {answer}"))
        self.assertEqual(router.match("take a screenshot!").tool, "take_screenshot")
        self.assertEqual(router.match("volume 40!").args, {"action": "set", "value": 40})
        self.assertIsNone(router.match("5 factorial examples"))
    def test_weather_unit_routes(self):
        for text in ("use fahrenheit", "Use Fahrenheit", "switch to fahrenheit", "turn on imperial",
                     "set weather units to imperial", "change units to imperial"):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual((route.tool, route.args), ("change_setting", {"key": "weather_units", "value": "imperial"}))
                self.assertFalse(route.llm_preferred)
        for text in ("use celsius", "Use Celsius", "switch to celsius", "use metric", "set weather units to metric"):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual((route.tool, route.args), ("change_setting", {"key": "weather_units", "value": "metric"}))
        self.assertIsNone(router.match("use fahrenheit to measure the oven"))
        from config.settings import SETTING_CHOICES, coerce_setting
        self.assertEqual(SETTING_CHOICES["weather_units"], ("metric", "imperial"))
        self.assertEqual(coerce_setting("weather_units", "Imperial"), "imperial")
        with self.assertRaises(ValueError):
            coerce_setting("weather_units", "kelvin")

    def test_factorial_commands(self):
        for text, answer in (("5 factorial", "120"), ("what is 5 factorial", "120"),
                             ("calculate 0 factorial", "1"), ("How much is 6 factorial?", "720"),
                             ("5.0 factorial", "120"), ("factorial of 5", "120")):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual(route.tool, "calculate")
                self.assertFalse(route.llm_preferred)
                self.assertTrue(info.calculate(**route.args).endswith(f"= {answer}"))

        for text in ("5 factorial examples", "explain 5 factorial", "5 factorials"):
            self.assertIsNone(router.match(text), text)

    def test_snooze_durations(self):
        for text, minutes in (("snooze", 10), ("snooze for 15 minutes", 15), ("snooze for 1 hour", 60),
                              ("snooze for an hour", 60), ("snooze for half an hour", 30),
                              ("snooze reminder for 2 hours", 120)):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual(route.tool, "snooze_reminder")
                self.assertEqual(route.args, {"minutes": minutes})
                self.assertIsNotNone(registry.clean_args(registry.tools[route.tool], route.args))
    def test_delete_note_and_todo_routes(self):
        route = router.match("delete note 3")
        self.assertEqual((route.tool, route.args), ("delete_note", {"note_id": 3}))
        route = router.match("remove note number 3")
        self.assertEqual((route.tool, route.args), ("delete_note", {"note_id": 3}))
        route = router.match("delete task 2")
        self.assertEqual((route.tool, route.args), ("delete_todo", {"which": "2"}))
        route = router.match("remove milk from my to-do list")
        self.assertEqual((route.tool, route.args), ("delete_todo", {"which": "milk"}))
        for text in ("delete note 3", "delete task 2", "remove milk from my to-do list"):
            r = router.match(text)
            self.assertIsNotNone(registry.clean_args(registry.tools[r.tool], r.args), text)
        self.assertIsNone(router.match("delete my notes"))

    def test_note_search_routes(self):
        for text, search in (
            ("find milk in my notes", "milk"),
            ("search my notes for milk", "milk"),
            ("Find Milk and eggs in my notes?", "Milk and eggs"),
            ("Please search my notes for 100%", "100%"),
            ("search my notes for milk on google", "milk on google"),
            ("find resume pdf in my notes", "resume pdf"),
        ):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual(route.tool, "list_notes")
                self.assertEqual(route.args, {"search": search})
                self.assertFalse(route.llm_preferred)
                self.assertEqual(registry.clean_args(registry.tools[route.tool], route.args), route.args)

        for text, tool, args in (
            ("show my notes", "list_notes", {}),
            ("find my resume pdf", "find_files", {"name": "resume", "extension": "pdf"}),
            ("search for milk", "web_search", {"query": "milk"}),
            ("take a note search my notes for milk", "add_note", {"content": "search my notes for milk"}),
        ):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertEqual((route.tool, route.args), (tool, args))

        for text in ("find in my notes", "find   in my notes", "search my notes for"):
            self.assertIsNone(router.match(text), text)

    def test_everyday_wordings(self):
        for text, tool, args in (
            ("What reminders do I have?", "list_reminders", {}),
            ("Find notes about milk", "list_notes", {"search": "milk"}),
            ("find notes about Milk and eggs", "list_notes", {"search": "Milk and eggs"}),
            ("Capture my screen", "take_screenshot", {}),
            ("How many minutes in 2 hours?", "convert_units", {"value": 2.0, "from_unit": "hours", "to_unit": "minutes"}),
            ("how many seconds in 5 minutes", "convert_units", {"value": 5.0, "from_unit": "minutes", "to_unit": "seconds"}),
            ("how many cm in 2 m", "convert_units", {"value": 2.0, "from_unit": "m", "to_unit": "cm"}),
            # the wordings that already worked
            ("Show my reminders", "list_reminders", {}),
            ("Find milk in my notes", "list_notes", {"search": "milk"}),
            ("Take a screenshot", "take_screenshot", {}),
            ("Convert 2 hours to minutes", "convert_units", {"value": 2.0, "from_unit": "hours", "to_unit": "minutes"}),
            ("5 m to cm", "convert_units", {"value": 5.0, "from_unit": "m", "to_unit": "cm"}),
            ("Set a timer for 10 minutes", "set_timer", {"duration": "10 minutes", "label": ""}),
            ("Find my resume PDF", "find_files", {"name": "resume", "extension": "pdf"}),
        ):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual((route.tool, route.args), (tool, args))
                self.assertIsNotNone(registry.clean_args(registry.tools[route.tool], route.args))
        self.assertEqual(registry.tools["convert_units"].func(None, 2, "hours", "minutes"), "2 hours = 120 minutes")

        for text in ("how many km in 3 hours", "how many people in 2 cities", "find notes about",
                     "what reminders do i have to set", "capture my screen name", "capture my screen and email it"):
            self.assertIsNone(router.match(text), text)

    def test_note_search_stays_local(self):
        for mode in ("rules", "hybrid"):
            with self.subTest(mode=mode):
                a, script, events = helpers.make_assistant(helpers.says("unexpected fallback"), mode=mode)
                a.memory.add_note("buy Milk and eggs")
                a.memory.add_note("read a book", title="Milk recipe")
                a.memory.add_note("budget 100%")
                a.memory.add_note("budget 1000")
                for text in ("find milk in my notes", "search my notes for milk"):
                    reply = a.handle(text)
                    self.assertIn("buy Milk and eggs", reply)
                    self.assertIn("read a book", reply)  # title matches too
                    self.assertNotIn("budget", reply)
                reply = a.handle("search my notes for 100%")
                self.assertIn("budget 100%", reply)
                self.assertNotIn("budget 1000", reply)
                reply = a.handle("search my notes for Milk and eggs")
                self.assertIn("buy Milk and eggs", reply)
                self.assertNotIn("read a book", reply)
                self.assertEqual(a.handle("search my notes for milk and delete note 1"), "No notes found.")
                self.assertEqual(a.handle("search my notes for missing"), "No notes found.")
                self.assertEqual([d["name"] for kind, d in events if kind == "tool"], ["list_notes"] * 6)
                self.assertEqual(script.requests, [])
                self.assertEqual(len(a.memory.list_notes()), 4)  # read-only

    def test_open_with_an_article_prefers_the_ai(self):
        for text, name in (("open a new tab", "new tab"), ("open a bank account", "bank account"),
                           ("launch a browser", "browser")):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route)
                self.assertEqual((route.tool, route.args), ("open_app", {"name": name}))
                self.assertTrue(route.llm_preferred)
        for text, name in (("open notepad", "notepad"), ("open the calculator", "calculator"),
                           ("open resume.pdf", "resume.pdf")):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertEqual((route.tool, route.args), ("open_app", {"name": name}))
                self.assertFalse(route.llm_preferred)

    def test_open_with_an_article_still_works_without_ai(self):
        a, script, events = helpers.make_assistant(mode="rules")
        with helpers.Recorder("open_app") as r:
            a.handle("open a calculator")
        self.assertEqual(r.calls, [("open_app", {"name": "calculator"})])
        self.assertEqual(script.requests, [])
    def test_date_question_wordings(self):
        for text in ("what's the date", "what is the date today", "what day is it today", "what day is it",
                     "today's date", "what's today's date", "what is the date"):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertIsNotNone(route, text)
                self.assertEqual((route.tool, route.args), ("current_datetime", {}))
        for text in ("what is the date of the exam", "what day is the meeting", "what date is the exam"):
            with self.subTest(text=text):
                route = router.match(text)
                self.assertNotEqual(getattr(route, "tool", None), "current_datetime", text)

    def test_ai_needed(self):
        for text in ("tell me a joke", "open notepad and type hello", "explain quantum computing"):
            self.assertIsNone(router.match(text), text)

    def test_not_a_command(self):
        """Sentences that used to trigger the wrong action."""
        for text in ("forget it", "forget about it", "forget that", "close this", "open it", "call me later", "call me back at 5",
                     "type of diabetes", "type 2 diabetes symptoms", "press release for my startup", "finish my homework",
                     "complete my essay on the french revolution", "start writing an essay about dogs", "go to the gym tomorrow",
                     "switch to the openai website", "use a different approach", "continue", "next", "go back", "volume of a sphere",
                     "how does a timer work", "9876543210", "12/05/2026", "50 ways to leave", "find a good restaurant"):
            self.assertIsNone(router.match(text), f"{text!r} → {router.match(text)}")

    def test_arguments(self):
        def args(text, playing=False):
            return router.match(text, playing).args
        self.assertEqual(args("increase volume to 70"), {"action": "set", "value": 70})
        self.assertEqual(args("turn the volume down by 20"), {"action": "down", "value": 20})
        for text in ("brightness to max", "set brightness to maximum", "brightness full", "full brightness"):
            with self.subTest(text=text):
                self.assertEqual(args(text), {"action": "set", "value": 100})
        self.assertEqual(args("brightness 40"), {"action": "set", "value": 40})
        self.assertEqual(args("brightness up"), {"action": "up"})
        self.assertEqual(args("brightness down"), {"action": "down"})
        self.assertEqual(args("shut down in 10 minutes"), {"action": "shutdown", "delay_seconds": 600})
        self.assertEqual(args("start a 30 second timer for eggs"), {"duration": "30 second", "label": "eggs"})
        self.assertEqual(args("go to google"), {"name": "google"})
        self.assertEqual(args("kill chrome"), {"name": "chrome", "force": True})
        self.assertEqual(args("roll a dice"), {"count": 1})
        self.assertEqual(args("roll two dice"), {"count": 2})
        self.assertEqual(args("next", playing=True), {"action": "next"})           # only while a song is loaded
        self.assertEqual(args("random number"), {"lowest": 1, "highest": 100})
        self.assertEqual(args("pick a number between 1 and 10"), {"lowest": 1, "highest": 10})          


    def test_curly_apostrophes(self):
        self.assertEqual(router.match("what\u2019s the time").tool, "current_datetime")
        self.assertEqual(router.match("don\u2019t speak").args, {"action": "mute"})
        self.assertEqual(router.match("what's the time").tool, "current_datetime")
    def test_please_after_comma(self):
        self.assertEqual(router.match("volume up, please").args, {"action": "up", "value": None})
        self.assertEqual(router.match("take a screenshot, please").tool, "take_screenshot")
        self.assertEqual(router.match("take a note buy milk, bread and eggs").args, {"content": "buy milk, bread and eggs"})
    def test_name_capitalisation(self):
        self.assertEqual(router.match("call me DJ").args["value"], "DJ")
        self.assertEqual(router.match("my name is McDonald").args["value"], "McDonald")
        self.assertEqual(router.match("my name is priya sharma").args["value"], "Priya Sharma")
    def test_cancel_named_timer(self):
        self.assertEqual(router.match("cancel the pasta timer").args, {"which": "pasta"})
        self.assertEqual(router.match("cancel the timer").args, {"which": "timer"})
        self.assertEqual(router.match("stop my timer").args, {"which": "timer"})
        self.assertEqual(router.match("cancel timer").args, {"which": "timer"})
        self.assertEqual(router.match("cancel the pasta timer").tool, "cancel_reminder")


class CancelTimersTests(unittest.TestCase):
    def setUp(self):
        self.memory = Memory(":memory:")
        due = datetime.now() + timedelta(hours=1)
        self.reminder = self.memory.add_reminder("Call mom", due)
        self.memory.add_reminder("Timer finished: 5 minutes", due)
        self.memory.add_reminder("Timer finished: eggs", due)

    def say(self, command):
        route = router.match(command)
        ctx = SimpleNamespace(memory=self.memory, emit=lambda *a, **k: None)
        return registry.tools[route.tool].func(ctx, **route.args)

    def left(self):
        return [r["id"] for r in self.memory.list_reminders(include_failed=True)]

    def test_timer_commands_keep_the_reminder(self):
        for command in ("cancel all timers", "delete my timers", "clear timers"):
            with self.subTest(command=command):
                self.setUp()
                self.assertEqual(self.say(command), "Cancelled 2 timers.")
                self.assertEqual(self.left(), [self.reminder])

    def test_no_timers(self):
        self.say("cancel all timers")
        self.assertEqual(self.say("cancel all timers"), "You have no timers.")
        self.assertEqual(self.left(), [self.reminder])

    def test_cancel_all_reminders_is_unchanged(self):
        self.say("cancel all reminders")
        self.assertEqual(self.left(), [])


class WorldTimeTests(unittest.TestCase):
    ist = timezone(timedelta(hours=5, minutes=30))

    def test_winter_and_summer_time(self):
        self.assertEqual(info.world_time("London", datetime(2026, 1, 15, 12, 0, tzinfo=self.ist)),
                         "It's 6:30 AM on Thursday, 15 January 2026 in London.")
        self.assertEqual(info.world_time("London", datetime(2026, 7, 15, 12, 0, tzinfo=self.ist)),
                         "It's 7:30 AM on Wednesday, 15 July 2026 in London.")

    def test_tomorrow_yesterday_and_unknown_place(self):
        self.assertIn("tomorrow", info.world_time("Tokyo", datetime(2026, 1, 15, 23, 30, tzinfo=self.ist)))
        self.assertIn("yesterday", info.world_time("San Francisco", datetime(2026, 1, 15, 1, 0, tzinfo=self.ist)))
        self.assertEqual(info.world_time("Atlantis", datetime(2026, 1, 15, 12, 0, tzinfo=self.ist)),
                         "I don't know the time zone for Atlantis.")
        self.assertIn("in Mumbai", info.world_time("Mumbai", datetime(2026, 1, 15, 12, 0, tzinfo=self.ist)))
        self.assertTrue(info.world_time("Asia/Tokyo", datetime(2026, 1, 15, 12, 0, tzinfo=self.ist)).startswith("It's "))

    def test_router_and_tool(self):
        for text, place in (("what time is it in London", "london"), ("time in New York", "new york")):
            route = router.match(text)
            self.assertIsNotNone(route, text)
            self.assertEqual((route.tool, route.args), ("world_time", {"place": place}))
            self.assertIsNotNone(registry.clean_args(registry.tools[route.tool], route.args), text)
        self.assertEqual(router.match("what time is it").tool, "current_datetime")
        self.assertIsNone(router.match("what time is it in 3 hours"))
        self.assertIsNone(router.match("time in Germany"))
        self.assertIn("London", registry.tools["world_time"].func(None, "London"))

class WhatsAppCountryCodeTests(unittest.TestCase):
    def test_numbers_without_country_code_use_the_default(self):
        self.assertTrue(info.whatsapp("98765 43210", "hi")[0].startswith("https://wa.me/919876543210?"))
        self.assertTrue(info.whatsapp("415 555 2671", "hi", "1")[0].startswith("https://wa.me/14155552671?"))
        self.assertTrue(info.whatsapp("07911 123456", "hi", "44")[0].startswith("https://wa.me/447911123456?"))

    def test_leading_zero_and_existing_country_code(self):
        self.assertTrue(info.whatsapp("0 415 555 2671", "hi", "+1")[0].startswith("https://wa.me/14155552671?"))
        self.assertTrue(info.whatsapp("+44 7911 123456", "hi", "91")[0].startswith("https://wa.me/447911123456?"))
        self.assertTrue(info.whatsapp("91 98765 43210", "", "91")[0].startswith("https://wa.me/919876543210?"))

    def test_numbers_that_include_a_country_code_are_kept(self):
        self.assertTrue(info.whatsapp("44 7911 123456", "hi", "91")[0].startswith("https://wa.me/447911123456?"))
        self.assertTrue(info.whatsapp("0044 7911 123456", "hi", "91")[0].startswith("https://wa.me/447911123456?"))
        self.assertTrue(info.whatsapp("1 415 555 2671", "hi", "91")[0].startswith("https://wa.me/14155552671?"))
        self.assertTrue(info.whatsapp("0091 98765 43210", "hi", "1")[0].startswith("https://wa.me/919876543210?"))

    def test_short_numbers_always_get_the_default_code(self):
        self.assertTrue(info.whatsapp("9123456789", "hi", "91")[0].startswith("https://wa.me/919123456789?"))
        self.assertTrue(info.whatsapp("0151 23456789", "hi", "49")[0].startswith("https://wa.me/4915123456789?"))

    def test_setting_is_validated(self):
        from config.settings import coerce_setting
        self.assertEqual(coerce_setting("whatsapp_country_code", "+44"), "44")
        self.assertEqual(coerce_setting("whatsapp_country_code", "91"), "91")
        with self.assertRaises(ValueError):
            coerce_setting("whatsapp_country_code", "abc")
        with self.assertRaises(ValueError):
            coerce_setting("whatsapp_country_code", "1234")

class CoinAndDiceTests(unittest.TestCase):
    def test_flip_coin(self):
        for side in ("heads", "tails"):
            with patch("random.choice", return_value=side):
                self.assertEqual(flip_coin(None), f"It's {side}!")

    def test_roll_dice(self):
        with patch("random.randint", return_value=4):
            self.assertEqual(roll_dice(None), "You rolled a 4!")
        with patch("random.randint", side_effect=[3, 5]):
            self.assertEqual(roll_dice(None, 2), "You rolled 3, 5. Total: 8.")

    def test_dice_limit(self):
        for count in (0, 11, 50):
            self.assertEqual(roll_dice(None, count), "I can roll between 1 and 10 dice at once.")

    def test_random_number(self):
        with patch("random.randint", return_value=7):
            self.assertEqual(random_number(None), "Your random number is 7!")
            self.assertEqual(random_number(None, 1, 10), "Your random number is 7!")

    def test_random_number_limits(self):
        with patch("random.randint", return_value=10) as mocked:
            result = random_number(None, 1, 10)
            self.assertEqual(result, "Your random number is 10!")
            mocked.assert_called_with(1, 10)

    def test_random_number_reversed_range(self):
        result = random_number(None, 10, 1)
        self.assertIn("lowest number cannot be greater", result.lower())


class TextTests(unittest.TestCase):
    def test_stop_words(self):
        for t in ("stop", "Stop speaking.", "please stop", "shut up", "stop reading", "radheya stop", "bas karo"):
            self.assertTrue(is_stop_command(t, "radheya"), t)
        for t in ("stop the music and play jazz", "open stopwatch"):
            self.assertFalse(is_stop_command(t, "radheya"), t)

    def test_wake_word(self):
        self.assertEqual(strip_wake_word("Hey Radheya, open chrome", "radheya"), (True, "open chrome"))
        self.assertEqual(strip_wake_word("open chrome, radheya", "radheya"), (True, "open chrome"))
        self.assertFalse(strip_wake_word("open chrome", "radheya")[0])
        self.assertFalse(strip_wake_word("what does karnaradheya mean", "radheya")[0])

    def test_misheard_wake_word(self):
        for heard in ("Radhya, open chrome", "hey radheyaa open chrome", "Radhe ya open chrome", "राधेय open chrome", "open chrome radhya"):
            self.assertEqual(strip_wake_word(heard, "Radheya"), (True, "open chrome"), heard)
        for other in ("radhe radhe", "radhika open chrome", "call radha", "radhyana open chrome"):
            self.assertFalse(strip_wake_word(other, "radheya")[0], other)
        self.assertTrue(is_stop_command("radhya stop", "radheya"))
        self.assertFalse(strip_wake_word("radhya open chrome", "jarvis")[0])        # only for this name

    def test_yes_or_no(self):
        for t in ("yes", "Yes please.", "ok", "sure, go ahead", "do it", "haan bhej do", "हाँ", "हां जी"):
            self.assertIs(yes_or_no(t), True, t)
        for t in ("no", "no, don't send it", "okay, never mind", "don't do it", "cancel", "नहीं", "जी नहीं"):
            self.assertIs(yes_or_no(t), False, t)
        for t in ("send it to Rahul instead", "yes but change the subject", "ok what time is it", ""):
            self.assertIsNone(yes_or_no(t), t)          # must never count as a yes

    def test_speech_cleanup(self):
        out = clean_for_speech("**Hello** see https://x.com\n```print(1)```", 500)
        self.assertNotIn("**", out)
        self.assertNotIn("https", out)
        self.assertIn("5 * 3", clean_for_speech("5 * 3 = 15"))
        self.assertIn("my_file_name", clean_for_speech("my_file_name.txt"))

    def test_html_is_escaped(self):
        self.assertNotIn("<img", md_to_html('<img src=x onerror="alert(1)"> **bold**'))
        self.assertIn("<b>bold</b>", md_to_html("**bold**").replace("strong>", "b>"))


class KeysUnitsMathsTests(unittest.TestCase):
    def test_keys(self):
        self.assertEqual(parse_keys("control shift t"), (["ctrl", "shift", "t"], 1))
        self.assertEqual(parse_keys("tab 3 times"), (["tab"], 3))
        self.assertEqual(parse_keys("ctrl + plus"), (["ctrl", "+"], 1))
        self.assertIsNone(parse_keys("release for my startup"))

    def test_units(self):
        self.assertAlmostEqual(convert(10, "lbs", "kgs"), 4.5359, 3)
        self.assertAlmostEqual(convert(100, "fahrenheit", "celsius"), 37.778, 3)
        # Singular and plural degree expressions convert the same way.
        for singular, plural in (("degree Celsius", "degrees Celsius"),
                                 ("degree Fahrenheit", "degrees Fahrenheit"),
                                 ("degree Kelvin", "degrees Kelvin")):
            self.assertAlmostEqual(convert(100, singular, "degree Fahrenheit"),
                                   convert(100, plural, "degrees Fahrenheit"), 6)
        self.assertAlmostEqual(convert(100, "degree Celsius", "degree Fahrenheit"), 212.0, 6)
        self.assertAlmostEqual(convert(32, "degree Fahrenheit", "degree Celsius"), 0.0, 6)
        self.assertAlmostEqual(convert(0, "degree Celsius", "degree Kelvin"), 273.15, 6)
        self.assertAlmostEqual(convert(273.15, "degree Kelvin", "degrees Celsius"), 0.0, 6)
        self.assertAlmostEqual(convert(5, "km", "miles"), 3.1069, 3)
        self.assertIsNone(convert(1, "kg", "miles"))

    def test_speed_units(self):
        for amount, source, target, expected in (
            (10, "mph", "kmh", 16.09344),
            (5, "m/s", "kmph", 18),
            (5, "mps", "km/h", 18),
            (10, "knots", "kmph", 18.52),
            (1, "knot", "kph", 1.852),
            (5, "meters per second", "kmh", 18),
            (5, "metres per second", "kmh", 18),
            (1, "meter per second", "kmh", 3.6),
            (1, "metre per second", "kmh", 3.6),
        ):
            with self.subTest(source=source, target=target):
                self.assertAlmostEqual(convert(amount, source, target), expected)
                self.assertAlmostEqual(convert(expected, target, source), amount)
        self.assertIsNone(convert(1, "m/s", "m"))
        self.assertIsNone(convert(1, "kmh", "kg"))
        self.assertAlmostEqual(convert(5, "m", "cm"), 500)

    def test_time_units(self):
        for amount, source, target, expected in (
            (3, "hours", "minutes", 180),
            (2, "days", "hours", 48),
            (90, "seconds", "minutes", 1.5),
            (1, "week", "day", 7),
            (2, "hrs", "sec", 7200),
            (1, "wk", "d", 7),
            (5, "m", "cm", 500),
        ):
            with self.subTest(source=source, target=target):
                self.assertAlmostEqual(convert(amount, source, target), expected)
                self.assertAlmostEqual(convert(expected, target, source), amount)
        self.assertIsNone(convert(3, "hours", "km"))
        self.assertIsNone(convert(5, "m", "sec"))

    def test_calculator(self):
        for text, answer in {
            "15% of 2,400": "360", "20% off 500": "400", "200 + 10%": "220", "5x3": "15", "2 to the power 10": "1,024",
            "square root of 144": "12", "factorial of 5": "120", "1,00,000 / 4": "25,000", "0.1+0.2": "0.3", "log(8,2)": "3",
        }.items():
            self.assertTrue(info.calculate(text).endswith(f"= {answer}"), info.calculate(text))

    def test_calculator_limits(self):
        """These used to freeze the app or crash."""
        for text in ("9**9**9", "factorial(5000000)", "99999**99999", "(-8)**0.5", "10/0", "__import__('os')", "(" * 250, "1e308*10"):
            self.assertNotIn("= ", info.calculate(text).replace(text, ""), text)


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.m = Memory(":memory:")

    def test_conversation_context(self):
        self.m.add_message("user", "hello")
        self.m.add_message("assistant", "hi!")
        self.assertEqual([x["role"] for x in self.m.recent_messages()], ["user", "assistant"])
        old = self.m.conversation_id
        self.m.new_conversation()
        self.assertNotEqual(old, self.m.conversation_id)
        self.assertEqual(self.m.recent_messages(), [])

    def test_failed_turns_are_not_context(self):
        for role, text, source in (("user", "weather?", "text"), ("assistant", "I couldn't reach the AI model: quota", ""),
                                   ("user", "again", "text"), ("assistant", "No internet", ERROR_SOURCE),
                                   ("user", "hi", "text"), ("assistant", "Hello!", "groq/x")):
            self.m.add_message(role, text, source)
        self.assertEqual([x["content"] for x in self.m.context_messages()], ["hi", "Hello!"])

    def test_contacts(self):
        self.m.upsert_contact("Ritesh Kumar", "r@example.com")
        self.assertEqual(self.m.find_contact("ritesh")["email"], "r@example.com")
        self.assertIsNone(self.m.find_contact("zzz"))
        self.m.upsert_contact("Ritesh Patil", "p@example.com")
        self.assertIsNone(self.m.find_contact("ritesh"))                # two people: never pick one silently
        self.assertEqual(len(self.m.match_contacts("ritesh")), 2)
        self.assertEqual(self.m.find_contact("Ritesh Patil")["email"], "p@example.com")

    def test_settings(self):
        self.m.set_setting("tts_rate", 200)
        self.m.set_setting("voice_enabled", False)
        self.assertEqual(self.m.get_setting("tts_rate"), 200)
        self.assertIs(self.m.get_setting("voice_enabled"), False)
        self.m.set_setting("theme", "pink")                             # damaged values can't break the app
        self.m.set_setting("tts_rate", "99999")
        self.assertEqual((self.m.get_setting("theme"), self.m.get_setting("tts_rate")), ("dark", 320))

    def test_memories(self):
        self.m.remember("User likes tea")
        self.m.remember("user likes tea")   # duplicate ignored
        self.assertEqual(len(self.m.list_memories()), 1)
        for vague in ("it", "that", "e", "about it", "%", "_"):
            self.assertEqual(self.m.forget(vague), 0, vague)            # "forget it" used to delete everything with "it"
        self.assertEqual(self.m.forget("tea"), 1)

    def test_ambiguous_matches_leave_all_rows_alone(self):
        self.m.add_todo("Call mom")
        self.m.add_todo("Call the bank")
        tasks = self.m.list_todos()
        self.assertIsNone(self.m.complete_todo("call"))
        self.assertIsNone(self.m.delete_todo("call"))
        self.assertEqual(self.m.list_todos(include_done=True), tasks)

        self.m.remember("My car is blue")
        self.m.remember("My car insurance ends in May")
        facts = self.m.list_memories()
        self.assertEqual(self.m.forget("car"), 0)
        self.assertEqual(self.m.list_memories(), facts)

    def test_todos(self):
        self.m.add_todo("Read it all")
        self.m.add_todo("Pay electricity bill")
        self.assertIsNone(self.m.complete_todo("it is"))
        self.assertEqual(self.m.complete_todo("the electric bill")["task"], "Pay electricity bill")


if __name__ == "__main__":
    unittest.main()