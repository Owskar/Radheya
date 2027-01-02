# Radheya

**Control your PC by voice, with any AI model.**

[![Tests](https://github.com/Owskar/Radheya/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Owskar/Radheya/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

<p align="center">
  <img src="docs/demo.gif" width="560" alt="Radheya sets a reminder, converts hours to minutes and finds a note at once, then shows an e-mail and asks before sending it">
  <br>
  <sub>Real app screens. The e-mail is an example.</sub>
</p>

> I've called my laptop *Radheya* since 2021. Then I taught it to listen.
>
> Radheya is another name for Karna, the loyal and generous hero of the Mahabharata.

A desktop assistant you can **talk to or type to**. It controls your PC, manages reminders, e-mail, notes and files,
and answers questions using **any AI model you choose**: Claude, OpenAI GPT, Google Gemini, or local / open models
such as **Qwen, Llama and Kimi** through Ollama or LM Studio. It **speaks** its answers, and you can say **“stop”**
at any moment to cut it off. It **remembers** your conversations and personal facts in a small local
**SQLite** database. Use it in a desktop window, in the terminal, or as a **web version** in a browser or on your phone
(also as a **Docker** image).

![Chat window](docs/screenshot_chat.png)

---

## ✨ What's new in v2 (compared with v1)

| v1 (Adaptive Voice-Controlled PC) | v2 (this version) |
|---|---|
| Hard-coded `if "open" in command` chain | **AI tool-calling**: the model decides which of 70+ actions to run, chains steps (“open Notepad and type hello”) and writes texts. A fast offline rules router still handles simple commands instantly. |
| Gemini only | **11 providers**: Claude, GPT, Gemini, Ollama (Qwen / Llama / Kimi), LM Studio, Kimi API, Qwen API, DeepSeek, Groq, OpenRouter, any OpenAI-compatible server. Switch by voice, automatic **fallback** when one fails, **“ask Gemini …”**, and **“compare models: …”** side by side. |
| Listen only, blocking Streamlit loop | **Listens and speaks**. Speech can be interrupted instantly (“stop”, Esc, Stop button). Hands-free mode with optional **wake word** and follow-up window. Push-to-talk. |
| No memory | **SQLite memory**: conversation context, long-term facts (“remember that…”), searchable history. |
| Voice only | **Typing box** with command history (↑/↓), plus voice. |
| Reminder fixed at 10 s, lost on restart | Natural time (“tomorrow at 9”, “every weekday at 7”, “in half an hour”), repeating reminders, timers, snooze. Stored in the database, so they survive restarts. Desktop notification plus spoken alert. |
| E-mail: hard-coded contacts, fixed body | Contacts managed by voice. The AI writes subject and body. CC, attachments, **confirmation before sending**, **read your inbox** (IMAP). |
| 9 hard-coded apps | Opens **any installed app** (indexes the Start Menu and Store apps), websites, folders and URLs, with fuzzy names (“open vs code”). |
| API keys & password in source code | All secrets in `.env`, never in code or the database. |

## 🧰 Features

- **AI brains:** switch models live, fallback chain, compare models, ask a specific model. Models without native tool-calling still work (prompted JSON tools).
- **Screen understanding:** “what's on my screen?” / “what does this error mean?” sends a screenshot to a vision model.
- **Apps & web:** open or close any app, websites, folders · Google / YouTube / Amazon / GitHub search · play a song on YouTube · read and summarise web pages · WhatsApp message.
- **PC control:** volume, brightness, lock / sleep / shutdown / restart (with confirmation and cancel), screenshots, type text, keyboard shortcuts, clipboard, system / battery / network status, running apps.
- **Files:** find files, recent downloads, open by number, create folders, save text files, delete to the Recycle Bin (with confirmation).
- **Productivity:** reminders, alarms, timers, snooze, notes, to-do list with priorities, contacts.
- **E-mail:** compose and send (CC, attachments incl. “latest screenshot”), check unread, read e-mail N.
- **Info (no keys needed):** time and date, weather and 3-day forecast, news by topic, Wikipedia, dictionary, exact calculator, currency conversion.
- **Voice:** offline voice (pyttsx3) or natural neural voices (Edge TTS, e.g. Indian English), speed / volume / male-female by voice, mute, read clipboard / file / PDF aloud.
- **Optional local vocabulary (desktop / CLI):** [save common mishearings and review spelling suggestions](docs/local-vocabulary.md) without automatically submitting the transcript.
- **UI:** dark desktop window with Chat, Reminders, Notes & To-dos, Memory & Contacts, History and Settings tabs; tray icon; shortcuts (Enter, Esc, Ctrl+M, Ctrl+N, F1).

## 🚀 Setup (Windows)

1. Install **Python 3.12** (3.11 and 3.13 work too; 3.14 and newer don't yet, because some voice packages are missing there).
   It may be installed next to a newer Python: the launcher picks the right one.
2. Double-click **`run_windows.bat`**. It creates a virtual environment, installs everything, creates `.env`, opens it
   and starts the assistant.
3. Put **at least one** AI key in `.env` (e.g. `GEMINI_API_KEY`, `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`) and press
   *Re-check providers* in the Settings tab, **or** install [Ollama](https://ollama.com) and run `ollama pull qwen3`
   for a free local model.
4. Click 🎤 or press **Ctrl+M** to talk, or just type.

Choosing a local model? [Compare Qwen and Llama on seven Notepad tasks](docs/local-llm-benchmarks.md) with Radheya v2.2.0.

Manual install:
```bash
py -3.12 -m venv .venv && .venv\Scripts\activate      # (Linux/macOS: python3.12 -m venv .venv; source .venv/bin/activate)
pip install -r requirements.txt -c requirements.lock   # the lock file holds the tested versions (Windows)
copy .env.example .env                                 # then edit .env
python main.py            # desktop app
python main.py --cli      # terminal mode   (--cli --voice to hear replies)
python main.py --check    # diagnose settings, microphone, voices and AI providers
python main.py --serve    # web version         (first: pip install -r requirements-server.txt)
```

> **PyAudio** is needed for the microphone. On Windows `pip install PyAudio` uses a prebuilt wheel. On Linux install `portaudio19-dev` first; on macOS run `brew install portaudio`.

## 🌐 Web version and Docker

![Web version in a browser](docs/screenshot_web.png)

The same assistant in a browser: chat, voice, reminders, notes, to-dos, contacts, e-mail, history and settings.
The browser does the listening and speaking.

```bash
docker compose up -d --build         # start or update, then open http://localhost:8080
docker compose logs assistant        # shows the sign-in token of the first start
docker compose down                  # stop; your data stays in the volume "assistant-data"
```

API keys and preferences come from `.env`, which is never copied into the image.

> **A container can't control your Windows PC** (apps, volume, screenshots, your files, the microphone): it has no access
> to it. Use the desktop app for that. To control this PC *from your phone*, run the web version directly on Windows:
> `python main.py --serve --pc-control --host 0.0.0.0` (Windows asks once whether to allow the connection)

| In `.env` | |
|---|---|
| `RADHEYA_AUTH_TOKEN` | Your own sign-in token (12 characters or more). If empty, one is generated and kept in `web_token.txt` in the data folder. |
| `RADHEYA_PORT` | Another port than 8080. |
| `RADHEYA_BIND=0.0.0.0` | Docker: other devices in your network can connect. By default only this computer can. |
| `TZ=Asia/Kolkata` | Docker: fixed time zone. Without it, reminders use the time zone of your browser. |

- **Phone or internet:** browsers allow the microphone only over `https://` or on `localhost`, so put an HTTPS proxy in
  front and leave `RADHEYA_BIND` alone. With [Caddy](https://caddyserver.com) that is
  `caddy reverse-proxy --from radheya.example.com --to localhost:8080`.
- **Privacy:** speech recognition is a service of the browser; Chrome sends the audio to Google.
- **One person per installation:** everyone who has the token sees the same conversations and data.
- **Free local AI in Docker:** `docker-compose.yml` contains an optional Ollama service; the steps are in the file.
- **Backup:** `docker compose stop`, then `docker compose cp assistant:/data ./backup`, then `docker compose start`.
- **Scripts:** `curl -H "Authorization: Bearer TOKEN" -H "Content-Type: application/json" -d '{"text": "what is on my to-do list", "wait": true}' http://localhost:8080/api/chat`

## 🗣 Example commands

| Say or type… | What happens |
|---|---|
| “Open VS Code” / “close Chrome” / “open downloads” | Launches / closes apps, folders, sites |
| “Open Notepad and write a leave application for tomorrow” | AI chains: open app → writes the text → types it |
| “Remind me to call mom tomorrow at 6 pm” · “drink water every 2 hours” | Persistent (repeating) reminder |
| “Set a timer for 10 minutes” · “snooze” | Timer / snooze |
| “Add contact Ritesh with email ritesh@example.com” | Saves a contact |
| “Email Ritesh that the demo moved to Friday and attach the latest screenshot” | AI writes the mail → shows preview → you say “yes” |
| “Check my email” · “read email 2” | Reads your inbox |
| “Switch to Gemini” · “use the local model” · “ask Claude …” · “compare models: …” | Multi-model control |
| “What's on my screen?” | Vision model describes the screen |
| “Remember that my exam is on 20 March” · “what do you remember about me?” | Long-term memory |
| “Volume 40” · “brightness down” · “lock the computer” · “shutdown in 5 minutes” · “cancel shutdown” | PC control |
| “Weather in Pune tomorrow” · “news about ISRO” · “15% of 2400” · “100 dollars to rupees” | Info |
| “Find my resume pdf” → “open 1” | File search |
| “Play Arijit Singh” · “next song” · “play Kesariya on YouTube” | Music |
| “Read my clipboard” → “stop” | Read aloud and interrupt |
| “Speak faster” · “use a male voice” · “mute voice” · “set wake word to radheya” | Voice settings |

All commands that work without an AI key: **[docs/commands.md](docs/commands.md)**

## 🏗 Architecture

```
            ┌──── PySide6 window / CLI / web page (server/) ───┐
 mic ──► Listener (SpeechRecognition / Whisper)     typing box │
            └──────────────┬───────────────────────────────────┘
                           ▼
                 core/assistant.py  ── stop / barge-in, confirmations, context
                    │            │
          core/router.py     llm/manager.py ── Claude · GPT · Gemini · Ollama(Qwen/Llama/Kimi) · …
        (instant, offline)       │  (tool calling, fallback, compare, vision)
                    └─────┬──────┘
                          ▼
              core/tools.py registry  ◄── tools/*.py (70+ actions, one JSON schema each)
                          ▼
            services/ (apps, system, media, e-mail, info, files, reminders, speech)
                          ▼
              core/memory.py  ── SQLite: chats, memories, contacts, reminders, notes, to-dos, settings, logs
```

- **Routing modes** (sidebar or `ROUTING_MODE`): `hybrid` (default: instant rules plus AI for the rest), `llm` (AI decides everything), `rules` (fully offline).
- **Safety:** e-mails, deleting, shutdown, running a program file (such as `setup.exe`), saving a shortcut to one and similar need your “yes”. Installed apps open right away. After the AI has read a web page, an e-mail or a file, *every* action the AI chooses needs one, also in your next messages, so that instructions hidden in such a text can't do anything on their own. A new chat ends these extra questions.
- **Overloaded model:** if the main Gemini model is busy or slow, a second, faster one is asked at the same time and the first answer counts.
- **Speech output** runs in a separate process, so “stop” kills it immediately, even mid-sentence.
- **Barge-in:** while it speaks, only “stop”-type phrases (or the wake word) are accepted, and its own echo is ignored. **Headphones** give the best results.

New to the code? **[How Radheya works](docs/how-it-works.md)** follows a message step by step and shows which file to open.

### Add your own command in 10 lines
For a beginner-friendly walkthrough of the tool registry, parameter validation, safety flags, and examples, see the [Custom Tools Guide](docs/custom-tools.md).
```python
# tools/my_tools.py   (then add it to tools/__init__.py)
from core.tools import P, tool

@tool("open_project", "Open my college project folder in VS Code.",
      {"name": P("string", "Project name")}, ["name"],
      acts=True, desktop=True)      # it starts a program, and it needs your own PC
def open_project(ctx, name: str):
    import subprocess
    subprocess.Popen(["code", rf"C:\Projects\{name}"])
    return f"Opened {name} in VS Code"
```
Every model (Claude, GPT, Gemini, Qwen…) can now call it automatically.

## 📁 Project structure
```
main.py                 entry point (window / --cli / --serve / --check)
run_windows.bat         sets everything up and starts it
config/settings.py      providers, defaults (secrets only from .env)
core/assistant.py       orchestrator
core/router.py          offline intent rules
core/tools.py           tool registry
core/memory.py          SQLite storage
core/timeparse.py       natural-language dates for reminders
llm/                    provider clients (OpenAI-compatible, Anthropic, Gemini) + manager
services/               speech in/out, apps, system, media, e-mail, info, files, reminders
tools/                  the actions exposed to the AI and the router
ui/                     PySide6 window + theme
server/                 web version: FastAPI app, sign-in, live events, the page (static/)
Dockerfile, docker-compose.yml, .dockerignore
requirements*.txt/.lock wanted packages / tested versions, for the desktop app and the web version
tests/                  offline tests: python tests/run_all.py
data/                   created at runtime: assistant.db, logs, screenshots
```

## Command benchmark

Run `python -m benchmarks.router --out router-results` to check the built-in router without a model. See the [benchmark method and scoring](benchmarks/README.md).

## 🔧 Troubleshooting
- **Anything:** run `run_windows.bat --check`. It tests settings, microphone, voices and the AI connection.
- **PyAudio or pygame can't be installed:** you are using Python 3.14 or newer. Install Python 3.12 and run `run_windows.bat` again.
- **“No microphone found” / PyAudio errors:** run `python main.py --check`; install PyAudio; check Windows microphone privacy settings.
- **It hears itself while speaking:** use headphones, or set a wake word.
- **Speech recognition is offline / unreliable:** `pip install faster-whisper` and set `STT_ENGINE=whisper_local`.
- **Model “not found”:** click ⟳ next to the model box to fetch the provider's real model list, or say “list models for gemini”.
- **Local model forgets things or ignores tools:** Ollama's default context is too small for the list of tools. Set the Windows environment variable `OLLAMA_CONTEXT_LENGTH=16384` and restart Ollama. Also use a tool-capable model (`qwen3`, `llama3.1`, `kimi-k2.6:cloud`). Others still work through the prompted-JSON fallback.
- **Gmail login fails:** you need an **App Password** (2-step verification on), not your normal password.
- **Weather and news** come from free services by default. [Open-Meteo](https://open-meteo.com/en/terms) is free for non-commercial use only; for a commercial product set `OPENWEATHER_API_KEY`.
- Logs: `data/logs/assistant.log`.

## 🤝 Contributors Welcome!

Radheya is actively welcoming open-source contributors,
from beginners to experienced engineers.

Interested in Python, AI agents, local LLMs, desktop
automation, or voice technology? Come build with us!

- 🌱 [Good First Issues](https://github.com/Owskar/Radheya/labels/good%20first%20issue)
- 🛠️ [Help Wanted](https://github.com/Owskar/Radheya/labels/help%20wanted)
- 💬 [Community Discussions](https://github.com/Owskar/Radheya/discussions)
- 📖 [Contribution Guidelines](CONTRIBUTING.md)
- 🗺️ [Development Roadmap](https://github.com/users/Owskar/projects/3)

Ideas, bug reports, documentation improvements,
and pull requests are always welcome.

## ⭐ Enjoying Radheya?

If you find Radheya useful or believe in the future of open-source AI desktop assistants,
consider starring this repository.

Your support helps more developers discover Radheya and motivates us to keep improving it.

## 📄 License

[MIT](LICENSE)

## Custom Tools Guide

For a beginner-friendly walkthrough of the tool registry, parameter validation, and examples, see [Custom Tools Guide](docs/custom-tools.md).

