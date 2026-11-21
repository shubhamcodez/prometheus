// Minimal VT/ANSI cleanup for the ConPTY / Unix PTY stream in the terminal strip (QA-22).
// Not a full terminal emulator: it drops colour, cursor and title sequences, applies
// clear-screen, carriage-return overwrites and backspaces, and keeps the text.

/* eslint-disable no-control-regex -- intentional ANSI/VT control-byte matchers */
const OSC = /\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g
const CSI = /\x1b\[([0-9;?<=>]*)([ -/]*)([@-~])/g
const ESC_OTHER = /\x1b[()*+][0-9A-Za-z]|\x1b[=>78DEHMNOZc\\]/g
const CLEAR = '\u0000CLEAR\u0000'
/* eslint-enable no-control-regex */

function overwrite(line) {
  if (!line.includes('\r')) return line
  return line.split('\r').reduce((acc, part) => part + acc.slice(part.length), '')
}

export function cleanPty(raw) {
  let s = String(raw || '').replace(OSC, '')
  s = s.replace(CSI, (_m, params, _inter, final) => {
    if (final === 'C') {
      const n = parseInt(params || '1', 10)
      return ' '.repeat(Math.max(1, Math.min(200, Number.isFinite(n) ? n : 1)))
    }
    if (final === 'J' && (params === '2' || params === '3')) return CLEAR
    if ((final === 'H' || final === 'f') && params && params !== '1;1' && params !== '1') return '\n'
    return ''
  })
  s = s.replace(ESC_OTHER, '')
  const cut = s.lastIndexOf(CLEAR)
  if (cut !== -1) s = s.slice(cut + CLEAR.length)
  s = s.split(CLEAR).join('')
  s = s.replace(/\r\n/g, '\n').split('\n').map(overwrite).join('\n')
  let prev
  do {
    prev = s
    // eslint-disable-next-line no-control-regex -- backspace scrubbing
    s = s.replace(/[^\n\x08]\x08/g, '')
  } while (s !== prev)
  // eslint-disable-next-line no-control-regex -- strip leftover C0 controls
  s = s.replace(/[\x00-\x08\x0b\x0c\x0e-\x1a\x1c-\x1f\x7f]/g, '').replace(/\x1b/g, '')
  return s.replace(/\n{3,}/g, '\n\n')
}

export default cleanPty
