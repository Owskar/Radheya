# Optional local vocabulary (desktop / CLI)

In the desktop Settings tab, select **Edit local vocabulary…** and enter
confirmed spellings together with common mishearings. For example:

```json
{"Blue Moon": ["Blue Mohn"], "Lake Iris": ["Lake Ires"]}
```

Save to confirm the list, or cancel to keep your current list. It lives in
`local_vocabulary.json` in Radheya's existing data directory. An empty object
(`{}`) disables suggestions. No profile, new dependency or network access is
needed. The CLI uses the same local list.

When an accepted voice transcript (after the existing wake-word gate) includes
a known mishearing, its original text is displayed separately from the proposed
spelling. It is not submitted to the assistant; type the desired text and send
it explicitly. The suggestion cannot confirm, stop or execute a command. An
actual literal stop command continues to work normally. Unmatched voice input
and typed input retain their existing handling. A malformed local file raises
an error without rewriting it or forwarding the affected voice transcript.
Browser speech input is unchanged in this first desktop/CLI version.

The list contains only entries deliberately saved by the user. Recognized
speech is not added to it. Review messages are transient, not stored as chat
history. The saved spelling itself does not bypass existing command safeguards.

Offline tests:

```sh
python tests/test_local_vocabulary.py
python -m unittest discover -s tests -p test_ui.py -k LocalVocabularyUITests
```

The latter uses Qt's offscreen test platform and synthetic transcripts.
