import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { bytesToBase64, logoSvgMarkup } from './themedLogo.js'

test('logo svg bakes the theme palette and drops unsafe colors', () => {
  const svg = logoSvgMarkup({
    ground: '#112233',
    flame: 'red; }',
    core: '#abcdef',
    ember: '#445566',
  })
  assert.match(svg, /fill="#112233"/)
  assert.match(svg, /fill="#6FA486"/)
  assert.match(svg, /fill="#abcdef"/)
  assert.match(svg, /fill="#445566"/)
  assert.match(svg, /M29\.53/)
  assert.doesNotMatch(svg, /red/)
})

test('bytesToBase64 matches the standard alphabet', () => {
  assert.equal(bytesToBase64(new Uint8Array([104, 101, 108, 108, 111])), 'aGVsbG8=')
  assert.equal(bytesToBase64(new Uint8Array([1, 2])), 'AQI=')
})

test('every theme defines its own logo flame', () => {
  const css = readFileSync(new URL('./theme.css', import.meta.url), 'utf8')
  const flames = ['sage', 'obsidian', 'aurora', 'amethyst', 'parchment', 'harbor', 'cinder'].map((id) => {
    const marker = `[data-theme="${id}"]`
    const start = css.indexOf(marker)
    assert.ok(start >= 0, id)
    const next = css.indexOf('[data-theme=', start + marker.length)
    const block = css.slice(start, next === -1 ? css.length : next)
    for (const token of ['--logo-ground', '--logo-flame', '--logo-core', '--logo-ember']) {
      assert.match(block, new RegExp(`${token}:\\s*#[0-9a-fA-F]{6}`), `${id} ${token}`)
    }
    return block.match(/--logo-flame:\s*(#[0-9a-fA-F]{6})/)[1].toLowerCase()
  })
  assert.equal(new Set(flames).size, flames.length)
})
