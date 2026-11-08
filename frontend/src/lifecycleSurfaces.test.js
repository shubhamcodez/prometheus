import assert from 'node:assert/strict'
import test from 'node:test'
import { DictationPhase, setDictationPhase } from './dictationLifecycle.js'
import {
  EditorAction,
  classifyEditorAction,
  editorActionBlocksRun,
  editorActionBlocksSave,
} from './editorActionLifecycle.js'
import {
  GmailProbe,
  GoogleAuthStatus,
  classifyGmailProbe,
  classifyGoogleAuth,
  googleAuthCanSignIn,
} from './googleAuthLifecycle.js'
import {
  SetupSurface,
  classifySetupSurface,
  setupSurfaceBlocksSend,
  setupSurfaceShowsBanner,
  setupSurfaceShowsHome,
  setupSurfaceShowsPrompt,
} from './setupLifecycle.js'
import {
  ShellSessionPhase,
  classifyShellSession,
  shellSessionAcceptsInput,
  shellSessionBusyLabel,
} from './shellSessionLifecycle.js'
import { SpendPhase, classifySpendPhase, spendMeterTone, spendPhaseLabel } from './spendLifecycle.js'

test('spend phase matches the allowance meter', () => {
  assert.equal(classifySpendPhase({ used: 0, cap: 80000, warn: 40000 }), SpendPhase.OK)
  assert.equal(classifySpendPhase({ used: 40000, cap: 80000, warn: 40000 }), SpendPhase.WARN)
  assert.equal(classifySpendPhase({ used: 60000, cap: 80000, warn: 40000 }), SpendPhase.WARN)
  assert.equal(classifySpendPhase({ used: 72000, cap: 80000, warn: 40000 }), SpendPhase.CRITICAL)
  assert.equal(classifySpendPhase({ used: 80000, cap: 80000, warn: 40000 }), SpendPhase.CAPPED)
  assert.equal(classifySpendPhase({ used: 0, cap: 0, warn: 0 }), SpendPhase.CAPPED)
  assert.equal(spendMeterTone(SpendPhase.OK), '')
  assert.equal(spendMeterTone(SpendPhase.WARN), ' control-plane__meter--warning')
  assert.equal(spendMeterTone(SpendPhase.CRITICAL), ' control-plane__meter--danger')
  assert.equal(spendMeterTone(SpendPhase.CAPPED), ' control-plane__meter--danger')
  assert.equal(spendPhaseLabel(SpendPhase.WARN), 'Allowance warning')
})

test('editor save and run block each other', () => {
  assert.equal(classifyEditorAction({}), EditorAction.IDLE)
  assert.equal(classifyEditorAction({ saving: true, running: true }), EditorAction.RUNNING)
  assert.equal(editorActionBlocksSave(EditorAction.RUNNING), true)
  assert.equal(editorActionBlocksRun(EditorAction.SAVING), true)
  assert.equal(editorActionBlocksSave(EditorAction.IDLE), false)
})

test('dictation yields the mic to a live voice session', () => {
  assert.equal(
    setDictationPhase(DictationPhase.IDLE, DictationPhase.LISTENING, { voiceLive: true }),
    DictationPhase.IDLE,
  )
  assert.equal(
    setDictationPhase(DictationPhase.LISTENING, DictationPhase.LISTENING, { voiceLive: true }),
    DictationPhase.IDLE,
  )
  assert.equal(
    setDictationPhase(DictationPhase.IDLE, DictationPhase.LISTENING),
    DictationPhase.LISTENING,
  )
})

test('setup surface keeps the modal and the send block apart', () => {
  assert.equal(classifySetupSurface({}), SetupSurface.UNKNOWN)
  assert.equal(
    classifySetupSurface({ setupKnown: true, modelReady: true, showPrompt: false }),
    SetupSurface.READY,
  )
  const firstRun = classifySetupSurface({ setupKnown: true, modelReady: false, showPrompt: true })
  assert.equal(firstRun, SetupSurface.FIRST_RUN)
  assert.equal(setupSurfaceShowsPrompt(firstRun), true)
  assert.equal(setupSurfaceBlocksSend(firstRun), true)
  assert.equal(setupSurfaceShowsHome(firstRun, { welcomeOpen: true }), true)
  assert.equal(setupSurfaceShowsBanner(firstRun, { welcomeOpen: true }), false)
  const blocked = classifySetupSurface({ setupKnown: true, modelReady: false, showPrompt: false })
  assert.equal(blocked, SetupSurface.BLOCKED)
  assert.equal(setupSurfaceShowsPrompt(blocked), false)
  assert.equal(setupSurfaceBlocksSend(blocked), true)
  assert.equal(setupSurfaceShowsBanner(blocked, { welcomeOpen: false }), true)
})

test('google auth prefers the server status', () => {
  assert.equal(
    classifyGoogleAuth({ status: 'connected', configured: false, connected: true }),
    GoogleAuthStatus.CONNECTED,
  )
  assert.equal(
    classifyGoogleAuth({ status: 'pending', configured: true, connected: false }),
    GoogleAuthStatus.PENDING,
  )
  assert.equal(classifyGoogleAuth({ configured: false }), GoogleAuthStatus.NOT_CONFIGURED)
  assert.equal(classifyGoogleAuth({ configured: true, connected: false }), GoogleAuthStatus.DISCONNECTED)
  assert.equal(googleAuthCanSignIn(GoogleAuthStatus.PENDING), true)
  assert.equal(googleAuthCanSignIn(GoogleAuthStatus.NOT_CONFIGURED), false)
  assert.equal(googleAuthCanSignIn(GoogleAuthStatus.CONNECTED), false)
  assert.equal(classifyGmailProbe(null), GmailProbe.HIDDEN)
  assert.equal(classifyGmailProbe({ ok: true }), GmailProbe.OK)
  assert.equal(classifyGmailProbe({ ok: false, error: 'no' }), GmailProbe.UNAVAILABLE)
})

test('shell session busy wins over an open id', () => {
  assert.equal(classifyShellSession({}), ShellSessionPhase.CLOSED)
  assert.equal(classifyShellSession({ id: 'abc' }), ShellSessionPhase.OPEN)
  assert.equal(classifyShellSession({ id: 'abc', busy: true }), ShellSessionPhase.BUSY)
  assert.equal(shellSessionAcceptsInput(ShellSessionPhase.BUSY), false)
  assert.equal(shellSessionAcceptsInput(ShellSessionPhase.OPEN), true)
  assert.equal(shellSessionBusyLabel(ShellSessionPhase.BUSY, 'Command (Enter)'), 'Running…')
  assert.equal(shellSessionBusyLabel(ShellSessionPhase.OPEN, 'Command (Enter)'), 'Command (Enter)')
})
