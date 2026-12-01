/**
 * Client for the FastAPI backend in src/api. The UI is served by the same app, so requests are
 * same-origin and carry the session cookie that POST /auth/login sets. The /midi endpoints need it.
 */
const MIDI = '/midi';
const AUTH = '/auth';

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

  /**
   * @param {string} message
   * @param {number} [status] the HTTP status, when the server answered
   */
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

/** @type {(() => Promise<void>) | null} */
let signIn = null;

/**
 * Sets what happens when a /midi request finds no valid session: `handler` should resolve once the
 * user has signed in again, and the request is then retried. Without a handler, the request fails
 * with a 401 ApiError.
 * @param {() => Promise<void>} handler
 */
export function onUnauthorized(handler) {
  signIn = handler;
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

async function request(url, init) {
  let response;
  try {
    response = await fetch(url, init);
  } catch {
    throw new ApiError('Could not reach the server.');
  }
  if (!response.ok) throw new ApiError(await errorMessage(response), response.status);
  return response;
}

/** `request` for the endpoints that need a session: on a 401, waits for sign-in and tries again. */
async function authorized(url, init) {
  for (;;) {
    try {
      return await request(url, init);
    } catch (error) {
      if (error.status !== 401 || !signIn) throw error;
      await signIn();
    }
  }
}

/**
 * GET /auth/session: whether this browser has a valid session.
 * @returns {Promise<boolean>}
 */
export async function isSignedIn() {
  const response = await request(`${AUTH}/session`);
  return (await response.json()).authenticated === true;
}

/**
 * POST /auth/login: signs in. The server answers with an HttpOnly session cookie. A wrong password
 * rejects with a 401 ApiError.
 * @param {string} password
 */
export async function login(password) {
  await request(`${AUTH}/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password }),
  });
}

/** POST /auth/logout: ends the session on the server and clears its cookie. */
export async function logout() {
  await request(`${AUTH}/logout`, { method: 'POST' });
}

/**
 * POST /generate: uploads the sheets (in playing order) and starts a run.
 * @param {File[]} sheets PNG, JPEG, WebP or PDF files. The server checks their declared type.
 * @returns {Promise<string>} the task id
 */
export async function generate(sheets) {
  const form = new FormData();
  for (const sheet of sheets) form.append('sheets', sheet, sheet.name);
  const response = await authorized(`${MIDI}/generate`, { method: 'POST', body: form });
  return (await response.json()).task;
}

/**
 * GET /progress/{task}: follows the run's server-sent events until `end`.
 *
 * The server asks for reconnects after 5 s, so the stream is closed as soon as `end` arrives;
 * otherwise the browser would reconnect and get `end` again. A dropped connection is retried by
 * EventSource itself, and the run keeps going on the server meanwhile. If the stream fails because
 * the session has gone, it waits for sign-in (see `onUnauthorized`) and opens a new stream.
 *
 * @param {string} taskId
 * @param {{
 *   onEvent: (name: string, message: string) => void,
 *   onConnectionLost?: () => void,
 *   onConnectionRestored?: () => void,
 * }} handlers `onEvent` gets every node event, a run's `error` event, and then `end`.
 * @returns {Promise<void>} resolves on `end`; rejects if the task is unknown or the stream fails for good
 */
export async function followProgress(taskId, handlers) {
  const connection = { lost: false };
  while (!(await streamProgress(taskId, handlers, connection))) {
    // EventSource doesn't expose the response status, so ask whether the session is what failed.
    if (!signIn || (await isSignedIn())) throw new ApiError('The progress stream failed.');
    await signIn();
  }
}

/**
 * One EventSource on /progress. Resolves true on `end`, or false if the stream fails for good, which
 * includes a 401. Rejects if the task is unknown.
 */
function streamProgress(taskId, { onEvent, onConnectionLost, onConnectionRestored }, connection) {
  return new Promise((resolve, reject) => {
    const source = new EventSource(`${MIDI}/progress/${encodeURIComponent(taskId)}`);

    for (const name of NODE_EVENTS) {
      source.addEventListener(name, (event) => onEvent(name, message(event)));
    }
    source.addEventListener('end', (event) => {
      source.close();
      onEvent('end', message(event));
      resolve(true);
    });
    source.addEventListener('not_found', (event) => {
      source.close();
      reject(new ApiError(message(event)));
    });
    source.addEventListener('open', () => {
      if (connection.lost) {
        connection.lost = false;
        onConnectionRestored?.();
      }
    });
    // "error" names both the server's event for a failed run (a MessageEvent with data) and
    // EventSource's own connection failure (a plain Event). A failure leaves the source CLOSED when
    // the server answered with an error status, and CONNECTING while the browser retries.
    source.addEventListener('error', (event) => {
      if (event instanceof MessageEvent) {
        onEvent('error', message(event));
      } else if (source.readyState === EventSource.CLOSED) {
        resolve(false);
      } else if (!connection.lost) {
        connection.lost = true;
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
  const response = await authorized(`${MIDI}/download/${encodeURIComponent(taskId)}`);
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
  const response = await authorized(`${MIDI}/convert`, { method: 'POST', body: form });
  return response.blob();
}
