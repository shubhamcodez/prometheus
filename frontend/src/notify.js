/** Browser / Tauri notifications when Prometheus finishes or needs HITL (Claude Code notify hook). */

export async function ensureNotifyPermission() {
  if (typeof window === 'undefined' || typeof Notification === 'undefined') return 'denied'
  if (Notification.permission === 'granted') return 'granted'
  if (Notification.permission === 'denied') return 'denied'
  try {
    return await Notification.requestPermission()
  } catch {
    return 'denied'
  }
}

export const LONG_RUN_MS = 20000

export function shouldPlayFinishSound(elapsedMs, minMs = LONG_RUN_MS) {
  return Number(elapsedMs) >= minMs
}

export function playFinishSound() {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext
    if (!Ctx) return
    const ctx = new Ctx()
    const osc = ctx.createOscillator()
    const gain = ctx.createGain()
    osc.frequency.value = 660
    gain.gain.setValueAtTime(0.05, ctx.currentTime)
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.18)
    osc.connect(gain)
    gain.connect(ctx.destination)
    osc.start()
    osc.stop(ctx.currentTime + 0.2)
    osc.onended = () => ctx.close()
  } catch {
    /* ignore */
  }
}

export function notifyPrometheus(title, body) {
  if (typeof document !== 'undefined' && document.visibilityState === 'visible') return
  if (typeof Notification === 'undefined' || Notification.permission !== 'granted') return
  try {
    new Notification(title || 'Prometheus', { body: String(body || '').slice(0, 180) })
  } catch {
    /* ignore */
  }
}
