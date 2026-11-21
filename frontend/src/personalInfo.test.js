import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { postTargets } from './personalInfoLifecycle.js'

const page = readFileSync(new URL('./PersonalInfo.jsx', import.meta.url), 'utf8')
const app = readFileSync(new URL('./App.jsx', import.meta.url), 'utf8')
const shell = readFileSync(new URL('./shellPanelLifecycle.js', import.meta.url), 'utf8')

test('personal info page has a passwords section and does not render a saved password', () => {
  assert.match(page, /Personal info/)
  assert.match(page, />\s*Passwords\s*</)
  assert.match(page, /type="password"/)
  assert.equal(page.includes('correct-horse'), false)
  assert.match(app, /ShellPanel\.PERSONAL/)
  assert.match(shell, /PERSONAL:\s*'personal'/)
})

test('post targets use a plugin when one is connected and a saved login otherwise', () => {
  const channels = [
    { id: 'x', name: 'X', postable: true, plugin: { id: 'plg_x', name: 'X' } },
    { id: 'linkedin', name: 'LinkedIn', postable: true, plugin: null },
    { id: 'other', name: 'Other', postable: false, plugin: null },
  ]
  const accounts = [
    { id: 'acc_x', channel: 'x', username: 'ada', label: 'Work' },
    { id: 'acc_li', channel: 'linkedin', username: 'ada@example.com', label: '' },
    { id: 'acc_other', channel: 'other', username: 'ada', label: 'Bank' },
  ]
  const targets = postTargets(channels, accounts)
  assert.deepEqual(
    targets.map((row) => row.id),
    ['acc_x', 'acc_li'],
  )
  assert.equal(targets[0].via, 'Plugin · X')
  assert.equal(targets[1].via, 'Saved login')
})

test('a connected plugin with no saved login is still a post target', () => {
  const targets = postTargets(
    [{ id: 'instagram', name: 'Instagram', postable: true, plugin: { name: 'Instagram' } }],
    [],
  )
  assert.equal(targets[0].id, 'plugin:instagram')
})
