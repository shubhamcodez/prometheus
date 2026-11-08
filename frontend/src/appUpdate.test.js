import assert from 'node:assert/strict'
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import {
  UPDATE_MANIFEST_URL,
  UPDATE_SITE_ORIGIN,
  compareVersions,
  isNewerVersion,
  nextDownloadProgress,
  offerFromCheck,
  updateNotification,
  updateProgressText,
} from './appUpdate.js'
import { AppUpdatePhase, appUpdateIsBusy, setAppUpdatePhase } from './appUpdateLifecycle.js'

const here = dirname(fileURLToPath(import.meta.url))
const root = join(here, '../..')

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    if (name === 'node_modules' || name === 'dist') continue
    const path = join(dir, name)
    if (statSync(path).isDirectory()) walk(path, out)
    else if (/\.(js|jsx|css)$/.test(name)) out.push(path)
  }
  return out
}

test('the manifest URL is defined once and matches the updater endpoint', () => {
  assert.equal(UPDATE_MANIFEST_URL, `${UPDATE_SITE_ORIGIN}/prometheus/latest.json`)
  assert.equal(new URL(UPDATE_MANIFEST_URL).pathname, '/prometheus/latest.json')
  const conf = JSON.parse(readFileSync(join(root, 'src-tauri/tauri.conf.json'), 'utf8'))
  assert.deepEqual(conf.plugins.updater.endpoints, [UPDATE_MANIFEST_URL])
  assert.equal(conf.plugins.updater.windows.installMode, 'passive')
  assert.equal(conf.bundle.createUpdaterArtifacts, true)
  assert.ok(String(conf.plugins.updater.pubkey || '').length > 40)
  assert.match(conf.app.security.csp, new RegExp(UPDATE_SITE_ORIGIN.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
  const caps = JSON.parse(readFileSync(join(root, 'src-tauri/capabilities/default.json'), 'utf8'))
  assert.ok(caps.permissions.includes('updater:default'))
  assert.ok(caps.permissions.includes('process:allow-restart'))
  assert.ok(caps.permissions.includes('notification:default'))
  const hits = walk(join(root, 'frontend/src')).filter((path) => readFileSync(path, 'utf8').includes(UPDATE_SITE_ORIGIN))
  assert.deepEqual(hits.map((path) => path.slice(root.length + 1).replaceAll('\\', '/')), ['frontend/src/appUpdate.js'])
})

test('only a newer semver is an update', () => {
  assert.equal(compareVersions('0.1.5', '0.1.4'), 1)
  assert.equal(compareVersions('v0.1.4', '0.1.4'), 0)
  assert.equal(compareVersions('0.1.3', '0.1.4'), -1)
  assert.equal(compareVersions('0.2.0', '0.1.9'), 1)
  assert.equal(compareVersions('nope', '0.1.4'), null)
  assert.equal(isNewerVersion('0.1.5', '0.1.4'), true)
  assert.equal(isNewerVersion('0.1.4', '0.1.4'), false)
  assert.equal(isNewerVersion('0.1.4', '0.1.5'), false)
})

test('a missing manifest, empty signature, older version, or network failure stays quiet', () => {
  const failed = offerFromCheck(null, new Error('offline'))
  assert.equal(failed.notify, false)
  assert.equal(failed.offer, false)
  assert.equal(failed.completed, false)

  const missing = offerFromCheck(null, null)
  assert.equal(missing.notify, false)
  assert.equal(missing.offer, false)
  assert.equal(missing.completed, true)

  const emptySignature = offerFromCheck({
    version: '0.1.5',
    currentVersion: '0.1.4',
    rawJson: { platforms: { 'windows-x86_64': { signature: '  ', url: 'https://example.com/setup.exe' } } },
  }, null)
  assert.equal(emptySignature.offer, false)
  assert.equal(emptySignature.notify, false)

  const sameVersion = offerFromCheck({
    version: '0.1.4',
    currentVersion: '0.1.4',
    rawJson: { platforms: { 'windows-x86_64': { signature: 'abc', url: 'https://example.com/setup.exe' } } },
  }, null)
  assert.equal(sameVersion.offer, false)
  assert.equal(sameVersion.notify, false)

  const ready = offerFromCheck({
    version: '0.1.5',
    currentVersion: '0.1.4',
    rawJson: { platforms: { 'windows-x86_64': { signature: 'abc', url: 'https://example.com/setup.exe' } } },
  }, null)
  assert.equal(ready.offer, true)
  assert.equal(ready.notify, true)
  assert.equal(ready.version, '0.1.5')
  assert.deepEqual(updateNotification('0.1.5'), { title: 'Prometheus', body: 'A new update is available.' })
  assert.equal(updateNotification(''), null)
})

test('idle does not jump to installing', () => {
  assert.equal(setAppUpdatePhase(AppUpdatePhase.IDLE, AppUpdatePhase.INSTALLING), AppUpdatePhase.IDLE)
  assert.equal(setAppUpdatePhase(AppUpdatePhase.IDLE, AppUpdatePhase.DOWNLOADING), AppUpdatePhase.IDLE)
  assert.equal(
    setAppUpdatePhase(AppUpdatePhase.AVAILABLE, AppUpdatePhase.DOWNLOADING),
    AppUpdatePhase.DOWNLOADING,
  )
  assert.equal(
    setAppUpdatePhase(AppUpdatePhase.DOWNLOADING, AppUpdatePhase.INSTALLING),
    AppUpdatePhase.INSTALLING,
  )
  assert.equal(appUpdateIsBusy(AppUpdatePhase.DOWNLOADING), true)
  assert.equal(appUpdateIsBusy(AppUpdatePhase.INSTALLING), true)
  assert.equal(appUpdateIsBusy(AppUpdatePhase.AVAILABLE), false)
  assert.equal(appUpdateIsBusy(AppUpdatePhase.IDLE), false)
  assert.equal(appUpdateIsBusy(AppUpdatePhase.CHECKING), false)
})

test('download progress accumulates chunks', () => {
  let progress = nextDownloadProgress({}, { event: 'Started', data: { contentLength: 10 } })
  assert.equal(progress.percent, 0)
  progress = nextDownloadProgress(progress, { event: 'Progress', data: { chunkLength: 3 } })
  progress = nextDownloadProgress(progress, { event: 'Progress', data: { chunkLength: 2 } })
  assert.equal(progress.downloaded, 5)
  assert.equal(progress.percent, 50)
  progress = nextDownloadProgress(progress, { event: 'Finished' })
  assert.equal(progress.percent, 100)
  assert.equal(updateProgressText('downloading', 50), '50%')
  assert.equal(updateProgressText('idle', 50), '')
  const unknown = nextDownloadProgress({}, { event: 'Started', data: {} })
  assert.equal(unknown.percent, null)
  assert.equal(updateProgressText('downloading', null), '…')
})
