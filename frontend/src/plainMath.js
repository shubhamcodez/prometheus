// Model replies often carry TeX (\( ... \), \[ ... \], $$ ... $$). The chat renderer has no math
// support, so markdown ate the backslashes and showed "(10{,}000 \times 1.07^{30})". Turn the
// common TeX into readable Unicode text outside code spans and fences (QA-13).

const SUPERSCRIPT = { 0: '⁰', 1: '¹', 2: '²', 3: '³', 4: '⁴', 5: '⁵', 6: '⁶', 7: '⁷', 8: '⁸', 9: '⁹', '-': '⁻', '+': '⁺' }
const SYMBOLS = [
  ['\\times', '×'], ['\\cdot', '·'], ['\\div', '÷'], ['\\pm', '±'], ['\\mp', '∓'],
  ['\\Rightarrow', '⇒'], ['\\implies', '⇒'], ['\\Leftarrow', '⇐'], ['\\iff', '⇔'], ['\\Leftrightarrow', '⇔'],
  ['\\rightarrow', '→'], ['\\to', '→'], ['\\leftarrow', '←'], ['\\approx', '≈'], ['\\neq', '≠'], ['\\ne', '≠'],
  ['\\leq', '≤'], ['\\le', '≤'], ['\\geq', '≥'], ['\\ge', '≥'], ['\\infty', '∞'], ['\\sum', 'Σ'], ['\\prod', 'Π'],
  ['\\alpha', 'α'], ['\\beta', 'β'], ['\\gamma', 'γ'], ['\\delta', 'δ'], ['\\Delta', 'Δ'], ['\\theta', 'θ'],
  ['\\lambda', 'λ'], ['\\mu', 'μ'], ['\\pi', 'π'], ['\\sigma', 'σ'], ['\\Sigma', 'Σ'], ['\\ldots', '…'], ['\\dots', '…'],
  ['\\%', '%'], ['\\$', '$'], ['\\&', '&'], ['\\#', '#'], ['\\_', '_'],
]

export function texToText(tex) {
  let s = String(tex || '')
  s = s.replace(/\{,\}/g, ',')
  s = s.replace(/\\(?:left|right|big|Big|bigg|Bigg)\s*([()[\]|.]|\\[{}])/g, (_, d) => (d === '.' ? '' : d.replace('\\', '')))
  for (let i = 0; i < 4; i += 1) {
    const before = s
    s = s.replace(/\\(?:text|mathrm|mathbf|textbf|mathit|operatorname|boxed)\s*\{([^{}]*)\}/g, '$1')
    s = s.replace(/\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, (_, a, b) => `${/^[\w.]+$/.test(a) ? a : `(${a})`}/${/^[\w.]+$/.test(b) ? b : `(${b})`}`)
    s = s.replace(/\\sqrt\s*\{([^{}]*)\}/g, '√($1)')
    if (s === before) break
  }
  for (const [cmd, ch] of SYMBOLS) {
    const esc = cmd.replace(/[\\$%&#_]/g, (c) => `\\${c}`)
    s = s.replace(new RegExp(`${esc}(?![A-Za-z])`, 'g'), ch)
  }
  s = s.replace(/\^\{([-+]?\d+)\}|\^([-+]?\d)/g, (_, a, b) => [...(a ?? b)].map((c) => SUPERSCRIPT[c] ?? c).join(''))
  // Non-numeric exponents/subscripts (e.g. ^{nt}, _{i+1}): drop braces, keep grouping readable.
  s = s.replace(/\^\{([^{}]+)\}/g, (_, a) => (/^\w$/.test(a) ? `^${a}` : `^(${a})`))
  s = s.replace(/_\{([^{}]+)\}/g, (_, a) => (/^\w$/.test(a) ? `_${a}` : `_(${a})`))
  s = s.replace(/\\[,;:!]|\\quad|\\qquad|~/g, ' ')
  return s.replace(/[ \t]{2,}/g, ' ').trim()
}

function convertProse(text) {
  return text
    .replace(/\$\$([\s\S]+?)\$\$/g, (_, m) => `\n\n${texToText(m)}\n\n`)
    .replace(/\\\[([\s\S]+?)\\\]/g, (_, m) => `\n\n${texToText(m)}\n\n`)
    .replace(/\\\(([\s\S]+?)\\\)/g, (_, m) => texToText(m))
}

export function plainMath(markdown) {
  const text = String(markdown ?? '')
  if (!/\\[([]|\$\$/.test(text)) return text
  // Leave fenced code and inline code untouched.
  const parts = text.split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g)
  return parts.map((part, i) => (i % 2 === 1 ? part : convertProse(part))).join('')
}