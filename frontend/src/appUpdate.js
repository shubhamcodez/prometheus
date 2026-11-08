import { AppUpdatePhase } from './appUpdateLifecycle.js'

/** QSI Labs production origin. The updater manifest URL is defined only here. */
export const UPDATE_SITE_ORIGIN = 'https://www.quantitativesuperintelligencelabs.com'

export const UPDATE_MANIFEST_URL = `${UPDATE_SITE_ORIGIN}/prometheus/latest.json`

function parseVersion(value) {
  const raw = String(value ?? '').trim().replace(/^v/i, '')
  const match = /^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+.*)?$/.exec(raw)
  if (!match) return null
  return {
    parts: [Number(match[1]), Number(match[2]), Number(match[3])],
    pre: match[4] || '',
  }
}

/** 1 when left is newer, -1 when right is newer, 0 when equal, null when either is not semver. */
export function compareVersions(left, right) {
  const a = parseVersion(left)
  const b = parseVersion(right)
  if (!a || !b) return null
  for (let i = 0; i < 3; i += 1) {
    if (a.parts[i] !== b.parts[i]) return a.parts[i] > b.parts[i] ? 1 : -1
  }
  if (a.pre === b.pre) return 0
  if (!a.pre) return 1
  if (!b.pre) return -1
  return a.pre > b.pre ? 1 : -1
}

export function isNewerVersion(remote, current) {
  return compareVersions(remote, current) === 1
}

/** Signature string from a static or dynamic updater manifest, or undefined when the manifest has no signature field. */
export function announcedSignature(manifest) {
  if (!manifest || typeof manifest !== 'object') return undefined
  if (typeof manifest.signature === 'string') return manifest.signature
  const platforms = manifest.platforms
  if (!platforms || typeof platforms !== 'object') return undefined
  const preferred = platforms['windows-x86_64'] || platforms['windows-aarch64']
  const row = preferred || Object.values(platforms).find((item) => item && typeof item === 'object')
  if (!row || typeof row !== 'object') return undefined
  return typeof row.signature === 'string' ? row.signature : ''
}

export function shouldOfferUpdate(update) {
  if (!update || typeof update !== 'object') return false
  const version = String(update.version || '').trim()
  if (!version) return false
  const current = String(update.currentVersion || '').trim()
  if (current && !isNewerVersion(version, current)) return false
  const signature = announcedSignature(update.rawJson)
  if (typeof signature === 'string' && !signature.trim()) return false
  return true
}

export function updateNotification(version) {
  const label = String(version || '').trim()
  if (!label) return null
  return { title: 'Prometheus', body: 'A new update is available.' }
}

/** A failed check stays quiet and can be tried again. A finished check with nothing to install stays quiet. */
export function offerFromCheck(update, error) {
  if (error) return { phase: AppUpdatePhase.IDLE, notify: false, offer: false, completed: false }
  if (!shouldOfferUpdate(update)) {
    return { phase: AppUpdatePhase.CURRENT, notify: false, offer: false, completed: true }
  }
  const version = String(update.version).trim()
  return {
    phase: AppUpdatePhase.AVAILABLE,
    notify: true,
    offer: true,
    completed: true,
    version,
    notice: updateNotification(version),
  }
}

export function nextDownloadProgress(state, event) {
  const downloaded = Number(state?.downloaded) || 0
  const total = Number(state?.total) || 0
  const percent = state?.percent ?? null
  if (!event || typeof event.event !== 'string') return { downloaded, total, percent }
  if (event.event === 'Started') {
    const nextTotal = Number(event.data?.contentLength) || 0
    return { downloaded: 0, total: nextTotal, percent: nextTotal > 0 ? 0 : null }
  }
  if (event.event === 'Progress') {
    const nextDownloaded = downloaded + (Number(event.data?.chunkLength) || 0)
    const nextPercent = total > 0 ? Math.min(100, Math.round((nextDownloaded / total) * 100)) : null
    return { downloaded: nextDownloaded, total, percent: nextPercent }
  }
  if (event.event === 'Finished') return { downloaded, total, percent: 100 }
  return { downloaded, total, percent }
}

export function updateProgressText(phase, percent) {
  if (phase !== AppUpdatePhase.DOWNLOADING && phase !== AppUpdatePhase.INSTALLING) return ''
  if (percent == null) return '…'
  return `${percent}%`
}

export function updateControlLabel(phase, version, percent) {
  if (phase === AppUpdatePhase.DOWNLOADING) {
    return percent == null ? 'Downloading update' : `Downloading update, ${percent}%`
  }
  if (phase === AppUpdatePhase.INSTALLING) return 'Installing update'
  if (phase === AppUpdatePhase.AVAILABLE) return version ? `Install update ${version}` : 'Install update'
  if (phase === AppUpdatePhase.CHECKING) return 'Checking for updates'
  if (phase === AppUpdatePhase.CURRENT) return 'Up to date'
  return 'Check for updates'
}
