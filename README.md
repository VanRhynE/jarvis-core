\# Jarvis



A personal, local-first voice assistant. It runs on your own computer with

Ollama and Python, costs nothing to run, and keeps your data on your machine.



You can talk to it or type to it. A supervisor reads each request and hands it

to a specialist worker: chat, math, home devices, weather, news, daily briefing

or web search.



\## What it does



\- \*\*Chat\*\* with a configurable personality, remembering facts you tell it.

\- \*\*Home control\*\* through a permission gate. The model only proposes an action;

&#x20; code decides whether it is allowed, needs a typed confirmation, or is denied.

&#x20; (Devices are simulated for now, in `devices.py`.)

\- \*\*Weather\*\* for your saved location, with a saved forecast as an offline fallback.

\- \*\*News\*\* from RSS feeds and YouTube channels, matched to your interests. Every

&#x20; item carries its real source, attached by code, not by the model.

\- \*\*Daily briefing\*\*: greeting, date, weather and top news ("good morning").

\- \*\*Web search\*\* with honest sourcing. It says so when it cannot confirm something.

\- \*\*Learns your interests\*\* from your YouTube export and your Edge history, with

&#x20; manual overrides that always win.

\- \*\*Voice\*\*: speech in with faster-whisper, speech out with Kokoro or Piper,

&#x20; and an optional hands-free wake word ("Jarvis").



\## Safety design



\- Workers that read the internet (news, search, weather, briefing) have no

&#x20; ability to act on devices.

\- Device actions always pass the permission gate. Risky ones (such as unlocking)

&#x20; need typed confirmation.

\- Edge history is read only for sites on an approved list you review first

&#x20; (`edge\_sites.json`). Only topic scores are kept, never the pages themselves.

\- Personal files are excluded from git (see `.gitignore`).



\## Requirements



\- Windows 11 (the voice and device code uses Windows-only packages)

\- Python 3 (a recent version, 3.11 or newer)

\- \[Ollama](https://ollama.com) installed and running

\- A graphics card with about 8 GB of memory is comfortable for `qwen3:8b`

\- Roughly 1 GB of free disk space for models



\## Setup



1\. Get the code and open a Terminal in the project folder:



&#x20;  ```

&#x20;  git clone https://github.com/VanRhynE/jarvis-core.git

&#x20;  cd jarvis-core

&#x20;  ```



2\. Create the virtual environment and install packages:



&#x20;  ```

&#x20;  python -m venv .venv

&#x20;  .venv\\Scripts\\activate

&#x20;  pip install -r requirements.txt

&#x20;  ```



3\. Download the language model:



&#x20;  ```

&#x20;  ollama pull qwen3:8b

&#x20;  ```



4\. Keep the model loaded between questions (recommended). Run this once, then

&#x20;  quit and restart Ollama:



&#x20;  ```

&#x20;  setx OLLAMA\_KEEP\_ALIVE 30m

&#x20;  ```



5\. Download the voice files into the project folder (the same folder as

&#x20;  `jarvis.py`). They are large, so they are not stored in git:



&#x20;  - \*\*Kokoro\*\*: `kokoro-v1.0.onnx` and `voices-v1.0.bin`, from the

&#x20;    kokoro-onnx project's GitHub releases.

&#x20;  - \*\*Piper\*\* (optional extra voices): `en\_US-amy-medium`,

&#x20;    `en\_US-lessac-medium` and `en\_GB-alan-medium`. Each needs both the

&#x20;    `.onnx` file and its `.onnx.json` file, from the `rhasspy/piper-voices`

&#x20;    repository on Hugging Face.



&#x20;  The speech-recognition model (faster-whisper "small") downloads itself the

&#x20;  first time you use the microphone.



6\. Start Jarvis:



&#x20;  ```

&#x20;  python jarvis.py

&#x20;  ```



&#x20;  The banner lists the commands available in your version.



\## Things to say or type



| Say or type | What happens |

| --- | --- |

| `good morning` / `brief me` | Daily briefing |

| `what's the weather?` | Weather for your saved location |

| `what's happening in esports?` | News on a topic |

| `search for ...` / `look up ...` | Web search with sources |

| `location: your town` | Saves your location |

| `interests` | Shows what Jarvis thinks you like |

| `interest: remove comedy` | Removes an interest |

| `interest: programming = 0.8` | Sets how much you like something |

| `learn from youtube` | Learns from your Google Takeout export |

| `learn from edge` | Learns from approved sites in your Edge history |

| `forget edge` | Removes what was learned from Edge |

| `check my news feeds` | Tests every news feed |

| `quit` | Exits |



\## Learning from your own data



\*\*YouTube\*\*: request a Google Takeout export of your YouTube data (watch

history, search history and subscriptions) and put the files in the `imports`

folder, then say `learn from youtube`.



\*\*Edge\*\*: the first `learn from edge` creates `edge\_sites.json`, a list of sites

Jarvis may look at, and stops. Read and edit the list, then run the command

again. Close Edge completely first, including its icon near the clock, because

Edge locks its history while it is open.



\## Files you should not share



These hold personal data and are ignored by git: `memory.json`, `persona.json`,

`permissions.json`, `devices\_state.json`, `activity\_log.jsonl`, `interests.json`,

`imports/`, `news\_cache.json`, `channels.json`, `edge\_sites.json`,

`weather\_cache.json`, and the large voice model files.



\## Project layout



| File | Purpose |

| --- | --- |

| `jarvis.py` | Main program: prompt, voice loop and commands |

| `supervisor.py` | Routing and the chat, math, home, weather and briefing workers |

| `news\_worker.py`, `news\_tools.py`, `channel\_tools.py` | News and YouTube channel lane |

| `search\_worker.py`, `search\_tools.py` | Web search and honest sourcing |

| `youtube\_import.py`, `edge\_import.py`, `interests.py` | Learning interests |

| `devices.py`, `permissions.py` | Devices and the permission gate |

| `persona.py`, `memory.py`, `voices.py`, `web\_tools.py` | Personality, memory, speech, weather |

| `search\_check.py` | Diagnostic for the search backends |



\## Roadmap



Real device control (Home Assistant), a scheduled morning briefing, more

language support, Steam and Spotify imports, and phone and watch versions.

