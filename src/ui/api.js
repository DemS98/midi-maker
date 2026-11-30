/**
 * Client for the FastAPI backend in src/api. The UI is served by the same app, so requests are same-origin.
 */
const BASE = '/midi';

/**
 * Events /progress sends for graph node updates, in pipeline order. A run that raises sends `error`
 * instead of the rest, and every stream ends with `end`.
 */
export const NODE_EVENTS = ['read_layout', 'split_pages', 'transcribe_line', 'render_midi'];

/** fastapi.sse JSON-encodes each event's data, so a message arrives as a JSON string. */
function message(event) {
  try {
    const value = JSON.parse(event.data);
    return typeof value === 'string' ? value : JSON.stringify(value);
  } catch {
    return event.data;
  }
}

export class ApiError extends Error {
  name = 'ApiError';
}

async function errorMessage(response) {
  try {
    const body = await response.json();
    if (typeof body?.message === 'string') return body.message; // the app's own exception handlers
    if (Array.isArray(body?.detail)) return body.detail.map((d) => d.msg).join('; '); // request validation (422)
    if (typeof body?.detail === 'string') return body.detail;
  } catch {
    // Not JSON.
  }
  return `Request failed with status ${response.status}`;
}

async function request(path, init) {
  let response;
  try {
    response = await fetch(BASE + path, init);
  } catch {
    throw new ApiError('Could not reach the server.');
  }
  if (!response.ok) throw new ApiError(await errorMessage(response));
  return response;
}

/**
 * POST /generate: uploads the sheets (in playing order) and starts a run.
 * @param {File[]} sheets PNG, JPEG, WebP or PDF files. The server checks their declared type.
 * @returns {Promise<string>} the task id
 */
export async function generate(sheets) {
  const form = new FormData();
  for (const sheet of sheets) form.append('sheets', sheet, sheet.name);
  const response = await request('/generate', { method: 'POST', body: form });
  return (await response.json()).task;
}

/**
 * GET /progress/{task}: follows the run's server-sent events until `end`.
 *
 * The server asks for reconnects after 5 s, so the stream is closed as soon as `end` arrives;
 * otherwise the browser would reconnect and get `end` again. A dropped connection is retried by
 * EventSource itself, and the run keeps going on the server meanwhile.
 *
 * @param {string} taskId
 * @param {{
 *   onEvent: (name: string, message: string) => void,
 *   onConnectionLost?: () => void,
 *   onConnectionRestored?: () => void,
 * }} handlers `onEvent` gets every node event, a run's `error` event, and then `end`.
 * @returns {Promise<void>} resolves on `end`; rejects if the task is unknown or the stream fails for good
 */
export function followProgress(taskId, { onEvent, onConnectionLost, onConnectionRestored }) {
  return new Promise((resolve, reject) => {
    const source = new EventSource(`${BASE}/progress/${encodeURIComponent(taskId)}`);
    let lost = false;

    for (const name of NODE_EVENTS) {
      source.addEventListener(name, (event) => onEvent(name, message(event)));
    }
    source.addEventListener('end', (event) => {
      source.close();
      onEvent('end', message(event));
      resolve();
    });
    source.addEventListener('not_found', (event) => {
      source.close();
      reject(new ApiError(message(event)));
    });
    source.addEventListener('open', () => {
      if (lost) {
        lost = false;
        onConnectionRestored?.();
      }
    });
    // "error" names both the server's event for a failed run (a MessageEvent with data) and
    // EventSource's own connection failure (a plain Event).
    source.addEventListener('error', (event) => {
      if (event instanceof MessageEvent) {
        onEvent('error', message(event));
      } else if (source.readyState === EventSource.CLOSED) {
        reject(new ApiError('The progress stream failed.'));
      } else if (!lost) {
        lost = true;
        onConnectionLost?.();
      }
    });
  });
}

/**
 * GET /download/{task}: waits for the run and returns its MIDI file. This also removes the task from
 * the server, so call it once per run, even after a failed run.
 * @param {string} taskId
 * @returns {Promise<Blob>}
 */
export async function download(taskId) {
  const response = await request(`/download/${encodeURIComponent(taskId)}`);
  return response.blob();
}

/**
 * POST /convert: renders a MIDI file to audio on the server.
 * @param {Blob} midi
 * @param {'mp3' | 'ogg' | 'wav'} format
 * @returns {Promise<Blob>}
 */
export async function convert(midi, format) {
  const form = new FormData();
  // The server checks the declared content type, so state it explicitly.
  form.append('midi', new File([midi], 'input.mid', { type: 'audio/midi' }));
  form.append('format', format);
  const response = await request('/convert', { method: 'POST', body: form });
  return response.blob();
}
