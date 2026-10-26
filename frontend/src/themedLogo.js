import { LOGO_CORE, LOGO_EMBER, LOGO_FLAME } from './logoPaths.js'

/** Canonical mark, used when a theme token is missing or not a plain hex color. */
export const LOGO_PALETTE_FALLBACK = {
  ground: '#060807',
  flame: '#6FA486',
  core: '#DBF3E3',
  ember: '#CFAE5D',
}

const HEX_COLOR = /^#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/

function cssColor(value, fallback) {
  const color = String(value ?? '').trim()
  return HEX_COLOR.test(color) ? color : fallback
}

function paletteColors(palette = {}) {
  return {
    ground: cssColor(palette.ground, LOGO_PALETTE_FALLBACK.ground),
    flame: cssColor(palette.flame, LOGO_PALETTE_FALLBACK.flame),
    core: cssColor(palette.core, LOGO_PALETTE_FALLBACK.core),
    ember: cssColor(palette.ember, LOGO_PALETTE_FALLBACK.ember),
  }
}

/** SVG markup with the theme colors baked in, for the favicon and the raster used by the OS icon. */
export function logoSvgMarkup(palette, size) {
  const colors = paletteColors(palette)
  const n = Number(size)
  const dims = Number.isInteger(n) && n >= 16 && n <= 512 ? ` width="${n}" height="${n}"` : ''
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"${dims} fill="none">` +
    `<circle cx="32" cy="32" r="32" fill="${colors.ground}"/>` +
    `<path fill="${colors.flame}" d="${LOGO_FLAME}"/>` +
    `<path fill="${colors.core}" d="${LOGO_CORE}"/>` +
    `<path fill="${colors.ember}" d="${LOGO_EMBER}"/>` +
    '</svg>'
  )
}

export function bytesToBase64(bytes) {
  let binary = ''
  const chunk = 0x4000
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk))
  }
  return btoa(binary)
}

export function readLogoPalette() {
  const style = getComputedStyle(document.documentElement)
  const pick = (name, fallback) => cssColor(style.getPropertyValue(name), fallback)
  return {
    ground: pick('--logo-ground', LOGO_PALETTE_FALLBACK.ground),
    flame: pick('--logo-flame', LOGO_PALETTE_FALLBACK.flame),
    core: pick('--logo-core', LOGO_PALETTE_FALLBACK.core),
    ember: pick('--logo-ember', LOGO_PALETTE_FALLBACK.ember),
  }
}

export function applyThemedFavicon(palette) {
  if (typeof document === 'undefined') return
  const href = `data:image/svg+xml,${encodeURIComponent(logoSvgMarkup(palette))}`
  let link = document.querySelector('link[data-theme-icon]')
  if (!link) {
    link = document.createElement('link')
    link.rel = 'icon'
    link.type = 'image/svg+xml'
    link.setAttribute('data-theme-icon', '')
    document.head.appendChild(link)
  }
  link.href = href
  document.querySelectorAll('link[rel="icon"]:not([data-theme-icon])').forEach((node) => {
    node.media = 'not all'
  })
}

export function rasterizeLogo(palette, size) {
  const svg = logoSvgMarkup(palette, size)
  const url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml;charset=utf-8' }))
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.onload = () => {
      try {
        const canvas = document.createElement('canvas')
        canvas.width = size
        canvas.height = size
        const ctx = canvas.getContext('2d')
        if (!ctx) throw new Error('no canvas')
        ctx.clearRect(0, 0, size, size)
        ctx.drawImage(img, 0, 0, size, size)
        resolve(new Uint8Array(ctx.getImageData(0, 0, size, size).data))
      } catch (err) {
        reject(err)
      } finally {
        URL.revokeObjectURL(url)
      }
    }
    img.onerror = () => {
      URL.revokeObjectURL(url)
      reject(new Error('logo raster failed'))
    }
    img.src = url
  })
}

function desktopShell() {
  return typeof window !== 'undefined' && Boolean(window.__TAURI_INTERNALS__ || window.__TAURI__)
}

let syncTicket = 0

/** Paint the favicon, and on the desktop app the window icon plus shortcuts that launch this exe. */
export function syncThemedLogo(themeId) {
  if (typeof document === 'undefined') return
  const palette = readLogoPalette()
  applyThemedFavicon(palette)
  const ticket = ++syncTicket
  if (!desktopShell()) return
  rasterizeLogo(palette, 256)
    .then((rgba) => {
      if (ticket !== syncTicket) return null
      return import('@tauri-apps/api/core').then(({ invoke }) =>
        invoke('set_theme_icon', {
          themeId,
          rgbaBase64: bytesToBase64(rgba),
          size: 256,
        }),
      )
    })
    .catch(() => {})
}
