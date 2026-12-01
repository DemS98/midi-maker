import * as api from './api.js';
import { Terminal } from './terminal.js';

/** Upload types the API accepts, with their file extensions. The server checks the declared type. */
const SHEET_TYPES = {
  'image/png': ['png'],
  'image/jpeg': ['jpg', 'jpeg'],
  'image/webp': ['webp'],
  'application/pdf': ['pdf'],
};

/** Download formats. MIDI is the in-memory file; the others are rendered by POST /midi/convert. */
const FORMATS = { mid: 'MIDI', mp3: 'MP3', ogg: 'OGG', wav: 'WAV' };

/** Piano-roll scale. For a sequence timed in seconds, Magenta's `pixelsPerTimeStep` is pixels per second. */
const PIXELS_PER_SECOND = 40;

/** Space left before the playback position when the piano roll scrolls to it, as Magenta's own paging does. */
const SCROLL_LEAD = 20;

/** Progress bar value reached at each stage. Transcription fills the span from `split` to `transcribed`. */
const STAGE = { uploaded: 3, layout: 7, split: 10, transcribed: 94, rendered: 97, downloading: 98, done: 100 };

const ICONS = {
  up: '<path d="m6 15 6-6 6 6"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  remove: '<path d="M18 6 6 18M6 6l12 12"/>',
};

const $ = (id) => document.getElementById(id);
const ui = {
  dropzone: $('dropzone'),
  fileInput: $('file-input'),
  sheetList: $('sheet-list'),
  orderHint: $('order-hint'),
  sheetsError: $('sheets-error'),
  generateBtn: $('generate-btn'),
  clearBtn: $('clear-btn'),
  progressSection: $('progress-section'),
  progressBar: $('progress-bar'),
  progressStatus: $('progress-status'),
  progressPercent: $('progress-percent'),
  progressError: $('progress-error'),
  log: $('log'),
  resultSection: $('result-section'),
  player: $('player'),
  visualizer: $('piano-roll'),
  playerError: $('player-error'),
  downloadBtn: $('download-btn'),
  downloadError: $('download-error'),
  signOutBtn: $('sign-out-btn'),
  loginDialog: $('login-dialog'),
  loginForm: $('login-form'),
  password: $('password'),
  loginError: $('login-error'),
  loginBtn: $('login-btn'),
};

const terminal = new Terminal(ui.log);

const state = {
  /** @type {File[]} sheets in playing order */
  sheets: [],
  running: false,
  progress: 0,
  /** @type {File | null} the generated MIDI file, kept in memory for playback and download */
  midi: null,
  /** file name for downloads, without extension */
  baseName: 'output',
  /** @type {Map<string, Promise<Blob>>} audio renders of `midi`, by format */
  conversions: new Map(),
};

// The player scripts come from a CDN. Without them, generating and downloading still work.
const playerAvailable = Boolean(
  window.core && customElements.get('midi-player') && customElements.get('midi-visualizer'),
);

// ---------- Helpers ----------

function plural(n, word) {
  return `${n} ${word}${n === 1 ? '' : 's'}`;
}

function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
}

function clock() {
  return new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
}

