import { readFileSync } from 'node:fs'

const css = readFileSync(new URL('./theme.css', import.meta.url), 'utf8')

function block(id) {
  const marker = `[data-theme="${id}"]`
  const start = css.indexOf(marker)
  if (start < 0) throw new Error(`missing ${id}`)
  const next = css.indexOf('[data-theme', start + marker.length)
  return css.slice(start, next === -1 ? css.length : next)
}

function tokens(text) {
  return [...text.matchAll(/--([a-z0-9-]+)\s*:/g)].map((m) => m[1])
}

const sage = tokens(block('sage'))
for (const id of ['obsidian', 'aurora', 'amethyst', 'parchment', 'harbor', 'cinder']) {
  const got = new Set(tokens(block(id)))
  const missing = sage.filter((t) => !got.has(t))
  console.log(id, 'tokens', got.size, 'missing', missing.join(',') || 'none')
}
