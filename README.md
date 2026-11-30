# midi-maker

Turns a photo, scan, or PDF of printed sheet music into a MIDI file. You can run it from the command line or as an HTTP API. The API can also render a MIDI file to audio.

midi-maker is a [LangGraph](https://github.com/langchain-ai/langgraph) pipeline built around OpenAI vision models. It is experimental. Expect wrong notes, especially on small or blurry images.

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

You need Python 3.11 or newer, a Unix shell, and an OpenAI API key. To convert MIDI to mp3 or ogg through the API, you also need [ffmpeg](https://ffmpeg.org/).

```sh
cp .env.example .env          # then put your OPENAI_API_KEY in .env
```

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

### HTTP API

The API in `src/api/` is a [FastAPI](https://fastapi.tiangolo.com/) app that runs the same pipeline. Create `.venv` first, either by running `./generate-midi.sh` once or with `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`. Then start the server:

```sh
cd src/api && PYTHONPATH=../.. ../../.venv/bin/python main.py
```

It listens on `http://127.0.0.1:8000`, reloads when the code changes, and serves interactive docs at `/docs`.

| Endpoint | Send | Get back |
| --- | --- | --- |
| `POST /midi/generate` | Form field `sheets`, once per file: PNG, JPEG, WebP or PDF, in playing order | `{"task": "<id>", "message": "Started agent"}` |
| `GET /midi/progress/<id>` | | Server-sent events as the run goes: `read_layout`, `split_pages`, one `transcribe_line` per line, `render_midi`, then `end` |
| `GET /midi/download/<id>` | | The MIDI file, once the run has finished |
| `POST /midi/convert` | Form fields `midi` (a MIDI file) and `format` (`mp3`, `ogg` or `wav`) | The audio file |

For example, with curl:

```sh
curl -F sheets=@page1.png -F sheets=@page2.png http://127.0.0.1:8000/midi/generate
curl -N http://127.0.0.1:8000/midi/progress/<id>        # wait for the "end" event
curl -o piece.mid http://127.0.0.1:8000/midi/download/<id>
curl -F "midi=@piece.mid;type=audio/midi" -F format=mp3 -o piece.mp3 http://127.0.0.1:8000/midi/convert
```

- **The run starts right away:** `/midi/generate` starts the pipeline as soon as it has loaded the pages, whether or not you follow its progress. You can connect to `/midi/progress` at any time: events from before you connected are sent first. Calling only `/midi/download` also works: it waits for the whole run.
- **Open one progress stream per task:** each event goes to only one `/midi/progress` connection. Two connections open at once split the events between them, although both still get `end`.
- **Each task can be downloaded once:** calling `/midi/download` forgets the task straight away, and the MIDI file is deleted after it's sent. After that, `/midi/progress` gets `not_found` and `/midi/download` gets a 404. If your connection drops while `/midi/download` is waiting, the server still deletes the file when the run ends, so the file is lost. If you follow `/midi/progress` to `end` first, `/midi/download` doesn't have to wait. Tasks are kept in memory, so restarting the server loses them. A task that is never downloaded stays on the server until then.
- **File types:** the API checks the content type each upload declares. curl sets it from the file extension for `.png`, `.jpg` and `.pdf`, but sends `.webp` and `.mid` as `application/octet-stream`, which is rejected. For those, add the type yourself, as in `;type=image/webp` or `;type=audio/midi`.
- **Audio:** `/midi/convert` uses a simple built-in synthesizer, with one sound per instrument family and no soundfont. Use it to check the notes, not as a realistic recording.
- **Errors:** errors come back as JSON with a `message` field: 400 for an unsupported file type, an unreadable MIDI file, or a run that produced no MIDI file, 404 for an unknown task, and 500 for anything else, including a sheet file that can't be opened. For an unknown or already downloaded task, `/midi/progress` sends a single `not_found` event instead.
- **When a run fails:** if the pipeline fails partway through (for example, on an OpenAI error), `/midi/progress` still sends `end`, but no `render_midi` event comes before it. `/midi/download` returns a 400 with the message "MIDI file was not generated". The actual error is in the server log. `/midi/download` returns the same 400 when the first page isn't sheet music, which `/midi/progress` reports in its `read_layout` event.

### Configuration

Set these environment variables in `.env` or in your shell. They apply to both the command line and the API.

| Variable | Default | What it does |
| --- | --- | --- |
| `MIDI_AGENT_MODEL` | `gpt-6.1-terra` | Model that transcribes the lines |
| `MIDI_AGENT_MODEL_CHEAP` | `gpt-5-nano` | Model that reads the page layout |
| `MIDI_AGENT_REASONING_EFFORT` | `high` | More effort means fewer misread notes, but slower and more expensive runs |
| `MIDI_AGENT_MAX_RETRIES` | `2` | How many times a line that fails the checks is re-read |
| `MIDI_AGENT_VERIFY` | `0` | Set to `1` to add a proofreading pass per line (one extra model call each) |
| `MIDI_AGENT_DEBUG_DIR` | unset | Saves the line images and every transcription attempt to this directory |

## What it can read

- **Supported:** treble, bass, alto and tenor clefs; key and time signature changes; accidentals; ties; tuplets; dotted notes; up to two voices per staff; repeats and 1st/2nd endings; dynamics; octave lines; up to 15 staves per line.
- **Not supported:** drum notation (it plays as pitched notes), grace notes, D.C./D.S./coda jumps, tempo changes within the piece, articulations and ornaments.
- **Image quality:** clean scans with large staves work best. On small, low-resolution images (around 500 px wide), the model often misreads pitches even when it gets the rhythm and bar structure right.
- **PDFs:** each page is rendered to an image. A scanned page keeps the scan's own resolution, so a PDF of scans is read exactly like the same scans given as image files. A page exported from notation software (vector graphics) is rendered so that staff lines are about 16 px apart, which is sharper than an enlarged small image. Password-protected PDFs can't be opened.

## Project layout

```
generate-midi.sh     Command-line entry point: sets up .venv and runs the pipeline
src/api/
  main.py            HTTP API entry point and error responses
  controllers/       The /midi endpoints
  services/          Runs the pipeline for each task; MIDI-to-audio synthesizer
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