function baseName(fileName) {
  return fileName.replace(/\.[^.]*$/, '').replace(/[\\/:*?"<>|]+/g, '_').trim() || 'output';
}

function showNotice(el, message) {
  el.textContent = message;
  el.hidden = !message;
}

function reveal(el) {
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  el.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
}

function setBusy(button, label) {
  button.disabled = Boolean(label);
  button.setAttribute('aria-busy', String(Boolean(label)));
  if (label) button.textContent = label;
}

function saveFile(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = Object.assign(document.createElement('a'), { href: url, download: name });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30_000);
}

/** Returns `file` with a type the API accepts, inferring it from the extension if needed, or null. */
function asSheet(file) {
  if (file.type in SHEET_TYPES) return file;
  const extension = file.name.split('.').pop().toLowerCase();
  const type = Object.keys(SHEET_TYPES).find((t) => SHEET_TYPES[t].includes(extension));
  return type ? new File([file], file.name, { type, lastModified: file.lastModified }) : null;
}

// ---------- Sheets ----------

function addSheets(files) {
  if (state.running) return;
  const rejected = [];
  for (const file of files) {
    const sheet = asSheet(file);
    if (sheet) state.sheets.push(sheet);
    else rejected.push(file.name);
  }
  showNotice(
    ui.sheetsError,
    rejected.length ? `Skipped ${rejected.join(', ')}: only PNG, JPEG, WebP and PDF files are supported.` : '',
  );
  renderSheets();
}

function sheetItem(sheet, index) {
  const li = document.createElement('li');
  li.className = 'sheet';

  const number = Object.assign(document.createElement('span'), { className: 'sheet-index', textContent: index + 1 });
  const badge = Object.assign(document.createElement('span'), {
    className: 'badge',
    textContent: sheet.type === 'application/pdf' ? 'PDF' : 'IMG',
  });
  const name = Object.assign(document.createElement('span'), {
    className: 'sheet-name',
    textContent: sheet.name,
    title: sheet.name,
  });
  const size = Object.assign(document.createElement('span'), {
    className: 'sheet-size',
    textContent: formatSize(sheet.size),
  });

  const actions = document.createElement('span');
  actions.className = 'sheet-actions';
  const buttons = [
    ['up', `Move ${sheet.name} up`, index === 0],
    ['down', `Move ${sheet.name} down`, index === state.sheets.length - 1],
    ['remove', `Remove ${sheet.name}`, false],
  ];
  for (const [action, label, disabled] of buttons) {
    const button = document.createElement('button');
    Object.assign(button, { type: 'button', className: 'icon-btn', title: label, disabled: disabled || state.running });
    button.dataset.action = action;
    button.dataset.index = String(index);
    button.setAttribute('aria-label', label);
    button.innerHTML = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
      stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[action]}</svg>`;
    actions.append(button);
  }

  li.append(number, badge, name, size, actions);
  return li;
}

function renderSheets() {
  ui.sheetList.replaceChildren(...state.sheets.map(sheetItem));
  ui.sheetList.hidden = state.sheets.length === 0;
  ui.orderHint.hidden = state.sheets.length < 2;
  updateControls();
}

function onSheetAction(event) {
  const button = event.target.closest('button[data-action]');
  if (!button || state.running) return;
  const { action } = button.dataset;
  const index = Number(button.dataset.index);

  if (action === 'remove') {
    state.sheets.splice(index, 1);
  } else {
    const target = index + (action === 'up' ? -1 : 1);
    [state.sheets[index], state.sheets[target]] = [state.sheets[target], state.sheets[index]];
  }
  renderSheets();

  // Keep keyboard focus on the item that was moved, or on the list once the button is gone.
  if (action !== 'remove') {
    const moved = index + (action === 'up' ? -1 : 1);
    const same = ui.sheetList.querySelector(`[data-action="${action}"][data-index="${moved}"]`);
    const other = ui.sheetList.querySelector(`[data-action="${action === 'up' ? 'down' : 'up'}"][data-index="${moved}"]`);
    (same?.disabled ? other : same)?.focus();
  } else if (state.sheets.length) {
    ui.sheetList.querySelector(`[data-action="remove"][data-index="${Math.min(index, state.sheets.length - 1)}"]`)?.focus();
  } else {
    ui.fileInput.focus();
  }
}

function updateControls() {
  const busy = state.running;
  ui.fileInput.disabled = busy;
  ui.dropzone.setAttribute('aria-disabled', String(busy));
  ui.generateBtn.disabled = busy || state.sheets.length === 0;
  ui.generateBtn.setAttribute('aria-busy', String(busy));
  ui.generateBtn.textContent = busy ? 'Generating…' : 'Generate MIDI';
  ui.clearBtn.hidden = state.sheets.length === 0;
  ui.clearBtn.disabled = busy;
}

// ---------- Progress ----------

function setProgress(value, status) {
  state.progress = Math.max(state.progress, Math.min(100, value));
  const percent = Math.round(state.progress);
  ui.progressBar.style.setProperty('--value', `${state.progress}%`);
  ui.progressBar.setAttribute('aria-valuenow', String(percent));
  ui.progressPercent.textContent = `${percent}%`;
  if (status) ui.progressStatus.textContent = status;
}

function resetProgress() {
  state.progress = 0;
  ui.progressBar.dataset.state = 'running';
  setProgress(0, 'Starting…');
  showNotice(ui.progressError, '');
  terminal.clear();
}

/** Logs a message from the UI itself, as opposed to an event from the server. */
function note(message) {
  terminal.println(`${clock()}  ${message}`);
}

/** Logs a server event and moves the progress bar. `run` collects what the run has reported so far. */
function onProgressEvent(run, name, message) {
  const line = `${clock()}  [${name}] ${message}`;
  // Line counts redraw a single log line, like a CLI progress line.
  if (name === 'transcribe_line') terminal.overwrite(line);
  else terminal.println(line);

  switch (name) {
    case 'read_layout':
      run.notMusic = message.startsWith('Not a music sheet');
      setProgress(STAGE.layout, run.notMusic ? 'Not a music sheet' : 'Splitting the pages into lines…');
      break;
    case 'split_pages': // "Found <n> lines. …"
      run.total = Number(/\d+/.exec(message)?.[0] ?? 0);
      setProgress(STAGE.split, `Transcribing lines (0 of ${run.total})…`);
      break;
    case 'transcribe_line': {
      // "<done>/<total> lines transcribed, …". Parsed rather than counted, so that an event lost
      // to a reconnect doesn't throw the count off.
      const [, done, total] = /(\d+)\/(\d+)/.exec(message) ?? [];
      run.done = done ? Number(done) : run.done + 1;
      if (total) run.total = Number(total);
      const share = run.total ? Math.min(run.done / run.total, 1) : 0;
      setProgress(
        STAGE.split + (STAGE.transcribed - STAGE.split) * share,
        run.done < run.total ? `Transcribing lines (${run.done} of ${run.total})…` : 'Writing the MIDI file…',
      );
      break;
    }
    case 'render_midi':
      run.rendered = true;
      setProgress(STAGE.rendered, 'Wrote the MIDI file');
      break;
    case 'error': // the graph raised; `end` follows
      run.error = message;
      ui.progressBar.dataset.state = 'error';
      ui.progressStatus.textContent = 'The run failed';
      break;
  }
}

// ---------- Generate ----------

async function generate() {
  if (state.running || state.sheets.length === 0) return;
  const sheets = [...state.sheets];
  startRun(sheets);
  const run = { notMusic: false, rendered: false, error: null, done: 0, total: 0 };

  try {
    note(`Uploading ${plural(sheets.length, 'sheet')}…`);
    setProgress(1, 'Uploading the sheets…');
    const taskId = await api.generate(sheets);
    note(`Started task ${taskId}.`);
    setProgress(STAGE.uploaded, 'Reading the sheet layout…');

    await api.followProgress(taskId, {
      onEvent: (name, message) => onProgressEvent(run, name, message),
      onConnectionLost: () => note('Lost the connection to the progress stream. Reconnecting…'),
      onConnectionRestored: () => note('Reconnected.'),
    });

    if (run.rendered) setProgress(STAGE.downloading, 'Downloading the MIDI file…');
    let blob;
    try {
      blob = await api.download(taskId); // also frees the task on the server, so it's called after failed runs too
    } catch (error) {
      if (run.error) throw new Error(`${run.error}: the run failed before writing the MIDI file. The server log has the details.`);
      if (run.notMusic) throw new Error("The first page doesn't look like sheet music, so nothing was transcribed.");
      if (!run.rendered) {
        throw new Error(`The run stopped before writing the MIDI file (${error.message}). The server log has the details.`);
      }
      throw error;
    }

    state.midi = new File([blob], `${state.baseName}.mid`, { type: 'audio/midi' });
    note(`Downloaded ${state.midi.name} (${formatSize(blob.size)}).`);
    setProgress(STAGE.done, 'Done');
    ui.progressBar.dataset.state = 'done';
    showResult();
  } catch (error) {
    note(`Error: ${error.message}`);
    ui.progressBar.dataset.state = 'error';
    ui.progressStatus.textContent = 'Failed';
    showNotice(ui.progressError, error.message);
  } finally {
    state.running = false;
    renderSheets();
  }
}

function startRun(sheets) {
  state.running = true;
  state.midi = null;
  state.conversions.clear();
  state.baseName = baseName(sheets[0].name);

  if (playerAvailable) ui.player.stop();
  ui.resultSection.hidden = true;
  resetProgress();
  ui.progressSection.hidden = false;
  renderSheets();
  reveal(ui.progressSection);
}

// ---------- Result ----------

/** Visualizer settings, with note colours from the current theme's CSS tokens. */
function themeVisualizer() {
  if (!playerAvailable) return;
  const css = getComputedStyle(document.documentElement);
  ui.visualizer.config = {
    noteHeight: 4,
    pixelsPerTimeStep: PIXELS_PER_SECOND,
    noteRGB: css.getPropertyValue('--note-rgb').trim(),
    activeNoteRGB: css.getPropertyValue('--note-active-rgb').trim(),
  };
}

async function showResult() {
  const midi = state.midi;
  ui.resultSection.hidden = false;
  showNotice(ui.downloadError, '');
  updateDownloadButton();
  reveal(ui.resultSection);

  if (!playerAvailable) {
    ui.player.hidden = ui.visualizer.hidden = true;
    showNotice(ui.playerError, "The MIDI player couldn't be loaded from cdn.jsdelivr.net, so playback is off. You can still download the file.");
    return;
  }

  try {
    const sequence = await window.core.blobToNoteSequence(midi);
    if (state.midi !== midi) return; // a newer run has started
    // A visualizer bound to a player only gets the notes when playback starts, so give them to it now.
    ui.visualizer.noteSequence = sequence;
    ui.player.noteSequence = sequence;
    // The visualizer redraws inside the same scrolling box, which would keep the last piece's
    // position. Its redraw is deferred, so the old drawing is still there to scroll now.
    const roll = pianoRoll();
    if (roll) roll.scrollLeft = 0;
    showNotice(ui.playerError, '');
  } catch (error) {
    showNotice(ui.playerError, `Couldn't read the MIDI file for playback: ${error?.message ?? error}`);
  }
}

