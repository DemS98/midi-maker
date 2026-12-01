# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

An agent that turns a photo, scan, or PDF of printed sheet music into a MIDI file. It is a LangGraph pipeline (`src/agent/`) that uses OpenAI vision models through `langchain_openai`. It writes MIDI with `python-midi/`, a copy of the `python-midi` library (imported as `midi`) that is kept in this repo.

The graph has two front ends: the `generate-midi.sh` CLI, and a FastAPI app in `src/api/` (see [HTTP API](#http-api-srcapi)). The FastAPI app also serves a browser UI from `src/ui/` (see [Web UI](#web-ui-srcui)).

## Commands

Run the CLI from the repo root. The code imports `src.agent...`, and output paths are relative to the current directory.

```sh
./generate-midi.sh path/to/sheet.png   # full run; creates .venv and installs requirements.txt the first time
./generate-midi.sh p1.png p2.png       # several pages, in order, joined into one output.mid
./generate-midi.sh score.pdf           # every page of a PDF; images and PDFs can be mixed
```

- It needs Python 3.12 or newer, because the pinned `numpy==2.5.4` requires it. The code itself only needs 3.11, for `typing.NotRequired` in `models/state.py`. The existing `.venv` is 3.13, and `.python-version` pins 3.13 for FastAPI Cloud. Without the pin, FastAPI Cloud picks the newest Python (3.15 as of 2026-12), and several pinned packages, `pydantic-core` among them, have no wheels for it and get compiled from source.
- The script installs requirements only when it creates `.venv`. After `requirements.txt` changes, run `.venv/bin/pip install -r requirements.txt`. `requirements.txt` is a pip freeze that includes everything `fastapi[standard]` pulls in. A `.venv` made before that lacks the `fastapi` command (`fastapi-cli`), and one made before the API was added also lacks `fastapi`, `uvicorn` and `python-multipart`.
- A run writes `output.mid` and redraws `graph.png` (a Mermaid render of the graph, gitignored) in the current directory. A full run takes several minutes at `high` reasoning effort.
- The graph doesn't choose the output file. The caller passes it in as `AgentState.output`: the script passes `output.mid`, and the API passes a temp file.
- It needs `OPENAI_API_KEY` in `.env`; `.env.example` is the template. The API server also needs `AGENT_PASSWORD_HASH` (see [API server](#api-server)). The Claude settings block reads of `.env`, so leave that file alone.
- `test/` holds one sample: `wonderwall.pdf` (Wonderwall, piano, 7 pages of scans, about 6 px staff spacing) and `output.mid` from an earlier run.
- The settings in `src/agent/config.py` can be overridden with environment variables or `.env`:
  - `MIDI_AGENT_MODEL` / `MIDI_AGENT_MODEL_CHEAP`: model names
  - `MIDI_AGENT_REASONING_EFFORT`: reasoning effort
  - `MIDI_AGENT_MAX_RETRIES`: re-reads per line
  - `MIDI_AGENT_VERIFY=1`: turns on the proofreading pass
  - `MIDI_AGENT_DEBUG_DIR=<dir>`: saves `layout.json`, each line's PNG and every attempt's JSON there. Use this for debugging accuracy.
- The image steps run without any model calls, so you can check them quickly and for free:
  ```sh
  .venv/bin/python -c "from base64 import b64encode; from src.agent.imaging import split_systems; \
  print([l.bars for l in split_systems(b64encode(open('sheet.png','rb').read()).decode(), 2)])"
  ```
  The `2` is the number of staves per system (2 for a piano grand staff). The output is the bar count of each line, with `None` where the bars couldn't be counted.
  For a PDF, render the pages with `read_pages` first. This runs on the sample in about 2 s and prints one list of bar counts per page, or `None` for a page that didn't split. Currently all 7 pages split, into 34 lines:
  ```sh
  .venv/bin/python -c "from src.agent.pages import read_pages; from src.agent.imaging import split_systems; \
  print([s and [l.bars for l in s] for s in (split_systems(p['image'], 2) for p in read_pages(['test/wonderwall.pdf']))])"
  ```
  `notation.check_system` / `notation.to_score` are pure functions over the pydantic models, so you can test them the same way.
- The main app has no test suite and no linter configured.

### python-midi

- `requirements.txt` installs `./python-midi` as a regular (non-editable) package, and the CLI uses that copy. After editing `python-midi/src/midi/`, reinstall it with `.venv/bin/pip install ./python-midi`. Until then, the CLI keeps using the old installed copy.
- The API server always imports the source: `src/api/__init__.py` puts `python-midi/src` first on `sys.path`. `pyproject.toml`, which is what FastAPI Cloud installs from, leaves python-midi out. Its builder installs the dependencies after copying only the config files, so building `./python-midi` there fails with `error in 'egg_base' option: 'src' does not exist`. That happens even when python-midi is a uv workspace member.
- Ignore `python-midi/build/`. It holds stale build output.
- Tests use pytest, which is not in `.venv`. Install it, then:
  - run all tests: `cd python-midi && ../.venv/bin/python -m pytest`
  - run one test: `../.venv/bin/python -m pytest tests/test_events.py::<test_name>`

### API server

```sh
.venv/bin/fastapi dev                   # from the repo root: uvicorn on 127.0.0.1:8000, with reload
.venv/bin/fastapi dev --host 0.0.0.0    # the same, reachable from other machines on the network
.venv/bin/fastapi run                   # 0.0.0.0:8000, no reload
```

- Run it from the repo root. The `fastapi` command reads `[tool.fastapi] entrypoint = "src.api.main:app"` from `pyproject.toml` in the current directory, and puts that directory on `sys.path`. That makes `src.api` and `src.agent` importable. `main.py` has no `__main__` block, so `python main.py` no longer starts anything.
- Reload watches every `.py` file under the repo root, not only `src/api`. That includes `src/agent`, `python-midi` and `.venv` (a `pip install` too). Each reload drops all sessions and tasks.
- The web UI is at http://127.0.0.1:8000/. Its files are served straight from `src/ui/`, so after editing them you only reload the page. They don't trigger a server reload.
- `fastapi dev` binds to 127.0.0.1 only. With `--host 0.0.0.0`, or with `fastapi run`, other machines on the network can reach the server. Every `/midi` endpoint needs a signed-in session (see [Authentication](#authentication)).
  - A page opened from another machine is served over plain http from an origin other than localhost. That isn't a secure context, so APIs such as `crypto.randomUUID` and `navigator.clipboard` don't exist there. Don't rely on them in `src/ui/`.
- The server won't start unless `AGENT_PASSWORD_HASH` (environment or `.env`) holds a bcrypt hash of the web UI password. To make one:
  ```sh
  .venv/bin/python -c "import bcrypt, getpass; print(bcrypt.hashpw(getpass.getpass().encode(), bcrypt.gensalt()).decode())"
  ```
  In `.env` the hash can go in unquoted, because python-dotenv leaves its `$`s alone. In a shell, single-quote it, or the shell expands them.
- With curl, sign in first and keep the cookie: `curl -c jar -H 'Content-Type: application/json' -d '{"password": "…"}' http://127.0.0.1:8000/auth/login`, then pass `-b jar` to the `/midi` requests.

- `src/api` is a regular package (`src` itself has no `__init__.py`, so it is a namespace package). The API's modules import each other relatively (`from ..services import ...`) and import the agent as `src.agent`, so only the repo root needs to be on the path. The API's `models` package has nothing to do with `src/agent/models`.
- Converting to audio, in any format, calls the system `ffmpeg` binary, which decodes the SoundFont's mp3 recordings. It also needs internet access the first time each recording is used: recordings are downloaded from storage.googleapis.com and cached in `~/.cache/midi-maker/sgm_plus` (under `$XDG_CACHE_HOME` if that is set). `MIDI_API_SOUNDFONT_CACHE` (environment or `.env`) moves the cache. Point it at a scratch directory when testing.
- Uploads are checked against the content type the client declares, not against the file. curl sends `.webp` and `.mid` as `application/octet-stream`, which gets a 400, so add `;type=image/webp` or `;type=audio/midi`.
- In API modules, get loggers with `config.log.get_logger("<short name>")`, for example `get_logger("midi")`. It names the logger `src.api.<short name>`, which puts it under `src.api`, the logger `setup_logging` sets to DEBUG. Don't pass `__name__`: it already starts with `src.api.`, so the prefix would be doubled.

## Architecture

### Graph (`src/agent/graph.py`)

The input has two parts:

- `AgentState.pages`: a list of `{image, mime_type}` (base64), one per page in playing order.
- `AgentState.output`: the path of the MIDI file to write.

`pages.read_pages` builds the pages from the input files (command-line arguments or API uploads), so the graph only ever sees images:

- An image file is one page.
- Each PDF page is rendered with `pypdfium2` to a grayscale PNG. A scan (a raster image covering at least a quarter of the page) is rendered at that image's own resolution. A vector page is rendered at the dpi that puts its staff spacing at `imaging.TARGET_STAFF_SPACING`, measured on a 150 dpi probe render, or at 200 dpi if no staves are found. Both are capped at `imaging.MAX_WIDTH` px wide.
- Don't render PDFs at a fixed high dpi. `find_staves` detects staff lines as ridges 2 px away from their neighbours, so lines 4 px thick or more disappear, and a fixed 600 dpi render made splitting fail.

1. **`read_layout`**: one call to the cheap model with the **first page only**; the layout applies to every page. It returns `PageLayout`: whether the image is music, tempo, starting meter, and the staves of one system with their clefs and GM programs. If the image is not music, the graph ends here.
2. **`split_pages`**: deterministic, in `imaging.split_systems` run on each page, with no model involved. It produces one flat `lines: list[Line]` in reading order; each `Line` records its page, its index on the page, and `whole_page`.
   - It finds staff lines as thin horizontal ridges in the pixels.
   - It groups staves into systems by checking for barlines that span the gap between them. The group size must match `len(layout.staves)`.
   - It upscales each system to about 16 px staff spacing.
   - It counts bars from barlines that run the full height of the system. This returns `None` for single-staff systems, where a long stem can't be told apart from a barline.
   - If splitting a page fails, that whole page is sent as one "line" (`whole_page=True`). This is per page: other pages are still split.
3. **`transcribe_line`**: one parallel run per line of every page, started with `Send`, using the best model. Only the first line of the first page gets the pickup / opening `time_change` hint. Debug files are named `line<n>` for one page and `page<p>_line<n>` for several.
   - The model returns a `SystemTranscription`.
   - `notation.check_system` checks it: bar numbering, staves per bar, and voice durations against the meter.
   - Any errors are sent back with `RETRY_PROMPT`, up to `MAX_RETRIES` times, and the attempt with the fewest errors is kept.
   - The bar count from the barlines is only checked on attempt 1 and is never put in the prompt, because the model would anchor on it. A mismatch only asks the model to recount, since barline detection can also be wrong.
   - With `VERIFY` on, a line that passed the checks gets one fresh proofreading call (`VERIFY_PROMPT` plus `describe_system` of the kept attempt). The proofread version replaces it only if it also passes the checks.
4. **`render_midi`**: sorts the transcriptions by their position in `lines` (so pages play in order), runs `notation.to_score` on all of them as one piece, then `tools.write_midi(score, state["output"])`.

`AgentState.transcriptions` uses an `operator.add` reducer because parallel lines finish in any order.

### HTTP API (`src/api/`)

A FastAPI app with two routers: `controllers/midi.py` under `/midi`, and `controllers/auth.py` under `/auth` (see [Authentication](#authentication)). It uses only what `src/agent/__init__.py` exports (`get_graph`, `elapsed`, `read_pages`, `Page`).

| Endpoint | What it does |
| --- | --- |
| `POST /generate` | Takes form field `sheets` (PNG, JPEG, WebP or PDF). Copies each upload to a temp file, runs `read_pages`, deletes the temp files, and returns a task id from `services.Agent.start`. Each temp file's extension comes from the declared content type, because `read_pages` uses the extension to tell an image from a PDF. |
| `GET /progress/{task_id}` | Server-sent events, one per graph node update (`read_layout`, `split_pages`, `transcribe_line`, `render_midi`), then `error` if the graph raised, then `end`. `fastapi.sse` JSON-encodes each event's `data`, so a message arrives as a quoted JSON string. |
| `GET /download/{task_id}` | Forgets the task, waits for the run to finish, returns the MIDI file, then deletes the file. |
| `POST /convert` | Takes form fields `midi` and `format` (`mp3`/`ogg`/`wav`) and renders the MIDI to audio with `services/audio.py`. It doesn't use the graph. |

- `services.Agent` keeps its tasks in an in-memory dict, so they are lost on restart and aren't shared between worker processes. A `models.Task` holds the run's `asyncio.Task`, an `asyncio.Queue` of `Event`s, and the path of its own temp `.mid`, which is passed in as `AgentState.output`.
- `start` launches the run immediately with `asyncio.create_task`, so it must be called from inside the event loop, as the async `/generate` handler does. The run goes ahead whether or not any client follows it. `Agent.__run_agent` reads `graph.astream(...)`, turns each node update into an `Event`, and puts it on the task's queue. Its `finally` always queues an `end` event, even when the run fails.
- `/progress` (`Agent.updates`) takes events off the queue, so each event reaches only one reader:
  - Events queued before a stream opens are delivered when it opens.
  - Two streams open at once split the events between them.
  - `end` is put back on the queue after it is read, so every open stream stops, and a stream opened after the run has finished gets only `end`.
- `/download` (`Agent.result`) removes the task from the dict first, then waits for the run under `asyncio.shield`. A `/progress` stream that is already open keeps going, because it holds its own reference to the task. After the removal, a new `/progress` gets a single `not_found` event and another `/download` gets a 404. The intended order is still one `/progress` stream to `end`, then `/download`, which by then just returns the finished file.
- uvicorn doesn't cancel a handler when its client disconnects (checked with uvicorn 0.54 and Starlette 1.10). A `/download` whose client has gone keeps waiting, and its `BackgroundTask` still deletes the `.mid`. The file is lost, and a retry gets a 404. If the handler really is cancelled, the `shield` keeps the run going, but the task is already gone, so its `.mid` is never served or deleted.
- A task that is never downloaded keeps its entry in the dict and leaves its `.mid` in the temp directory.
- Errors inside a run never reach the exception handlers. `__run_agent` catches exceptions from the graph (an OpenAI error, for example), logs them, and queues an `error` event with the fixed message "MIDI agent error". The exception's own text stays in the server log. `/progress` then ends with the usual `end` event. `/download` finds the temp `.mid` empty and raises `MidiReadError("MIDI file was not generated")`, which gives a 400. A page that isn't sheet music ends the same way at `/download`.
- `services/audio.py` renders MIDI so that it sounds like the web UI's playback. It mixes the same SGM+ SoundFont recordings the same way Magenta.js's `Instrument.playNote` does on Tone.js 14. The module docstring has the rules: velocity picks the recording, there is a 0.1 s fade after note-off plus the recording's release part, and missing instruments or pitches are silent.
  - The output is stereo at the browser's level. The one difference: a mix that would clip in the browser is scaled down to −1 dBFS.
  - The recordings are fetched with 8 at a time downloading and decoding.
  - On `test/output.mid` it renders in about 2.5 s with a warm cache, plus a few seconds for 50 downloads the first time.
  - Checked against Chromium rendering the same notes through Magenta's own `playNote` in `Tone.Offline`: correlation 0.9998 on the piano sample, and 1.0000 on a violin-and-drums file that includes notes longer than a recording's held part.
  - WAV is written with `wave`; mp3 and ogg are made by piping PCM into ffmpeg. Rendering is CPU-bound, so `/convert` runs it in the threadpool.
- `main.py` maps the custom exceptions in `errors/` to status codes: `UnsupportedMediaError` (raised from the request models' pydantic validators) and `MidiReadError` (raised by `services/audio.py` for a bad `/convert` upload, and by `/download` when the run produced no MIDI) give 400, `AuthenticationError` gives 401, `TaskNotFoundError` gives 404, and anything else gives 500 with the generic message "Something has gone wrong in the server". `SheetReadError`, which `/generate` raises when `read_pages` fails, has no handler, so it gets that generic 500 and its own message never reaches the client.
- Logging is configured when `controllers/midi.py` is imported (`config/log.py`): `src.agent` at INFO, `src.api` at DEBUG.

#### Authentication

A single password, with no user names. The web UI and `/auth` are public; `/midi` is not.

| Endpoint | What it does |
| --- | --- |
| `POST /auth/login` | Takes JSON `{"password": …}` and checks it against `AGENT_PASSWORD_HASH`. On a match it sets the session cookie and returns 204; otherwise it returns 401 "Wrong password". |
| `POST /auth/logout` | Ends the session and clears the cookie. It returns 204 whether or not there was a session. |
| `GET /auth/session` | Returns `{"authenticated": bool}`. It needs no session. |

- The `/midi` router has a `require_session` dependency. Without a valid session, it returns 401 "Not signed in" before the handler runs, so no task is touched: a `/download` that gets a 401 can simply be retried after signing in.
- `services/auth.py` reads and checks the hash when it is imported, so a missing or malformed hash stops the server from starting, with a message that says how to make one.
- bcrypt 5 raises on passwords longer than 72 bytes, where other implementations truncate them. `check_password` truncates them itself, which avoids a 500 and still matches hashes made elsewhere. A check takes about 0.25 s at the default cost, so `/login` runs it in the threadpool.
- `services.auth.Sessions` keeps random tokens with their expiry (7 days after sign-in) in an in-memory dict. Like tasks, they are lost on restart, which includes every reload under `fastapi dev`. After one, the UI asks for the password again.
- The `midi_maker_session` cookie is `HttpOnly` and `SameSite=Strict`. It is `Secure` only when the request came over https, because the server is usually reached over plain http, where a browser drops a `Secure` cookie.
- A session is only checked when a request starts. A `/progress` stream that is already open keeps going after its session ends.
- Failed sign-ins are logged with the client address. There is no rate limiting: bcrypt's cost is the only thing slowing down guessing.

### Web UI (`src/ui/`)

Plain HTML, CSS and JavaScript ES modules, with no build step. `main.py` mounts the directory as `StaticFiles` at `/`, after the routers, because a mount at `/` catches every path. The UI and the API share an origin, so the API needs no CORS.

- `api.js` is a thin client for the `/midi` and `/auth` endpoints. `terminal.js` turns a read-only `<textarea>` into a small terminal: `\n` ends a line, and the text written after `\r` replaces the current line. `app.js` holds the state and wires up the page.
- Flow: `POST /generate`, then an `EventSource` on `/progress`, then `/download`, then playback. `/download` is called after failed runs too, because it is what removes the task on the server. The MIDI is kept in memory as a `File`. `/convert` runs at most once per format for each MIDI: the pending promise is cached and dropped on failure.
- Sign-in: on load, `app.js` asks `GET /auth/session` and opens the sign-in `<dialog>` (with `showModal`) if there is no session. The "Sign out" button in the header is shown only while signed in.
  - Every `/midi` fetch goes through `authorized()` in `api.js`. On a 401 it calls the handler set with `api.onUnauthorized`, which is `signIn` in `app.js`. That opens the dialog and resolves after sign-in, and then the request is sent again. Requests that get a 401 at the same time share one dialog. Requests that don't need a session, including `/auth/login` itself, use plain `request()`.
  - EventSource can't see status codes. When the `/progress` stream fails for good (`readyState` `CLOSED`, which is what a 401 gives), `followProgress` asks `/auth/session`. If the session is gone, it waits for sign-in and opens a new stream. Otherwise it fails as before.
  - The dialog can't be dismissed. Its `cancel` event is prevented, but Chrome closes the dialog on a second Escape without firing `cancel`, so the `close` listener reopens it while a sign-in is pending.
  - After signing in, the UI checks `/auth/session` again. A browser that refuses cookies then gets an error, instead of a dialog that keeps coming back.
- The stream is closed as soon as `end` arrives. Otherwise the server's `retry: 5000` makes the browser reconnect, and it gets `end` again.
- `error` is also the name of EventSource's own connection-failure event. A server-sent `error` arrives as a `MessageEvent` with `data`, and a connection failure as a plain `Event`. `api.followProgress` tells them apart that way.
- Progress: `transcribe_line` events overwrite one log line through `\r`. The bar moves through fixed stages (`STAGE` in `app.js`), and the transcription span is filled from the `<done>/<total>` in the message. The message is parsed rather than the events counted, so an event missed during a reconnect doesn't skew the bar. If the server's message wording changes, update the parsing in `onProgressEvent`.
- Playback uses `html-midi-player` 1.6.0 (`<midi-player>` and a piano-roll `<midi-visualizer>`), on Magenta.js `core` 1.23.1 and Tone.js 14.7.58. All three load from jsDelivr, and the SGM+ SoundFont loads from storage.googleapis.com. If the scripts fail to load, the page disables playback, and generating and downloading still work.
  - `services/audio.py` copies this player's sound for `/convert`. If you change the player's `sound-font`, or the Magenta or Tone versions, check `audio.py` against them.
  - The visualizer is bound with `player.addVisualizer()` in JS, not with the player's `visualizer="#id"` attribute. The bundle defines `<midi-player>` before `<midi-visualizer>`, so with a deferred script the attribute's selector is resolved while the visualizer is still a plain element, and the binding is silently dropped.
  - A bound visualizer only receives the notes when playback starts. `app.js` therefore parses the blob once with `core.blobToNoteSequence` and sets `noteSequence` on both elements.
  - Note colours come from the `--note-rgb` and `--note-active-rgb` CSS tokens through the visualizer's `config`, which is set again when the colour scheme changes.
  - The player moves the visualizer only through note events during playback, and Magenta's piano roll only ever scrolls forward. `seekVisualizer` in `app.js` keeps the roll in step on two events:
    - the seek bar's `input` event, which is composed, so it reaches the `<midi-player>` host;
    - the player's `start` event, because pressing play after the end restarts from 0.
    It maps time to x as `time × PIXELS_PER_SECOND`, which is the config's `pixelsPerTimeStep`.
  - A new MIDI starts the roll's `scrollLeft` at 0. Otherwise the roll keeps the last piece's position, because the visualizer redraws inside the same scrolling box.
- The upload check is against the declared content type, so a file whose browser-assigned type isn't one the API accepts is re-wrapped with the type its extension implies.
- There are no UI tests. To exercise the page without model calls, run the real app with `services.Agent`'s compiled graph swapped for a fake: replace `_AGENT._Agent__agent` in `sys.modules["src.api.controllers.midi"]`, not through attribute access on the package, because `controllers/__init__.py` re-exports the router under the name `midi`. Then drive it with Playwright against the system `/usr/bin/chromium`.
  - Set `AGENT_PASSWORD_HASH` in the environment to the hash of a test password. The environment takes precedence over `.env`. To simulate a lost session, clear `_SESSIONS._Sessions__expiry` in `sys.modules["src.api.controllers.auth"]`.
  - Playwright isn't in `.venv`, and the system Python can't make venvs because `ensurepip` is missing. `.venv/bin/pip install --target <scratch dir> playwright` and then `PYTHONPATH=<scratch dir>` works.

### Core design rule: the model reads, code computes

`models/transcription.py` describes notation **exactly as printed**: letter and octave of the staff position, only the accidentals printed in front of a note, written note values, ties, tuplets, repeat and volta marks. `notation.py` does all the music arithmetic:

- key signatures, and accidentals carrying through the bar (per staff, across voices)
- ties
- tuplet ratios
- octave lines (8va/8vb)
- pickup bars
- repeat and ending expansion (`play_order`)
- dynamics → velocity
- absolute ticks at `music.PPQ = 480`

Don't ask the model for MIDI numbers or ticks. An earlier single-shot design did that and was much less accurate.

### Constraints on the transcription schemas

- They are used with `with_structured_output(..., strict=True)`, so every field must be required and fields can't use range constraints like `ge`/`le`. Express ranges as `Literal`s, or check them in code.
- Field `description`s are effectively part of the prompt, alongside `prompts.py`.

### Output models

- `models/music.py` (`Score`/`Track`/`Note`, absolute ticks) is the resolved form that `write_midi` consumes. Code builds it; the model never fills it in.
- `to_score` keeps at most 15 staves and skips MIDI channel 9, which is reserved for percussion.
- `write_midi` merges overlapping notes of the same pitch on one channel, so one note's note-off doesn't cut the others short.

### LLM and inputs

- `llm.get_llm` always builds a `ChatOpenAI`, so `MIDI_AGENT_MODEL*` must name OpenAI models.
- `llm.get_llm` is cached per model name. Don't pass `temperature`, because the GPT-5-family reasoning models reject anything other than the default.
- Accuracy has mostly been tested on low-resolution previews, about 536 px wide with about 4.5 px staff spacing. On those, reading pitches, not the bar structure, is what limits accuracy.
