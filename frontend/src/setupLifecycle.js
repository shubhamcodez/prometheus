/**
 * First-run setup vs "this chat has no usable model".
 *
 * These used to be two booleans that the banner, the home card, the modal,
 * and send each re-checked. They overlap only as first-run (no key and no
 * model). A selected model that is not installed is blocked without the modal.
 */

export const SetupSurface = Object.freeze({
  UNKNOWN: 'unknown',
  READY: 'ready',
  FIRST_RUN: 'first_run',
  BLOCKED: 'blocked',
})

export function classifySetupSurface({ setupKnown = false, modelReady = false, showPrompt = false } = {}) {
  if (!setupKnown) return SetupSurface.UNKNOWN
  if (modelReady) return SetupSurface.READY
  if (showPrompt) return SetupSurface.FIRST_RUN
  return SetupSurface.BLOCKED
}

export function setupSurfaceBlocksSend(surface) {
  return surface === SetupSurface.FIRST_RUN || surface === SetupSurface.BLOCKED
}

export function setupSurfaceShowsBanner(surface, { welcomeOpen = false } = {}) {
  return setupSurfaceBlocksSend(surface) && !welcomeOpen
}

export function setupSurfaceShowsHome(surface, { welcomeOpen = false } = {}) {
  return setupSurfaceBlocksSend(surface) && welcomeOpen
}

export function setupSurfaceShowsPrompt(surface) {
  return surface === SetupSurface.FIRST_RUN
}