/** The piano roll's scrolling box, or null until a sequence has been drawn. */
function pianoRoll() {
  return ui.visualizer.querySelector('.piano-roll-visualizer');
}

/**
 * Moves the piano roll to `time` (in seconds): highlights the notes sounding then and, if that point
 * is off screen, scrolls to it.
 *
 * Without this, a seek leaves the roll behind: the player only drives the visualizer through note
 * events while playing, and Magenta's piano roll only ever scrolls forward.
 */
function seekVisualizer(time) {
  const sequence = ui.visualizer.noteSequence;
  const roll = pianoRoll();
  if (!sequence || !roll) return;

  // The latest-starting note still sounding at `time`. Redrawing with it highlights its chord.
  let current = null;
  for (const note of sequence.notes) {
    if (note.startTime <= time && time < note.endTime && !(current && current.startTime >= note.startTime)) {
      current = note;
    }
  }
  if (current) ui.visualizer.redraw(current);
  else ui.visualizer.clearActiveNotes();

  // Same rule as Magenta's paging: off screen, the position moves to SCROLL_LEAD from the left edge.
  const x = time * PIXELS_PER_SECOND;
  if (x < roll.scrollLeft || x > roll.scrollLeft + roll.clientWidth) {
    roll.scrollLeft = Math.max(0, x - SCROLL_LEAD);
  }
}

