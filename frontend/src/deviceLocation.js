import { isDesktopShell } from './api'

/**
 * Device coordinates when location is already allowed.
 * The desktop window grants that permission itself, so a chat never asks.
 * A browser only reads a grant that already exists. Denied or unset stays null.
 * @returns {Promise<{latitude: number, longitude: number} | null>}
 */
export function readDeviceCoordinates() {
  if (typeof navigator === 'undefined' || !navigator.geolocation?.getCurrentPosition) {
    return Promise.resolve(null)
  }
  return locationReadable().then((ok) => {
    if (!ok) return null
    return new Promise((resolve) => {
      let settled = false
      const finish = (value) => {
        if (settled) return
        settled = true
        resolve(value)
      }
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          const latitude = Number(pos?.coords?.latitude)
          const longitude = Number(pos?.coords?.longitude)
          if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) finish(null)
          else finish({ latitude, longitude })
        },
        () => finish(null),
        { enableHighAccuracy: false, timeout: 8000, maximumAge: 10 * 60 * 1000 },
      )
    })
  })
}

async function locationReadable() {
  const desktop = isDesktopShell()
  try {
    if (!navigator.permissions?.query) return desktop
    const status = await navigator.permissions.query({ name: 'geolocation' })
    if (status.state === 'denied') return false
    if (status.state === 'granted') return true
    return desktop
  } catch {
    return desktop
  }
}
