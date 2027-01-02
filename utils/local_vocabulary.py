"""Local vocabulary suggestions for speech transcripts (Radheya #139).

The caller displays suggestions alongside the unchanged transcript. This module
does not submit requests, interpret commands, access audio, or call a service.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
import tempfile
from pathlib import Path
import re
import unicodedata


@dataclass(frozen=True)
class Suggestion:
    start: int
    end: int
    heard: str
    spelling: str


@dataclass(frozen=True)
class VocabularyResult:
    original: str
    suggestions: tuple[Suggestion, ...]


def _phrase(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Vocabulary entries must be nonempty strings")
    return " ".join(text.split())


def _pattern(phrase: str) -> re.Pattern:
    # Multiword aliases tolerate whitespace variation but not arbitrary typos.
    return re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, phrase.split())) +
                      r"(?!\w)", re.IGNORECASE)


def _matches(pattern: re.Pattern, text: str):
    for match in pattern.finditer(text):
        start, end = match.span()
        # Unicode combining marks belong to the word even though Python's
        # regex word class does not include them.
        if start and unicodedata.category(text[start - 1]).startswith("M"):
            continue
        if end < len(text) and unicodedata.category(text[end]).startswith("M"):
            continue
        yield start, end


def _overlap(a, b) -> bool:
    return a[0] < b[1] and b[0] < a[1]


class LocalVocabulary:
    """One installation's explicitly saved spellings and common mishearings.

    A JSON file may be saved or loaded by an explicit caller-supplied path.
    No transcript is stored and no profile or command API is needed.
    """

    def __init__(self, words: dict[str, list[str]] | None = None):
        if words is None:
            words = {}
        if not isinstance(words, dict):
            raise ValueError("Vocabulary must be a mapping")
        self._words: dict[str, list[str]] = {}
        canonical = {}
        aliases = {}
        for spelling, mishearings in words.items():
            _phrase(spelling)
            key = _phrase(spelling).casefold()
            if key in canonical:
                raise ValueError("Duplicate confirmed spelling")
            canonical[key] = spelling
            if not isinstance(mishearings, list):
                raise ValueError("Mishearings must be a list")
            self._words[spelling] = []
            for alias in mishearings:
                alias = _phrase(alias)
                k = alias.casefold()
                if k in aliases and aliases[k] != spelling:
                    raise ValueError("Ambiguous mishearing")
                aliases[k] = spelling
                if alias not in self._words[spelling]:
                    self._words[spelling].append(alias)
        for k, spelling in aliases.items():
            if k in canonical and canonical[k] != spelling:
                raise ValueError("Mishearing conflicts with a confirmed spelling")

    def suggest(self, transcript: str) -> VocabularyResult:
        if not isinstance(transcript, str):
            raise ValueError("Transcript must be a string")
        protected = [span for spelling in self._words
                     for span in _matches(_pattern(_phrase(spelling)), transcript)]
        candidates = set()
        for spelling, aliases in self._words.items():
            for alias in aliases:
                for start, end in _matches(_pattern(alias), transcript):
                    if any(_overlap((start, end), span) for span in protected):
                        continue
                    candidates.add(Suggestion(start, end, transcript[start:end], spelling))
        # Never choose silently between overlapping, conflicting candidates.
        suggestions = tuple(sorted(
            (s for s in candidates if not any(
                other != s and _overlap((s.start, s.end), (other.start, other.end))
                for other in candidates)),
            key=lambda s: (s.start, s.end, s.spelling)))
        return VocabularyResult(transcript, suggestions)

    def save(self, path: Path) -> None:
        """Save only the confirmed vocabulary, not recognized speech."""
        # A concurrent reader sees either the previous valid list or the new one.
        fd, name = tempfile.mkstemp(prefix=".vocabulary-", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(self.to_json())
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)

    def to_json(self) -> str:
        return json.dumps(self._words, ensure_ascii=False, indent=2) + "\n"

    @classmethod
    def load(cls, path: Path) -> LocalVocabulary:
        """Missing vocabulary is empty; malformed files fail without rewriting."""
        try:
            content = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls()
        return cls.from_json(content)

    @classmethod
    def from_json(cls, content: str) -> LocalVocabulary:
        """Validate explicit local edits before changing the saved file."""
        def checked_object(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError("Duplicate vocabulary entry")
                obj[key] = value
            return obj
        data = json.loads(content, object_pairs_hook=checked_object)
        if not isinstance(data, dict):
            raise ValueError("Vocabulary must be a mapping")
        return cls(data)