function selectedFormat() {
  return document.querySelector('input[name="format"]:checked').value;
}

function updateDownloadButton() {
  ui.downloadBtn.textContent = `Download ${FORMATS[selectedFormat()]}`;
}

/** Renders `midi` to `format` on the server, once per format and file. */
function convert(midi, format) {
  let pending = state.conversions.get(format);
  if (!pending) {
    pending = api.convert(midi, format);
    state.conversions.set(format, pending);
    pending.catch(() => {
      if (state.conversions.get(format) === pending) state.conversions.delete(format); // so it can be retried
    });
  }
  return pending;
}

async function download() {
  const midi = state.midi;
  const format = selectedFormat();
  if (!midi) return;
  showNotice(ui.downloadError, '');

  if (format === 'mid') {
    saveFile(midi, midi.name);
    return;
  }

  setBusy(ui.downloadBtn, `Converting to ${FORMATS[format]}…`);
  try {
    const audio = await convert(midi, format);
    if (state.midi === midi) saveFile(audio, `${state.baseName}.${format}`);
  } catch (error) {
    showNotice(ui.downloadError, `Couldn't convert to ${FORMATS[format]}: ${error.message}`);
  } finally {
    setBusy(ui.downloadBtn, null);
    updateDownloadButton();
  }
}

// ---------- Sign-in ----------

/** While the sign-in dialog is open: a promise that resolves once the user has signed in, and its resolver. */
let pendingSignIn = null;
let finishSignIn = null;

/**
 * Opens the sign-in dialog, unless it's already open. Resolves once the user has signed in, so that
 * a request that found no session (see `api.onUnauthorized`) can go ahead.
 */
function signIn() {
  if (!pendingSignIn) {
    pendingSignIn = new Promise((resolve) => { finishSignIn = resolve; });
    ui.signOutBtn.hidden = true;
    ui.password.value = '';
    showNotice(ui.loginError, '');
    ui.loginDialog.showModal();
  }
  return pendingSignIn;
}

