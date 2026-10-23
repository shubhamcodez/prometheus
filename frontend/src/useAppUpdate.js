import { useEffect, useSyncExternalStore } from 'react'
import { isDesktopShell } from './api'
import {
  nextDownloadProgress,
  offerFromCheck,
  updateControlLabel,
  updateProgressText,
} from './appUpdate'

const listeners = new Set()
let snapshot = { phase: 'idle', version: '', percent: null, checkDone: false }
let checkTask = null
let updateResource = null
let notified = false

function emit(patch) {
  snapshot = { ...snapshot, ...patch }
  for (const listener of listeners) listener(snapshot)
}

async function sendDesktopNotice(notice) {
  if (!notice) return
  try {
    const { isPermissionGranted, requestPermission, sendNotification } = await import('@tauri-apps/plugin-notification')
    let granted = await isPermissionGranted()
    if (!granted) {
      const permission = await requestPermission()
      granted = permission === 'granted'
    }
    if (!granted) return
    sendNotification(notice)
  } catch {
    /* A missing permission or a failed toast stays quiet. */
  }
}

async function closeUpdate(update) {
  if (update && typeof update.close === 'function') {
    try {
      await update.close()
    } catch {
      /* ignore */
    }
  }
}

async function ensureCheck() {
  if (snapshot.checkDone) return
  if (!isDesktopShell()) {
    emit({ phase: 'idle', checkDone: true, version: '', percent: null })
    return
  }
  if (!checkTask) {
    emit({ phase: 'checking' })
    checkTask = (async () => {
      let update = null
      try {
        const { check } = await import('@tauri-apps/plugin-updater')
        update = await check()
        const offer = offerFromCheck(update, null)
        if (!offer.offer) {
          await closeUpdate(update)
          updateResource = null
          emit({ phase: offer.phase, checkDone: true, version: '', percent: null })
          return
        }
        updateResource = update
        emit({ phase: 'available', checkDone: true, version: offer.version, percent: null })
        if (!notified) {
          notified = true
          await sendDesktopNotice(offer.notice)
        }
      } catch {
        await closeUpdate(update)
        updateResource = null
        checkTask = null
        emit({ phase: 'idle', checkDone: false, version: '', percent: null })
      }
    })()
  }
  await checkTask
}

async function installUpdate() {
  const update = updateResource
  if (!update || snapshot.phase === 'downloading' || snapshot.phase === 'installing') return
  emit({ phase: 'downloading', percent: 0 })
  let progress = { downloaded: 0, total: 0, percent: 0 }
  try {
    await update.downloadAndInstall((event) => {
      progress = nextDownloadProgress(progress, event)
      if (event?.event === 'Finished') emit({ phase: 'installing', percent: 100 })
      else emit({ phase: 'downloading', percent: progress.percent })
    }, { restartAfterInstall: true })
    const { relaunch } = await import('@tauri-apps/plugin-process')
    await relaunch()
  } catch {
    emit({ phase: updateResource ? 'available' : 'idle', percent: null })
  }
}

export async function activateAppUpdate() {
  try {
    if (snapshot.phase === 'downloading' || snapshot.phase === 'installing') return
    if (!snapshot.checkDone) await ensureCheck()
    if (snapshot.phase !== 'available' || !updateResource) return
    await installUpdate()
  } catch {
    /* Stay quiet. The icon remains available for another try. */
  }
}

function subscribe(onStoreChange) {
  listeners.add(onStoreChange)
  return () => listeners.delete(onStoreChange)
}

function getSnapshot() {
  return snapshot
}

/** One update check after the shell is on screen. It does not block the chat UI. */
export function useAppUpdate() {
  const state = useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
  useEffect(() => {
    const timer = window.setTimeout(() => {
      void ensureCheck()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [])
  return {
    phase: state.phase,
    label: updateControlLabel(state.phase, state.version, state.percent),
    percentLabel: updateProgressText(state.phase, state.percent),
    available: state.phase === 'available',
    busy: state.phase === 'downloading' || state.phase === 'installing',
    activate: activateAppUpdate,
  }
}
