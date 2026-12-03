# midi-maker

Turns a photo, scan, or PDF of printed sheet music into a MIDI file. You can run it from the command line, from a web page in your browser, or as an HTTP API. The web page plays the result back, and the API and the web page can both save it as audio.

midi-maker is a [LangGraph](https://github.com/langchain-ai/langgraph) pipeline built around OpenAI vision models. It is experimental. Expect wrong notes, especially on small or blurry images.

## Demo

https://github.com/user-attachments/assets/d0b5fde5-96b5-43ea-82cd-9cef50e6e060

## How it works

```mermaid
flowchart LR
    img["Sheet images or PDFs<br/>(one image per page)"] --> layout["Read layout<br/>(model, first page)"]
    layout -->|"not sheet music"| stop(["Stop"])
    layout --> split["Split pages into lines<br/>(image processing)"]
    split --> l1["Transcribe line 1<br/>(model)"]
    split --> l2["Transcribe line 2<br/>(model)"]
    split --> ln["Transcribe line N<br/>(model)"]
    l1 --> render["Convert to notes<br/>(code)"]
    l2 --> render
    ln --> render
    render --> out[("MIDI file")]
```

PDFs are first rendered to one image per page. Then:

1. **Read layout:** a small model looks at the first page and reports the tempo, the time signature, and the staves of each line, with their clefs and instruments. These apply to every page.
2. **Split into lines:** on each page, image processing finds the staff lines, crops out each line (system), enlarges it, and counts its bars from the barlines. A page that can't be split is read whole, in one pass.
3. **Transcribe lines:** a larger model reads every line of every page in parallel, bar by bar.
4. **Convert to notes:** code joins the lines of all pages in order, turns them into timed notes, and writes one MIDI file.

### Each line is checked and re-read

```mermaid
flowchart TD
    line["Line image"] --> read["Model transcribes the line"]
    read --> check{"Checks pass?"}
    check -->|"yes"| keep["Keep it"]
    check -->|"no, retries left"| retry["Send the problems back"]
    retry --> read
    check -->|"no retries left"| best["Keep the attempt<br/>with the fewest problems"]
```

The checks need no image. They catch bars whose notes and rests don't add up to the time signature, the wrong number of staves in a bar, and bar counts that disagree with the barlines found in the image.

### The model reads, code computes

The model only reports what is printed on the page. Everything that takes music theory or arithmetic is done in code:

| The model reports | Code works out |
| --- | --- |
| Each notehead's staff position (letter and octave) and any accidental printed in front of it | The sounding pitch, from the key signature and the accidentals that carry through the bar |
| Note values, dots, tuplet numbers | Exact durations and start times |
| Ties, repeat signs, 1st/2nd endings | Tied notes joined, repeats played out in order |
| Dynamics, octave lines (8va, 8vb) | Note velocity, octave shifts |

## Setup and usage

You need Python 3.12 or newer, a Unix shell, and an OpenAI API key. To convert MIDI to audio (mp3, ogg or wav) through the web page or the API, you also need [ffmpeg](https://ffmpeg.org/).

```sh
cp .env.example .env          # then put your OPENAI_API_KEY in .env
```

The server also needs a password hash in `.env`; see [Password](#password).

### Command line

```sh
./generate-midi.sh path/to/sheet.png
./generate-midi.sh path/to/score.pdf             # every page of the PDF
./generate-midi.sh page1.png page2.png page3.png   # a multi-page piece
```

- **First run:** the script creates `.venv` and installs `requirements.txt`. It doesn't install them again after that, so if you pull a change that adds requirements, run `.venv/bin/pip install -r requirements.txt`.
- **Output:** each run writes `output.mid` and a diagram of the pipeline, `graph.png`, to the current directory.
- **Run time:** a full run usually takes several minutes, and progress is logged as each line finishes.
- **Pages:** pass one image per page, or PDFs, in playing order; they become a single `output.mid`. You can mix the two: every page of a PDF is used, in order. The layout (staves, tempo, starting time signature) is read from the first page only, so every page must use the same staves. The pages' lines are all transcribed in parallel, so a long piece sends many model requests at once.

### Server: web page and HTTP API

The server in `src/api/` is a [FastAPI](https://fastapi.tiangolo.com/) app. It runs the same pipeline, and serves both the web page and the HTTP API. Create `.venv` first, either by running `./generate-midi.sh` once or with `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`. Then start the server from the project's root folder:

```sh
.venv/bin/fastapi dev
```

If you've activated the virtual environment (`. .venv/bin/activate`), `fastapi dev` is enough. The `fastapi` command finds the app through `pyproject.toml`, so it has to be started from the folder that contains that file. If `.venv/bin/fastapi` is missing, your `.venv` is older than the switch to the `fastapi` command. Run `.venv/bin/pip install -r requirements.txt` to add it.

By default the server listens on port 8000 of this machine only, at `http://127.0.0.1:8000`. It restarts when a Python file in the project changes. To let other devices on your network use it, first read the **Network** note under [Password](#password). Then do one of these:

- **Restart on changes:** run `.venv/bin/fastapi dev --host 0.0.0.0`.
- **No restarts:** run `.venv/bin/fastapi run`, which listens on all addresses by default.

The other devices can then reach the server at `http://<the machine's IP address>:8000`.

#### Password

The web page and the `/midi` endpoints need a password, because every run uses your OpenAI key. The server keeps only a bcrypt hash of the password, in `AGENT_PASSWORD_HASH`, and won't start without it. To make the hash:

```sh
.venv/bin/python -c "import bcrypt, getpass; print(bcrypt.hashpw(getpass.getpass().encode(), bcrypt.gensalt()).decode())"
```

The command asks for the password without showing it, then prints a hash that starts with `$2b$`. Put it in `.env` as it is, without quotes:

```sh
AGENT_PASSWORD_HASH=$2b$12$...
```

If you set the variable in your shell instead, put the hash in single quotes. Otherwise the shell replaces the parts that start with `$`.

- **Sessions:** signing in lasts 7 days in that browser, or until you sign out. Sessions are kept in memory, so restarting the server signs everyone out. That includes the automatic restart after a code change.
- **Network:** `fastapi dev` only accepts connections from this machine. If you open the server to your network with `--host 0.0.0.0` or `fastapi run`, keep in mind that it uses plain http. The password and the session cookie then cross the network unencrypted. There is also no limit on how many passwords someone can try, so use a strong one. On a network you don't trust, keep the server on `127.0.0.1`, or block port 8000 with a firewall.

#### Web page

Open `http://127.0.0.1:8000/` in a browser. If you started the server for your network, use `http://<the machine's IP address>:8000/` from other devices.

1. **Sign in:** the page asks for the password first.
2. **Add your sheets:** drop PNG, JPEG, WebP or PDF files on the page, or browse for them. Use the arrows to put them in playing order.
3. **Generate:** while the pipeline runs, the page shows a log of its events and a progress bar. The bar moves on as each line is transcribed, and the line count in the log updates in place.
4. **Listen:** when the run finishes, the MIDI file plays in the page with real instrument sounds. A piano roll shows the notes and follows playback, including when you seek.
5. **Download:** save the result as MIDI, MP3, OGG or WAV. The audio files are made by the server, and sound the same as the playback in the page.

- **Signing out:** use the **Sign out** button at the top right. If your session ends while you're using the page, for example because you signed out in another tab, the page asks for the password again. Once you sign in, it carries on with what it was doing, including a run in progress.
- **Keep the page open while it runs:** after a reload or after closing the tab, the page can't pick the run up again, so it asks before you leave.
- **Playback needs internet access:** the player's scripts load from [jsDelivr](https://www.jsdelivr.com/) and its instrument sounds from Google's storage. Without them, the page can still generate and download files, but it can't play them.

#### HTTP API

Interactive docs are at `http://127.0.0.1:8000/docs`.

Sign in with `/auth/login` first. It returns a session cookie, which every `/midi` request must send. Without a valid one, the `/midi` endpoints return 401.

| Endpoint | Send | Get back |
| --- | --- | --- |
| `POST /auth/login` | JSON `{"password": "..."}` | 204 and the session cookie, or 401 for a wrong password |
| `POST /auth/logout` | | 204. The session ends and the cookie is cleared |
| `GET /auth/session` | | `{"authenticated": true}` or `{"authenticated": false}` |
| `POST /midi/generate` | Form field `sheets`, once per file: PNG, JPEG, WebP or PDF, in playing order | `{"task": "<id>", "message": "Started agent"}` |
| `GET /midi/progress/<id>` | | Server-sent events as the run goes: `read_layout`, `split_pages`, one `transcribe_line` per line, `render_midi`, then `end`. If the run fails, `error` replaces the events that were still to come, and `end` follows it. Each event's data is a JSON-encoded string |
| `GET /midi/download/<id>` | | The MIDI file, once the run has finished |
| `POST /midi/convert` | Form fields `midi` (a MIDI file) and `format` (`mp3`, `ogg` or `wav`) | The audio file |

For example, with curl:

```sh
curl -c cookies.txt -H 'Content-Type: application/json' -d '{"password": "<password>"}' http://127.0.0.1:8000/auth/login
curl -b cookies.txt -F sheets=@page1.png -F sheets=@page2.png http://127.0.0.1:8000/midi/generate
curl -b cookies.txt -N http://127.0.0.1:8000/midi/progress/<id>        # wait for the "end" event
curl -b cookies.txt -o piece.mid http://127.0.0.1:8000/midi/download/<id>
curl -b cookies.txt -F "midi=@piece.mid;type=audio/midi" -F format=mp3 -o piece.mp3 http://127.0.0.1:8000/midi/convert
```

`-c` saves the session cookie to `cookies.txt`, and `-b` sends it.

- **The run starts right away:** `/midi/generate` starts the pipeline as soon as it has loaded the pages, whether or not you follow its progress. You can connect to `/midi/progress` at any time: events from before you connected are sent first. Calling only `/midi/download` also works: it waits for the whole run.
- **Open one progress stream per task:** each event goes to only one `/midi/progress` connection. Two connections open at once split the events between them, although both still get `end`.
- **Each task can be downloaded once:** calling `/midi/download` forgets the task straight away, and the MIDI file is deleted after it's sent. After that, `/midi/progress` gets `not_found` and `/midi/download` gets a 404. If your connection drops while `/midi/download` is waiting, the server still deletes the file when the run ends, so the file is lost. If you follow `/midi/progress` to `end` first, `/midi/download` doesn't have to wait. Tasks are kept in memory, so restarting the server loses them. A task that is never downloaded stays on the server until then.
- **File types:** the API checks the content type each upload declares. curl sets it from the file extension for `.png`, `.jpg` and `.pdf`, but sends `.webp` and `.mid` as `application/octet-stream`, which is rejected. For those, add the type yourself, as in `;type=image/webp` or `;type=audio/midi`.
- **Audio:** `/midi/convert` plays the MIDI with the SGM+ SoundFont, a set of recorded General MIDI instruments and drums. These are the same recordings the web page plays, mixed the same way, so the file sounds like the playback in the page.
  - **First use:** each recording is downloaded from Google's storage the first time a conversion uses it, so the first conversions need internet access.
  - **Cache:** recordings are cached in `~/.cache/midi-maker/sgm_plus`, or `$XDG_CACHE_HOME/midi-maker/sgm_plus` if that variable is set. Set `MIDI_API_SOUNDFONT_CACHE` to use another directory.
  - **Output:** stereo, at the same volume as the page's playback. It is turned down only where the page's playback would distort.
- **Errors:** errors come back as JSON with a `message` field: 400 for an unsupported file type, an unreadable MIDI file, or a run that produced no MIDI file, 401 for a missing or expired session or a wrong password, 404 for an unknown task, and 500 for anything else, including a sheet file that can't be opened. For an unknown or already downloaded task, `/midi/progress` sends a single `not_found` event instead.
- **When a run fails:** if the pipeline fails partway through (for example, on an OpenAI error), `/midi/progress` sends an `error` event with the message "MIDI agent error", then `end`. `/midi/download` returns a 400 with the message "MIDI file was not generated". The actual error is in the server log. `/midi/download` returns the same 400 when the first page isn't sheet music, which `/midi/progress` reports in its `read_layout` event.

### Configuration

Set these environment variables in `.env` or in your shell. The `MIDI_AGENT_` settings apply to the command line, the web page and the API.

| Variable | Default | What it does |
| --- | --- | --- |
| `AGENT_PASSWORD_HASH` | none (required) | Server only: bcrypt hash of the password for the web page and the API (see [Password](#password)) |
| `MIDI_AGENT_MODEL` | `gpt-6.1-terra` | Model that transcribes the lines |
| `MIDI_AGENT_MODEL_CHEAP` | `gpt-5-nano` | Model that reads the page layout |
| `MIDI_AGENT_REASONING_EFFORT` | `high` | More effort means fewer misread notes, but slower and more expensive runs |
| `MIDI_AGENT_MAX_RETRIES` | `2` | How many times a line that fails the checks is re-read |
| `MIDI_AGENT_VERIFY` | `0` | Set to `1` to add a proofreading pass per line (one extra model call each) |
| `MIDI_AGENT_DEBUG_DIR` | unset | Saves the line images and every transcription attempt to this directory |
| `MIDI_API_SOUNDFONT_CACHE` | `~/.cache/midi-maker/sgm_plus` | Server only: where the SoundFont recordings used for audio conversion are cached |

## What it can read

- **Supported:** treble, bass, alto and tenor clefs; key and time signature changes; accidentals; ties; tuplets; dotted notes; up to two voices per staff; repeats and 1st/2nd endings; dynamics; octave lines; up to 15 staves per line.
- **Not supported:** drum notation (it plays as pitched notes), grace notes, D.C./D.S./coda jumps, tempo changes within the piece, articulations and ornaments.
- **Image quality:** clean scans with large staves work best. On small, low-resolution images (around 500 px wide), the model often misreads pitches even when it gets the rhythm and bar structure right.
- **PDFs:** each page is rendered to an image. A scanned page keeps the scan's own resolution, so a PDF of scans is read exactly like the same scans given as image files. A page exported from notation software (vector graphics) is rendered so that staff lines are about 16 px apart, which is sharper than an enlarged small image. Password-protected PDFs can't be opened.

## Project layout

```
generate-midi.sh     Command-line entry point: sets up .venv and runs the pipeline
pyproject.toml       Tells the fastapi command where the server app is
src/api/
  main.py            The server app: error responses, and serves the web page
  controllers/       The /midi and /auth endpoints
  services/          Runs the pipeline for each task; renders MIDI to audio with the SoundFont;
                     checks the password and keeps sign-in sessions
src/ui/              Web page: plain HTML, CSS and JavaScript, no build step
  index.html         Page structure
  style.css          Styles, in light and dark themes
  app.js             Sign-in, sheets, progress, playback and downloads
  api.js             Client for the /midi and /auth endpoints
  terminal.js        Progress log whose last line can update in place
src/agent/
  graph.py           The pipeline steps and how they connect
  pages.py           Loads the input files; renders PDF pages to images
  imaging.py         Staff detection, line splitting, barline counting
  notation.py        Transcription checks, and conversion to timed notes
  prompts.py         Instructions given to the models
  models/            Data schemas: what the model returns, and the final score
  tools/tools.py     MIDI file writer
python-midi/         Bundled copy of the python-midi library
```

## Credits

MIDI files are written with a bundled copy of [python-midi](https://github.com/vishnubob/python-midi) by Giles Hall, released under the MIT license (see `python-midi/LICENSE`).

The web page plays MIDI with [html-midi-player](https://github.com/cifkao/html-midi-player) by Ondřej Cífka (BSD-2-Clause). It is built on [Magenta.js](https://github.com/magenta/magenta-js) (Apache-2.0) and [Tone.js](https://github.com/Tonejs/Tone.js) (MIT), and all three load from jsDelivr. Its instrument sounds, and those of the API's audio conversion, come from the SGM+ SoundFont hosted by the Magenta project.