async function submitPassword(event) {
  event.preventDefault();
  if (ui.loginBtn.disabled) return;
  showNotice(ui.loginError, '');
  setBusy(ui.loginBtn, 'Signing in…');

  try {
    await api.login(ui.password.value);
    // A browser that refuses cookies drops the session, and the next request would ask again.
    if (!(await api.isSignedIn())) {
      throw new Error("The browser didn't keep the session cookie. Allow cookies for this site and sign in again.");
    }
  } catch (error) {
    showNotice(ui.loginError, error.message);
    ui.password.focus();
    ui.password.select();
    return;
  } finally {
    setBusy(ui.loginBtn, null);
    ui.loginBtn.textContent = 'Sign in';
  }

  const resolve = finishSignIn;
  pendingSignIn = finishSignIn = null; // before close(), so the `close` listener doesn't reopen the dialog
  ui.loginDialog.close();
  ui.signOutBtn.hidden = false;
  resolve();
}

async function signOut() {
  let failure = '';
  try {
    await api.logout();
  } catch (error) {
    failure = `Couldn't end the session on the server: ${error.message}`;
  }
  signIn();
  showNotice(ui.loginError, failure);
}

// ---------- Wiring ----------

api.onUnauthorized(signIn);
ui.loginForm.addEventListener('submit', submitPassword);
// The dialog can't be dismissed while signed out. Escape fires `cancel`, which is prevented, but
// Chrome closes the dialog on a second Escape without firing it, so reopen the dialog then.
ui.loginDialog.addEventListener('cancel', (event) => event.preventDefault());
ui.loginDialog.addEventListener('close', () => {
  if (pendingSignIn && !ui.loginDialog.open) ui.loginDialog.showModal();
});
ui.signOutBtn.addEventListener('click', signOut);

const hasFiles = (event) => event.dataTransfer?.types.includes('Files');
let dragDepth = 0;

ui.fileInput.addEventListener('change', () => {
  addSheets(ui.fileInput.files);
  ui.fileInput.value = ''; // so choosing the same file again still fires `change`
});

ui.dropzone.addEventListener('dragenter', (event) => {
  if (!hasFiles(event) || state.running) return;
  event.preventDefault();
  dragDepth++;
  ui.dropzone.classList.add('dragover');
});
ui.dropzone.addEventListener('dragleave', () => {
  if (dragDepth > 0 && --dragDepth === 0) ui.dropzone.classList.remove('dragover');
});
ui.dropzone.addEventListener('drop', (event) => {
  dragDepth = 0;
  ui.dropzone.classList.remove('dragover');
  addSheets(event.dataTransfer.files);
});

// Files dropped anywhere else would make the browser open them and leave the page, so accept drops
// only on the drop zone.
for (const type of ['dragover', 'drop']) {
  window.addEventListener(type, (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    if (type === 'dragover') {
      const accept = !state.running && ui.dropzone.contains(event.target);
      event.dataTransfer.dropEffect = accept ? 'copy' : 'none';
    }
  });
}

ui.sheetList.addEventListener('click', onSheetAction);
ui.generateBtn.addEventListener('click', generate);
ui.clearBtn.addEventListener('click', () => {
  if (state.running) return;
  state.sheets = [];
  showNotice(ui.sheetsError, '');
  renderSheets();
});

for (const radio of document.querySelectorAll('input[name="format"]')) {
  radio.addEventListener('change', updateDownloadButton);
}
ui.downloadBtn.addEventListener('click', download);

window.addEventListener('beforeunload', (event) => {
  if (state.running) event.preventDefault(); // leaving would lose the run
});

if (playerAvailable) {
  // Bound here rather than with the player's `visualizer` attribute: the bundle defines <midi-player>
  // before <midi-visualizer>, so with a deferred script the attribute's selector is resolved while
  // the visualizer is still a plain element, and the binding is dropped.
  ui.player.addVisualizer(ui.visualizer);
  // Seeks. The seek bar is the player's only <input>, and its `input` event is composed, so it
  // reaches the host. It fires while dragging too, so the roll follows the bar. `currentTime` reads
  // the bar's value.
  ui.player.addEventListener('input', () => seekVisualizer(ui.player.currentTime));
  // Playback can also start from somewhere new: pressing play after the end starts again from 0.
  ui.player.addEventListener('start', () => seekVisualizer(ui.player.currentTime));
  themeVisualizer();
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', themeVisualizer);
}
renderSheets();

// Ask for the password up front, not only at the first request.
api.isSignedIn().then(
  (signedIn) => {
    if (signedIn) ui.signOutBtn.hidden = false;
    else signIn();
  },
  () => {}, // the server is unreachable, and the first request will say so
);
