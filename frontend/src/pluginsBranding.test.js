import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const page = readFileSync(new URL('./Plugins.jsx', import.meta.url), 'utf8')
const css = readFileSync(new URL('./styles/plugins.css', import.meta.url), 'utf8')
const composer = readFileSync(new URL('./styles/composer.css', import.meta.url), 'utf8')
const app = readFileSync(new URL('./App.jsx', import.meta.url), 'utf8')

test('plugins page does not name other assistants or paint a logo mark', () => {
  for (const word of ['ChatGPT', 'Claude', 'Grok', 'plugin-mark', 'Which assistant']) {
    assert.equal(page.includes(word), false, word)
  }
  assert.equal(css.includes('plugin-mark'), false)
  assert.equal(css.includes('plugins-filters'), false)
  assert.equal(composer.includes('chat-plugins__mark'), false)
  assert.equal(app.includes('chat-plugins__mark'), false)
})
