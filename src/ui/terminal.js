/**
 * A terminal-style writer over a read-only <textarea>.
 *
 * "\n" ends the current line. "\r" returns to the start of the current line, and the text written
 * after it replaces that line, the way a CLI progress line redraws itself.
 */
export class Terminal {
  #el;
  #lines = [''];
  #returned = false; // a "\r" was written: the next text replaces the current line

  /** @param {HTMLTextAreaElement} textarea */
  constructor(textarea) {
    this.#el = textarea;
  }

  /** @param {string} text */
  write(text) {
    for (const part of text.split(/(\r\n|\n|\r)/)) {
      if (part === '\n' || part === '\r\n') {
        this.#lines.push('');
        this.#returned = false;
      } else if (part === '\r') {
        this.#returned = true;
      } else if (part) {
        const last = this.#lines.length - 1;
        this.#lines[last] = (this.#returned ? '' : this.#lines[last]) + part;
        this.#returned = false;
      }
    }
    this.#render();
  }

  /** Writes `text` on a line of its own. */
  println(text) {
    const atLineStart = this.#returned || this.#lines.at(-1) === '';
    this.write(`${atLineStart ? '' : '\n'}${text}\n`);
  }

  /** Replaces the current line with `text` and stays on it, so the next `overwrite` replaces it again. */
  overwrite(text) {
    this.write(`\r${text}`);
  }

  clear() {
    this.#lines = [''];
    this.#returned = false;
    this.#render();
  }

  #render() {
    const el = this.#el;
    // Keep following new output, unless the user has scrolled up to read something.
    const follow = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
    el.value = this.#lines.join('\n');
    if (follow) el.scrollTop = el.scrollHeight;
  }
}
