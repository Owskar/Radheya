"""Offline tests for local vocabulary suggestions: no microphone or services."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from utils.local_vocabulary import LocalVocabulary, Suggestion


class LocalVocabularyTests(unittest.TestCase):
    def setUp(self):
        self.words = LocalVocabulary({"Blue Moon": ["Blue Mohn"], "Lake Iris": ["Lake Ires"]})

    def test_preserve_confirmed_spelling(self):
        result = self.words.suggest(" Blue Moon! ")
        self.assertEqual(result.original, " Blue Moon! ")
        self.assertEqual(result.suggestions, ())

    def test_suggest_original_and_exact_span(self):
        result = self.words.suggest("Open Blue Mohn.")
        self.assertEqual(result.original, "Open Blue Mohn.")
        self.assertEqual(result.suggestions, (Suggestion(5, 14, "Blue Mohn", "Blue Moon"),))

    def test_case_and_whitespace(self):
        result = self.words.suggest("blue\tMOHN")
        self.assertEqual(result.suggestions, (Suggestion(0, 9, "blue\tMOHN", "Blue Moon"),))

    def test_empty_and_unknown(self):
        for transcript in ("", "Blue Monday", "Open browser"):
            result = self.words.suggest(transcript)
            self.assertEqual(result.original, transcript)
            self.assertEqual(result.suggestions, ())

    def test_no_partial_word(self):
        self.assertEqual(self.words.suggest("Blue Mohnton").suggestions, ())

    def test_multiple_suggestions_and_repetition(self):
        result = self.words.suggest("Blue Mohn, Lake Ires, Blue Mohn")
        self.assertEqual([x.spelling for x in result.suggestions],
                         ["Blue Moon", "Lake Iris", "Blue Moon"])

    def test_canonical_phrase_protected_against_alias(self):
        words = LocalVocabulary({"Blue Moon": [], "Mohn": ["Moon"]})
        self.assertEqual(words.suggest("Blue Moon").suggestions, ())

    def test_conflicting_aliases_rejected(self):
        with self.assertRaises(ValueError):
            LocalVocabulary({"Blue Moon": ["Blue Mohn"], "Lake Iris": ["blue mohn"]})
        with self.assertRaises(ValueError):
            LocalVocabulary({"Blue Moon": [], "Lake Iris": ["blue moon"]})

    def test_overlapping_suggestions_are_not_guesses(self):
        words = LocalVocabulary({"first": ["blue flower"], "second": ["flower green"]})
        self.assertEqual(words.suggest("blue flower green").suggestions, ())

    def test_suggestion_is_not_command_or_confirmation(self):
        words = LocalVocabulary({"yes": ["yess"], "stop": ["stap"], "shutdown": ["shut down"]})
        for original, spelling in (("yess", "yes"), ("stap", "stop"), ("shut down", "shutdown")):
            result = words.suggest(original)
            self.assertEqual(result.original, original)
            self.assertEqual(result.suggestions[0].spelling, spelling)
            self.assertFalse(hasattr(result, "execute"))

    def test_unicode_word_boundary(self):
        words = LocalVocabulary({"नमस्ते": ["नम"]})
        self.assertEqual(words.suggest("नमः").suggestions, ())

    def test_explicit_local_save_reload_and_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "words.json"
            self.assertEqual(LocalVocabulary.load(path).suggest("Blue Mohn").suggestions, ())
            self.words.save(path)
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("Open Blue Mohn.", text)
            restored = LocalVocabulary.load(path)
            self.assertEqual(restored.suggest("Blue Mohn"), self.words.suggest("Blue Mohn"))
            self.assertEqual(LocalVocabulary().suggest("Blue Mohn").suggestions, ())

    def test_invalid_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "words.json"
            for bad in ("not json", "null", '{"Name":"wrong"}', '{"Name":[],"Name":[]}'):
                path.write_text(bad, encoding="utf-8")
                with self.assertRaises(ValueError):
                    LocalVocabulary.load(path)
                self.assertEqual(path.read_text(encoding="utf-8"), bad)


if __name__ == "__main__":
    unittest.main()
