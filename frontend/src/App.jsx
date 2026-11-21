import { useState, useEffect, useLayoutEffect, useRef, useCallback, useMemo, memo, forwardRef, useImperativeHandle, useId } from 'react'
import CodeMirror from '@uiw/react-codemirror'
import { Prec } from '@codemirror/state'
import { keymap } from '@codemirror/view'
import { languageExtensionsForPath, themeExtensionsForScheme } from './filePreviewCodeMirror'
import { ChatGlyph, Icon } from './icons'
import {
  appendTimeline,
  attachTimelineShot,
  rememberPendingShot,
} from './timelineMemory'
import {
  clipProgressDetail,
  groupStandaloneToolIndexes,
  preferCollapsedProcess,
  quietProgressLine,
  stepStatusLabel,
  toolMessageFailure,
} from './progressStrip'
import { toolCardOutcome } from './toolCardOutcome'
import { resumeChatId, shouldAbortComposer } from './runTarget'
import { attachRunListPoll } from './runListPoll'
import { userBubbleText, userFileLabels } from './messageFiles'
import {
  listChats,
  setCurrentChat,
  getCurrentChatId,
  readChatLog,
  createNewChat,
  deleteChat,
  sendMessageStream,
  sendMessageWithFiles,
  fetchMessagesAfterSeq,
  appendChatLog,
  getChatsStoragePath,
  setChatsStoragePath,
  getModelSetting,
  setModelSetting,
  switchModelSetting,
  setModelGeneration,
  getGoogleAuthStatus,
  startGoogleLogin,
  getGmailProfile,
  googleLogout,
  googleDisconnect,
  agentStepsWsUrl,
  initApiAuth,
  authHeaders,
  startShellSession,
  writeShellSession,
  pollShellSession,
  resizeShellSession,
  stopShellSession,
  runWorkspaceFile,
  getUserProfile,
  saveUserProfile,
  getWeather,
  getWeatherAt,
  getRuntimeSettings,
  acknowledgeSettingsRepair,
  setAutonomyLevel,
  setDesktopArmed,
  setChatEncryption,
  setShellEnabled,
  setDebugEnabled,
  saveApiKeys,
  getWorkspaceStatus,
  linkWorkspace,
  unlinkWorkspace,
  fetchWorkspaceSnapshot,
  listWorkspaceFiles,
  workspaceTreeStamp,
  readWorkspaceFile,
  writeWorkspaceFile,
  listPendingApprovals,
  resolveAgentApproval,
  pickWorkspaceFolderNative,
  isDesktopShell,
  searchChats,
  compactChat,
  postChatHelp,
  postSurfaceTurn,
  postChatHandoff,
  postChatRecap,
  postSearchMemory,
  postSideTurn,
  postUndoRestore,
  forkChat,
  mergeChat,
  getChatMeta,
  runSlash,
  rewindChat,
  undoPrompt,
  reactToReply,
  listChatReactions,
  listBookmarks,
  addBookmark,
  deleteBookmark,
  getUsageStats,
  createCanvas,
  getSlashCatalog,
  setRunMode,
  setAssistanceMode,
  enrollLearning,
  setSpendLimits,
  setQuietHours,
  setDreamingSettings,
  getDreamStatus,
  runDreamNow,
  revertDream,
  setComposerPredictions,
  setQuietProgress,
  predictNextMessage,
  listTasks,
  cancelTask,
  listActiveRuns,
  stopActiveRun,
  steerActiveRun,
  listCheckpoints,
  restoreCheckpoint,
  listFacts,
  addFact,
  previewFactDiff,
  revertFacts,
  deleteFact,
  getIdentity,
  saveIdentity,
  listPlugins,
  updatePlugin,
  getLocalModels,
  getLocalModelJob,
  downloadLocalModel,
  cancelLocalModelDownload,
  deleteLocalModel,
  loadLocalModel,
  setLocalAccelerator,
  connectLocalEndpoint,
  clearLocalEndpoint,
  listCustomAgents,
  createCustomAgent,
} from './api'
import { MemoryMap } from './MemoryMap'
import { ThemePicker } from './ThemePicker'
import { syncThemedLogo } from './themedLogo'
import {
  SYSTEM_THEME_ID,
  applyThemeToDocument,
  readStoredThemeChoice,
  resolveThemeId,
  storeThemeChoice,
  systemPrefersDark,
  themeScheme,
} from './themes'
import { CreateAgentModal } from './CreateAgentModal'
import { SetupPrompt } from './SetupPrompt'
import {
  apiKeyFields,
  cloudMenuLabel,
  cloudProviders,
  catalogFitLabel,
  contextHint,
  contextWindowSummary,
  contextWindowTitle,
  formatContextTokens,
  inferenceBudgetLine,
  labelWithContext,
  localContextForDisplay,
  modelShortName,
  needsModelSetup,
  providerFallbackName,
  providerVendor,
  suggestedContextSuffix,
  withLocalContext,
} from './modelSetup'
import {
  classifySetupSurface,
  setupSurfaceBlocksSend,
  setupSurfaceShowsBanner,
  setupSurfaceShowsHome,
  setupSurfaceShowsPrompt,
} from './setupLifecycle'
import {
  GoogleAuthStatus,
  classifyGmailProbe,
  classifyGoogleAuth,
  googleAuthCanSignIn,
  googleAuthChip,
  googleAuthChipClass,
  googleAuthDescription,
  GmailProbe,
} from './googleAuthLifecycle'
import {
  ShellSessionPhase,
  classifyShellSession,
  shellSessionAcceptsInput,
  shellSessionBusyLabel,
} from './shellSessionLifecycle'
import { CustomAgentEditor } from './CustomAgentEditor'
import { Sidebar } from './Sidebar'
import { PluginsPage } from './Plugins'
import { PersonalInfoPage } from './PersonalInfo'
import { UsagePage } from './UsagePage'
import { TitleBar } from './TitleBar'
import FolderGrants from './FolderGrants'
import { AssistanceModeMenu, ControlPlane, ModeMenu } from './ControlPlane'
import {
  buildSnapshotFromDirectoryHandle,
  listTreePathsFromDirectoryHandle,
  buildSnapshotFromFileList,
  canUseDirectoryPicker,
  parseRelPathsFromSnapshotMarkdown,
  readProjectFileText,
  readProjectFileAsDataUrl,
  isProjectImagePath,
  writeProjectFileText,
} from './projectSnapshot'
import {
  saveProjectRootHandleRecord,
  loadProjectRootHandleRecord,
  clearProjectRootHandleRecord,
  ensureDirectoryReadPermission,
  ensureDirectoryReadWritePermission,
} from './projectHandleStorage'
import {
  getPreviewFileText,
  getPreviewImageDataUrl,
  clearPreviewCacheForRoot,
  putPreviewFileText,
} from './projectFileCache'
import { getActiveFileMention, rankProjectPathMatches } from './projectPathSuggest'
import { ProjectFileTree } from './ProjectFileTree'
import { CodingEditSummaryCards } from './CodingEditSummaryCards'
import { CodingIdeHost } from './CodingIdeHost'
import { recordsFromTerminalPayload } from './terminalRun'
import { WorkspaceFileReview } from './WorkspaceFileReview'
import GhostCompleteToggle from './GhostCompleteToggle'
import {
  normalizeRelPath,
  upsertTab,
  closeTab,
  markSaved,
  markConflict,
  upsertTabContent,
  tabFromPreview,
  activeFilePayload,
  workspaceFileKind,
  tabPartialFromWorkspaceRead,
  tabFromDiskAndCache,
  refreshTabFromWorkspaceRead,
} from './codingEditorState'
import {
  CodingPreviewView,
  classifyCodingPreviewView,
  codingPreviewShowsEditor,
  codingPreviewShowsImage,
} from './codingPreviewLifecycle'
import {
  EditorAction,
  classifyEditorAction,
  editorActionBlocksRun,
  editorActionBlocksSave,
} from './editorActionLifecycle'
import {
  preferBackendWorkspaceWrite,
  ensureWorkspaceLinked,
  workspaceWriteErrorMessage,
  recordWorkspaceUndoIfChanged,
  workspaceSaveKind,
  saveResultKind,
} from './codingDesktopWrite'
import { stripPrometheusFileFencesForDisplay, hiddenDiffLabel } from './workspaceFileEdits'
import { choiceLines } from './choiceLines'
import { planProgressLine } from './planProgress'
import { SweTodoStatus, sweTodoIsActive, sweTodoIsDone } from './sweTodoLifecycle'
import { outlineEntries, transcriptWindow } from './chatOutline'
import { composeTalk, speechTranscript } from './voiceInput'
import { DictationPhase, dictationIsListening, setDictationPhase } from './dictationLifecycle'
import { createVoiceSession } from './voiceSession'
import {
  VOICE_PHASE_LABEL,
  VoicePhase,
  setVoicePhase as transitionVoicePhase,
  voiceIsLive,
} from './voiceLifecycle'
import {
  ComposerPrimary,
  SendPipeline,
  classifyComposerPrimary,
  classifySendPipeline,
  composerPrimaryClass,
} from './composerLifecycle'
import { StreamPhase, acceptTerminalRuns, isTerminalStreamPhase, parseStreamPhase, setStreamPhase, streamPhaseAccepts } from './streamLifecycle'
import {
  maxKnownSeq,
  reconcileAfterMidFrameDrop,
  shouldReconcileOnStreamError,
} from './sseReplayReconcile'
import { localFallbackAllowed } from './workspaceReviewLifecycle'
import { IntroducePhase, classifyIntroduce } from './introduceLifecycle'
import { isOpenTaskStatus } from './taskLifecycle'
import {
  LocalModelJobStatus,
  applyLocalModelJob,
  localModelJobIsBusy,
  localModelJobIsTerminal,
  parseLocalModelJobStatus,
} from './localModelJobLifecycle'
import { ShellPanel, parseShellPanel, setShellPanel, shellPanelPath } from './shellPanelLifecycle'
import {
  CodingMode,
  codingModeEnabled as isCodingModeOn,
  parseCodingMode,
  setCodingMode as transitionCodingMode,
} from './codingModeLifecycle'
import DebugTerminal from './DebugTerminal'
import { readDeviceCoordinates } from './deviceLocation'
import LivePreview, { isPreviewLanguage } from './LivePreview'
import ShareableCanvas from './ShareableCanvas'
import { ensureNotifyPermission, notifyPrometheus, playFinishSound, shouldPlayFinishSound } from './notify'
import {
  EMPTY_USER_PROFILE,
  INTRODUCE_STEPS,
  INTRODUCE_STEP_COUNT,
  normalizeProfileAnswer,
  setUserProfileField,
  profileWithLocation,
  formatIntroduceWelcome,
  formatIntroduceQuestion,
} from './userProfileIntroduce'
import {
  pushWorkspaceCommitBatch,
  workspaceUndoStatus,
  peekWorkspaceUndo,
  finalizeWorkspaceUndoPop,
  peekWorkspaceRedo,
  finalizeWorkspaceRedoPop,
  clearWorkspaceUndo,
} from './workspaceUndoHistory'
import ReactMarkdown from 'react-markdown'
import { plainMath } from './plainMath'
import { cleanPty } from './termText.js'
import remarkGfm from 'remark-gfm'
import { markdownUrlTransform } from './markdownUrl.js'
import './App.css'

const REMARK_PLUGINS = [remarkGfm]
let lastWorkspacePathsJson = ''

const CODING_LAYOUT_STORAGE_KEY = 'prometheus-coding-layout-widths'

const EXPLORER_PANEL = { min: 200, max: 560, default: 280 }
const CHAT_RAIL_PANEL = { min: 280, max: 720, default: 400 }

function clampPanelWidth(n, lo, hi) {
  const x = Number(n)
  if (!Number.isFinite(x)) return lo
  return Math.min(hi, Math.max(lo, x))
}

function readCodingLayoutWidths() {
  try {
    const raw = localStorage.getItem(CODING_LAYOUT_STORAGE_KEY)
    if (raw) {
      const o = JSON.parse(raw)
      return {
        explorer: clampPanelWidth(o.explorer, EXPLORER_PANEL.min, EXPLORER_PANEL.max),
        chatRail: clampPanelWidth(o.chatRail, CHAT_RAIL_PANEL.min, CHAT_RAIL_PANEL.max),
      }
    }
  } catch {
    /* ignore */
  }
  return { explorer: EXPLORER_PANEL.default, chatRail: CHAT_RAIL_PANEL.default }
}

/** Plain text from ReactMarkdown element children. */
function markdownNodeToPlainText(node) {
  if (node == null || node === false) return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(markdownNodeToPlainText).join('')
  if (typeof node === 'object' && node.props?.children != null) {
    return markdownNodeToPlainText(node.props.children)
  }
  return ''
}

/**
 * Match heading or label text to a pending workspace edit path (relative, forward slashes).
 */
function resolveEditFilePathFromHeading(files, rawHeading) {
  if (!files?.length || rawHeading == null) return null
  let t = String(rawHeading).trim().replace(/^#+\s*/, '').replace(/`/g, '').trim().replace(/\\/g, '/')
  if (!t) return null
  if (files.some((f) => f.path === t)) return t
  const bySuffix = files.find((f) => f.path.endsWith('/' + t))
  if (bySuffix) return bySuffix.path
  const wantBase = t.includes('/') ? t.split('/').pop() : t
  const baseHits = files.filter((f) => f.path.split('/').pop() === wantBase)
  if (baseHits.length === 1) return baseHits[0].path
  return null
}

/** Hide sandbox chart lines in tool JSON, step timeline, and old chat logs. */
function redactImagePayloadsInText(text) {
  if (!text || typeof text !== 'string') return text
  return text
    .split('\n')
    .map((line) => {
      const t = line.trim()
      if (/^PROMETHEUS_IMAGE_(PNG|JPE?G|GIF|WEBP):/i.test(t)) return '[chart image hidden]'
      if (t.length > 200 && /^[A-Za-z0-9+/=]+$/.test(t) && t.startsWith('iVBOR')) return '[chart image hidden]'
      if (t.length > 200 && /^[A-Za-z0-9+/=]+$/.test(t) && t.startsWith('/9j')) return '[chart image hidden]'
      return line
    })
    .join('\n')
}

function formatToolCardResult(raw) {
  const s = String(raw ?? '')
  try {
    const o = JSON.parse(s)
    if (o && typeof o === 'object' && typeof o.stdout === 'string') {
      return JSON.stringify({ ...o, stdout: redactImagePayloadsInText(o.stdout) }, null, 2)
    }
    return JSON.stringify(o, null, 2)
  } catch {
    return redactImagePayloadsInText(s)
  }
}

/** Past-tense chip labels for the tools the backend logs as `tool` messages. */
const TOOL_CHIPS = {
  web_search: { icon: 'globe', label: 'Searched the web' },
  python_sandbox: { icon: 'code', label: 'Ran code' },
  swe_loop: { icon: 'code', label: 'Worked on the code' },
  shell: { icon: 'terminal', label: 'Ran commands' },
  yfinance: { icon: 'trend', label: 'Pulled market data' },
  google_workspace: { icon: 'calendar', label: 'Used Google Workspace' },
  weather: { icon: 'sun', label: 'Checked the weather' },
  github_issue: { icon: 'bug', label: 'Read a GitHub issue' },
  mcp_call: { icon: 'plugins', label: 'Used a plugin' },
  run_tests: { icon: 'flask', label: 'Ran tests' },
  read_file: { icon: 'files', label: 'Read a file' },
}

/** Fields of a logged tool call, or null when the content is not a tool JSON object. */
function parseToolMessage(content) {
  try {
    const t = typeof content === 'string' ? JSON.parse(content) : content
    if (!t || typeof t !== 'object') return null
    const name = t.name || 'tool'
    const input = t.input ?? ''
    const result = t.result ?? ''
    const parsed = typeof result === 'string' ? (() => { try { return JSON.parse(result) } catch { return null } })() : result
    const file =
      (parsed && typeof parsed === 'object' && (parsed.file || parsed.path)) ||
      (input && typeof input === 'object' && (input.path || input.file)) ||
      ''
    const inputText = input === '' || input == null ? '' : typeof input === 'string' ? input : JSON.stringify(input)
    const title = String(name).replace(/[_-]+/g, ' ').trim().replace(/^./, (c) => c.toUpperCase()) || 'Tool'
    let sources = 0
    if (name === 'web_search') {
      sources = Array.isArray(parsed?.results) ? parsed.results.length : (String(result).match(/^\s*URL:\s*\S/gm) || []).length
    }
    let runs = []
    if (name === 'shell' && Array.isArray(t.runs)) {
      runs = t.runs.filter((row) => row && typeof row === 'object' && (row.display || row.stdout || row.stderr))
    }
    if (!runs.length && name === 'shell' && parsed && typeof parsed === 'object' && (parsed.command || parsed.stdout || parsed.stderr)) {
      runs = [{
        display: parsed.command || inputText || 'shell',
        stdout: parsed.stdout || '',
        stderr: parsed.stderr || '',
        error: parsed.error || null,
        ok: parsed.ok !== false && !parsed.error,
      }]
    }
    const failure = toolMessageFailure(t)
    const outcome = toolCardOutcome(t)
    return {
      name,
      input,
      inputText,
      result,
      title,
      sources,
      runs,
      chip: TOOL_CHIPS[name] || { icon: 'tool', label: `Used ${title}` },
      label: `${file ? `${name} · ${file}` : name}${inputText ? ` (${inputText})` : ''}`,
      target: file || inputText,
      extra: file && typeof input === 'string' && input && input !== file ? input : '',
      failed: failure.failed,
      status: failure.status,
      outcome,
    }
  } catch {
    return null
  }
}

function ToolDetail({ info, id }) {
  return (
    <div className="msg-tool-detail" id={id}>
      {info.inputText ? (
        <>
          <span className="msg-tool-detail__label">Input</span>
          <pre className="msg-tool-detail__pre">
            {typeof info.input === 'string' ? info.input : JSON.stringify(info.input, null, 2)}
          </pre>
        </>
      ) : null}
      <span className="msg-tool-detail__label">Result</span>
      <pre className="msg-tool-result msg-tool-result--body">{formatToolCardResult(info.result)}</pre>
    </div>
  )
}

/** The command and its output, visible in the transcript the way a shell block is. */
function ShellRunList({ runs }) {
  if (!runs?.length) return null
  return (
    <div className="msg-shell-runs">
      {runs.map((run, i) => {
        const output = [run.stdout, run.stderr, run.error].filter(Boolean).join('\n')
          || (run.ok === false ? 'Command failed.' : '(no output)')
        const failed = run.ok === false || !!run.error
        return (
          <div key={`${run.display || 'shell'}-${i}`} className={`msg-shell-run${failed ? ' msg-shell-run--failed' : ''}`}>
            <div className="msg-shell-run__cmd">
              <span className="msg-shell-run__prompt" aria-hidden="true">$</span>
              <span>{run.display || 'shell'}</span>
            </div>
            <pre className="msg-shell-run__out">{output}</pre>
          </div>
        )
      })}
    </div>
  )
}

/** A tool call with no reply after it (a reply folds its tool calls into header chips). */
const ToolMessageCard = memo(function ToolMessageCard({ content }) {
  const [expanded, setExpanded] = useState(false)
  const info = useMemo(() => parseToolMessage(content), [content])
  if (!info) return <span className="msg-text">{content}</span>
  return (
    <div
      className={`msg-tool-card${expanded ? ' msg-tool-card--expanded' : ' msg-tool-card--collapsed'}${info.failed ? ' msg-tool-card--failed' : ''}`}
    >
      <div className="msg-tool-title-row">
        <span className="msg-tool-icon" aria-hidden="true">
          <ChatGlyph name={info.chip.icon} />
        </span>
        <span className="msg-tool-label msg-tool-label--grow" title={info.label}>
          <span className="msg-tool-name">{info.title}</span>
          {info.target ? <span className="msg-tool-target">{info.target}</span> : null}
          {info.extra ? <span className="msg-tool-extra">{info.extra}</span> : null}
        </span>
        {info.outcome ? <span className="msg-tool-status">{info.outcome}</span> : null}
        {info.status ? <span className="msg-tool-status">{info.status}</span> : null}
        <button
          type="button"
          className="msg-tool-toggle"
          onClick={() => setExpanded((e) => !e)}
          aria-expanded={expanded}
        >
          <span>{expanded ? 'Hide details' : 'Details'}</span>
          <ChatGlyph name="chevronDown" className="msg-tool-toggle__chevron" />
        </button>
      </div>
      <ShellRunList runs={info.runs} />
      {expanded ? <ToolDetail info={info} /> : null}
    </div>
  )
})

/** Several standalone tool dumps collapse into one quiet row until expanded. */
const ToolGroupCard = memo(function ToolGroupCard({ contents }) {
  const [expanded, setExpanded] = useState(false)
  const infos = useMemo(
    () => (contents || []).map((c) => parseToolMessage(c)).filter(Boolean),
    [contents],
  )
  if (!infos.length) return null
  if (infos.length === 1) return <ToolMessageCard content={contents[0]} />
  const failed = infos.some((info) => info.failed)
  const failedStatus = infos.find((info) => info.status)?.status || ''
  const summary = infos
    .map((info) => info.chip?.label || info.title)
    .filter(Boolean)
    .slice(0, 4)
    .join(' · ')
  return (
    <div
      className={`msg-tool-card msg-tool-card--group${expanded ? ' msg-tool-card--expanded' : ' msg-tool-card--collapsed'}${failed ? ' msg-tool-card--failed' : ''}`}
    >
      <div className="msg-tool-title-row">
        <span className="msg-tool-icon" aria-hidden="true">
          <ChatGlyph name="tool" />
        </span>
        <span className="msg-tool-label msg-tool-label--grow" title={summary}>
          <span className="msg-tool-name">
            {infos.length} tools
          </span>
          <span className="msg-tool-target">{summary}</span>
        </span>
        {infos.find((info) => info.outcome)?.outcome ? (
          <span className="msg-tool-status">{infos.find((info) => info.outcome).outcome}</span>
        ) : null}
        {failedStatus ? <span className="msg-tool-status">{failedStatus}</span> : null}
        <button
          type="button"
          className="msg-tool-toggle"
          onClick={() => setExpanded((e) => !e)}
          aria-expanded={expanded}
        >
          <span>{expanded ? 'Hide details' : 'Details'}</span>
          <ChatGlyph name="chevronDown" className="msg-tool-toggle__chevron" />
        </button>
      </div>
      {expanded
        ? infos.map((info, i) => (
            <div key={`${info.name}-${i}`} className="msg-tool-group-item">
              <div className="msg-tool-group-item__head">
                <ChatGlyph name={info.chip.icon} className="msg-tool-group-item__icon" />
                <span>{info.chip.label || info.title}</span>
                {info.target ? <span className="msg-tool-target">{info.target}</span> : null}
              </div>
              <ToolDetail info={info} />
            </div>
          ))
        : null}
    </div>
  )
})

/** Chips in a reply header for the tool calls just before it; each chip opens that call's input and result. */
const ReplyToolChips = memo(function ReplyToolChips({ tools, idBase }) {
  const [open, setOpen] = useState(-1)
  const shown = open >= 0 ? tools[open] : null
  return (
    <>
      <span className="msg-reply-chips">
        {tools.map((info, k) => (
          <button
            key={k}
            type="button"
            className={`msg-reply-chip${info.failed ? ' msg-reply-chip--failed' : ''}`}
            title={info.target ? `${info.chip.label}: ${info.target}` : info.chip.label}
            aria-expanded={open === k}
            aria-controls={open === k ? `${idBase}-${k}` : undefined}
            onClick={() => setOpen((cur) => (cur === k ? -1 : k))}
          >
            <ChatGlyph name={info.chip.icon} className="msg-reply-chip__icon" />
            <span className="msg-reply-chip__label">{info.chip.label}</span>
            {info.sources ? (
              <>
                <span className="msg-reply-chip__sep" aria-hidden="true" />
                <span className="msg-reply-chip__muted">
                  {info.sources} source{info.sources === 1 ? '' : 's'}
                </span>
              </>
            ) : null}
            {info.outcome ? <span className="msg-reply-chip__status">{info.outcome}</span> : null}
            {info.status ? <span className="msg-reply-chip__status">{info.status}</span> : null}
            <ChatGlyph name="chevronDown" className="msg-reply-chip__chevron" />
          </button>
        ))}
      </span>
      {shown ? <ToolDetail info={shown} id={`${idBase}-${open}`} /> : null}
      <ShellRunList runs={tools.flatMap((info) => info.runs || [])} />
    </>
  )
})

/** Copy assistant text without embedding multi‑MB base64 images. */
function stripChartDataUrlsForCopy(md) {
  if (!md || typeof md !== 'string') return md
  return md.replace(
    /!\[[^\]]*]\(data:image\/[^)]+\)/g,
    '![chart]([image omitted — see above])',
  )
}

const COPY_ICON = (
  <Icon name="copy" className="chat-glyph msg-copy-icon" />
)

const CLIP_MENU_ICON = (
  <Icon name="paperclip" className="chat-tool-icon" />
)

const MIC_ICON = (
  <Icon name="mic" className="chat-dictate-icon" />
)

const WAVEFORM_ICON = (
  <Icon name="waveform" className="chat-primary-icon" />
)

const SEND_ARROW_ICON = (
  <Icon name="send" className="chat-primary-icon" />
)

const STOP_SQUARE_ICON = (
  <Icon name="stop" className="chat-primary-icon" />
)

function VoiceBars({ phase }) {
  return (
    <span className={`voice-bars voice-bars--${phase || 'listening'}`} aria-hidden>
      <span />
      <span />
      <span />
      <span />
    </span>
  )
}

const GLOBE_MENU_ICON = (
  <Icon name="globe" className="chat-tool-icon" />
)

/** Composer menu: web search, then the plugins installed on this computer. */
function ComposerPluginsMenu({ webOn, onToggleWeb, onOpenPlugins, onNotice }) {
  const [open, setOpen] = useState(false)
  const [plugins, setPlugins] = useState([])
  const wrapRef = useRef(null)
  const triggerRef = useRef(null)

  useEffect(() => {
    let cancel = false
    listPlugins()
      .then((data) => {
        if (!cancel) setPlugins(Array.isArray(data?.plugins) ? data.plugins : [])
      })
      .catch(() => {})
    return () => {
      cancel = true
    }
  }, [])

  useEffect(() => {
    if (!open) return undefined
    let cancel = false
    listPlugins()
      .then((data) => {
        if (!cancel) setPlugins(Array.isArray(data?.plugins) ? data.plugins : [])
      })
      .catch((err) => {
        if (!cancel) onNotice?.(err?.message || 'Could not load plugins.')
      })
    const onDoc = (event) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target)) setOpen(false)
    }
    document.addEventListener('mousedown', onDoc)
    return () => {
      cancel = true
      document.removeEventListener('mousedown', onDoc)
    }
  }, [open, onNotice])

  const togglePlugin = async (row) => {
    const next = !row.enabled
    setPlugins((list) => list.map((item) => (item.id === row.id ? { ...item, enabled: next } : item)))
    try {
      await updatePlugin(row.id, { enabled: next })
    } catch (err) {
      setPlugins((list) => list.map((item) => (item.id === row.id ? { ...item, enabled: row.enabled } : item)))
      onNotice?.(err?.message || 'Could not update that plugin.')
    }
  }

  const anyOn = webOn || plugins.some((row) => row.enabled)

  return (
    <div className="chat-plugins" ref={wrapRef}>
      <button
        ref={triggerRef}
        type="button"
        className="chat-web-chip"
        aria-label="Plugins"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-pressed={anyOn}
        title="Web search and installed plugins"
        onClick={() => setOpen((value) => !value)}
      >
        <Icon name="plugins" className="chat-tool-icon" />
        <span className="chat-web-chip__label">Plugins</span>
      </button>
      {open ? (
        <div className="chat-plugins__pop" role="menu" aria-label="Plugins">
          <div className="chat-plugins__head">Plugins</div>
          <button
            type="button"
            role="menuitemcheckbox"
            aria-checked={webOn}
            className={`chat-plugins__item${webOn ? ' is-on' : ''}`}
            onClick={onToggleWeb}
          >
            {GLOBE_MENU_ICON}
            <span className="chat-plugins__text">
              <span className="chat-plugins__name">Web search</span>
              <span className="chat-plugins__hint">Search the web with your messages</span>
            </span>
            {webOn ? <Icon name="check" className="chat-plugins__check" /> : null}
          </button>
          {plugins.length === 0 ? (
            <p className="chat-plugins__empty">No other plugins installed yet.</p>
          ) : (
            plugins.map((row) => {
              const ready = Boolean(row.url || row.command)
              const hint = ready
                ? row.description || 'Installed on this computer'
                : 'Add an MCP address on the Plugins page before turning this on'
              return (
              <button
                key={row.id}
                type="button"
                role="menuitemcheckbox"
                aria-checked={!!row.enabled}
                className={`chat-plugins__item${row.enabled ? ' is-on' : ''}`}
                title={hint}
                disabled={!ready && !row.enabled}
                onClick={() => togglePlugin(row)}
              >
                <span className="chat-plugins__text">
                  <span className="chat-plugins__name">{row.name || 'Plugin'}</span>
                  <span className="chat-plugins__hint">{hint}</span>
                </span>
                {row.enabled ? <Icon name="check" className="chat-plugins__check" /> : null}
              </button>
              )
            })
          )}
          <button type="button" className="chat-plugins__open" onClick={() => { setOpen(false); onOpenPlugins?.() }}>
            Open Plugins
          </button>
        </div>
      ) : null}
    </div>
  )
}

/** One line under the composer: what the current run mode may do. */
const COMPOSER_MODE_NOTES = {
  ask: { icon: 'shield', text: 'Ask mode answers without changing files' },
  agent: { icon: 'info', text: 'Agent mode can act, within your autonomy setting' },
  plan: { icon: 'shield', text: 'Plan mode explains and plans, and changes nothing' },
  architect: { icon: 'info', text: 'Architect mode writes a proposal and stops before editing' },
  draft: { icon: 'info', text: 'Draft mode asks before it changes files, mail, or the screen' },
}

const CHOICE_ICONS = [
  [/\b(e-?mail|mail|inbox|send)\b/i, 'mail'],
  [/\b(cheap|cheaper|budget|cost|costs|price|prices|money|save)\b/i, 'coins'],
  [/\b(trip|travel|train|flight|day trip|itinerary|visit)\b/i, 'train'],
  [/\b(calendar|meeting|schedule|remind|tomorrow|week)\b/i, 'calendar'],
  [/\b(chart|plot|graph)\b/i, 'barChart'],
  [/\b(code|fix|bug|test|tests|patch|apply)\b/i, 'code'],
  [/\b(search|look up|sources|web)\b/i, 'globe'],
  [/\b(write|draft|rewrite|shorter|longer)\b/i, 'edit'],
  [/\b(checklist|list|steps)\b/i, 'list'],
]

/** Icon for a suggested reply chip, picked from its words. */
function choiceIcon(text) {
  return CHOICE_ICONS.find(([re]) => re.test(text))?.[1] || 'reply'
}

/** Message time: just the clock today, the date as well on older messages. */
function formatMessageTime(ts) {
  const d = new Date(ts * 1000)
  const clock = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  if (d.toDateString() === new Date().toDateString()) return clock
  return `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })} · ${clock}`
}

/** Explorer folder mark. */
const REPO_FOLDER_ICON = (
  <Icon name="folder" className="repo-folder-icon" />
)

async function copyTextToClipboard(text) {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    try {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.setAttribute('readonly', '')
      ta.style.position = 'fixed'
      ta.style.left = '-9999px'
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      document.body.removeChild(ta)
      return true
    } catch {
      return false
    }
  }
}

const CopyResponseButton = memo(function CopyResponseButton({ text }) {
  const [copied, setCopied] = useState(false)
  const plain = typeof text === 'string' ? text : String(text ?? '')
  const stripped = useMemo(
    () =>
      stripChartDataUrlsForCopy(plain)
        .replace(/```choices\s*\r?\n[\s\S]*?```/g, '')
        .replace(/\n{3,}/g, '\n\n')
        .trim(),
    [plain],
  )
  const handleCopy = async () => {
    const toCopy = stripped
    if (!toCopy.trim()) return
    if (await copyTextToClipboard(toCopy)) {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    }
  }
  return (
    <button
      type="button"
      className={`msg-action msg-copy-btn${copied ? ' is-done' : ''}`}
      onClick={handleCopy}
      disabled={!stripped.trim()}
      title={copied ? 'Copied' : 'Copy'}
      aria-label={copied ? 'Copied to clipboard' : 'Copy response to clipboard'}
    >
      {copied ? <ChatGlyph name="check" /> : COPY_ICON}
    </button>
  )
})

function CodeCopyButton({ text }) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      className={`msg-code__copy${copied ? ' is-done' : ''}`}
      disabled={!text.trim()}
      onClick={async () => {
        if (!text.trim()) return
        if (await copyTextToClipboard(text)) {
          setCopied(true)
          window.setTimeout(() => setCopied(false), 2000)
        }
      }}
      aria-label={copied ? 'Code copied' : 'Copy code'}
    >
      {copied ? <ChatGlyph name="check" /> : COPY_ICON}
      <span aria-hidden="true">{copied ? 'Copied' : 'Copy'}</span>
    </button>
  )
}

function diffLineKind(line) {
  if (/^(\+\+\+|---)(\s|$)/.test(line)) return 'meta'
  if (line.startsWith('@@')) return 'hunk'
  if (line.startsWith('+')) return 'add'
  if (line.startsWith('-')) return 'del'
  return ''
}

/** Fenced code in a reply: language label, copy button, and +/- line tints for diffs. */
function MarkdownCodeBlock({ children }) {
  const child = Array.isArray(children) ? children[0] : children
  const codeClass = child?.props?.className || ''
  const full = (codeClass.match(/language-(\S+)/) || [])[1] || ''
  const lang = (codeClass.match(/language-([\w-]+)/) || [])[1] || ''
  const label = full.startsWith('prometheus-file:') ? full.slice('prometheus-file:'.length) : lang
  const text = markdownNodeToPlainText(child?.props?.children ?? children).replace(/\n$/, '')
  const diff = lang === 'diff' || lang === 'patch'
  return (
    <div className={`msg-code${diff ? ' msg-code--diff' : ''}`}>
      <div className="msg-code__bar">
        <span className="msg-code__lang">{label || 'code'}</span>
        <CodeCopyButton text={text} />
      </div>
      <pre className="msg-code__pre">
        {diff ? (
          <code className={codeClass}>
            {text.split('\n').map((line, i) => {
              const kind = diffLineKind(line)
              return (
                <span key={i} className={`msg-code__line${kind ? ` msg-code__line--${kind}` : ''}`}>
                  {line || ' '}
                </span>
              )
            })}
          </code>
        ) : (
          children
        )}
      </pre>
    </div>
  )
}

function MarkdownTable(props) {
  const { node: _node, ...rest } = props
  return (
    <div className="msg-table-wrap">
      <table {...rest} />
    </div>
  )
}

const CHAT_STARTERS = [
  {
    icon: 'compass',
    tone: 'gold',
    tag: 'Travel',
    title: 'Plan a weekend trip',
    desc: 'Slow mornings and a sunset spot each night',
    prompt: 'Plan a relaxed weekend in Lisbon with good food and a sunset spot each evening.',
  },
  {
    icon: 'edit',
    tone: 'accent',
    tag: 'Writing',
    title: 'Draft a message',
    desc: 'A friendly note to get the heating fixed',
    prompt: 'Help me write a friendly note asking my landlord to fix the heating this week.',
  },
  {
    icon: 'trend',
    tone: 'ink',
    tag: 'Finance',
    title: 'Check the markets',
    desc: 'How Apple and Microsoft did this year',
    prompt: 'How have Apple and Microsoft shares done this year? Keep it short.',
  },
  {
    icon: 'barChart',
    tone: 'mint',
    tag: 'Chart',
    title: 'Make a quick chart',
    desc: '$10,000 growing at 7% a year for 30 years',
    prompt: 'Plot how $10,000 grows at 7% a year over 30 years.',
  },
]

const CODING_STARTERS = [
  {
    icon: 'book',
    tone: 'accent',
    tag: 'Explore',
    title: 'Explain this project',
    desc: 'What it does and how the code is laid out',
    prompt: 'Give me a quick tour of this project: what it does and how the code is organized.',
  },
  {
    icon: 'bug',
    tone: 'ink',
    tag: 'Fix',
    title: 'Fix a failing test',
    desc: 'Run the tests and patch the first failure',
    prompt: 'Run the tests, find the first failure, and propose a fix.',
  },
  {
    icon: 'sparkles',
    tone: 'gold',
    tag: 'Improve',
    title: 'Suggest an improvement',
    desc: 'One small, useful change, implemented',
    prompt: 'Suggest one small, useful improvement to this project and implement it.',
  },
  {
    icon: 'flask',
    tone: 'mint',
    tag: 'Tests',
    title: 'Write missing tests',
    desc: 'Cover an important module that has none',
    prompt: 'Find an important module that has no tests and write tests for it.',
  },
]

/** First name from a remembered "My name is …" fact, or '' when memory has none. */
function nameFromFacts(facts) {
  const rows = Array.isArray(facts) ? facts : []
  for (const f of [...rows.filter((r) => r?.key === 'name'), ...rows]) {
    const m = String(f?.text || '').match(/\b[Mm]y name(?: is|['’]s)\s+(\p{Lu}[\p{L}\p{M}'’-]{0,30})/u)
    if (m) return m[1].replace(/['’-]+$/, '')
  }
  return ''
}

const HOME_HELLO = { night: 'Hello', morning: 'Good morning', afternoon: 'Good afternoon', evening: 'Good evening' }

const HOME_LEDE = {
  night: 'What’s on your mind?',
  morning: 'What would you like to get done this morning?',
  afternoon: 'What can I help with this afternoon?',
  evening: 'What would you like to do tonight?',
}

function prefersFahrenheit() {
  const lang = (navigator.language || '').toLowerCase()
  return lang === 'en-us' || lang === 'en-lr' || lang === 'en-mm'
}

function formatBytes(value) {
  const n = Number(value)
  if (!Number.isFinite(n) || n <= 0) return ''
  const units = ['B', 'KB', 'MB', 'GB']
  let size = n
  let unit = 0
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024
    unit += 1
  }
  const digits = size >= 10 || unit === 0 ? 0 : 1
  return `${size.toFixed(digits)} ${units[unit]}`
}

function DownloadProgress({ job, onCancel }) {
  const status = parseLocalModelJobStatus(job?.status)
  const busy = localModelJobIsBusy(status)
  if (!busy) return null
  const loading = status === LocalModelJobStatus.LOADING
  const removing = status === LocalModelJobStatus.REMOVING
  const pct = Math.max(0, Math.min(100, Number(job.progress) || 0))
  const received = formatBytes(job.received)
  const total = formatBytes(job.total)
  const amount = !removing && received && total ? `${received} of ${total}` : ''
  const known = status === LocalModelJobStatus.DOWNLOADING && Number(job.total) > 0
  const canceling = /cancel/i.test(job.message || '')
  const fallbackLabel = removing
    ? 'Removing model…'
    : loading
      ? 'Loading model weights…'
      : 'Downloading…'
  const sideLabel = known ? `${pct}%` : removing ? 'Removing…' : loading ? 'Loading…' : 'Downloading…'
  return (
    <div className="download-progress" role="status">
      <div className="download-progress__top">
        <span className="download-progress__label">{job.message || fallbackLabel}</span>
        <span className="download-progress__pct">{sideLabel}</span>
      </div>
      <div
        className={`download-progress__bar${known ? '' : ' download-progress__bar--busy'}`}
        role="progressbar"
        aria-label={removing ? 'Remove progress' : loading ? 'Model load progress' : 'Download progress'}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={known ? pct : undefined}
      >
        <span style={known ? { width: `${Math.max(pct, 2)}%` } : undefined} />
      </div>
      <div className="download-progress__foot">
        {amount ? <p className="download-progress__meta">{amount}</p> : <span />}
        {typeof onCancel === 'function' && status === LocalModelJobStatus.DOWNLOADING ? (
          <button
            type="button"
            className="ui-btn ui-btn--ghost download-progress__cancel"
            disabled={canceling}
            aria-label="Cancel download"
            onClick={onCancel}
          >
            <Icon name="stop" />
            {canceling ? 'Canceling…' : 'Cancel'}
          </button>
        ) : null}
      </div>
    </div>
  )
}

const LOCAL_MODEL_TIER_LABEL = { small: 'Smaller', medium: 'Mid-size', large: 'Larger' }

function groupLocalCatalog(catalog) {
  const groups = [
    { key: 'small', label: LOCAL_MODEL_TIER_LABEL.small, items: [] },
    { key: 'medium', label: LOCAL_MODEL_TIER_LABEL.medium, items: [] },
    { key: 'large', label: LOCAL_MODEL_TIER_LABEL.large, items: [] },
  ]
  const byKey = Object.fromEntries(groups.map((g) => [g.key, g]))
  for (const m of catalog || []) {
    const tier = byKey[m.tier] ? m.tier : m.size_gb <= 2 ? 'small' : m.size_gb <= 6 ? 'medium' : 'large'
    byKey[tier].items.push(m)
  }
  return groups.filter((g) => g.items.length)
}

/** One short line under the date: "Partly cloudy, 54°F in Seattle". */
function homeWeatherLine(weather, place) {
  if (!place) return ''
  if (!weather || weather.loading) return `Checking the weather in ${place}…`
  if (!weather.ok) return `Weather unavailable in ${weather.place || place}`
  const summary = weather.summary
    ? weather.summary.charAt(0).toUpperCase() + weather.summary.slice(1)
    : ''
  const temp = weather.temperature == null ? '' : `${weather.temperature}${weather.unit || '°'}`
  const where = weather.place || place
  const conditions = [summary, temp].filter(Boolean).join(', ')
  return conditions ? `${conditions} in ${where}` : where
}

/** Empty chat, above the composer: today's date, local weather, and a greeting. */
function ChatHome({ name, coding, project, location, weather }) {
  const [now, setNow] = useState(() => new Date())
  const place = (location || '').trim()
  const weatherLine = place ? homeWeatherLine(weather, place) : ''
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 30000)
    return () => window.clearInterval(timer)
  }, [])
  const hour = now.getHours()
  const part = hour < 5 ? 'night' : hour < 12 ? 'morning' : hour < 17 ? 'afternoon' : 'evening'
  const dayIcon = hour >= 5 && hour < 9 ? 'sunrise' : hour >= 9 && hour < 17 ? 'sun' : hour >= 17 && hour < 20 ? 'sunset' : 'moon'
  const title = name ? `${HOME_HELLO[part]}, ${name}` : part === 'night' ? 'Hello there' : HOME_HELLO[part]
  const lede = coding
    ? project
      ? `What should we work on in ${project}?`
      : 'Open a folder to work on a project, or ask a coding question.'
    : HOME_LEDE[part]
  return (
    <section className="chat-home" aria-labelledby="chat-home-title">
      <p className="chat-home__date">
        <ChatGlyph name={dayIcon} />
        <time dateTime={now.toISOString()}>
          {now.toLocaleDateString([], { weekday: 'long', month: 'long', day: 'numeric' })}
          {' · '}
          {now.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}
        </time>
      </p>
      <div className="chat-home__next">
        {weatherLine ? <p className="chat-home__weather">{weatherLine}</p> : null}
        <p className="chat-home__lede">{lede}</p>
      </div>
      <h2 id="chat-home-title" className="chat-home__title">
        {title}
      </h2>
    </section>
  )
}

/** Empty chat, below the composer: starter cards that fill the composer, or the setup card when no model is ready. */
function ChatHomeCards({ starters, setup, onPick, onOpenSettings }) {
  return (
    <div className="chat-home-cards">
      {setup ? (
        <div className="chat-home__setup" role="status">
          <span className="chat-home__setup-icon" aria-hidden="true">
            <ChatGlyph name="key" />
          </span>
          <div className="chat-home__setup-copy">
            <p className="chat-home__setup-title">{setup.title}</p>
            <p className="chat-home__setup-text">{setup.message}</p>
          </div>
          <button type="button" className="ui-btn ui-btn--primary" onClick={onOpenSettings}>
            Open Settings
          </button>
        </div>
      ) : (
        <div className="chat-home-cards__grid" role="group" aria-label="Starter prompts">
          {starters.map((s) => (
            <button
              key={s.title}
              type="button"
              className={`chat-starter chat-starter--${s.tone}`}
              title={s.prompt}
              onClick={() => onPick(s.prompt)}
            >
              <span className="chat-starter__top" aria-hidden="true">
                <span className="chat-starter__icon">
                  <ChatGlyph name={s.icon} />
                </span>
                <span className="chat-starter__tag">{s.tag}</span>
                <span className="chat-starter__go">
                  <ChatGlyph name="arrowUpRight" />
                </span>
              </span>
              <span className="chat-starter__title">{s.title}</span>
              <span className="chat-starter__desc">{s.desc}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

const RUNNABLE_RUNTIME = {
  '.py': 'Python',
  '.pyw': 'Python',
  '.js': 'Node',
  '.mjs': 'Node',
  '.cjs': 'Node',
  '.ts': 'TypeScript',
  '.mts': 'TypeScript',
  '.cts': 'TypeScript',
  '.ps1': 'PowerShell',
  '.sh': 'Bash',
  '.bash': 'Bash',
  '.rb': 'Ruby',
  '.go': 'Go',
  '.php': 'PHP',
  '.pl': 'Perl',
  '.lua': 'Lua',
  '.r': 'R',
  '.bat': 'Batch',
  '.cmd': 'Batch',
}

function runnableRuntimeForPath(relPath) {
  const name = String(relPath || '').replace(/\\/g, '/').split('/').pop() || ''
  const dot = name.lastIndexOf('.')
  if (dot < 0) return null
  return RUNNABLE_RUNTIME[name.slice(dot).toLowerCase()] || null
}

/** VS Code–style file tab above chat when opening from explorer (editable; Save writes disk or cache). */
function ChatFilePreview({ preview, onClose, onSave, onRun, onDraftChange, colorScheme }) {
  const [draft, setDraft] = useState('')
  const [saving, setSaving] = useState(false)
  const [running, setRunning] = useState(false)
  const [saveError, setSaveError] = useState(null)
  const [saveFlash, setSaveFlash] = useState(null)
  const editorViewRef = useRef(null)
  const scrollCleanupRef = useRef(null)
  const saveHotkeyRef = useRef(() => {})
  const runHotkeyRef = useRef(() => {})
  const editorInflightRef = useRef(null)
  const lineGutterRef = useRef(null)

  const lineCount = useMemo(() => Math.max(1, draft.split('\n').length), [draft])

  const syncLineGutterScroll = useCallback(() => {
    const view = editorViewRef.current
    const gh = lineGutterRef.current
    if (!view || !gh) return
    gh.scrollTop = view.scrollDOM.scrollTop
  }, [])

  useEffect(() => {
    syncLineGutterScroll()
  }, [draft, syncLineGutterScroll])

  useEffect(() => {
    setSaveError(null)
    setSaveFlash(null)
    setRunning(false)
  }, [preview?.relPath, preview?.loading, preview?.error, preview?.kind])

  const externalDraft = typeof preview?.draft === 'string' ? preview.draft : null

  const previewView = classifyCodingPreviewView(preview)

  useEffect(() => {
    if (!codingPreviewShowsEditor(previewView)) {
      setDraft('')
      return
    }
    setDraft(externalDraft ?? preview.body ?? '')
  }, [
    preview?.relPath,
    preview?.loading,
    preview?.error,
    preview?.body,
    preview?.kind,
    previewView,
    externalDraft,
  ])

  const handleChange = useCallback(
    (value) => {
      setDraft(value)
      if (preview?.relPath) onDraftChange?.(preview.relPath, value)
    },
    [onDraftChange, preview?.relPath],
  )

  const title = preview?.title ?? ''
  const error = preview?.error ?? null
  const source = preview?.source ?? null
  const body = preview?.body ?? ''
  const isImage = codingPreviewShowsImage(previewView)
  const showEditor = codingPreviewShowsEditor(previewView)
  const dirty = showEditor && draft !== body
  const editorAction = classifyEditorAction({ saving, running })

  const handleSave = useCallback(async (opts) => {
    const nested = opts?.nested === true
    const held =
      editorInflightRef.current != null ||
      editorActionBlocksSave(classifyEditorAction({ saving, running }))
    if (!nested && (!onSave || !preview?.relPath || held || !dirty)) {
      return { ok: true, skipped: true }
    }
    if (!onSave || !preview?.relPath || !dirty) return { ok: true, skipped: true }
    const owned = nested ? null : {}
    if (owned) editorInflightRef.current = owned
    setSaving(true)
    setSaveError(null)
    setSaveFlash(null)
    try {
      const r = await onSave(preview.relPath, draft)
      if (!r?.ok) {
        setSaveError(r?.error || 'Save failed.')
        return r || { ok: false, error: 'Save failed.' }
      }
      setSaveFlash(
        r.cacheOnly ? 'Saved to browser cache (re-link folder to write disk)' : 'Saved to disk',
      )
      window.setTimeout(() => setSaveFlash(null), 4000)
      return r
    } catch (e) {
      const msg = e?.message || 'Save failed.'
      setSaveError(msg)
      return { ok: false, error: msg }
    } finally {
      const stillOurs = owned != null && editorInflightRef.current === owned
      if (stillOurs) editorInflightRef.current = null
      if (nested || stillOurs) setSaving(false)
    }
  }, [onSave, preview?.relPath, saving, running, dirty, draft])

  const runtimeLabel = runnableRuntimeForPath(preview?.relPath)
  const canRun = !!onRun && !!preview?.relPath && !!runtimeLabel && showEditor

  const handleRun = useCallback(async () => {
    if (!onRun || !preview?.relPath || editorActionBlocksRun(classifyEditorAction({ saving, running })) || editorInflightRef.current) {
      return
    }
    if (!runnableRuntimeForPath(preview.relPath)) {
      setSaveError('No Run command for this file type.')
      return
    }
    const owned = {}
    editorInflightRef.current = owned
    setSaveError(null)
    setSaveFlash(null)
    try {
      if (dirty) {
        if (!onSave) {
          setSaveError('Save the file first, then Run.')
          return
        }
        const saved = await handleSave({ nested: true })
        if (!saved?.ok || saved.skipped) return
        if (saved.cacheOnly) {
          setSaveError('This file is only in the browser cache. Link the folder so Run can execute it on disk.')
          return
        }
      }
      setRunning(true)
      const r = await onRun(preview.relPath)
      if (!r?.ok) {
        setSaveError(r?.error || 'Run failed.')
        return
      }
      setSaveFlash(`Finished (exit ${r.returncode ?? 0})`)
      window.setTimeout(() => setSaveFlash(null), 4000)
    } catch (e) {
      setSaveError(e?.message || 'Run failed.')
    } finally {
      if (editorInflightRef.current === owned) {
        editorInflightRef.current = null
        setRunning(false)
      }
    }
  }, [onRun, preview?.relPath, running, saving, dirty, onSave, handleSave])

  useLayoutEffect(() => {
    saveHotkeyRef.current = () => {
      void handleSave()
    }
    runHotkeyRef.current = () => {
      void handleRun()
    }
  }, [handleSave, handleRun])

  useEffect(() => {
    if (!canRun) return undefined
    const onKey = (e) => {
      if (e.key !== 'F5' || e.defaultPrevented) return
      e.preventDefault()
      runHotkeyRef.current()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [canRun])

  const scheme = colorScheme === 'light' ? 'light' : 'dark'
  const cmExtensions = useMemo(
    () => [
      ...themeExtensionsForScheme(scheme),
      ...languageExtensionsForPath(preview?.relPath ?? ''),
      Prec.highest(
        keymap.of([
          {
            key: 'Mod-s',
            run: () => {
              saveHotkeyRef.current()
              return true
            },
          },
          {
            key: 'F5',
            run: () => {
              runHotkeyRef.current()
              return true
            },
          },
          {
            key: 'Mod-F5',
            run: () => {
              runHotkeyRef.current()
              return true
            },
          },
        ]),
      ),
    ],
    [scheme, preview?.relPath],
  )

  const onCreateEditor = useCallback((view) => {
    editorViewRef.current = view
    scrollCleanupRef.current?.()
    const el = view.scrollDOM
    const sync = () => {
      const gh = lineGutterRef.current
      if (gh) gh.scrollTop = el.scrollTop
    }
    el.addEventListener('scroll', sync, { passive: true })
    sync()
    scrollCleanupRef.current = () => el.removeEventListener('scroll', sync)
  }, [])

  useEffect(() => {
    return () => {
      scrollCleanupRef.current?.()
      scrollCleanupRef.current = null
      editorViewRef.current = null
    }
  }, [preview?.relPath])

  if (!preview) return null

  const fileName = String(preview.relPath || title).split(/[\\/]/).pop() || title
  const crumbs = title.split('/').filter(Boolean)
  const showActions = showEditor && (onSave || canRun)
  const flashTone = /exit (?!0\))|cache/i.test(saveFlash || '') ? 'warning' : 'success'
  const hintIcon = (
    <Icon name="info" />
  )

  return (
    <div className="chat-file-preview" role="region" aria-label="Open file">
      <div className="chat-file-preview__toolbar">
        <div className="chat-file-preview__tab" title={title}>
          <ProjectFileTree.FileIcon name={fileName} />
          <span className="chat-file-preview__name">{fileName}</span>
          {dirty ? (
            <span className="chat-file-preview__dirty" title="Unsaved changes">
              <span className="sr-only">Unsaved changes</span>
            </span>
          ) : null}
          <button
            type="button"
            className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm chat-file-preview__close"
            onClick={onClose}
            aria-label="Close file"
            title="Close file"
          >
            <Icon name="x" />
          </button>
        </div>
        {showActions ? (
          <div className="chat-file-preview__actions">
            {onSave ? (
              <button
                type="button"
                className={`ui-btn ui-btn--sm${dirty ? ' ui-btn--primary' : ''} chat-file-preview__save`}
                onClick={() => handleSave()}
                disabled={!dirty || editorActionBlocksSave(editorAction)}
                title="Save (Ctrl+S)"
              >
                {editorAction === EditorAction.SAVING ? 'Saving…' : 'Save'}
              </button>
            ) : null}
            {canRun ? (
              <button
                type="button"
                className="ui-btn ui-btn--sm chat-file-preview__run"
                onClick={() => handleRun()}
                disabled={editorActionBlocksRun(editorAction)}
                title={`Run ${runtimeLabel} File (F5)`}
              >
                <Icon name="play" weight="fill" />
                {editorAction === EditorAction.RUNNING ? 'Running…' : 'Run'}
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
      <div className="chat-file-preview__crumbs">
        <span className="sr-only">{title}</span>
        <span className="chat-file-preview__path" aria-hidden>
          {crumbs.map((part, i) => (
            <span key={`${i}-${part}`} className="chat-file-preview__crumb">
              {i > 0 ? (
                <Icon name="chevronRight" className="chat-file-preview__crumb-sep" />
              ) : null}
              <span className="chat-file-preview__crumb-text">{part}</span>
            </span>
          ))}
        </span>
        {showActions ? (
          <span className="chat-file-preview__status" role="status">
            {saveError ? (
              <span className="ui-chip ui-chip--danger chat-file-preview__chip" title={saveError}>
                {saveError}
              </span>
            ) : null}
            {saveFlash && !saveError ? (
              <span className={`ui-chip ui-chip--${flashTone} chat-file-preview__chip`} title={saveFlash}>
                {saveFlash}
              </span>
            ) : null}
          </span>
        ) : null}
      </div>
      {source === 'snapshot' && !isImage ? (
        <p className="chat-file-preview__hint">
          {hintIcon}
          <span>
            Showing text from your project index, so it may be cut short. Reopen the folder with the system folder
            picker for full file access.
          </span>
        </p>
      ) : null}
      {source === 'cache' ? (
        <p className="chat-file-preview__hint">
          {hintIcon}
          <span>
            {isImage
              ? 'This image comes from the browser cache. Open the folder again to load the latest version from disk.'
              : 'Edits save to the browser cache only. Open the folder again to save to disk.'}
          </span>
        </p>
      ) : null}
      {previewView === CodingPreviewView.LOADING ? (
        <div className="chat-file-preview__state chat-file-preview__loading" role="status">
          <span className="chat-file-preview__spinner" aria-hidden />
          <span>Loading file…</span>
        </div>
      ) : null}
      {previewView === CodingPreviewView.ERROR ? (
        <div className="chat-file-preview__state chat-file-preview__error" role="alert">
          <Icon name="warning" className="chat-file-preview__state-icon" />
          <span className="chat-file-preview__state-title">Couldn’t open this file</span>
          <span className="chat-file-preview__state-text">{error}</span>
        </div>
      ) : null}
      {showEditor ? (
        <div className="chat-file-preview__body">
          <div className="chat-file-preview__editor-wrap">
            <CodeMirror
              className="chat-file-preview__codemirror"
              value={draft}
              height="100%"
              minHeight="10rem"
              theme="none"
              indentWithTab
              basicSetup={{ lineNumbers: false, foldGutter: false }}
              extensions={cmExtensions}
              onCreateEditor={onCreateEditor}
              onChange={handleChange}
              aria-label="File contents"
            />
            <div
              className="chat-file-preview__line-gutter"
              style={{ width: `${Math.max(2, String(lineCount).length) + 2}ch` }}
              aria-hidden
            >
              <div ref={lineGutterRef} className="chat-file-preview__line-gutter-scroll">
                {Array.from({ length: lineCount }, (_, i) => (
                  <div key={i + 1} className="chat-file-preview__line-num">
                    {i + 1}
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      ) : null}
      {isImage && preview.imageUrl ? (
        <div className="chat-file-preview__body chat-file-preview__body--media">
          <img src={preview.imageUrl} alt={fileName} className="chat-file-preview__image" />
        </div>
      ) : null}
    </div>
  )
}

const CODING_MODE_KEY = 'prometheus-coding-mode-enabled'

function readStoredCodingMode() {
  try {
    return isCodingModeOn(parseCodingMode(localStorage.getItem(CODING_MODE_KEY), CodingMode.OFF))
  } catch {
    /* ignore */
  }
  return false
}

function readInitialPanel() {
  if (typeof window === 'undefined') return ShellPanel.CHATS
  const params = new URLSearchParams(window.location.search)
  if (params.get('google_connected') === '1' || params.get('google_auth_error')) {
    return ShellPanel.SETTINGS
  }
  const path = (window.location.pathname || '/').replace(/\/+$/, '') || '/'
  if (path === '/settings' || path.endsWith('/settings')) return ShellPanel.SETTINGS
  if (path === '/activity' || path.endsWith('/activity')) return ShellPanel.ACTIVITY
  if (path === '/usage' || path.endsWith('/usage')) return ShellPanel.USAGE
  if (path === '/plugins' || path.endsWith('/plugins')) return ShellPanel.PLUGINS
  if (path === '/personal' || path.endsWith('/personal')) return ShellPanel.PERSONAL
  return ShellPanel.CHATS
}

const TERMINAL_EXPANDED_KEY = 'prometheus-terminal-expanded'

function terminalBackendLabel(backend, shell) {
  if (backend === 'conpty') return 'ConPTY'
  if (backend === 'unix_pty') return 'PTY'
  if (backend === 'pipe') return 'pipe'
  if (shell === 'powershell' || shell === 'pwsh') return 'PowerShell'
  if (shell === 'bash') return 'Bash'
  return shell || 'Server shell'
}

function measureTerminalSize(el) {
  if (!el) return { cols: 80, rows: 24 }
  const style = window.getComputedStyle(el)
  const fontSize = Number.parseFloat(style.fontSize) || 13
  const lineHeight = Number.parseFloat(style.lineHeight) || fontSize * 1.35
  const width = el.clientWidth || 640
  const height = el.clientHeight || 200
  const cols = Math.max(40, Math.min(200, Math.floor(width / (fontSize * 0.62))))
  const rows = Math.max(8, Math.min(80, Math.floor(height / lineHeight)))
  return { cols, rows }
}

/** Host shell strip. Prefers ConPTY/Unix PTY; falls back to a pipe session. */
const ChatTerminalPanel = forwardRef(function ChatTerminalPanel(_props, ref) {
  const [expanded, setExpanded] = useState(() => {
    try {
      return localStorage.getItem(TERMINAL_EXPANDED_KEY) === '1'
    } catch {
      return false
    }
  })
  const setExpandedPersist = useCallback((v) => {
    setExpanded(v)
    try {
      if (v) localStorage.setItem(TERMINAL_EXPANDED_KEY, '1')
      else localStorage.removeItem(TERMINAL_EXPANDED_KEY)
    } catch {
      /* ignore */
    }
  }, [])

  const [lines, setLines] = useState([])
  const [stream, setStream] = useState('')
  const [cmd, setCmd] = useState('')
  const [busy, setBusy] = useState(false)
  const [shellLabel, setShellLabel] = useState(null)
  const [backendLabel, setBackendLabel] = useState(null)
  const outRef = useRef(null)
  const sessionRef = useRef('')
  const afterRef = useRef(0)
  const ptyRef = useRef(false)
  const ensureRef = useRef(null)

  useEffect(() => {
    if (!expanded) return
    const el = outRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [lines, stream, expanded])

  const ensureSession = useCallback(async () => {
    if (sessionRef.current) return sessionRef.current
    if (ensureRef.current) return ensureRef.current
    ensureRef.current = (async () => {
      const size = measureTerminalSize(outRef.current)
      const started = await startShellSession(size)
      sessionRef.current = started.id
      afterRef.current = 0
      ptyRef.current = !!started.pty
      if (started.shell) setShellLabel(started.shell)
      setBackendLabel(terminalBackendLabel(started.backend, started.shell))
      if (started.fallback) {
        setLines((L) => [...L, { kind: 'err', text: started.fallback }].slice(-400))
      }
      return started.id
    })()
    try {
      return await ensureRef.current
    } finally {
      ensureRef.current = null
    }
  }, [])

  useEffect(() => {
    if (!expanded) return undefined
    let cancelled = false
    const tick = async () => {
      if (!sessionRef.current) return
      try {
        const data = await pollShellSession(sessionRef.current, afterRef.current)
        if (cancelled || !data?.ok) return
        afterRef.current = data.after || afterRef.current
        if (data.backend) setBackendLabel(terminalBackendLabel(data.backend, data.shell))
        if (data.shell) setShellLabel(data.shell)
        ptyRef.current = !!data.pty
        const text = data.text || ''
        if (text) {
          if (data.pty) setStream((prev) => (prev + text).slice(-120000))
          else setLines((L) => [...L, { kind: 'out', text }].slice(-400))
        }
        if (data.alive === false) {
          sessionRef.current = ''
          setLines((L) => [...L, { kind: 'err', text: 'Shell session ended.' }].slice(-400))
        }
      } catch {
        /* API may still be starting */
      }
    }
    tick()
    const timer = window.setInterval(tick, 200)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [expanded])

  useEffect(() => {
    if (!expanded) return undefined
    const el = outRef.current
    if (!el || typeof ResizeObserver === 'undefined') return undefined
    let last = { cols: 0, rows: 0 }
    const ro = new ResizeObserver(() => {
      if (!sessionRef.current || !ptyRef.current) return
      const next = measureTerminalSize(el)
      if (next.cols === last.cols && next.rows === last.rows) return
      last = next
      resizeShellSession(sessionRef.current, next.cols, next.rows).catch(() => {})
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [expanded])

  const appendResult = useCallback((result) => {
    if (result?.runtime) setShellLabel(result.runtime)
    else if (result?.shell) setShellLabel(result.shell)
    if (!result?.ok) {
      const parts = [result?.error, result?.stderr].filter(Boolean)
      const msg = parts.join('\n') || `Exited with code ${result?.returncode ?? -1}.`
      setLines((L) => [...L, { kind: 'err', text: msg }].slice(-400))
      return
    }
    let out = ''
    if (result?.stdout) out += result.stdout
    if (result?.stderr) out += (out ? '\n' : '') + result.stderr
    setLines((L) => [...L, { kind: 'out', text: out || `(exit ${result?.returncode ?? 0})` }].slice(-400))
  }, [])

  useImperativeHandle(
    ref,
    () => ({
      prepareRun(command) {
        setExpandedPersist(true)
        setBusy(true)
        const label = command || 'Run'
        setLines((L) => [...L, { kind: 'in', text: label }].slice(-400))
      },
      finishRun(result) {
        setBusy(false)
        if (result?.display) {
          setLines((L) => {
            const next = L.slice()
            for (let i = next.length - 1; i >= 0; i -= 1) {
              if (next[i].kind === 'in') {
                next[i] = { ...next[i], text: result.display }
                break
              }
            }
            return next.slice(-400)
          })
        }
        appendResult(result || { ok: false, error: 'Run failed.' })
      },
    }),
    [appendResult, setExpandedPersist],
  )

  const run = useCallback(async () => {
    const c = cmd.trim()
    if (!c || !shellSessionAcceptsInput(classifyShellSession({ id: sessionRef.current, busy }))) return
    setCmd('')
    // QA-32: a ConPTY shell echoes the typed line itself, so only echo locally for pipe shells.
    const echo = { kind: 'in', text: c }
    setBusy(true)
    try {
      await ensureSession()
      if (!ptyRef.current) setLines((L) => [...L, echo].slice(-400))
      const r = await writeShellSession(sessionRef.current, c)
      if (r.shell) setShellLabel(r.shell)
      if (r.backend) setBackendLabel(terminalBackendLabel(r.backend, r.shell))
      const wasPty = ptyRef.current
      ptyRef.current = !!r.pty
      if (wasPty && !r.pty) setLines((L) => [...L, echo].slice(-400))
      if (!r.ok) {
        if ((r.error || '').toLowerCase().includes('unknown shell session')) sessionRef.current = ''
        setLines((L) => [...L, { kind: 'err', text: r.error || 'The shell rejected that line.' }].slice(-400))
      } else if (!r.pty) {
        setLines((L) => [...L, { kind: 'out', text: r.output || '(no output)' }].slice(-400))
      }
      // PTY output arrives via poll into `stream`.
    } catch (e) {
      sessionRef.current = ''
      setLines((L) => [...L, echo, { kind: 'err', text: e?.message || String(e) }].slice(-400))
    } finally {
      setBusy(false)
    }
  }, [cmd, busy, ensureSession])

  const shellSummary = [shellLabel === 'powershell' || shellLabel === 'pwsh' ? 'PowerShell' : shellLabel === 'bash' ? 'Bash' : shellLabel, backendLabel]
    .filter(Boolean)
    .join(' · ') || 'Server shell'
  const shellPhase = classifyShellSession({ id: sessionRef.current, busy })
  const shellBusy = shellPhase === ShellSessionPhase.BUSY

  if (!expanded) {
    return (
      <div className="chat-terminal chat-terminal--collapsed">
        <button
          type="button"
          className="chat-terminal__bar"
          onClick={() => setExpandedPersist(true)}
          aria-expanded="false"
          aria-busy={shellBusy}
        >
          <span className="chat-terminal__chev" aria-hidden>
            <Icon name="chevronUp" />
          </span>
          <span className="chat-terminal__label">Terminal</span>
          {shellBusy ? <span className="chat-terminal__busy" aria-hidden /> : null}
          <span className="chat-terminal__hint">
            {shellSessionBusyLabel(shellPhase, `${shellSummary} · Run (F5) or expand`)}
          </span>
        </button>
      </div>
    )
  }

  return (
    <div className="chat-terminal chat-terminal--expanded">
      <div className="chat-terminal__head">
        <button
          type="button"
          className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm chat-terminal__collapse"
          onClick={() => setExpandedPersist(false)}
          aria-expanded="true"
          aria-label="Collapse terminal panel"
          title="Collapse terminal"
        >
          <Icon name="chevronDown" />
        </button>
        <span className="chat-terminal__title">Terminal</span>
        <span className="chat-terminal__meta">{shellSummary}</span>
        {shellBusy ? <span className="chat-terminal__busy" aria-hidden /> : null}
        <button
          type="button"
          className="ui-btn ui-btn--ghost ui-btn--sm chat-terminal__clear"
          onClick={() => {
            setLines([])
            setStream('')
          }}
        >
          Clear
        </button>
        <button
          type="button"
          className="ui-btn ui-btn--ghost ui-btn--sm"
          onClick={() => {
            const id = sessionRef.current
            sessionRef.current = ''
            afterRef.current = 0
            if (id) stopShellSession(id).catch(() => {})
          }}
          title="Stop shell session"
        >
          Stop
        </button>
      </div>
      <div className="chat-terminal__out-wrap" ref={outRef}>
        {lines.length === 0 && !stream ? (
          <div className="chat-terminal__placeholder">
            Interactive host shell (ConPTY on Windows when available). Run the open file with{' '}
            <kbd className="ui-kbd">F5</kbd>, or type a command. File Run uses the linked project and does not need the
            host shell.
          </div>
        ) : (
          <>
            {lines.map((row, i) => (
              <div key={i} className={`chat-terminal__line chat-terminal__line--${row.kind}`}>
                {row.kind === 'in' ? <span className="chat-terminal__tag">$</span> : null}
                <pre className="chat-terminal__pre">{row.text}</pre>
              </div>
            ))}
            {stream ? (
              <div className="chat-terminal__line chat-terminal__line--out">
                <pre className="chat-terminal__pre chat-terminal__pre--stream">{cleanPty(stream)}</pre>
              </div>
            ) : null}
          </>
        )}
      </div>
      <div className="chat-terminal__input-row">
        <span className="chat-terminal__prompt" aria-hidden>
          <Icon name="chevronRight" />
        </span>
        <input
          type="text"
          className="chat-terminal__input"
          value={cmd}
          onChange={(e) => setCmd(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              run()
            }
          }}
          placeholder={shellSessionBusyLabel(shellPhase, 'Command (Enter)')}
          disabled={!shellSessionAcceptsInput(shellPhase)}
          spellCheck={false}
          autoComplete="off"
          aria-label="Terminal command"
          aria-busy={shellBusy}
        />
      </div>
    </div>
  )
})

const DELETE_TOAST_FOCUSABLE = 'button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled)'

function ChatDeleteToast({ title, busy, error, onCancel, onConfirm }) {
  const dialogRef = useRef(null)
  const cancelRef = useRef(null)
  const onCancelRef = useRef(onCancel)
  const titleId = useId()
  const detailId = useId()
  const errorId = useId()

  useEffect(() => {
    onCancelRef.current = onCancel
  })

  useEffect(() => {
    const opener = document.activeElement
    const focusTimer = window.setTimeout(() => cancelRef.current?.focus(), 30)
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        onCancelRef.current?.()
        return
      }
      if (e.key !== 'Tab' || !dialogRef.current) return
      const nodes = [...dialogRef.current.querySelectorAll(DELETE_TOAST_FOCUSABLE)]
      if (!nodes.length) return
      const first = nodes[0]
      const last = nodes[nodes.length - 1]
      const inside = dialogRef.current.contains(document.activeElement)
      if (!inside || (e.shiftKey && document.activeElement === first)) {
        e.preventDefault()
        ;(e.shiftKey ? last : first).focus()
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.clearTimeout(focusTimer)
      window.removeEventListener('keydown', onKey)
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true })
    }
  }, [])

  return (
    <div className="chat-delete-toast-anchor">
      <div
        ref={dialogRef}
        className="chat-delete-toast"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={error ? `${detailId} ${errorId}` : detailId}
        aria-busy={busy || undefined}
      >
        <div className="chat-delete-toast__main">
          <span className="chat-delete-toast__icon" aria-hidden="true">
            <ChatGlyph name="trash" />
          </span>
          <div className="chat-delete-toast__copy">
            <p className="chat-delete-toast__title" id={titleId}>
              Delete this chat?
            </p>
            <p className="chat-delete-toast__name" id={detailId} title={title}>
              {title}
            </p>
            {error ? (
              <p className="chat-delete-toast__error" id={errorId} role="alert">
                {error}
              </p>
            ) : null}
          </div>
        </div>
        <div className="chat-delete-toast__actions">
          <button
            ref={cancelRef}
            type="button"
            className="ui-btn ui-btn--sm"
            onClick={onCancel}
            disabled={busy}
          >
            Cancel
          </button>
          <button
            type="button"
            className="ui-btn ui-btn--sm ui-btn--danger chat-delete-toast__confirm"
            onClick={onConfirm}
            disabled={busy}
          >
            {busy ? 'Deleting…' : 'Delete'}
          </button>
        </div>
      </div>
    </div>
  )
}

function App() {
  const [themeChoice, setThemeChoice] = useState(readStoredThemeChoice)
  const [prefersDark, setPrefersDark] = useState(systemPrefersDark)
  const activeThemeId = resolveThemeId(themeChoice, prefersDark)
  const colorScheme = themeScheme(activeThemeId)
  const [panel, setPanelState] = useState(() => parseShellPanel(readInitialPanel()))
  const setPanel = useCallback((next) => {
    setPanelState((cur) => setShellPanel(cur, next))
  }, [])
  const [chats, setChats] = useState([])
  const [currentChatId, setCurrentChatIdState] = useState(null)
  const [chatMeta, setChatMeta] = useState(null)
  const currentChatIdRef = useRef(null)
  // QA-26: New chat awaits stopEverything() (slow while a local model is busy).
  // A send typed in that window must wait for the new chat id, not reuse the old one.
  const newChatPendingRef = useRef(null)
  const loopPollRef = useRef(null)
  const terminalRef = useRef(null)
  const [messages, setMessages] = useState([])
  const messagesRef = useRef([])
  useEffect(() => {
    messagesRef.current = messages
  }, [messages])
  const [transcriptFrom, setTranscriptFrom] = useState(null)
  useEffect(() => {
    setTranscriptFrom(null)
  }, [currentChatId])
  const [input, setInput] = useState('')
  const [attachments, setAttachments] = useState([])
  const [storagePath, setStoragePath] = useState('')
  const [modelProvider, setModelProvider] = useState('openai')
  const [modelEffort, setModelEffort] = useState('')
  const [modelFast, setModelFast] = useState(false)
  const [modelCapabilities, setModelCapabilities] = useState(null)
  const [localModelId, setLocalModelId] = useState('')
  const [localModelsInfo, setLocalModelsInfo] = useState(null)
  const [runtimeBudget, setRuntimeBudget] = useState(null)
  const [accelBusy, setAccelBusy] = useState(false)
  const [accelError, setAccelError] = useState('')
  const [localJob, setLocalJob] = useState(null)
  const [localEndpointDraft, setLocalEndpointDraft] = useState('')
  const [localEndpointModelDraft, setLocalEndpointModelDraft] = useState('')
  const [localEndpointBusy, setLocalEndpointBusy] = useState(false)
  const [localEndpointError, setLocalEndpointError] = useState('')
  const localWarmKeyRef = useRef('')
  const [googleAuth, setGoogleAuth] = useState({
    configured: false,
    connected: false,
    pending: false,
    status: '',
    error: '',
    user: null,
  })
  const [gmailStatus, setGmailStatus] = useState(null)
  const [googleAuthBusy, setGoogleAuthBusy] = useState(false)
  const [sending, setSending] = useState(false)
  const [liveReply, setLiveReply] = useState(null)
  const [streamTimeline, setStreamTimeline] = useState([])
  const [streamTraceOpen, setStreamTraceOpen] = useState(false)
  const [livePlan, setLivePlan] = useState([])
  const [planStepsOpen, setPlanStepsOpen] = useState(false)
  /** Screenshots arrive on WebSocket; SSE step may arrive first or second — stash by step id */
  const screenshotPendingRef = useRef({})
  const streamPhaseRef = useRef(StreamPhase.CONTEXT)
  const wsRef = useRef(null)
  const streamPrometheusStripRef = useRef('')
  const messagesEndRef = useRef(null)
  const chatPinnedRef = useRef(true)
  const fileInputRef = useRef(null)
  const projectFolderInputRef = useRef(null)
  const projectRootHandleRef = useRef(null)
  const chatInputRef = useRef(null)
  useEffect(() => {
    const el = chatInputRef.current
    if (!el) return
    const long = input.length > 400 || input.split('\n').length > 6
    const cap = long ? Math.round(Math.min(window.innerHeight * 0.62, 720)) : 160
    el.style.maxHeight = `${cap}px`
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, cap)}px`
  }, [input])
  const voiceRecRef = useRef(null)
  const voiceHeldRef = useRef(false)
  const voicePrefixRef = useRef('')
  const [listening, setListening] = useState(false)
  const voiceRef = useRef(null)
  const [voicePhase, setVoicePhaseState] = useState(VoicePhase.IDLE)
  const setVoicePhase = useCallback((next) => {
    setVoicePhaseState((cur) => transitionVoicePhase(cur, next))
  }, [])
  const applyDictation = useCallback((next) => {
    setListening((current) =>
      dictationIsListening(
        setDictationPhase(current ? DictationPhase.LISTENING : DictationPhase.IDLE, next, {
          voiceLive: voiceIsLive(voicePhase),
        }),
      ),
    )
  }, [voicePhase])
  const [, setVoiceSessionId] = useState('')
  const mentionUiRef = useRef(null)
  const [fileMention, setFileMention] = useState(null)
  const [slashMention, setSlashMention] = useState(null)
  const [slashCatalog, setSlashCatalog] = useState([])
  const slashUiRef = useRef(null)
  const workspaceClearedRef = useRef(false)
  const [webSearchMode, setWebSearchMode] = useState(() => {
    try {
      return sessionStorage.getItem('prometheus-web-search-mode') === '1'
    } catch {
      return false
    }
  })
  const [workspaceLocalLabel, setWorkspaceLocalLabel] = useState(() => {
    try {
      return sessionStorage.getItem('prometheus-workspace-local-label') || ''
    } catch {
      return ''
    }
  })
  const [workspaceSnapshot, setWorkspaceSnapshot] = useState(() => {
    try {
      return sessionStorage.getItem('prometheus-workspace-snapshot') || ''
    } catch {
      return ''
    }
  })
  const [workspaceRelPaths, setWorkspaceRelPaths] = useState(() => {
    try {
      const raw = sessionStorage.getItem('prometheus-workspace-paths')
      const parsed = raw ? JSON.parse(raw) : null
      return Array.isArray(parsed) ? parsed : []
    } catch {
      return []
    }
  })
  const [projectImportBusy, setProjectImportBusy] = useState(false)
  const [codingModeEnabled, setCodingModeEnabledState] = useState(readStoredCodingMode)
  const setCodingModeEnabled = useCallback((next) => {
    setCodingModeEnabledState((cur) => isCodingModeOn(transitionCodingMode(cur, next)))
  }, [])
  const [openTabs, setOpenTabs] = useState([])
  const openTabsRef = useRef([])
  openTabsRef.current = openTabs
  const editorSelectionRef = useRef(null)
  const rememberEditorSelection = useCallback((selection) => {
    editorSelectionRef.current = selection
  }, [])
  const [activePath, setActivePath] = useState(null)
  /** Pending ```prometheus-file``` edits from last assistant turn (review before apply). */
  const [pendingWorkspaceEdits, setPendingWorkspaceEdits] = useState(null)
  const filePreview = useMemo(() => {
    const list = openTabs
    if (!list.length) return null
    const norm = activePath ? normalizeRelPath(activePath) : null
    return (norm && list.find((t) => t.relPath === norm)) || list[0] || null
  }, [openTabs, activePath])
  const setFilePreview = useCallback((nextOrFn) => {
    if (typeof nextOrFn === 'function') {
      setOpenTabs((tabs) => {
        const cur =
          (activePath && tabs.find((t) => t.relPath === normalizeRelPath(activePath))) ||
          tabs[0] ||
          null
        const next = nextOrFn(cur)
        if (!next) {
          queueMicrotask(() => setActivePath(null))
          return []
        }
        const partial = tabFromPreview(next) || {
          ...next,
          relPath: normalizeRelPath(next.relPath),
        }
        queueMicrotask(() => setActivePath(partial.relPath))
        return upsertTab(tabs, partial)
      })
      return
    }
    if (!nextOrFn) {
      setOpenTabs([])
      setActivePath(null)
      return
    }
    const partial = tabFromPreview(nextOrFn) || {
      ...nextOrFn,
      relPath: normalizeRelPath(nextOrFn.relPath),
    }
    setOpenTabs((tabs) => upsertTab(tabs, partial))
    setActivePath(partial.relPath)
  }, [activePath])
  const rememberEditorDraft = useCallback((relPath, draft) => {
    setOpenTabs((tabs) => upsertTabContent(tabs, relPath, draft))
  }, [])

  const closeEditorTab = useCallback((relPath) => {
    setOpenTabs((tabs) => {
      const result = closeTab(tabs, activePath, relPath)
      queueMicrotask(() => setActivePath(result.activePath))
      return result.tabs
    })
  }, [activePath])
  const [workspaceReviewFileIndex, setWorkspaceReviewFileIndex] = useState(0)
  /** Paths removed from the review queue (kept/discarded) so the right-rail cards stay in sync. */
  const [workspaceReviewHiddenPaths, setWorkspaceReviewHiddenPaths] = useState(() => new Set())
  const [workspaceUndoTick, setWorkspaceUndoTick] = useState(0)
  const [workspaceUndoUi, setWorkspaceUndoUi] = useState({ canUndo: false, canRedo: false })
  const [hideInlineDiffs, setHideInlineDiffs] = useState(false)
  const [introduceWizard, setIntroduceWizard] = useState(null)
  const introduceWizardRef = useRef(null)
  const [pendingApprovals, setPendingApprovals] = useState([])
  const [autonomyLevel, setAutonomyLevelState] = useState('confirm')
  const [autonomyTable, setAutonomyTable] = useState([
    {
      id: 'confirm',
      label: 'Ask before changing anything',
      description:
        'Looks up and reads freely. File edits, shell, mail, and screen control wait for you.',
    },
    {
      id: 'assist',
      label: 'Do low-risk changes on its own',
      description:
        'May apply ordinary writes without asking. High-impact actions still wait.',
    },
  ])
  const [runMode, setRunModeState] = useState('ask')
  const [assistanceMode, setAssistanceModeState] = useState('do')
  const [learningEnrolled, setLearningEnrolled] = useState(false)
  const [spendLimits, setSpendLimitsState] = useState({ max_tokens_per_run: 80000, warn_tokens: 40000 })
  const [quietHours, setQuietHoursState] = useState({
    enabled: false,
    start: '23:00',
    end: '08:00',
    timezone: 'local',
  })
  const [dreaming, setDreamingState] = useState({
    enabled: false,
    cloud_consent: false,
    hour_local: 3,
    lookback_hours: 36,
    max_chats: 12,
    last_run_at: null,
    summary: '',
    mode: '',
    running: false,
  })
  const [settingsRepair, setSettingsRepair] = useState(null)
  const [dreamBusy, setDreamBusy] = useState(false)
  const [composerPredictionsOn, setComposerPredictionsOn] = useState(true)
  const [quietProgressOn, setQuietProgressOn] = useState(true)
  const [composerSuggestion, setComposerSuggestion] = useState('')
  const composerSuggestGenRef = useRef(0)
  const [controlTasks, setControlTasks] = useState([])
  const [activeRuns, setActiveRuns] = useState([])
  const [workspaceFileRun, setWorkspaceFileRun] = useState(false)
  const [finishedCosts, setFinishedCosts] = useState([])
  const [liveUsage, setLiveUsage] = useState(null)
  const [checkpoints, setCheckpoints] = useState([])
  const [facts, setFacts] = useState([])
  const [homeLocation, setHomeLocation] = useState('')
  const [homeWeather, setHomeWeather] = useState(null)
  const homeLocationSaveRef = useRef(0)
  const seededWeatherPlace = useRef('')
  const [factDiff, setFactDiff] = useState([])
  const [factDraft, setFactDraft] = useState('')
  const [identity, setIdentity] = useState({ soul: '', user: '', memory: '' })
  const [desktopArmed, setDesktopArmedState] = useState(false)
  const [keysStatus, setKeysStatus] = useState({
    openai_set: false,
    xai_set: false,
    anthropic_set: false,
    deepseek_set: false,
    glm_set: false,
    kimi_set: false,
  })
  const [setupKnown, setSetupKnown] = useState(false)
  const [setupPromptDismissed, setSetupPromptDismissed] = useState(false)
  const [setupPromptBusy, setSetupPromptBusy] = useState(false)
  const [setupPromptError, setSetupPromptError] = useState('')
  const [chatsEncrypted, setChatsEncrypted] = useState(false)
  const [shellEnabled, setShellEnabledState] = useState(false)
  const [debugEnabled, setDebugEnabledState] = useState(false)
  const [packagedApp, setPackagedApp] = useState(false)
  const [privacyBusy, setPrivacyBusy] = useState(false)
  const [agents, setAgents] = useState([])
  const [hiddenAgents, setHiddenAgents] = useState([])
  const [agentEditorId, setAgentEditorId] = useState(null)
  const [createAgentOpen, setCreateAgentOpen] = useState(false)
  const [createAgentBusy, setCreateAgentBusy] = useState(false)
  const [createAgentError, setCreateAgentError] = useState('')
  const [settingsNote, setSettingsNote] = useState('')
  const [composerNotice, setComposerNotice] = useState('')
  const [appNotice, setAppNotice] = useState('')
  const [canvasOpen, setCanvasOpen] = useState(false)
  const [activeCanvasId, setActiveCanvasId] = useState('')
  const pinPreviewToCanvas = useCallback(
    async ({ kind, body, title }) => {
      try {
        const data = await createCanvas({
          title: title || 'Canvas',
          kind: kind || 'html',
          body: body || '',
          chatId: currentChatIdRef.current || '',
        })
        const id = data?.canvas?.id || data?.id
        if (id) {
          setActiveCanvasId(id)
          setCanvasOpen(true)
          setAppNotice(`Opened on canvas (${id}).`)
        }
      } catch (err) {
        setAppNotice(err?.message || 'Could not open canvas.')
      }
    },
    [],
  )
  const [chatPendingDelete, setChatPendingDelete] = useState(null)
  const [chatDeleteBusy, setChatDeleteBusy] = useState(false)
  const [chatDeleteError, setChatDeleteError] = useState('')
  const [keyDrafts, setKeyDrafts] = useState({})
  const [editingKeyId, setEditingKeyId] = useState('')
  const [workspaceDiskPath, setWorkspaceDiskPath] = useState('')
  const [messageQueue, setMessageQueue] = useState([])
  const [queueHeld, setQueueHeld] = useState(false)
  const [chatSearchQ, setChatSearchQ] = useState('')
  const [chatSearchHits, setChatSearchHits] = useState([])
  const chatSearchTimerRef = useRef(null)
  const [bookmarks, setBookmarks] = useState([])
  const [messageVotes, setMessageVotes] = useState({})
  const [reactionBusyKey, setReactionBusyKey] = useState('')
  const [, setUsageStats] = useState(null)
  const abortRef = useRef(null)
  const workspaceTreeStampRef = useRef('')
  const lastRunIdRef = useRef(null)
  /** F09: last durable seq from stream `accepted` (reconnect cursor for mid-frame drop). */
  const streamAfterSeqRef = useRef(0)
  const sendStartedAtRef = useRef(0)
  const activeRunsRef = useRef([])
  const workspaceFileRunCount = useRef(0)
  const controlPlaneSeq = useRef(0)
  const sendingRef = useRef(false)
  const sendingChatIdRef = useRef(null)
  const sendGenRef = useRef(0)
  const [sendingChatId, setSendingChatId] = useState(null)
  const messageQueueRef = useRef([])
  const queueHeldRef = useRef(false)
  const queueItemText = (item) => (typeof item === 'string' ? item : String(item?.text || ''))
  const queueItemChatId = (item) => (typeof item === 'string' ? null : item?.chatId || null)

  useEffect(() => {
    introduceWizardRef.current = introduceWizard
  }, [introduceWizard])

  useEffect(() => {
    currentChatIdRef.current = currentChatId
  }, [currentChatId])

  useEffect(() => {
    return () => {
      if (loopPollRef.current) clearInterval(loopPollRef.current)
      if (chatSearchTimerRef.current) clearTimeout(chatSearchTimerRef.current)
    }
  }, [])

  const [codingLayoutWidths, setCodingLayoutWidths] = useState(() => readCodingLayoutWidths())

  useEffect(() => {
    const t = window.setTimeout(() => {
      try {
        localStorage.setItem(CODING_LAYOUT_STORAGE_KEY, JSON.stringify(codingLayoutWidths))
      } catch {
        /* ignore */
      }
    }, 400)
    return () => window.clearTimeout(t)
  }, [codingLayoutWidths])

  const onExplorerPanelResizePointerDown = useCallback(
    (e) => {
      if (e.button !== 0) return
      e.preventDefault()
      e.stopPropagation()
      const startX = e.clientX
      const startW = codingLayoutWidths.explorer
      const onMove = (ev) => {
        const dx = ev.clientX - startX
        const next = clampPanelWidth(startW + dx, EXPLORER_PANEL.min, EXPLORER_PANEL.max)
        setCodingLayoutWidths((prev) => ({ ...prev, explorer: next }))
      }
      const onUp = () => {
        window.removeEventListener('pointermove', onMove)
        window.removeEventListener('pointerup', onUp)
        window.removeEventListener('pointercancel', onUp)
        document.body.style.removeProperty('cursor')
        document.body.style.removeProperty('user-select')
      }
      document.body.style.cursor = 'col-resize'
      document.body.style.userSelect = 'none'
      window.addEventListener('pointermove', onMove)
      window.addEventListener('pointerup', onUp)
      window.addEventListener('pointercancel', onUp)
    },
    [codingLayoutWidths.explorer],
  )

  const onChatRailResizePointerDown = useCallback(
    (e) => {
      if (e.button !== 0) return
      e.preventDefault()
      e.stopPropagation()
      const startX = e.clientX
      const startW = codingLayoutWidths.chatRail
      const onMove = (ev) => {
        const dx = startX - ev.clientX
        const next = clampPanelWidth(startW + dx, CHAT_RAIL_PANEL.min, CHAT_RAIL_PANEL.max)
        setCodingLayoutWidths((prev) => ({ ...prev, chatRail: next }))
      }
      const onUp = () => {
        window.removeEventListener('pointermove', onMove)
        window.removeEventListener('pointerup', onUp)
        window.removeEventListener('pointercancel', onUp)
        document.body.style.removeProperty('cursor')
        document.body.style.removeProperty('user-select')
      }
      document.body.style.cursor = 'col-resize'
      document.body.style.userSelect = 'none'
      window.addEventListener('pointermove', onMove)
      window.addEventListener('pointerup', onUp)
      window.addEventListener('pointercancel', onUp)
    },
    [codingLayoutWidths.chatRail],
  )

  const nudgeExplorerPanel = useCallback((delta) => {
    setCodingLayoutWidths((prev) => ({
      ...prev,
      explorer: clampPanelWidth(prev.explorer + delta, EXPLORER_PANEL.min, EXPLORER_PANEL.max),
    }))
  }, [])

  const nudgeChatRailPanel = useCallback((delta) => {
    setCodingLayoutWidths((prev) => ({
      ...prev,
      chatRail: clampPanelWidth(prev.chatRail + delta, CHAT_RAIL_PANEL.min, CHAT_RAIL_PANEL.max),
    }))
  }, [])

  useEffect(() => {
    mentionUiRef.current = fileMention
  }, [fileMention])

  useEffect(() => {
    slashUiRef.current = slashMention
  }, [slashMention])

  useEffect(() => {
    let cancelled = false
    getSlashCatalog()
      .then((data) => {
        if (cancelled) return
        const rows = [
          ...(data?.builtins || []),
          ...(data?.commands || []),
          ...(data?.skills || []).map((s) => ({ ...s, skill: true })),
        ]
        const seen = new Set()
        const uniq = []
        for (const row of rows) {
          const key = String(row?.name || '').toLowerCase()
          if (!key || seen.has(key)) continue
          seen.add(key)
          uniq.push(row)
        }
        setSlashCatalog(uniq)
      })
      .catch(() => {
        if (!cancelled) setSlashCatalog([])
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    if (!codingModeEnabled || workspaceRelPaths.length === 0) setFileMention(null)
  }, [codingModeEnabled, workspaceRelPaths.length])

  useEffect(() => {
    setWorkspaceReviewFileIndex(0)
    setWorkspaceReviewHiddenPaths(new Set())
  }, [pendingWorkspaceEdits?.id])

  const visibleWorkspaceEditsSession = useMemo(() => {
    if (!pendingWorkspaceEdits?.files?.length) return null
    const files = pendingWorkspaceEdits.files.filter((f) => !workspaceReviewHiddenPaths.has(f.path))
    if (!files.length) return null
    return { ...pendingWorkspaceEdits, files }
  }, [pendingWorkspaceEdits, workspaceReviewHiddenPaths])
  useEffect(() => {
    const n = visibleWorkspaceEditsSession?.files?.length ?? 0
    if (n === 0) return
    setWorkspaceReviewFileIndex((i) => Math.min(Math.max(0, i), n - 1))
  }, [visibleWorkspaceEditsSession?.files?.length])

  const selectWorkspaceEditFile = useCallback(
    (pathOrLabel) => {
      const files = visibleWorkspaceEditsSession?.files
      if (!files?.length || pathOrLabel == null) return
      const raw = String(pathOrLabel).trim()
      const path = files.some((f) => f.path === raw)
        ? raw
        : resolveEditFilePathFromHeading(files, raw)
      if (!path) return
      const i = files.findIndex((f) => f.path === path)
      if (i < 0) return
      setWorkspaceReviewFileIndex(i)
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          document
            .querySelector(
              '.coding-workbench .workspace-file-review--workbench[aria-label="Workspace file changes"]'
            )
            ?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
        })
      })
    },
    [visibleWorkspaceEditsSession]
  )

  const workspaceEditMarkdownComponents = useMemo(() => {
    const files = visibleWorkspaceEditsSession?.files
    const pre = (props) => {
      const child = Array.isArray(props.children) ? props.children[0] : props.children
      const className = child?.props?.className || ''
      const hidden = hiddenDiffLabel(className, hideInlineDiffs)
      const lang = (className.match(/language-([\w-]+)/) || [])[1] || ''
      if (hidden) {
        return (
          <p className="msg-diff-hidden">
            <ChatGlyph name="eyeOff" />
            <span>{hidden}</span>
          </p>
        )
      }
      if (lang === 'choices') return null
      if (isPreviewLanguage(lang)) {
        return (
          <LivePreview language={lang} className={className} onOpenCanvas={pinPreviewToCanvas}>
            {markdownNodeToPlainText(child?.props?.children)}
          </LivePreview>
        )
      }
      return <MarkdownCodeBlock>{props.children}</MarkdownCodeBlock>
    }
    const table = MarkdownTable
    if (!files?.length) return { pre, table }
    const mk = (tag) =>
      function WorkspaceEditHeading(props) {
        const { node: _node, ...rest } = props
        const Tag = tag
        const plain = markdownNodeToPlainText(rest.children)
        const path = resolveEditFilePathFromHeading(files, plain)
        if (!path) return <Tag {...rest} />
        return (
          <Tag {...rest}>
            <button
              type="button"
              className="msg-md-file-jump"
              title={path}
              onClick={(e) => {
                e.preventDefault()
                e.stopPropagation()
                selectWorkspaceEditFile(path)
              }}
            >
              {rest.children}
            </button>
          </Tag>
        )
      }
    return {
      pre,
      table,
      h1: mk('h1'),
      h2: mk('h2'),
      h3: mk('h3'),
      h4: mk('h4'),
    }
  }, [visibleWorkspaceEditsSession, selectWorkspaceEditFile, hideInlineDiffs, pinPreviewToCanvas])

  const syncSlashMentionFromCaret = useCallback(
    (value, cursorPos) => {
      const before = String(value || '').slice(0, cursorPos ?? 0)
      const m = before.match(/(?:^|\n)\/([a-zA-Z][\w:-]*)?$/)
      if (!m) {
        setSlashMention(null)
        return
      }
      const query = (m[1] || '').toLowerCase()
      const start = before.lastIndexOf('/')
      const matches = (slashCatalog.length ? slashCatalog : [{ name: 'help', description: 'Show the chat manual' }])
        .filter((row) => String(row.name || '').toLowerCase().startsWith(query))
        .slice(0, 12)
      setSlashMention((prev) => ({
        start,
        query,
        matches,
        highlight:
          prev && prev.query === query
            ? Math.min(prev.highlight || 0, Math.max(0, matches.length - 1))
            : 0,
      }))
    },
    [slashCatalog],
  )

  const applySlashMention = useCallback((name) => {
    const m = slashUiRef.current
    const el = chatInputRef.current
    if (!m || !el || !name) return
    const v = el.value
    const cur = el.selectionStart ?? v.length
    const before = v.slice(0, m.start)
    const after = v.slice(cur)
    const insertion = `/${name} `
    const next = before + insertion + after
    const caret = before.length + insertion.length
    setInput(next)
    setSlashMention(null)
    setTimeout(() => {
      el.focus()
      el.setSelectionRange(caret, caret)
    }, 0)
  }, [])

  const syncFileMentionFromCaret = useCallback(
    (value, cursorPos, kind) => {
      syncSlashMentionFromCaret(value, cursorPos)
      if (!codingModeEnabled || workspaceRelPaths.length === 0) {
        setFileMention(null)
        return
      }
      const m = getActiveFileMention(value, cursorPos)
      if (!m) {
        setFileMention(null)
        return
      }
      const matches = rankProjectPathMatches(workspaceRelPaths, m.query, 14)
      setFileMention((prev) => {
        let highlight = 0
        if (
          kind === 'select' &&
          prev &&
          prev.start === m.start &&
          prev.query === m.query &&
          prev.matches.length === matches.length &&
          prev.matches.every((p, i) => p === matches[i])
        ) {
          highlight = Math.min(prev.highlight, Math.max(0, matches.length - 1))
        }
        const prevSel = prev?.selectedPaths || []
        const selectedPaths = prevSel.filter((p) => matches.includes(p))
        return {
          start: m.start,
          query: m.query,
          matches,
          highlight,
          selectedPaths,
        }
      })
    },
    [codingModeEnabled, workspaceRelPaths, syncSlashMentionFromCaret],
  )

  const bumpFileMentionHighlight = useCallback((delta) => {
    setFileMention((mu) => {
      if (!mu?.matches?.length) return mu
      const n = mu.matches.length
      let h = (mu.highlight + delta) % n
      if (h < 0) h += n
      return { ...mu, highlight: h }
    })
  }, [])

  const toggleFileMentionSelect = useCallback((relPath) => {
    setFileMention((fm) => {
      if (!fm?.matches?.includes(relPath)) return fm
      const cur = [...(fm.selectedPaths || [])]
      const i = cur.indexOf(relPath)
      if (i >= 0) cur.splice(i, 1)
      else cur.push(relPath)
      return { ...fm, selectedPaths: cur }
    })
  }, [])

  const applyFileMentionMany = useCallback((paths) => {
    const m = mentionUiRef.current
    const el = chatInputRef.current
    if (!m || !el) return
    const unique = [...new Set(paths)].filter(Boolean)
    if (!unique.length) return
    const v = el.value
    const cur = el.selectionStart ?? v.length
    const before = v.slice(0, m.start)
    const after = v.slice(cur)
    const insertion = `${unique.map((p) => `@${p}`).join(' ')} `
    const next = before + insertion + after
    const caret = before.length + insertion.length
    setInput(next)
    setFileMention(null)
    setTimeout(() => {
      try {
        el.focus()
        el.setSelectionRange(caret, caret)
      } catch {
        /* ignore */
      }
    }, 0)
  }, [])

  const applyFileMention = useCallback((relPath) => {
    applyFileMentionMany([relPath])
  }, [applyFileMentionMany])

  const refreshChatList = useCallback(async () => {
    try {
      const list = await listChats()
      setChats(list)
    } catch {
      setChats([])
    }
  }, [])

  const generalChats = useMemo(() => chats || [], [chats])

  const refreshStoragePath = useCallback(async () => {
    try {
      const path = await getChatsStoragePath()
      setStoragePath(path || '')
    } catch {
      setStoragePath('')
    }
  }, [])

  const refreshAgents = useCallback(async () => {
    try {
      const data = await listCustomAgents(true)
      const list = Array.isArray(data?.agents) ? data.agents : []
      setAgents(list.filter((a) => !a.hidden))
      setHiddenAgents(list.filter((a) => a.hidden))
    } catch {
      setAgents([])
      setHiddenAgents([])
    }
  }, [])

  useEffect(() => {
    refreshAgents()
  }, [refreshAgents])

  const refreshModelSetting = useCallback(async () => {
    try {
      const data = await getModelSetting()
      setModelProvider(data?.provider || 'openai')
      setLocalModelId(data?.local_model_id || '')
      setModelEffort(data?.effort || '')
      setModelFast(!!data?.fast)
      if (data?.capabilities) setModelCapabilities(data.capabilities)
    } catch {
      setModelProvider('openai')
    }
  }, [])

  const refreshLocalModels = useCallback(async () => {
    try {
      const data = await getLocalModels()
      setLocalModelsInfo(data)
      if (data?.job) setLocalJob(data.job)
      const ep = data?.endpoint
      if (ep && typeof ep.raw === 'string') {
        setLocalEndpointDraft((prev) => (prev === '' || prev === (ep.raw || '') ? ep.raw || '' : prev))
      }
      if (ep && typeof ep.model === 'string' && ep.model) {
        setLocalEndpointModelDraft((prev) => (prev === '' || prev === ep.model ? ep.model : prev))
      }
    } catch {
      setLocalModelsInfo(null)
    }
  }, [])

  const chooseAccelerator = useCallback(async (backend) => {
    setAccelBusy(true)
    setAccelError('')
    try {
      const res = await setLocalAccelerator(backend)
      if (res?.status) setLocalModelsInfo(res.status)
      if (res?.reload_error) setAccelError(res.reload_error)
    } catch (e) {
      setAccelError(e?.message || String(e))
    } finally {
      setAccelBusy(false)
    }
  }, [])

  const refreshGoogleAuth = useCallback(async () => {
    try {
      const status = await getGoogleAuthStatus()
      const connected = !!status?.connected
      setGoogleAuth({
        configured: !!status?.configured,
        connected,
        pending: !!status?.pending,
        status: status?.status || '',
        error: status?.error || '',
        user: status?.user || null,
      })
      if (connected) {
        try {
          const g = await getGmailProfile()
          if (g?.ok) {
            setGmailStatus({
              ok: true,
              emailAddress: g.emailAddress,
              messagesTotal: g.messagesTotal,
            })
          } else {
            setGmailStatus({ ok: false, error: g?.error || 'Gmail unavailable' })
          }
        } catch (e) {
          setGmailStatus({ ok: false, error: e?.message || 'Gmail check failed' })
        }
      } else {
        setGmailStatus(null)
      }
    } catch {
      setGoogleAuth({
        configured: false,
        connected: false,
        pending: false,
        status: '',
        error: '',
        user: null,
      })
      setGmailStatus(null)
    }
  }, [])

  const refreshRuntime = useCallback(async () => {
    const [rtRes, wsRes] = await Promise.allSettled([getRuntimeSettings(), getWorkspaceStatus()])
    if (rtRes.status === 'fulfilled') {
      const rt = rtRes.value
      if (rt?.provider) setModelProvider(rt.provider)
      if (rt && Object.prototype.hasOwnProperty.call(rt, 'local_model_id')) {
        setLocalModelId(rt.local_model_id || '')
      }
      if (rt?.autonomy) setAutonomyLevelState(rt.autonomy)
      if (Array.isArray(rt?.autonomy_table) && rt.autonomy_table.length) {
        setAutonomyTable(rt.autonomy_table)
      }
      if (rt?.run_mode) setRunModeState(rt.run_mode)
      if (rt?.assistance_mode) setAssistanceModeState(rt.assistance_mode)
      else if (rt?.learning?.assistance_mode) setAssistanceModeState(rt.learning.assistance_mode)
      if (rt?.learning && Object.prototype.hasOwnProperty.call(rt.learning, 'enrolled')) {
        setLearningEnrolled(!!rt.learning.enrolled)
      }
      if (rt?.spend) setSpendLimitsState(rt.spend)
      if (rt?.quiet_hours) setQuietHoursState(rt.quiet_hours)
      if (rt?.dreaming) setDreamingState((prev) => ({ ...prev, ...rt.dreaming }))
      if (rt?.composer_predictions && Object.prototype.hasOwnProperty.call(rt.composer_predictions, 'enabled')) {
        setComposerPredictionsOn(!!rt.composer_predictions.enabled)
      }
      if (rt?.quiet_progress && Object.prototype.hasOwnProperty.call(rt.quiet_progress, 'enabled')) {
        setQuietProgressOn(!!rt.quiet_progress.enabled)
      }
      setDesktopArmedState(!!rt?.desktop_armed)
      setRuntimeBudget(
        rt?.inference_budget && typeof rt.inference_budget === 'object' ? rt.inference_budget : null,
      )
      if (rt?.keys) setKeysStatus(rt.keys)
      setChatsEncrypted(!!rt?.chats_encrypted)
      setShellEnabledState(!!rt?.shell_enabled)
      setDebugEnabledState(!!rt?.debug_enabled)
      setPackagedApp(!!rt?.packaged)
      setSettingsRepair(rt?.settings_repair && rt.settings_repair.needed ? rt.settings_repair : null)
      setSetupKnown(true)
    }
    if (wsRes.status !== 'fulfilled') return
    try {
      const ws = wsRes.value
      setWorkspaceDiskPath(ws?.linked ? ws.path || '' : '')
      if (ws?.linked && !workspaceClearedRef.current) {
        const listed = await listWorkspaceFiles()
        if (listed?.ok && Array.isArray(listed.paths) && listed.paths.length && !workspaceClearedRef.current) {
          setWorkspaceRelPaths(listed.paths)
          try {
            sessionStorage.setItem('prometheus-workspace-paths', JSON.stringify(listed.paths))
          } catch {
            /* ignore */
          }
          if (ws.label) {
            setWorkspaceLocalLabel((prev) => prev || ws.label)
            try {
              if (!sessionStorage.getItem('prometheus-workspace-local-label')) {
                sessionStorage.setItem('prometheus-workspace-local-label', ws.label)
              }
            } catch {
              /* ignore */
            }
          }
        }
      }
    } catch {
      /* ignore */
    }
  }, [])

  const refreshBookmarks = useCallback(async () => {
    try {
      const data = await listBookmarks()
      setBookmarks(Array.isArray(data?.bookmarks) ? data.bookmarks : [])
    } catch {
      setBookmarks([])
    }
  }, [])

  const refreshControlPlane = useCallback(async () => {
    const seq = ++controlPlaneSeq.current
    const [tasksRes, runsRes, cpsRes] = await Promise.allSettled([
      listTasks(null, true),
      listActiveRuns(),
      listCheckpoints(),
    ])
    if (seq !== controlPlaneSeq.current) return
    if (tasksRes.status === 'fulfilled') {
      setControlTasks(Array.isArray(tasksRes.value?.tasks) ? tasksRes.value.tasks : [])
    } else {
      setControlTasks([])
    }
    if (runsRes.status === 'fulfilled') {
      setActiveRuns(Array.isArray(runsRes.value?.runs) ? runsRes.value.runs : [])
      setFinishedCosts(Array.isArray(runsRes.value?.finished) ? runsRes.value.finished : [])
    } else {
      setActiveRuns([])
      setFinishedCosts([])
    }
    if (cpsRes.status === 'fulfilled') {
      setCheckpoints(Array.isArray(cpsRes.value?.checkpoints) ? cpsRes.value.checkpoints : [])
    } else {
      setCheckpoints([])
    }
  }, [])

  const refreshMemoryExtras = useCallback(async () => {
    const [factsRes, identityRes] = await Promise.allSettled([listFacts(), getIdentity()])
    if (factsRes.status === 'fulfilled') {
      setFacts(Array.isArray(factsRes.value?.facts) ? factsRes.value.facts : [])
    } else {
      setFacts([])
    }
    if (identityRes.status === 'fulfilled') {
      setIdentity(identityRes.value)
    }
  }, [])

  const refreshUsage = useCallback(async () => {
    try {
      setUsageStats(await getUsageStats())
    } catch {
      /* ignore */
    }
  }, [])

  const refreshPendingApprovals = useCallback(async () => {
    try {
      const data = await listPendingApprovals(currentChatId)
      setPendingApprovals(Array.isArray(data?.pending) ? data.pending : [])
    } catch {
      setPendingApprovals([])
    }
  }, [currentChatId])

  const refreshSettings = useCallback(async () => {
    // Independent Settings fetches — fan out instead of waiting one-by-one.
    await Promise.allSettled([
      refreshStoragePath(),
      refreshModelSetting(),
      refreshGoogleAuth(),
      refreshRuntime(),
      refreshLocalModels(),
      refreshControlPlane(),
      refreshMemoryExtras(),
    ])
  }, [refreshStoragePath, refreshModelSetting, refreshGoogleAuth, refreshRuntime, refreshLocalModels, refreshControlPlane, refreshMemoryExtras])

  useEffect(() => {
    activeRunsRef.current = activeRuns
  }, [activeRuns])

  const stopEverything = useCallback(async () => {
    voiceRef.current?.stop('client')
    abortRef.current?.abort()
    // Clear the composer stop state immediately — local model turns can sit in
    // "Thinking…" for a long time before the first SSE chunk, and abort alone
    // does not always unwind the UI until the server thread finishes.
    sendGenRef.current += 1
    sendingRef.current = false
    sendingChatIdRef.current = null
    streamPhaseRef.current = StreamPhase.DONE
    screenshotPendingRef.current = {}
    setSendingChatId(null)
    setSending(false)
    setLiveReply(null)
    setStreamTimeline([])
    setStreamTraceOpen(false)
    const ids = new Set()
    if (lastRunIdRef.current) ids.add(lastRunIdRef.current)
    for (const r of activeRunsRef.current || []) {
      const id = r?.run_id || r?.id
      if (id) ids.add(id)
    }
    await Promise.all([...ids].map((id) => stopActiveRun(id).catch(() => {})))
  }, [])

  useEffect(() => {
    const live = voiceRef.current
    if (!live?.chatId || !currentChatId) return
    if (live.chatId !== currentChatId) live.stop('chat-change')
  }, [currentChatId])

  const requestComposerSuggestion = useCallback(async (chatId) => {
    if (!composerPredictionsOn || !chatId) {
      setComposerSuggestion('')
      return
    }
    const typed = String(chatInputRef.current?.value || '').trim()
    if (typed) {
      setComposerSuggestion('')
      return
    }
    const gen = ++composerSuggestGenRef.current
    try {
      const data = await predictNextMessage(chatId, '')
      if (gen !== composerSuggestGenRef.current) return
      if (String(chatInputRef.current?.value || '').trim()) {
        setComposerSuggestion('')
        return
      }
      const text = String(data?.suggestion || '').trim()
      setComposerSuggestion(text)
    } catch {
      if (gen === composerSuggestGenRef.current) setComposerSuggestion('')
    }
  }, [composerPredictionsOn])

  const acceptComposerSuggestion = useCallback(() => {
    const text = String(composerSuggestion || '').trim()
    if (!text) return
    setInput(text)
    setComposerSuggestion('')
    requestAnimationFrame(() => {
      const node = chatInputRef.current
      if (!node) return
      node.focus()
      const caret = text.length
      node.selectionStart = caret
      node.selectionEnd = caret
    })
  }, [composerSuggestion])

  const selectChat = useCallback(async (chatId) => {
    try {
      // Hang up voice on switch. Do not abort a text turn — stream UI is scoped
      // to sendingChatId so another chat never shows that in-progress reply.
      voiceRef.current?.stop('chat-change')
      composerSuggestGenRef.current += 1
      setComposerSuggestion('')
      await setCurrentChat(chatId)
      setCurrentChatIdState(chatId)
      setTranscriptFrom(null)
      const [msgsRes, ratedRes, metaRes] = await Promise.allSettled([
        readChatLog(chatId),
        listChatReactions(chatId),
        getChatMeta(chatId),
      ])
      if (msgsRes.status === 'fulfilled') {
        setMessages(msgsRes.value || [])
      } else {
        setMessages([])
      }
      if (sendingRef.current && sendingChatIdRef.current === chatId) {
        const partial = streamPrometheusStripRef.current
        setLiveReply(partial ? stripPrometheusFileFencesForDisplay(partial) : '')
      } else {
        setLiveReply(null)
      }
      if (ratedRes.status === 'fulfilled') {
        const rated = ratedRes.value
        setMessageVotes(rated?.votes && typeof rated.votes === 'object' ? rated.votes : {})
      } else {
        setMessageVotes({})
      }
      if (metaRes.status === 'fulfilled') {
        const meta = metaRes.value
        setChatMeta(meta)
        setLivePlan(Array.isArray(meta?.plan) && meta.plan.length ? meta.plan : [])
      } else {
        setChatMeta(null)
        setLivePlan([])
      }
    } catch (e) {
      console.error(e)
    }
  }, [])

  useEffect(() => {
    refreshLocalModels()
  }, [refreshLocalModels])

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      await initApiAuth()
      if (cancelled) return
      // QA-17: on a cold start the sidecar can still be booting. Wait for runtime settings
      // so the model picker and key status don't stick to the defaults.
      for (let i = 0; i < 20 && !cancelled; i += 1) {
        try {
          const rt = await getRuntimeSettings()
          if (rt?.provider) break
        } catch {
          /* backend still starting */
        }
        await new Promise((r) => setTimeout(r, 1500))
        await initApiAuth()
      }
      if (cancelled) return
      await refreshRuntime()
      if (cancelled) return
      try {
        if (!workspaceClearedRef.current) {
          const ws = await getWorkspaceStatus()
          if (ws?.linked) {
            setWorkspaceDiskPath(ws.path || '')
            const listed = await listWorkspaceFiles()
            if (!cancelled && listed?.ok && Array.isArray(listed.paths) && listed.paths.length) {
              setWorkspaceRelPaths(listed.paths)
              try {
                sessionStorage.setItem('prometheus-workspace-paths', JSON.stringify(listed.paths))
              } catch {
                /* ignore */
              }
              if (ws.label) {
                setWorkspaceLocalLabel((prev) => prev || ws.label)
                try {
                  sessionStorage.setItem('prometheus-workspace-local-label', ws.label)
                } catch {
                  /* ignore */
                }
              }
            }
          }
        }
      } catch {
        /* token or sidecar not ready */
      }
      if (cancelled) return
      refreshChatList()
      try {
        const id = await getCurrentChatId()
        if (cancelled) return
        setCurrentChatIdState(id)
        if (id) await selectChat(id)
      } catch {
        if (!cancelled) setCurrentChatIdState(null)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [refreshChatList, selectChat, refreshRuntime])

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      await initApiAuth()
      if (cancelled) return
      refreshControlPlane()
      refreshMemoryExtras()
      const locationStamp = homeLocationSaveRef.current
      let saved = ''
      try {
        const profile = await getUserProfile()
        if (cancelled || locationStamp !== homeLocationSaveRef.current) return
        saved = String(profile?.demographics?.location || '').trim()
        setHomeLocation(saved)
      } catch {
        if (cancelled || locationStamp !== homeLocationSaveRef.current) return
      }
      const coords = await readDeviceCoordinates()
      if (cancelled || !coords || locationStamp !== homeLocationSaveRef.current) return
      let data
      try {
        data = await getWeatherAt(
          coords.latitude,
          coords.longitude,
          prefersFahrenheit() ? 'fahrenheit' : 'celsius',
        )
      } catch {
        return
      }
      if (cancelled || locationStamp !== homeLocationSaveRef.current) return
      const place = String(data?.brief?.place || '').trim()
      if (!place || !data?.brief?.ok) return
      if (place !== saved) seededWeatherPlace.current = place
      setHomeWeather(data.brief)
      homeLocationSaveRef.current += 1
      setHomeLocation(place)
      if (place === saved) return
      try {
        const profile = await getUserProfile()
        if (cancelled) return
        await saveUserProfile(profileWithLocation(profile, place))
      } catch {
        /* the home line still uses the detected place */
      }
    })()
    return () => {
      cancelled = true
    }
  }, [refreshControlPlane, refreshMemoryExtras])

  useEffect(() => {
    const place = homeLocation.trim()
    if (!place) {
      setHomeWeather(null)
      return undefined
    }
    if (seededWeatherPlace.current === place) {
      seededWeatherPlace.current = ''
      return undefined
    }
    let cancelled = false
    setHomeWeather({ loading: true, place })
    getWeather(place, prefersFahrenheit() ? 'fahrenheit' : 'celsius')
      .then((data) => {
        if (!cancelled) setHomeWeather(data?.brief || { ok: false, place })
      })
      .catch(() => {
        if (!cancelled) setHomeWeather({ ok: false, place })
      })
    return () => {
      cancelled = true
    }
  }, [homeLocation])

  useEffect(() => {
    return attachRunListPoll({
      workspaceFileRun,
      tick: () => {
        if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
        refreshControlPlane()
        if (sending) refreshChatList()
      },
    })
  }, [sending, workspaceFileRun, refreshControlPlane, refreshChatList])

  useEffect(() => {
    if (panel === ShellPanel.SETTINGS) refreshSettings()
  }, [panel, refreshSettings])

  useEffect(() => {
    const busy = localModelJobIsBusy(localJob?.status)
    const watchLocal = modelProvider === 'local'
    if (panel !== ShellPanel.SETTINGS && !busy && !watchLocal) return undefined
    let cancelled = false
    const pull = async () => {
      try {
        const job = await getLocalModelJob()
        if (cancelled) return
        // Don't resurrect a finished remove as a download bar from a stale poll.
        setLocalJob((prev) => {
          const prevStatus = parseLocalModelJobStatus(prev?.status)
          const nextStatus = parseLocalModelJobStatus(job?.status)
          if (
            prevStatus === LocalModelJobStatus.REMOVING &&
            (nextStatus === LocalModelJobStatus.IDLE || nextStatus === LocalModelJobStatus.READY)
          ) {
            return applyLocalModelJob(job, LocalModelJobStatus.IDLE, {
              message: '',
              received: 0,
              total: 0,
              progress: 0,
            })
          }
          if (
            prevStatus === LocalModelJobStatus.IDLE &&
            nextStatus === LocalModelJobStatus.READY &&
            !job?.model_id
          ) {
            return applyLocalModelJob(job, LocalModelJobStatus.IDLE, {
              message: '',
              received: 0,
              total: 0,
            })
          }
          return job ? { ...job, status: nextStatus } : job
        })
        if (job?.runtime) {
          setLocalModelsInfo((prev) => (prev ? { ...prev, runtime: job.runtime, job } : prev))
        }
        if (localModelJobIsTerminal(job?.status)) {
          refreshLocalModels()
          refreshModelSetting()
        }
      } catch {
        /* ignore */
      }
    }
    pull()
    const t = setInterval(pull, busy || watchLocal ? 800 : 4000)
    return () => {
      cancelled = true
      clearInterval(t)
    }
  }, [panel, localJob?.status, modelProvider, refreshLocalModels, refreshModelSetting])

  // Warm-load weights when Local is selected so the header shows Loading… then ready.
  useEffect(() => {
    if (modelProvider !== 'local' || !localModelId) return undefined
    const entry = (localModelsInfo?.catalog || []).find((m) => m.id === localModelId)
    const runtimeReady = !!(localModelsInfo?.runtime?.ready && localModelsInfo?.loaded_model_id === localModelId)
    if (!entry?.installed || entry.loaded || runtimeReady) {
      if (runtimeReady || entry?.loaded) localWarmKeyRef.current = localModelId
      return undefined
    }
    if (
      parseLocalModelJobStatus(localJob?.status) === LocalModelJobStatus.DOWNLOADING ||
      parseLocalModelJobStatus(localJob?.status) === LocalModelJobStatus.LOADING
    ) {
      return undefined
    }
    if (
      parseLocalModelJobStatus(localJob?.status) === LocalModelJobStatus.ERROR &&
      localJob?.model_id === localModelId
    ) {
      return undefined
    }
    if (localWarmKeyRef.current === `try:${localModelId}`) return undefined
    localWarmKeyRef.current = `try:${localModelId}`
    let cancelled = false
    ;(async () => {
      setLocalJob((prev) =>
        applyLocalModelJob(prev, LocalModelJobStatus.LOADING, {
          progress: 0,
          model_id: localModelId,
          message: 'Loading model weights into memory…',
        }),
      )
      try {
        await loadLocalModel(localModelId)
        if (cancelled) return
        localWarmKeyRef.current = localModelId
        setLocalJob((prev) =>
          applyLocalModelJob(prev, LocalModelJobStatus.READY, {
            model_id: localModelId,
            message: 'Model ready',
          }),
        )
        refreshLocalModels()
      } catch (err) {
        if (cancelled) return
        setLocalJob((prev) =>
          applyLocalModelJob(prev, LocalModelJobStatus.ERROR, {
            model_id: localModelId,
            error: err?.message || 'Could not load model.',
            message: err?.message || 'Could not load model.',
          }),
        )
      }
    })()
    return () => {
      cancelled = true
    }
  }, [
    modelProvider,
    localModelId,
    localModelsInfo?.catalog,
    localModelsInfo?.runtime?.ready,
    localModelsInfo?.loaded_model_id,
    localJob?.status,
    localJob?.model_id,
    refreshLocalModels,
  ])

  useEffect(() => {
    refreshPendingApprovals()
    refreshBookmarks()
    refreshUsage()
    const t = setInterval(() => {
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
      refreshPendingApprovals()
      refreshUsage()
    }, sending ? 8000 : 30000)
    return () => clearInterval(t)
  }, [sending, refreshPendingApprovals, refreshBookmarks, refreshUsage])

  useEffect(() => {
    applyThemeToDocument(activeThemeId)
    syncThemedLogo(activeThemeId)
  }, [activeThemeId])

  useEffect(() => {
    storeThemeChoice(themeChoice)
    if (themeChoice !== SYSTEM_THEME_ID) return undefined
    let mq
    try {
      mq = window.matchMedia('(prefers-color-scheme: dark)')
    } catch {
      return undefined
    }
    const onChange = (e) => setPrefersDark(e.matches)
    setPrefersDark(mq.matches)
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [themeChoice])

  useEffect(() => {
    try {
      localStorage.setItem(CODING_MODE_KEY, codingModeEnabled ? '1' : '0')
    } catch {
      /* ignore */
    }
  }, [codingModeEnabled])

  useEffect(() => {
    if (!codingModeEnabled) {
      setFilePreview(null)
      setPendingWorkspaceEdits(null)
    }
  }, [codingModeEnabled])

  useEffect(() => {
    if (!codingModeEnabled || !workspaceLocalLabel?.trim()) return
    let cancelled = false
    ;(async () => {
      try {
        const rec = await loadProjectRootHandleRecord()
        if (cancelled || !rec?.handle || rec.rootLabel !== workspaceLocalLabel.trim()) return
        if (rec.handle.kind !== 'directory') return
        if (!(await ensureDirectoryReadPermission(rec.handle))) return
        projectRootHandleRef.current = rec.handle
      } catch {
        /* ignore */
      }
    })()
    return () => {
      cancelled = true
    }
  }, [codingModeEnabled, workspaceLocalLabel])

  const resolveWorkspaceFileBase = useCallback(async (relPath) => {
    try {
      const disk = await readWorkspaceFile(relPath)
      if (disk?.ok && disk.content) return disk.content
    } catch {
      /* fall through to browser handle / cache */
    }
    let h = projectRootHandleRef.current
    if (!h) {
      try {
        const rec = await loadProjectRootHandleRecord()
        if (
          rec?.handle?.kind === 'directory' &&
          rec.rootLabel === workspaceLocalLabel.trim() &&
          (await ensureDirectoryReadPermission(rec.handle))
        ) {
          projectRootHandleRef.current = rec.handle
          h = rec.handle
        }
      } catch {
        /* ignore */
      }
    }
    if (h) {
      const t = await readProjectFileText(h, relPath)
      if (t) return t
    }
    const label = workspaceLocalLabel.trim()
    if (!label) return ''
    return (await getPreviewFileText(label, relPath)) || ''
  }, [workspaceLocalLabel])

  const saveProjectFile = useCallback(
    async (relPath, text, options = {}) => {
      const skipUndoRecord = !!options.skipUndoRecord
      if (isProjectImagePath(relPath)) {
        return { ok: false, error: 'Image previews are read-only.' }
      }
      let beforeSnapshot = ''
      if (!skipUndoRecord) {
        try {
          beforeSnapshot = await resolveWorkspaceFileBase(relPath)
        } catch {
          beforeSnapshot = ''
        }
      }
      const str = typeof text === 'string' ? text : String(text ?? '')
      const noteSaved = async (source) => {
        setOpenTabs((tabs) => markSaved(tabs, relPath, str))
        setOpenTabs((tabs) =>
          upsertTab(tabs, {
            relPath: normalizeRelPath(relPath),
            body: str,
            draft: str,
            source,
          }),
        )
        const wl = workspaceLocalLabel.trim()
        const rel = String(relPath || '').replace(/\\/g, '/')
        if (rel) {
          setWorkspaceRelPaths((prev) => {
            if (prev.includes(rel)) return prev
            const next = [...prev, rel]
            try {
              sessionStorage.setItem('prometheus-workspace-paths', JSON.stringify(next))
            } catch {
              /* ignore */
            }
            return next
          })
          workspaceTreeStampRef.current = ''
        }
        if (!skipUndoRecord && wl) {
          const recorded = await recordWorkspaceUndoIfChanged(wl, relPath, beforeSnapshot, str)
          if (recorded) setWorkspaceUndoTick((t) => t + 1)
        }
      }

      if (preferBackendWorkspaceWrite(workspaceDiskPath)) {
        if (workspaceDiskPath) {
          const linked = await ensureWorkspaceLinked(workspaceDiskPath)
          if (!linked.ok) return { ...linked, ok: false, save_kind: linked.save_kind || 'failed' }
        }
        try {
          const disk = await writeWorkspaceFile(relPath, str)
          if (saveResultKind('backend', disk) === 'durable_disk_write') {
            await noteSaved('disk')
            return { ok: true, save_kind: 'durable_disk_write' }
          }
          if (workspaceSaveKind(disk) === 'conflict') {
            setOpenTabs((tabs) => markConflict(tabs, relPath))
            return {
              ok: false,
              save_kind: 'conflict',
              error: disk?.error || 'The file on disk does not match this edit.',
            }
          }
          if (!localFallbackAllowed(disk)) {
            return {
              ok: false,
              save_kind: workspaceSaveKind(disk),
              error: disk?.error || 'That write is blocked.',
            }
          }
          if (preferBackendWorkspaceWrite(workspaceDiskPath) && isDesktopShell()) {
            return {
              ok: false,
              save_kind: 'failed',
              error: workspaceWriteErrorMessage(disk, workspaceDiskPath),
            }
          }
        } catch (error) {
          if (isDesktopShell()) {
            return {
              ok: false,
              save_kind: 'failed',
              error: workspaceWriteErrorMessage(error, workspaceDiskPath),
            }
          }
        }
      } else {
        try {
          const disk = await writeWorkspaceFile(relPath, str)
          if (saveResultKind('backend', disk) === 'durable_disk_write') {
            await noteSaved('disk')
            return { ok: true, save_kind: 'durable_disk_write' }
          }
          if (workspaceSaveKind(disk) === 'conflict') {
            setOpenTabs((tabs) => markConflict(tabs, relPath))
            return {
              ok: false,
              save_kind: 'conflict',
              error: disk?.error || 'The file on disk does not match this edit.',
            }
          }
          if (!localFallbackAllowed(disk)) {
            return {
              ok: false,
              save_kind: workspaceSaveKind(disk) === 'conflict' ? 'conflict' : 'failed',
              error: disk?.error || 'That write is blocked.',
            }
          }
        } catch {
          /* fall through */
        }
      }

      let h = projectRootHandleRef.current
      if (!h) {
        try {
          const rec = await loadProjectRootHandleRecord()
          if (rec?.handle?.kind === 'directory' && rec.rootLabel === workspaceLocalLabel.trim()) {
            if (await ensureDirectoryReadWritePermission(rec.handle)) {
              projectRootHandleRef.current = rec.handle
              h = rec.handle
            }
          }
        } catch {
          /* ignore */
        }
      }
      if (h) {
        if (!(await ensureDirectoryReadWritePermission(h))) {
          return {
            ok: false,
            save_kind: 'failed',
            error: 'Allow read & write access for this folder when the browser prompts.',
          }
        }
        const r = await writeProjectFileText(h, relPath, str)
        const kind = saveResultKind('handle', r)
        if (kind === 'browser_handle_write') {
          await noteSaved('handle')
          return { ...r, ok: true, save_kind: 'browser_handle_write' }
        }
        return {
          ...r,
          ok: false,
          save_kind: 'failed',
          error: r?.error || 'Could not write the file with the browser folder handle.',
        }
      }
      const label = workspaceLocalLabel.trim()
      if (!label) return { ok: false, save_kind: 'failed', error: 'No project linked.' }
      const okCache = await putPreviewFileText(label, relPath, str)
      if (okCache) {
        await noteSaved('cache')
        return { ok: true, cacheOnly: true, save_kind: 'preview_only' }
      }
      return { ok: false, save_kind: 'failed', error: 'Could not update cached copy.' }
    },
    [workspaceLocalLabel, workspaceDiskPath, resolveWorkspaceFileBase],
  )

  const acceptEditorHunk = useCallback((relPath, nextDraft, proposedContent) => {
    setOpenTabs((tabs) => upsertTabContent(tabs, relPath, nextDraft))
    if (proposedContent == null) return
    setPendingWorkspaceEdits((session) => {
      if (!session?.files?.length) return session
      const files = session.files.map((file) =>
        normalizeRelPath(file.path) === normalizeRelPath(relPath)
          ? { ...file, content: proposedContent }
          : file,
      )
      return { ...session, files }
    })
  }, [])

  const rejectEditorHunk = useCallback((relPath, _draft, nextProposed) => {
    if (nextProposed == null) {
      setWorkspaceReviewHiddenPaths((paths) => new Set(paths).add(normalizeRelPath(relPath)))
      return
    }
    setPendingWorkspaceEdits((session) => {
      if (!session?.files?.length) return session
      const files = session.files.map((file) =>
        normalizeRelPath(file.path) === normalizeRelPath(relPath)
          ? { ...file, content: nextProposed }
          : file,
      )
      return { ...session, files }
    })
  }, [])

  const acceptEditorFile = useCallback(
    async (relPath, content) => {
      const saved = await saveProjectFile(relPath, content)
      if (!saved?.ok) {
        setAppNotice(saved?.error || `Could not apply ${relPath}`)
        return
      }
      setWorkspaceReviewHiddenPaths((paths) => new Set(paths).add(normalizeRelPath(relPath)))
    },
    [saveProjectFile],
  )

  const rejectEditorFile = useCallback((relPath) => {
    setWorkspaceReviewHiddenPaths((paths) => new Set(paths).add(normalizeRelPath(relPath)))
  }, [])

  const runOpenWorkspaceFile = useCallback(async (relPath) => {
    const path = String(relPath || '').replace(/\\/g, '/')
    terminalRef.current?.prepareRun?.(path ? `Run ${path}` : 'Run')
    workspaceFileRunCount.current += 1
    setWorkspaceFileRun(true)
    try {
      const r = await runWorkspaceFile(path, 120)
      terminalRef.current?.finishRun?.(r)
      return r
    } catch (e) {
      const r = { ok: false, error: e?.message || String(e) }
      terminalRef.current?.finishRun?.(r)
      return r
    } finally {
      workspaceFileRunCount.current = Math.max(0, workspaceFileRunCount.current - 1)
      setWorkspaceFileRun(workspaceFileRunCount.current > 0)
      if (workspaceFileRunCount.current === 0) refreshControlPlane()
    }
  }, [refreshControlPlane])

  const restoreCheckpointById = useCallback(async (checkpointId) => {
    const r = await restoreCheckpoint(checkpointId)
    if (!r?.ok) {
      setAppNotice(r?.error || 'Could not restore checkpoint.')
      return false
    }
    await refreshControlPlane()
    const files = Array.isArray(r.restored) ? r.restored.filter(Boolean).join(', ') : r.restored || ''
    setAppNotice(files ? `Restored checkpoint files: ${files}` : `Restored checkpoint ${r.id || checkpointId}.`)
    return true
  }, [refreshControlPlane])

  const latestRestorableCheckpoint = useMemo(
    () =>
      checkpoints.find((c) => c?.kind === 'workspace_write' || c?.kind === 'overlay_turn') || null,
    [checkpoints],
  )

  const applyWorkspaceUndo = useCallback(async () => {
    const label = workspaceLocalLabel.trim()
    if (!label) return
    const peek = await peekWorkspaceUndo(label)
    if (!peek?.deltas?.length) return
    const results = new Map()
    for (const d of peek.deltas) {
      const r = await saveProjectFile(d.relPath, d.content, { skipUndoRecord: true })
      if (!r?.ok) {
        setAppNotice(r?.error || 'Could not undo one or more files.')
        return
      }
      results.set(d.relPath, r)
    }
    await finalizeWorkspaceUndoPop(label)
    setFilePreview((p) => {
      if (!p) return p
      const d = peek.deltas.find((x) => x.relPath === p.relPath)
      if (!d) return p
      const r = results.get(d.relPath)
      return { ...p, body: d.content, source: r?.cacheOnly ? 'cache' : 'handle' }
    })
    setWorkspaceUndoTick((t) => t + 1)
  }, [workspaceLocalLabel, saveProjectFile, workspaceUndoUi.canUndo])

  const applyWorkspaceRedo = useCallback(async () => {
    const label = workspaceLocalLabel.trim()
    if (!label) return
    const peek = await peekWorkspaceRedo(label)
    if (!peek?.deltas?.length) return
    const results = new Map()
    for (const d of peek.deltas) {
      const r = await saveProjectFile(d.relPath, d.content, { skipUndoRecord: true })
      if (!r?.ok) {
        setAppNotice(r?.error || 'Could not re-apply one or more files.')
        return
      }
      results.set(d.relPath, r)
    }
    await finalizeWorkspaceRedoPop(label)
    setFilePreview((p) => {
      if (!p) return p
      const d = peek.deltas.find((x) => x.relPath === p.relPath)
      if (!d) return p
      const r = results.get(d.relPath)
      return { ...p, body: d.content, source: r?.cacheOnly ? 'cache' : 'handle' }
    })
    setWorkspaceUndoTick((t) => t + 1)
  }, [workspaceLocalLabel, saveProjectFile])

  useEffect(() => {
    let cancelled = false
    const label = workspaceLocalLabel.trim()
    if (!label || !codingModeEnabled) {
      setWorkspaceUndoUi({ canUndo: false, canRedo: false })
      return
    }
    workspaceUndoStatus(label).then((s) => {
      if (!cancelled) setWorkspaceUndoUi(s)
    })
    return () => {
      cancelled = true
    }
  }, [workspaceLocalLabel, codingModeEnabled, workspaceUndoTick])

  const openProjectFile = useCallback(
    async (relPath) => {
      if (!codingModeEnabled || !workspaceLocalLabel?.trim() || !relPath) return
      setPanel(ShellPanel.CHATS)
      const title = `${workspaceLocalLabel}/${relPath.replace(/\\/g, '/')}`
      const isImage = isProjectImagePath(relPath)
      setFilePreview({
        relPath,
        title,
        kind: isImage ? 'image' : 'text',
        imageUrl: null,
        body: '',
        loading: true,
        error: null,
        source: null,
      })
      if (workspaceFileKind(relPath) !== 'text') {
        try {
          const remote = await readWorkspaceFile(relPath)
          const partial = tabPartialFromWorkspaceRead(relPath, remote)
          if (partial) {
            setFilePreview({ title, ...partial })
            return
          }
        } catch {
          /* Fall through to the folder handle when the API has no copy. */
        }
      }
      try {
        let h = projectRootHandleRef.current
        if (!h) {
          try {
            const rec = await loadProjectRootHandleRecord()
            if (
              rec?.handle?.kind === 'directory' &&
              rec.rootLabel === workspaceLocalLabel.trim() &&
              (await ensureDirectoryReadPermission(rec.handle))
            ) {
              projectRootHandleRef.current = rec.handle
              h = rec.handle
            }
          } catch {
            /* ignore */
          }
        }
        if (isImage) {
          let imageUrl = null
          let source = null
          if (h) {
            imageUrl = await readProjectFileAsDataUrl(h, relPath)
            if (imageUrl) source = 'handle'
          }
          if (!imageUrl) {
            imageUrl = await getPreviewImageDataUrl(workspaceLocalLabel, relPath)
            if (imageUrl) source = 'cache'
          }
          if (!imageUrl) {
            setFilePreview({
              relPath,
              title,
              kind: 'image',
              imageUrl: null,
              body: '',
              loading: false,
              error:
                'Could not load this image. Allow folder access if prompted, or re-import the project so previews are cached.',
              source: null,
            })
            return
          }
          setFilePreview({ relPath, title, kind: 'image', imageUrl, body: '', loading: false, error: null, source })
          return
        }
        let disk = null
        let diskSource = null
        if (h) {
          disk = await readProjectFileText(h, relPath)
          if (disk != null) diskSource = 'handle'
        }
        if (disk == null) {
          try {
            const remote = await readWorkspaceFile(relPath)
            if (remote?.ok && remote.content != null) {
              disk = remote.content
              diskSource = 'workspace'
            }
          } catch {
            /* ignore */
          }
        }
        const cache = await getPreviewFileText(workspaceLocalLabel, relPath)
        const chosen = tabFromDiskAndCache(relPath, disk, cache)
        if (chosen && disk != null && cache == null && diskSource) chosen.source = diskSource
        if (!chosen) {
          setFilePreview({
            relPath,
            title,
            kind: 'text',
            imageUrl: null,
            body: '',
            loading: false,
            error:
              'Could not read this file. Allow folder access if the browser asks, or re-import the project folder so previews are cached. Binary or unsupported types may not display as text.',
            source: null,
          })
          return
        }
        setFilePreview({ title, ...chosen })
      } catch (e) {
        setFilePreview({
          relPath,
          title,
          kind: isProjectImagePath(relPath) ? 'image' : 'text',
          imageUrl: null,
          body: '',
          loading: false,
          error: e?.message || 'Could not open file.',
          source: null,
        })
      }
    },
    [codingModeEnabled, workspaceLocalLabel, setPanel],
  )

  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    const connected = params.get('google_connected')
    const err = params.get('google_auth_error')
    if (connected === '1' || err) {
      setPanel(ShellPanel.SETTINGS)
      if (connected === '1') refreshGoogleAuth()
      if (err) setAppNotice(`Google sign-in failed: ${err}`)
      params.delete('google_connected')
      params.delete('google_auth_error')
      const q = params.toString()
      const next = `${window.location.pathname}${q ? `?${q}` : ''}${window.location.hash || ''}`
      window.history.replaceState({}, '', next)
    }
  }, [refreshGoogleAuth])

  useEffect(() => {
    const current = (window.location.pathname || '/').replace(/\/+$/, '') || '/'
    const known =
      current === '/' ||
      current === '/settings' ||
      current === '/activity' ||
      current === '/usage' ||
      current === '/plugins' ||
      current === '/personal' ||
      current.endsWith('/settings') ||
      current.endsWith('/activity') ||
      current.endsWith('/usage') ||
      current.endsWith('/plugins') ||
      current.endsWith('/personal')
    if (!known) return
    const desired = shellPanelPath(panel)
    if (current === desired) return
    const params = new URLSearchParams(window.location.search)
    const q = params.toString()
    const next = `${desired}${q ? `?${q}` : ''}${window.location.hash || ''}`
    window.history.replaceState({}, '', next)
  }, [panel])

  // Show Thinking when this view owns the in-flight turn, including the first
  // message before a chat id is assigned (sendingChatId may still be null).
  const streamActiveHere = Boolean(
    sending && (!sendingChatId || !currentChatId || sendingChatId === currentChatId),
  )
  const chatWelcomeOpen = messages.length === 0 && !streamActiveHere

  useEffect(() => {
    const scroller = messagesEndRef.current?.parentElement
    if (!scroller) return
    scroller.scrollTop = chatWelcomeOpen ? 0 : scroller.scrollHeight
    chatPinnedRef.current = !chatWelcomeOpen
  }, [messages.length, streamTimeline.length, chatWelcomeOpen, panel, codingModeEnabled])

  useEffect(() => {
    const scroller = messagesEndRef.current?.parentElement
    if (!scroller || typeof ResizeObserver === 'undefined') return undefined
    const observer = new ResizeObserver(() => {
      if (chatPinnedRef.current) scroller.scrollTop = scroller.scrollHeight
    })
    observer.observe(scroller)
    return () => observer.disconnect()
  }, [panel, codingModeEnabled])

  useEffect(() => {
    if (!liveReply || !chatPinnedRef.current) return
    const scroller = messagesEndRef.current?.parentElement
    if (scroller) scroller.scrollTop = scroller.scrollHeight
  }, [liveReply])

  useEffect(() => {
    let ws
    let cancelled = false
    ;(async () => {
      await initApiAuth()
      if (cancelled) return
      const url = agentStepsWsUrl()
      ws = new WebSocket(url)
      const bind = (socket) => {
        socket.onmessage = (e) => {
          try {
            const p = JSON.parse(e.data)
            if (p.screenshot == null || p.screenshot === '') return
            if (isTerminalStreamPhase(streamPhaseRef.current)) return
            if (p.chat_id && currentChatIdRef.current && p.chat_id !== currentChatIdRef.current) return
            if (p.run_id && lastRunIdRef.current && p.run_id !== lastRunIdRef.current) return
            const step = p.step
            if (!lastRunIdRef.current && p.screenshot) {
              if (isTerminalStreamPhase(streamPhaseRef.current)) return
              rememberPendingShot(screenshotPendingRef.current, step, p.screenshot)
              return
            }
            setStreamTimeline((prev) => {
              if (isTerminalStreamPhase(streamPhaseRef.current)) return prev
              const i = prev.findIndex((x) => x.kind === 'step' && x.step === step)
              if (i >= 0) return attachTimelineShot(prev, i, p.screenshot)
              rememberPendingShot(screenshotPendingRef.current, step, p.screenshot)
              return prev
            })
          } catch {
            /* ignore */
          }
        }
        socket.onclose = () => {
          if (cancelled) return
          setTimeout(() => {
            if (cancelled) return
            try {
              const next = new WebSocket(url)
              bind(next)
              wsRef.current = next
            } catch {
              /* ignore */
            }
          }, 1500)
        }
      }
      bind(ws)
      wsRef.current = ws
    })()
    return () => {
      cancelled = true
      try {
        (wsRef.current || ws)?.close()
      } catch {
        /* ignore */
      }
      wsRef.current = null
    }
  }, [])

  const handleStorageChange = async () => {
    const path = prompt('Enter folder path for chat storage:', storagePath)
    if (path == null || path === '') return
    try {
      await setChatsStoragePath(path)
      setStoragePath(path)
      refreshChatList()
    } catch (err) {
      setAppNotice(err?.message || 'Could not change storage location.')
    }
  }

  const applyGeneration = async ({ effort, fast }) => {
    try {
      const data = await setModelGeneration({ effort, fast })
      if (data?.effort != null) setModelEffort(data.effort)
      if (data?.fast != null) setModelFast(!!data.fast)
      if (data?.capabilities) setModelCapabilities(data.capabilities)
    } catch (err) {
      setAppNotice(err?.message || 'Could not save thinking effort.')
    }
  }

  const persistProviderChoice = async (provider, localModelIdArg = null) => {
    const chatId = currentChatIdRef.current || currentChatId || null
    if (chatId) {
      // Mid-conversation: block in-flight tools and persist text+artifact handoff.
      return switchModelSetting(provider, {
        chatId,
        localModelId: localModelIdArg,
      })
    }
    await setModelSetting(provider, localModelIdArg)
    return null
  }

  const applyModelChoice = async (value) => {
    try {
      if (typeof value === 'string' && value.startsWith('effort:')) {
        await applyGeneration({ effort: value.slice(7) })
        return
      }
      if (value === 'fast:toggle') {
        await applyGeneration({ fast: !modelFast })
        return
      }
      if (cloudProviders.some((row) => row.id === value)) {
        // Await handoff/block check before painting — in-flight tools return 409.
        await persistProviderChoice(value)
        setModelProvider(value)
        return
      }
      const mid = value.startsWith('local:') ? value.slice(6) : localModelId
      if (!mid) return
      if (mid === 'external') {
        await persistProviderChoice('local', 'external')
        setModelProvider('local')
        setLocalModelId('external')
        localWarmKeyRef.current = ''
        refreshLocalModels()
        return
      }
      const entry = (localModelsInfo?.catalog || []).find((m) => m.id === mid)
      if (entry && !entry.installed) {
        await downloadLocalModel(mid)
        setLocalJob((prev) =>
          applyLocalModelJob(prev, LocalModelJobStatus.DOWNLOADING, {
            progress: 1,
            model_id: mid,
            message: 'Starting download…',
          }),
        )
        setLocalModelId(mid)
        setModelProvider('local')
        localWarmKeyRef.current = ''
        return
      }
      // Persist (and block if a tool/edit is live) before painting the selection.
      await persistProviderChoice('local', mid)
      setModelProvider('local')
      setLocalModelId(mid)
      localWarmKeyRef.current = ''
      if (entry && entry.installed && !entry.loaded) {
        localWarmKeyRef.current = `try:${mid}`
        setLocalJob((prev) =>
          applyLocalModelJob(prev, LocalModelJobStatus.LOADING, {
            progress: 0,
            model_id: mid,
            message: 'Loading model weights into memory…',
          }),
        )
        try {
          await loadLocalModel(mid)
          localWarmKeyRef.current = mid
          setLocalJob((prev) =>
            applyLocalModelJob(prev, LocalModelJobStatus.READY, {
              model_id: mid,
              message: 'Model ready',
            }),
          )
        } catch (loadErr) {
          setLocalJob((prev) =>
            applyLocalModelJob(prev, LocalModelJobStatus.ERROR, {
              model_id: mid,
              error: loadErr?.message || 'Could not load model.',
              message: loadErr?.message || 'Could not load model.',
            }),
          )
          throw loadErr
        }
      }
      refreshLocalModels()
    } catch (err) {
      const msg = err?.message || 'Could not save model setting.'
      setAppNotice(msg)
    }
  }

  const handleModelChange = async (e) => {
    await applyModelChoice(e.target.value)
  }

  const connectLocalServer = async () => {
    const endpoint = (localEndpointDraft || '').trim()
    if (!endpoint) {
      setLocalEndpointError('Enter a localhost URL or port (for example 11434).')
      return
    }
    setLocalEndpointBusy(true)
    setLocalEndpointError('')
    try {
      const data = await connectLocalEndpoint(endpoint, localEndpointModelDraft.trim() || null)
      setModelProvider('local')
      setLocalModelId('external')
      if (data?.endpoint?.raw != null) setLocalEndpointDraft(data.endpoint.raw)
      if (data?.endpoint?.model) setLocalEndpointModelDraft(data.endpoint.model)
      setLocalJob((prev) =>
        applyLocalModelJob(prev, LocalModelJobStatus.READY, {
          model_id: 'external',
          message: 'Local server ready',
        }),
      )
      await refreshLocalModels()
      setAppNotice('Connected to local inference server.')
    } catch (err) {
      setLocalEndpointError(err?.message || 'Could not connect to that server.')
    } finally {
      setLocalEndpointBusy(false)
    }
  }

  const disconnectLocalServer = async () => {
    setLocalEndpointBusy(true)
    setLocalEndpointError('')
    try {
      await clearLocalEndpoint()
      setLocalEndpointDraft('')
      setLocalEndpointModelDraft('')
      if (modelProvider === 'local' && localModelId === 'external') {
        setModelProvider('openai')
        setLocalModelId('')
      }
      await refreshLocalModels()
    } catch (err) {
      setLocalEndpointError(err?.message || 'Could not clear the local server.')
    } finally {
      setLocalEndpointBusy(false)
    }
  }

  const dismissSetupPrompt = () => {
    if (setupPromptBusy) return
    setSetupPromptError('')
    setSetupPromptDismissed(true)
  }

  const saveSetupKey = async (drafts) => {
    const filled = Object.fromEntries(
      Object.entries(drafts || {}).map(([key, value]) => [key, String(value || '').trim()]),
    )
    if (!Object.values(filled).some(Boolean)) return
    setSetupPromptBusy(true)
    setSetupPromptError('')
    try {
      const st = await saveApiKeys(filled)
      setKeysStatus(st)
      setKeyDrafts({})
      setEditingKeyId('')
      const provider =
        (filled.openaiApiKey && 'openai') ||
        (filled.anthropicApiKey && 'anthropic') ||
        (filled.deepseekApiKey && 'deepseek') ||
        (filled.glmApiKey && 'glm') ||
        (filled.kimiApiKey && 'kimi') ||
        'xai'
      await setModelSetting(provider)
      setModelProvider(provider)
      setSettingsNote('Keys saved on this computer.')
    } catch (err) {
      setSetupPromptError(err?.message || 'Could not save that key.')
    } finally {
      setSetupPromptBusy(false)
    }
  }

  const downloadSuggestedModel = async () => {
    const mid = localModelsInfo?.suggested_model_id
    if (!mid || setupPromptBusy) return
    setSetupPromptBusy(true)
    setSetupPromptError('')
    let started = false
    try {
      await downloadLocalModel(mid)
      started = true
      setLocalModelId(mid)
      setModelProvider('local')
      setLocalJob((prev) =>
        applyLocalModelJob(prev, LocalModelJobStatus.DOWNLOADING, {
          progress: 1,
          model_id: mid,
          message: 'Starting download…',
        }),
      )
      setSetupPromptDismissed(true)
      await setModelSetting('local', mid)
    } catch (err) {
      const message = err?.message || 'Download failed.'
      if (started) setAppNotice(message)
      else setSetupPromptError(message)
    } finally {
      setSetupPromptBusy(false)
    }
  }

  const startLocalModelDownload = async (mid) => {
    if (!mid) return
    try {
      await downloadLocalModel(mid)
      setLocalJob((prev) =>
        applyLocalModelJob(prev, LocalModelJobStatus.DOWNLOADING, {
          progress: 1,
          model_id: mid,
          message: 'Starting download…',
        }),
      )
      setLocalModelId(mid)
      setModelProvider('local')
    } catch (err) {
      setAppNotice(err?.message || 'Download failed.')
    }
  }

  const cancelLocalDownload = async () => {
    try {
      setLocalJob((prev) =>
        prev ? { ...prev, message: prev.message?.includes('Cancel') ? prev.message : 'Canceling…' } : prev,
      )
      await cancelLocalModelDownload()
      refreshLocalModels()
    } catch (err) {
      setAppNotice(err?.message || 'Could not cancel download.')
    }
  }

  const removeLocalModel = async (mid) => {
    if (!mid) return
    const entry = (localModelsInfo?.catalog || []).find((m) => m.id === mid)
    const label = entry?.name || mid
    if (!window.confirm(`Delete ${label} from this computer?`)) return
    localWarmKeyRef.current = ''
    // Clear selection first so warm-load cannot restart this model mid-delete.
    if (localModelId === mid) {
      setLocalModelId('')
      setModelProvider('openai')
    }
    setLocalJob((prev) =>
      applyLocalModelJob(prev, LocalModelJobStatus.REMOVING, {
        progress: 0,
        received: 0,
        total: 0,
        model_id: mid,
        message: `Removing ${label}…`,
      }),
    )
    try {
      const data = await deleteLocalModel(mid)
      if (data?.catalog) setLocalModelsInfo(data)
      else await refreshLocalModels()
      setLocalJob((prev) =>
        applyLocalModelJob(prev, LocalModelJobStatus.IDLE, {
          progress: 0,
          received: 0,
          total: 0,
          model_id: '',
          message: '',
        }),
      )
      await refreshModelSetting()
    } catch (err) {
      setLocalJob((prev) =>
        applyLocalModelJob(prev, LocalModelJobStatus.ERROR, {
          model_id: mid,
          error: err?.message || 'Could not delete that model.',
          message: err?.message || 'Could not delete that model.',
        }),
      )
      setAppNotice(err?.message || 'Could not delete that model.')
    }
  }

  const handleAttach = () => {
    fileInputRef.current?.click()
  }

  const onFileChange = (e) => {
    const files = Array.from(e.target.files || [])
    setAttachments((prev) => [...prev, ...files])
    e.target.value = ''
  }

  const removeAttachment = (index) => {
    setAttachments((prev) => prev.filter((_, i) => i !== index))
  }

  const upsertVoiceMessage = (id, role, content) => {
    setMessages((prev) => {
      const index = prev.findIndex((msg) => msg.id === id)
      if (index === -1) {
        return [...prev, { id, role, content, ts: Date.now() / 1000 }]
      }
      const next = prev.slice()
      next[index] = { ...next[index], content }
      return next
    })
  }

  const appendMessage = (text, isUser, files = null) => {
    const names = Array.isArray(files) ? files.map((name) => String(name || '').trim()).filter(Boolean) : []
    setMessages((prev) => [
      ...prev,
      {
        id: `${Date.now()}-${prev.length}`,
        role: isUser ? 'user' : 'assistant',
        content: text,
        ...(names.length ? { files: names } : {}),
        ts: Date.now() / 1000,
      },
    ])
  }

  const appendToolMessage = (toolUsed) => {
    setMessages((prev) => [
      ...prev,
      {
        id: `${Date.now()}-tool-${prev.length}`,
        role: 'tool',
        content: JSON.stringify(toolUsed),
        ts: Date.now() / 1000,
      },
    ])
  }

  const toggleWebSearchMode = () => {
    setWebSearchMode((m) => {
      const next = !m
      try {
        if (next) sessionStorage.setItem('prometheus-web-search-mode', '1')
        else sessionStorage.removeItem('prometheus-web-search-mode')
      } catch {
        /* ignore */
      }
      return next
    })
  }

  const persistLocalProject = (label, snapshot, relPaths = []) => {
    workspaceClearedRef.current = false
    const list = Array.isArray(relPaths) ? relPaths : []
    setWorkspaceLocalLabel(label)
    setWorkspaceRelPaths(list)
    workspaceTreeStampRef.current = ''
    if (snapshot != null) setWorkspaceSnapshot(snapshot)
    try {
      localStorage.removeItem('prometheus-workspace-folder')
      sessionStorage.removeItem('prometheus-workspace-folder')
      sessionStorage.removeItem('prometheus-coding-project-path')
      sessionStorage.removeItem('prometheus-coding-project-mode')
      sessionStorage.setItem('prometheus-workspace-local-label', label)
      sessionStorage.setItem('prometheus-workspace-paths', JSON.stringify(list))
      if (snapshot != null) sessionStorage.setItem('prometheus-workspace-snapshot', snapshot)
    } catch (e) {
      try {
        sessionStorage.removeItem('prometheus-workspace-snapshot')
      } catch {
        /* ignore */
      }
      if (e?.name === 'QuotaExceededError') {
        setAppNotice(
          'This folder snapshot is too large for browser storage. The file tree is still available; try a smaller folder if chat context looks incomplete.',
        )
      }
    }
  }

  const applyWorkspacePaths = (paths) => {
    const list = Array.isArray(paths) ? paths : []
    setWorkspaceRelPaths((prev) => {
      if (prev.length === list.length && prev.every((p, i) => p === list[i])) return prev
      return list
    })
    try {
      const raw = JSON.stringify(list)
      if (raw !== lastWorkspacePathsJson) {
        lastWorkspacePathsJson = raw
        sessionStorage.setItem('prometheus-workspace-paths', raw)
      }
    } catch {
      /* ignore */
    }
  }

  const refreshCleanEditorTabs = async () => {
    const tabs = openTabsRef.current || []
    for (const tab of tabs) {
      if (!tab?.relPath || tab.dirty || tab.loading) continue
      try {
        const remote = await readWorkspaceFile(tab.relPath)
        const disk = remote?.ok && remote.content != null ? remote.content : null
        const cache = workspaceLocalLabel.trim()
          ? await getPreviewFileText(workspaceLocalLabel, tab.relPath)
          : null
        if (disk != null && cache != null) {
          const chosen = tabFromDiskAndCache(tab.relPath, disk, cache)
          if (chosen) {
            setOpenTabs((prev) => upsertTab(prev, chosen))
            continue
          }
        }
        setOpenTabs((prev) => refreshTabFromWorkspaceRead(prev, tab.relPath, remote))
      } catch {
        /* A tab that the API cannot read stays as it was. */
      }
    }
  }

  const reloadWorkspaceTree = async () => {
    if (workspaceClearedRef.current) return
    setProjectImportBusy(true)
    try {
      await initApiAuth()
      const listed = await listWorkspaceFiles()
      if (listed?.ok && Array.isArray(listed.paths) && listed.paths.length) {
        applyWorkspacePaths(listed.paths)
        workspaceTreeStampRef.current = ''
      }
    } catch (e) {
      setAppNotice(e?.message || 'Could not load the file list.')
    } finally {
      setProjectImportBusy(false)
    }
  }

  useEffect(() => {
    if (!codingModeEnabled) return
    const watching = Boolean(workspaceDiskPath || workspaceLocalLabel.trim() || projectRootHandleRef.current)
    if (!watching) return
    let cancelled = false

    const tick = async () => {
      if (cancelled || workspaceClearedRef.current) return
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
      try {
        const st = await workspaceTreeStamp()
        if (!cancelled && st?.ok && st.stamp && st.stamp !== workspaceTreeStampRef.current) {
          workspaceTreeStampRef.current = st.stamp
          const listed = await listWorkspaceFiles()
          if (!cancelled && listed?.ok && Array.isArray(listed.paths)) {
            applyWorkspacePaths(listed.paths)
            refreshCleanEditorTabs()
          }
        }
      } catch {
        const h = projectRootHandleRef.current
        if (!h || cancelled) return
        try {
          const paths = await listTreePathsFromDirectoryHandle(h)
          if (!cancelled && paths.length) applyWorkspacePaths(paths)
        } catch {
          /* ignore */
        }
      }
    }

    tick()
    const id = window.setInterval(tick, 5000)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [codingModeEnabled, workspaceDiskPath, workspaceLocalLabel])

  const clearProjectContext = () => {
    workspaceClearedRef.current = true
    workspaceTreeStampRef.current = ''
    const label = workspaceLocalLabel.trim()
    if (label) {
      clearPreviewCacheForRoot(label).catch(() => {})
      clearWorkspaceUndo(label).catch(() => {})
    }
    projectRootHandleRef.current = null
    clearProjectRootHandleRecord().catch(() => {})
    unlinkWorkspace().catch(() => {})
    setWorkspaceDiskPath('')
    setFilePreview(null)
    setPendingWorkspaceEdits(null)
    setWorkspaceLocalLabel('')
    setWorkspaceSnapshot('')
    setWorkspaceRelPaths([])
    try {
      localStorage.removeItem('prometheus-workspace-folder')
      sessionStorage.removeItem('prometheus-workspace-folder')
      sessionStorage.removeItem('prometheus-workspace-snapshot')
      sessionStorage.removeItem('prometheus-workspace-local-label')
      sessionStorage.removeItem('prometheus-workspace-paths')
      sessionStorage.removeItem('prometheus-coding-project-path')
      sessionStorage.removeItem('prometheus-coding-project-mode')
    } catch {
      /* ignore */
    }
  }

  useEffect(() => {
    if (!workspaceSnapshot.trim() || !workspaceLocalLabel.trim()) return
    if (workspaceRelPaths.length > 0) return
    try {
      const raw = sessionStorage.getItem('prometheus-workspace-paths')
      const parsed = raw ? JSON.parse(raw) : null
      if (Array.isArray(parsed) && parsed.length > 0) return
    } catch {
      /* fall through */
    }
    const parsed = parseRelPathsFromSnapshotMarkdown(workspaceSnapshot, workspaceLocalLabel)
    if (parsed.length) {
      setWorkspaceRelPaths(parsed)
      try {
        sessionStorage.setItem('prometheus-workspace-paths', JSON.stringify(parsed))
      } catch {
        /* ignore */
      }
    }
  }, [workspaceSnapshot, workspaceLocalLabel, workspaceRelPaths.length])

  const pickLocalProjectFolder = async () => {
    if (!codingModeEnabled) return
    workspaceClearedRef.current = false
    const nativePath = await pickWorkspaceFolderNative()
    if (nativePath) {
      setProjectImportBusy(true)
      try {
        const linked = await linkWorkspace(nativePath)
        if (!linked?.ok) {
          setAppNotice(linked?.error || 'Could not link that folder.')
          return
        }
        const snap = await fetchWorkspaceSnapshot()
        let paths = Array.isArray(snap?.rel_paths) ? snap.rel_paths : []
        if (!paths.length) {
          try {
            const listed = await listWorkspaceFiles()
            if (listed?.ok && Array.isArray(listed.paths)) paths = listed.paths
          } catch {
            /* ignore */
          }
        }
        persistLocalProject(snap?.label || linked.label || 'project', snap?.snapshot || '', paths)
        setWorkspaceDiskPath(snap?.path || nativePath)
      } catch (e) {
        setAppNotice(e?.message || 'Could not open that folder.')
      } finally {
        setProjectImportBusy(false)
      }
      return
    }
    if (isDesktopShell()) return
    if (canUseDirectoryPicker()) {
      try {
        const handle = await window.showDirectoryPicker()
        const rootName = handle.name || 'project'
        projectRootHandleRef.current = handle
        setProjectImportBusy(true)
        const { snapshot, relPaths } = await buildSnapshotFromDirectoryHandle(handle, rootName)
        if (snapshot) {
          try {
            persistLocalProject(rootName, snapshot, relPaths)
          } catch {
            /* quota handled inside */
          }
        }
        saveProjectRootHandleRecord(handle, rootName).catch(() => {})
        return
      } catch (e) {
        if (e?.name === 'AbortError') return
        console.warn(e)
      } finally {
        setProjectImportBusy(false)
      }
    }
    projectRootHandleRef.current = null
    projectFolderInputRef.current?.click()
  }

  const onProjectFolderInputChange = async (e) => {
    if (!codingModeEnabled) {
      e.target.value = ''
      return
    }
    const fl = e.target.files
    e.target.value = ''
    if (!fl?.length) return
    clearProjectRootHandleRecord().catch(() => {})
    setProjectImportBusy(true)
    try {
      const { snapshot, relPaths } = await buildSnapshotFromFileList(fl)
      const root = fl[0].webkitRelativePath.split(/[/\\]/)[0] || 'project'
      projectRootHandleRef.current = null
      if (snapshot) {
        try {
          persistLocalProject(root, snapshot, relPaths)
        } catch {
          /* quota handled inside */
        }
      }
    } catch (err) {
      setAppNotice(err?.message || 'Could not read that folder.')
    } finally {
      setProjectImportBusy(false)
    }
  }

  const workspaceDisplayLabel = () => workspaceLocalLabel.trim() || ''

  const beginIntroduceWizard = async () => {
    let profile
    try {
      profile = await getUserProfile()
    } catch {
      profile = structuredClone(EMPTY_USER_PROFILE)
    }
    const total = INTRODUCE_STEP_COUNT
    const firstBody = `${formatIntroduceWelcome(total)}${formatIntroduceQuestion(0, total)}`
    const initial = { stepIndex: 0, profile }
    introduceWizardRef.current = initial
    setIntroduceWizard(initial)
    appendMessage('/introduce', true)
    appendMessage(firstBody, false)
    try {
      const cid = currentChatId || (await getCurrentChatId())
      await postSurfaceTurn({
        chatId: cid,
        userContent: '/introduce',
        assistantContent: firstBody,
        surface: 'introduce',
      })
    } catch {
      /* ignore */
    }
    refreshChatList()
  }

  const continueIntroduceWizard = async (answerRaw) => {
    const w = introduceWizardRef.current
    if (!w) return
    appendMessage(answerRaw, true)

    const step = INTRODUCE_STEPS[w.stepIndex]
    const v = normalizeProfileAnswer(answerRaw)
    const profile = structuredClone(w.profile)
    if (step.appendix) {
      if (v) {
        profile.appendix_notes = [...(profile.appendix_notes || []), v]
      }
    } else {
      setUserProfileField(profile, step.key, v)
    }

    const nextIdx = w.stepIndex + 1
    const total = INTRODUCE_STEP_COUNT
    let assistantBody = ''
    if (nextIdx >= total) {
      try {
        await saveUserProfile(profile)
        homeLocationSaveRef.current += 1
        setHomeLocation(String(profile?.demographics?.location || '').trim())
        const jsonBlock = JSON.stringify(profile, null, 2)
        assistantBody = `**Profile saved.** I'll use these answers in later chats.\n\n\`\`\`json\n${jsonBlock}\n\`\`\`\n\nSend \`/introduce\` again anytime to update them.`
        appendMessage(assistantBody, false)
      } catch (e) {
        const err = e?.message || 'Could not save profile.'
        assistantBody = `**Profile not saved:** ${err}\n\nYour answers are in this chat. Try again when the API is running, or copy the JSON below.\n\n\`\`\`json\n${JSON.stringify(profile, null, 2)}\n\`\`\``
        appendMessage(assistantBody, false)
      }
      introduceWizardRef.current = null
      setIntroduceWizard(null)
    } else {
      assistantBody = formatIntroduceQuestion(nextIdx, total)
      const next = { stepIndex: nextIdx, profile }
      introduceWizardRef.current = next
      setIntroduceWizard(next)
      appendMessage(assistantBody, false)
    }
    try {
      const cid = currentChatId || (await getCurrentChatId())
      await postSurfaceTurn({
        chatId: cid,
        userContent: answerRaw,
        assistantContent: assistantBody,
        surface: 'introduce',
      })
    } catch {
      /* ignore */
    }
    refreshChatList()
  }

  const cloudReady = cloudProviders.some((row) => keysStatus[row.keyField])
  const localSelected = modelProvider === 'local' && !!localModelId
  const localEndpointActive =
    localSelected &&
    localModelId === 'external' &&
    !!(localModelsInfo?.endpoint?.ready || localModelsInfo?.endpoint?.base_url || localModelsInfo?.endpoint?.raw)
  const localInstalled = localSelected && !!(
    localEndpointActive ||
    localModelsInfo?.loaded_model_id === localModelId ||
    (localModelsInfo?.catalog || []).some((m) => m.id === localModelId && (m.installed || m.loaded))
  )
  const localRuntimeReady = !!(
    localSelected &&
    (
      localEndpointActive ||
      localModelsInfo?.loaded_model_id === localModelId ||
      (localModelsInfo?.runtime?.ready && localModelsInfo?.loaded_model_id === localModelId) ||
      (parseLocalModelJobStatus(localJob?.status) === LocalModelJobStatus.READY &&
        localJob?.model_id === localModelId)
    )
  )
  const localModelLoading = !!(
    localSelected &&
    localInstalled &&
    !localRuntimeReady &&
    (parseLocalModelJobStatus(localJob?.status) === LocalModelJobStatus.LOADING ||
      parseLocalModelJobStatus(localModelsInfo?.runtime?.status) === LocalModelJobStatus.LOADING)
  )
  // Cloud: keys. Local: downloaded is enough to chat (server may still be loading).
  const modelReady = cloudReady || localInstalled || (localSelected && !localModelsInfo)
  const headerModelReady = modelProvider === 'local' ? localRuntimeReady : modelReady
  const setupMessage = localSelected && localModelsInfo && !localInstalled
    ? 'That model is not on this computer yet. Open Settings and download it, or connect a localhost server.'
    : 'Add an API key in Settings, download a local model, or connect a localhost server.'
  const showSetupPrompt =
    !setupPromptDismissed &&
    needsModelSetup(setupKnown ? keysStatus : null, localModelsInfo, localJob)
  const setupSurface = classifySetupSurface({
    setupKnown,
    modelReady,
    showPrompt: showSetupPrompt,
  })

  const localDisplayContext = localContextForDisplay(
    modelCapabilities?.local?.context_tokens,
    localModelsInfo?.runtime?.inference_budget || runtimeBudget,
    localModelsInfo?.suggested_context_tokens,
  )
  const modelCapsForSummary = withLocalContext(modelCapabilities, localDisplayContext)
  const titlebarModelOptions = (() => {
    const opts = cloudProviders.map((row) => ({
      value: row.id,
      label: cloudMenuLabel(row, modelCapabilities?.[row.id]?.model),
      hint: contextHint(modelCapabilities?.[row.id]?.context_tokens, keysStatus[row.keyField] ? '' : 'Needs key'),
      title: contextWindowTitle(modelCapabilities?.[row.id]?.context_tokens),
      enabled: true,
      active: modelProvider === row.id,
    }))
    const endpointConfigured = !!(localModelsInfo?.endpoint?.raw || localModelsInfo?.endpoint?.base_url)
    if (endpointConfigured || localModelId === 'external') {
      opts.push({ key: 'local-server-head', heading: true, label: 'Local server' })
      const epLabel =
        localModelsInfo?.endpoint?.model ||
        localModelsInfo?.endpoint?.base_url ||
        localModelsInfo?.endpoint?.raw ||
        'Localhost'
      opts.push({
        value: 'local:external',
        label: epLabel,
        hint: localEndpointActive ? 'Ready' : 'Saved',
        enabled: true,
        active: modelProvider === 'local' && localModelId === 'external',
      })
    }
    const installed = (localModelsInfo?.catalog || []).filter((m) => m.installed)
    if (installed.length) {
      opts.push({ key: 'local-head', heading: true, label: 'On this PC' })
      for (const m of installed) {
        const active = modelProvider === 'local' && localModelId === m.id
        const loading = active && localModelLoading
        const ready = active && localRuntimeReady
        opts.push({
          value: `local:${m.id}`,
          label: m.name,
          hint: contextHint(
            localDisplayContext,
            loading ? 'Loading…' : ready || m.loaded ? 'Ready' : m.recommended ? 'Suggested' : '',
          ),
          title: contextWindowTitle(localDisplayContext),
          enabled: true,
          active,
        })
      }
    }
    const cap = modelCapabilities?.[modelProvider] || null
    const efforts = cap?.efforts || []
    if (efforts.length || cap?.note || cap?.fast || cap?.fast_note) {
      opts.push({ key: 'effort-head', heading: true, label: 'Effort' })
      for (const effort of efforts) {
        opts.push({
          value: `effort:${effort.id}`,
          label: effort.label,
          hint: effort.id === modelEffort ? 'On' : effort.id === cap.default ? 'Default' : '',
          enabled: true,
          active: effort.id === modelEffort,
        })
      }
      if (!efforts.length && cap?.note) {
        opts.push({
          key: 'effort-none',
          label: 'Not available',
          hint: '',
          enabled: false,
        })
      }
      if (cap?.fast) {
        opts.push({
          value: 'fast:toggle',
          label: 'Fast',
          hint: modelFast ? 'On' : 'Off',
          enabled: true,
          active: modelFast,
        })
      } else if (cap?.fast_note) {
        opts.push({
          key: 'fast-unavailable',
          label: 'Fast',
          hint: 'Unavailable',
          enabled: false,
        })
      }
    }
    return opts
  })()

  const handleSend = async (opts = {}) => {
    const raw = (opts.text != null ? String(opts.text) : input).trim()
    if (newChatPendingRef.current && !opts.chatId) {
      try {
        await newChatPendingRef.current
      } catch {
        /* ignore */
      }
    }
    const setupBlocked =
      setupSurfaceBlocksSend(setupSurface) && !/^\/(help|doctor|introduce)\b/i.test(raw || '')
    const explicitWs = (opts.webSearchQuery || '').trim()
    const extraWs =
      explicitWs || (webSearchMode && raw ? raw : '')
    const filesToSend = [...attachments]
    const cSnap = workspaceSnapshot.trim()
    const projectContextActive = codingModeEnabled && cSnap.length > 0
    const paintTerminalRuns = (raw) => {
      if (!acceptTerminalRuns(streamPhaseRef.current, false)) return
      for (const rec of recordsFromTerminalPayload(raw)) {
        terminalRef.current?.prepareRun?.(rec.display || 'Run')
        terminalRef.current?.finishRun?.(rec)
      }
    }
    let terminalSteps = 0
    const codingTurnFile = () => {
      if (!filePreview) return null
      const sel = editorSelectionRef.current
      const same = sel && normalizeRelPath(sel.path) === normalizeRelPath(filePreview.relPath)
      return activeFilePayload(filePreview, {
        selection: same ? sel : null,
        openTabs: openTabsRef.current,
      })
    }
    if (setupBlocked && raw && !opts.fromQueue) {
      setInput('')
      appendMessage(setupMessage, false)
      return
    }
    if (/^\/help\s*$/i.test(raw) && filesToSend.length === 0) {
      setInput('')
      setFileMention(null)
      setAttachments([])
      appendMessage('/help', true)
      try {
        const cid = currentChatId || (await getCurrentChatId())
        const data = await postChatHelp(cid)
        const body = data?.markdown || 'No help.'
        appendMessage(body, false)
        if (!data?.server_committed) {
          try {
            await appendChatLog('user', '/help')
            await appendChatLog('assistant', body)
          } catch {
            /* ignore */
          }
        }
      } catch (e) {
        appendMessage(e?.message || 'Help failed.', false)
      }
      refreshChatList()
      return
    }
    if (/^\/stop\s*$/i.test(raw) && filesToSend.length === 0) {
      setInput('')
      await stopEverything()
      return
    }
    if (/^\/compact\s*$/i.test(raw) && filesToSend.length === 0) {
      setInput('')
      appendMessage('/compact', true)
      try {
        const cid = currentChatId || (await getCurrentChatId())
        const data = await compactChat(cid)
        const body = data?.summary || data?.markdown || 'No summary.'
        appendMessage(body, false)
        if (!data?.server_committed) {
          try {
            await appendChatLog('user', '/compact')
            await appendChatLog('assistant', body)
          } catch {
            /* ignore */
          }
        }
      } catch (e) {
        appendMessage(e?.message || 'Compact failed.', false)
      }
      refreshChatList()
      return
    }
    if (/^\/handoff\s*$/i.test(raw) && filesToSend.length === 0) {
      setInput('')
      appendMessage('/handoff', true)
      try {
        const cid = currentChatId || (await getCurrentChatId())
        const data = await postChatHandoff(cid)
        const body = data?.markdown || 'No handoff.'
        try {
          await navigator.clipboard.writeText(body)
        } catch {
          /* ignore */
        }
        appendMessage(
          data?.display_markdown || `${body}\n\n_Copied to clipboard when the browser allowed it._`,
          false,
        )
        if (!data?.server_committed) {
          try {
            await appendChatLog('user', '/handoff')
            await appendChatLog('assistant', body)
          } catch {
            /* ignore */
          }
        }
      } catch (e) {
        appendMessage(e?.message || 'Handoff failed.', false)
      }
      refreshChatList()
      return
    }
    if (/^\/recap\s*$/i.test(raw) && filesToSend.length === 0) {
      setInput('')
      appendMessage('/recap', true)
      try {
        const cid = currentChatId || (await getCurrentChatId())
        const data = await postChatRecap(cid)
        const body = data?.markdown || 'No recap.'
        appendMessage(body, false)
        if (!data?.server_committed) {
          try {
            await appendChatLog('user', '/recap')
            await appendChatLog('assistant', body)
          } catch {
            /* ignore */
          }
        }
      } catch (e) {
        appendMessage(e?.message || 'Recap failed.', false)
      }
      refreshChatList()
      return
    }
    if (/^\/(?:btw|side)\s+/i.test(raw) && filesToSend.length === 0) {
      const q = raw.replace(/^\/(?:btw|side)\s+/i, '').trim()
      const cmdMatch = raw.match(/^\/(btw|side)\s+/i)
      const cmd = (cmdMatch?.[1] || 'side').toLowerCase()
      setInput('')
      appendMessage(raw, true)
      const ac = new AbortController()
      abortRef.current = ac
      sendingRef.current = true
      setSending(true)
      try {
        const cid = currentChatId || (await getCurrentChatId())
        const data = await postSideTurn(cid, q, cmd, '', ac.signal)
        if (data?.run_id) lastRunIdRef.current = data.run_id
        const body = data?.markdown || `**Side note** (main task unchanged)\n\n${data?.reply || '(no reply)'}`
        appendMessage(body, false)
        if (!data?.server_committed) {
          try {
            await appendChatLog('user', raw)
            await appendChatLog('assistant', body)
          } catch {
            /* ignore */
          }
        }
      } catch (e) {
        const aborted = e?.name === 'AbortError' || /aborted/i.test(e?.message || '')
        appendMessage(aborted ? 'Stopped.' : e?.message || 'Side question failed.', false)
      }
      abortRef.current = null
      sendingRef.current = false
      setSending(false)
      refreshChatList()
      return
    }
    const slashLocal = raw.match(/^\/([a-zA-Z][\w:-]*)(?:\s+([\s\S]*))?$/)
    const slashReserved = /^(help|stop|compact|handoff|recap|btw|side|search-memory|introduce)$/i
    if (slashLocal && !slashReserved.test(slashLocal[1]) && filesToSend.length === 0 && !opts.skipSlash) {
      const cmd = slashLocal[1]
      const rest = (slashLocal[2] || '').trim()
      if (/^undo$/i.test(cmd) && latestRestorableCheckpoint) {
        setInput('')
        setFileMention(null)
        appendMessage(raw, true)
        try {
          const cid = currentChatId || (await getCurrentChatId())
          const data = await postUndoRestore(cid, latestRestorableCheckpoint.id, raw)
          const ok = !!data?.ok
          if (ok) {
            await refreshControlPlane()
            const files = Array.isArray(data.restored)
              ? data.restored.filter(Boolean).join(', ')
              : data.restored || ''
            setAppNotice(
              files
                ? `Restored checkpoint files: ${files}`
                : `Restored checkpoint ${data.checkpoint_id || latestRestorableCheckpoint.id}.`,
            )
          } else {
            setAppNotice(data?.error || data?.markdown || 'Could not restore checkpoint.')
          }
          const body =
            data?.markdown ||
            (ok
              ? `Restored checkpoint \`${latestRestorableCheckpoint.id}\` (${latestRestorableCheckpoint.kind}).`
              : 'Could not restore checkpoint.')
          appendMessage(body, false)
          if (!data?.server_committed) {
            try {
              await appendChatLog('user', raw)
              await appendChatLog('assistant', body)
            } catch {
              /* ignore */
            }
          }
        } catch (e) {
          appendMessage(e?.message || 'Could not restore checkpoint.', false)
        }
        refreshChatList()
        return
      }
      try {
        const cid = currentChatId || (await getCurrentChatId())
        const data = await runSlash(cmd, rest, cid)
        setInput('')
        setFileMention(null)
        if (data?.set_mode) {
          try {
            await setRunMode(data.set_mode)
            setRunModeState(data.set_mode)
          } catch {
            /* ignore */
          }
        }
        if (data?.reload_runtime) {
          try {
            await refreshRuntime()
          } catch {
            /* ignore */
          }
        }
        if (typeof data?.restore_prompt === 'string') {
          setInput(data.restore_prompt)
        }
        if (data?.kind === 'notify') {
          const perm = await ensureNotifyPermission()
          notifyPrometheus('Prometheus', perm === 'granted' ? 'Notifications are on.' : 'Notifications were blocked.')
        }
        if (data?.set_provider) {
          try {
            await refreshModelSetting()
          } catch {
            /* ignore */
          }
        }
        if (/^(loop|proactive)$/i.test(cmd) && /^(stop|clear|off)$/i.test(rest) && loopPollRef.current) {
          clearInterval(loopPollRef.current)
          loopPollRef.current = null
        }
        if (data?.kind === 'loop') {
          if (loopPollRef.current) clearInterval(loopPollRef.current)
          loopPollRef.current = setInterval(async () => {
            const cid = currentChatIdRef.current
            if (!cid) return
            try {
              const msgs = await readChatLog(cid)
              setMessages(msgs || [])
            } catch {
              /* ignore */
            }
          }, 20000)
        }
        if (data?.kind === 'canvas') {
          if (data.canvas_id) {
            setActiveCanvasId(data.canvas_id)
            setCanvasOpen(true)
          }
        }
        if ((data?.kind === 'export' || data?.kind === 'copy') && data.text) {
          try {
            await navigator.clipboard.writeText(data.text)
          } catch {
            /* ignore */
          }
        }
        if (data?.kind === 'export' && data.text) {
          const blob = new Blob([data.text], { type: 'text/markdown;charset=utf-8' })
          const url = URL.createObjectURL(blob)
          const a = document.createElement('a')
          a.href = url
          a.download = data.filename || 'prometheus-chat.md'
          a.click()
          URL.revokeObjectURL(url)
        }
        if (data?.kind === 'prompt' && data.prompt) {
          await handleSend({ text: data.prompt, skipSlash: true })
          return
        }
        appendMessage(raw, true)
        const body = data?.markdown || data?.error || 'Done.'
        appendMessage(body, false)
        if (!data?.server_committed) {
          try {
            await appendChatLog('user', raw)
            await appendChatLog('assistant', body)
          } catch {
            /* ignore */
          }
        }
        if (data?.reload && cid) {
          await selectChat(cid)
        }
        refreshChatList()
        if (typeof data?.resume_prompt === 'string' && data.resume_prompt.trim()) {
          // QA-70: an approved hunk resumes the paused agent run.
          await handleSend({ text: data.resume_prompt, skipSlash: true })
        }
        return
      } catch (e) {
        if (!/unknown command/i.test(e?.message || '')) {
          setInput('')
          appendMessage(raw, true)
          appendMessage(e?.message || 'Command failed.', false)
          refreshChatList()
          return
        }
      }
    }
    if (/^\/search-memory\s+/i.test(raw) && filesToSend.length === 0) {
      const q = raw.replace(/^\/search-memory\s+/i, '').trim()
      setInput('')
      appendMessage(raw, true)
      try {
        const cid = currentChatId || (await getCurrentChatId())
        const data = await postSearchMemory(cid, q)
        const body = data?.markdown || 'No matching chats.'
        appendMessage(body, false)
        if (!data?.server_committed) {
          try {
            await appendChatLog('user', raw)
            await appendChatLog('assistant', body)
          } catch {
            /* ignore */
          }
        }
      } catch (e) {
        appendMessage(e?.message || 'Search failed.', false)
      }
      refreshChatList()
      return
    }
    if (/^\/introduce\/?\s*$/i.test(raw) && filesToSend.length === 0) {
      setInput('')
      setFileMention(null)
      setAttachments([])
      await beginIntroduceWizard()
      return
    }
    if (classifyIntroduce(introduceWizardRef.current) === IntroducePhase.ASKING && filesToSend.length > 0 && !/^\/introduce\/?\s*$/i.test(raw)) {
      const warn =
        '**Attachments are not used during `/introduce`.** Remove files from the composer, then answer the last question (or send `/introduce` to start over).'
      appendMessage(warn, false)
      try {
        await appendChatLog('assistant', warn)
      } catch {
        /* ignore */
      }
      refreshChatList()
      return
    }
    if (classifyIntroduce(introduceWizardRef.current) === IntroducePhase.ASKING && filesToSend.length === 0 && raw) {
      setInput('')
      setFileMention(null)
      setAttachments([])
      await continueIntroduceWizard(raw)
      return
    }
    if (!raw && filesToSend.length === 0 && !extraWs && !projectContextActive) {
      return
    }
    let chatId = opts.chatId || currentChatIdRef.current || currentChatId
    if (!chatId) {
      chatId = (await getCurrentChatId()) || null
      if (chatId) {
        currentChatIdRef.current = chatId
        setCurrentChatIdState(chatId)
      }
    }
    if (sendingRef.current && !opts.fromQueue) {
      const busyFor = sendingChatIdRef.current
      // Same chat only: queue follow-ups. Other chats must not block each other.
      if (busyFor && chatId && busyFor === chatId) {
        if (raw) {
          messageQueueRef.current = [...messageQueueRef.current, { text: raw, chatId }]
          setMessageQueue(messageQueueRef.current)
          setInput('')
          setFileMention(null)
        }
        return
      }
      if (busyFor && chatId && busyFor !== chatId) {
        abortRef.current?.abort()
        // Fall through: new sendGen below supersedes the aborted turn's cleanup.
      } else if (raw) {
        messageQueueRef.current = [...messageQueueRef.current, { text: raw, chatId: chatId || currentChatId }]
        setMessageQueue(messageQueueRef.current)
        setInput('')
        setFileMention(null)
        return
      } else {
        return
      }
    }
    setInput('')
    setFileMention(null)
    setAttachments([])
    composerSuggestGenRef.current += 1
    setComposerSuggestion('')

    const fileNames = filesToSend.map((f) => f.name).filter(Boolean)
    let displayText = raw
    if (fileNames.length === 1 && !displayText) displayText = fileNames[0]
    else if (fileNames.length > 1 && !displayText) displayText = fileNames.join(', ')
    if (explicitWs && !webSearchMode) {
      displayText = displayText ? `${displayText} · Web: ${explicitWs}` : `Web search: ${explicitWs}`
    }
    if (projectContextActive) {
      const label = workspaceDisplayLabel() || 'project'
      displayText = displayText
        ? `${displayText} · Project: ${label}`
        : `Project: ${label}`
    }
    const viewMatchesSend = () => currentChatIdRef.current === chatId
    let streamPhase = StreamPhase.CONTEXT
    streamPhaseRef.current = StreamPhase.CONTEXT
    // Show the user line in the open transcript when this turn belongs to it.
    if (!opts.chatId || opts.chatId === currentChatIdRef.current) {
      appendMessage(displayText, true, fileNames)
    }
    const myGen = ++sendGenRef.current
    sendingRef.current = true
    sendingChatIdRef.current = chatId
    setSendingChatId(chatId)
    sendStartedAtRef.current = Date.now()
    setSending(true)
    const ac = new AbortController()
    abortRef.current = ac
    lastRunIdRef.current = null
    streamAfterSeqRef.current = 0
    streamPrometheusStripRef.current = ''
    screenshotPendingRef.current = {}

    try {
      // UI reset must stay inside try: a throw here used to leave sending=true forever.
      if (viewMatchesSend()) {
        setLiveReply('')
        setStreamTimeline([])
        setStreamTraceOpen(false)
        setLivePlan([])
      }
      try {
        const appendedId = await appendChatLog('user', displayText, chatId, fileNames)
        if (!chatId && appendedId) {
          chatId = appendedId
          sendingChatIdRef.current = chatId
          setSendingChatId(chatId)
          currentChatIdRef.current = chatId
          setCurrentChatIdState(chatId)
        }
      } catch {
        /* ignore */
      }

      let reply
      if (filesToSend.length > 0) {
        const fileResult = await sendMessageWithFiles(
          raw || 'Please summarize or answer based on the attached documents.',
          filesToSend,
          chatId,
          extraWs.trim() || null,
          projectContextActive,
          projectContextActive ? cSnap || null : null,
          null,
          ac.signal,
          opts.resumeTaskId || null,
          projectContextActive ? codingTurnFile() : null,
        )
        if (fileResult?.run_id) lastRunIdRef.current = fileResult.run_id
        reply = typeof fileResult === 'string' ? fileResult : fileResult?.reply
        await appendChatLog('assistant', reply, chatId)
        if (viewMatchesSend()) appendMessage(reply, false)
        else if (currentChatIdRef.current === chatId) {
          try {
            setMessages((await readChatLog(chatId)) || [])
          } catch {
            /* ignore */
          }
        }
      } else {
        const formatAgentStep = (d) => {
          const n = d.step
          const thought = (d.thought || '').trim()
          const desc = (d.description || '').trim()
          const label = String(d.label || '').trim()
          const file = String(d.file || '').trim()
          const lower = `${desc} ${thought} ${label}`.toLowerCase()
          const retry = lower.includes('retry') || lower.includes('trying again')
          if (n === 0) {
            return {
              kind: 'step',
              phase: StreamPhase.PLAN,
              message: label || 'Forming a plan',
              label: label || 'Forming a plan',
              detail: clipProgressDetail(d.detail || desc || thought),
              step: 0,
              file,
              screenshot: d.screenshot || null,
            }
          }
          let message = label || `Step ${n}: ${(d.action || 'action').replace(/_/g, ' ')}`
          if (retry) message = label || `Step ${n} failed — trying again`
          const detail = clipProgressDetail(d.detail || desc || thought)
          return {
            kind: 'step',
            phase: StreamPhase.RUN,
            message,
            label: message,
            detail,
            step: n,
            file,
            screenshot: d.screenshot || null,
          }
        }

        const streamMsg =
          raw ||
          (extraWs
            ? ''
            : projectContextActive
              ? ''
              : 'Please summarize or answer based on the attached documents.')
        const streamResult = await sendMessageStream(streamMsg, null, chatId, {
            signal: ac.signal,
            onRun: (id) => {
              lastRunIdRef.current = id
              if (ac.signal.aborted) {
                stopActiveRun(id).catch(() => {})
              }
            },
            onAccepted: (data) => {
              if (data?.chat_id) {
                chatId = data.chat_id
                sendingChatIdRef.current = chatId
              }
              const seq = Number(data?.after_seq ?? data?.user_message?.seq ?? 0)
              if (Number.isFinite(seq) && seq > 0) streamAfterSeqRef.current = seq
            },
            webSearchQuery: extraWs.trim() || null,
            codingMode: projectContextActive,
            codingProjectSnapshot: projectContextActive ? cSnap || null : null,
            activeFile: projectContextActive ? codingTurnFile() : null,
            customAgentId: null,
            resumeTaskId: opts.resumeTaskId || null,
            onUsage: (u) => setLiveUsage(u),
            onChunk: (delta) => {
              streamPrometheusStripRef.current += delta
              if (viewMatchesSend()) {
                setLiveReply(stripPrometheusFileFencesForDisplay(streamPrometheusStripRef.current))
              }
            },
            onStatus: (d) => {
              if (!streamPhaseAccepts(streamPhase) || !streamPhaseAccepts(streamPhaseRef.current)) return
              const phase = parseStreamPhase(d.phase)
              const next = setStreamPhase(streamPhase, phase)
              if (next === streamPhase && phase !== streamPhase) return
              streamPhase = next
              streamPhaseRef.current = next
              d = { ...d, phase: next }
              setStreamTimeline((prev) => {
                if (!streamPhaseAccepts(streamPhaseRef.current) && phase !== StreamPhase.DONE) return prev
                return appendTimeline(prev, {
                  kind: 'status',
                  phase: d.phase,
                  message: d.message || d.phase,
                  detail:
                    d.next_steps ||
                    d.reasoning ||
                    (d.goal && d.phase === 'supervisor_done' ? `Goal: ${d.goal}` : '') ||
                    '',
                })
              })
            },
            onAgentStep: (d) => {
              if (isTerminalStreamPhase(streamPhase) || isTerminalStreamPhase(streamPhaseRef.current)) return
              const termRows = recordsFromTerminalPayload(d.result)
              if (termRows.length) {
                terminalSteps += termRows.length
                paintTerminalRuns(d.result)
              }
              if (d.action === 'update_plan') {
                let parsed = d.result
                if (typeof parsed === 'string') {
                  try {
                    parsed = JSON.parse(parsed)
                  } catch {
                    parsed = null
                  }
                }
                if (viewMatchesSend() && Array.isArray(parsed?.plan)) setLivePlan(parsed.plan)
              }
              const row = formatAgentStep(d)
              const pending = screenshotPendingRef.current[d.step]
              if (pending != null) {
                delete screenshotPendingRef.current[d.step]
              }
              const screenshot = d.screenshot || pending || row.screenshot || null
              setStreamTimeline((prev) => {
                if (isTerminalStreamPhase(streamPhaseRef.current)) return prev
                return appendTimeline(prev, { ...row, screenshot })
              })
            },
        })
        if (ac.signal.aborted) {
          throw new DOMException('Aborted', 'AbortError')
        }
        reply = streamResult?.reply ?? streamResult ?? ''
        if (streamResult?.run_id) lastRunIdRef.current = streamResult.run_id
        if (
          acceptTerminalRuns(streamPhaseRef.current, terminalSteps > 0) &&
          Array.isArray(streamResult?.tool_used?.runs)
        ) {
          paintTerminalRuns({ terminal: true, runs: streamResult.tool_used.runs })
        }
        if (!streamResult?.server_committed) {
          try {
            await appendChatLog('assistant', reply || '', chatId)
          } catch {
            /* ignore */
          }
        }
        if (viewMatchesSend()) {
          if (streamResult?.tool_used) appendToolMessage(streamResult.tool_used)
          if (streamResult?.file_edits?.length) {
            const edits = streamResult.file_edits
            setPendingWorkspaceEdits({ id: Date.now(), files: edits })
            setOpenTabs((tabs) => {
              let next = tabs
              for (const file of edits) {
                const relPath = normalizeRelPath(file?.path)
                if (!relPath) continue
                next = upsertTab(next, {
                  relPath,
                  body: typeof file.content === 'string' ? file.content : '',
                  kind: 'text',
                  source: 'proposal',
                })
              }
              return next
            })
            const first = normalizeRelPath(edits[0]?.path)
            if (first) setActivePath(first)
          }
          appendMessage(reply || '', false)
        } else if (currentChatIdRef.current === chatId) {
          try {
            setMessages((await readChatLog(chatId)) || [])
          } catch {
            /* ignore */
          }
        }
        if (streamResult?.pending_approvals?.length) {
          setPendingApprovals(streamResult.pending_approvals)
          notifyPrometheus('Prometheus needs approval', streamResult.pending_approvals[0]?.summary || 'A write is waiting.')
        } else {
          refreshPendingApprovals()
          if (shouldPlayFinishSound(Date.now() - sendStartedAtRef.current)) playFinishSound()
          notifyPrometheus('Prometheus finished', String(streamResult?.reply || reply || 'Done.').split('\n')[0])
        }
        refreshControlPlane()
        if (projectContextActive) refreshCleanEditorTabs()
        if (viewMatchesSend()) {
          try {
            const meta = await getChatMeta(chatId)
            setChatMeta(meta)
            if (Array.isArray(meta?.plan) && meta.plan.length) setLivePlan(meta.plan)
          } catch {
            /* ignore */
          }
        }
      }
      streamPhaseRef.current = StreamPhase.DONE
      screenshotPendingRef.current = {}
      if (viewMatchesSend()) {
        setLiveReply(null)
        setStreamTimeline([])
      }
      if (viewMatchesSend() && reply) {
        requestComposerSuggestion(chatId)
      }
    } catch (err) {
      const superseded = myGen !== sendGenRef.current
      if (!superseded) {
        streamPhaseRef.current = StreamPhase.DONE
      }
      if (!superseded && viewMatchesSend()) {
        setLiveReply(null)
        setStreamTimeline([])
        setStreamTraceOpen(false)
      }
      screenshotPendingRef.current = {}
      const aborted = err?.name === 'AbortError' || /aborted/i.test(err?.message || '')
      let midFrameRecovered = false
      // F09 mid-frame: stream closed before done — reconcile via after_seq instead of a duplicate error turn.
      if (!superseded && chatId && shouldReconcileOnStreamError(err, { aborted })) {
        try {
          const afterSeq =
            streamAfterSeqRef.current > 0
              ? streamAfterSeqRef.current
              : maxKnownSeq(messagesRef.current || [])
          const recovered = await reconcileAfterMidFrameDrop({
            chatId,
            afterSeq,
            localMessages: messagesRef.current || [],
            fetchAfterSeq: fetchMessagesAfterSeq,
          })
          if (recovered?.recoveredAssistant) {
            if (viewMatchesSend()) setMessages(recovered.messages)
            if (!aborted && shouldPlayFinishSound(Date.now() - sendStartedAtRef.current)) {
              playFinishSound()
            }
            refreshControlPlane()
            midFrameRecovered = true
          }
        } catch {
          /* fall through to error paint */
        }
      }
      // Superseded by another chat's send — don't paint "Stopped." into this transcript.
      if (!superseded && !midFrameRecovered) {
        if (!aborted && shouldPlayFinishSound(Date.now() - sendStartedAtRef.current)) playFinishSound()
        const msg = aborted
          ? 'Stopped.'
          : err?.message || 'Sorry, something went wrong. Please try again.'
        try {
          await appendChatLog('assistant', msg, chatId || currentChatId)
        } catch {
          /* ignore */
        }
        if (viewMatchesSend()) appendMessage(msg, false)
      }
    }
    const stillMine = myGen === sendGenRef.current
    if (stillMine) {
      if (abortRef.current === ac) abortRef.current = null
      sendingRef.current = false
      sendingChatIdRef.current = null
      setSendingChatId(null)
      setSending(false)
      refreshChatList()
      refreshUsage()
      const queued = messageQueueRef.current
      if (queued.length && !queueHeldRef.current) {
        const idx = queued.findIndex((item) => {
          const qid = queueItemChatId(item)
          return !qid || qid === chatId
        })
        if (idx >= 0) {
          const next = queued[idx]
          const rest = queued.filter((_, i) => i !== idx)
          messageQueueRef.current = rest
          setMessageQueue(rest)
          setComposerSuggestion('')
          setTimeout(
            () =>
              handleSend({
                text: queueItemText(next),
                chatId: queueItemChatId(next) || chatId,
                fromQueue: true,
              }),
            0,
          )
        }
      }
    }
  }

  const applyAllPendingEdits = useCallback(async () => {
    const files = visibleWorkspaceEditsSession?.files || []
    const label = workspaceLocalLabel.trim()
    const deltas = []
    for (const f of files) {
      let before = ''
      try {
        before = await resolveWorkspaceFileBase(f.path)
      } catch {
        before = ''
      }
      const r = await saveProjectFile(f.path, f.content, { skipUndoRecord: true })
      if (!r?.ok) {
        setAppNotice(r?.error || `Could not apply ${f.path}`)
        return
      }
      if (before !== f.content) {
        deltas.push({ relPath: f.path, before, after: f.content })
      }
    }
    if (label && deltas.length) {
      await pushWorkspaceCommitBatch(label, deltas)
      setWorkspaceUndoTick((t) => t + 1)
    }
    setPendingWorkspaceEdits(null)
    setWorkspaceReviewHiddenPaths(new Set())
  }, [visibleWorkspaceEditsSession, saveProjectFile, workspaceLocalLabel, resolveWorkspaceFileBase])

  const discardAllPendingEdits = useCallback(() => {
    setPendingWorkspaceEdits(null)
    setWorkspaceReviewHiddenPaths(new Set())
  }, [])

  const voiceLive = voiceIsLive(voicePhase)
  const composerPrimary = classifyComposerPrimary({
    streamActive: streamActiveHere,
    inputText: input,
    voiceLive,
  })
  const composerPrimaryMod = composerPrimaryClass(composerPrimary)
  const sendPipeline = classifySendPipeline({
    sending: streamActiveHere,
    hasLiveReply: Boolean(liveReply),
    queued: (messageQueue || []).length > 0,
  })

  const startVoice = async () => {
    if (voiceRef.current) return
    await initApiAuth()
    if (isDesktopShell() && !authHeaders()['X-Prometheus-Token']) {
      setAppNotice('Voice could not start because the desktop API token is not ready yet.')
      return
    }
    voiceHeldRef.current = false
    try {
      voiceRecRef.current?.stop()
    } catch {
      /* ignore */
    }
    applyDictation(DictationPhase.IDLE)
    const session = createVoiceSession({
      chatId: currentChatIdRef.current || '',
      customAgentId: '',
      webSearch: webSearchMode,
      onPhase: (phase) => setVoicePhase(phase || VoicePhase.IDLE),
      onSession: (id) => setVoiceSessionId(id || ''),
      onChatId: (id) => {
        if (!id) return
        session.chatId = id
        if (id !== currentChatIdRef.current) {
          setCurrentChat(id).catch(() => {})
          setCurrentChatIdState(id)
        }
      },
      onUserOpen: (id) => upsertVoiceMessage(`voice-${id}`, 'user', '…'),
      onUserText: (id, text) => upsertVoiceMessage(`voice-${id}`, 'user', text || '…'),
      onAssistantText: (id, text) => upsertVoiceMessage(`voice-${id}`, 'assistant', text || '…'),
      onError: (message) => {
        setAppNotice(message || 'Voice could not continue. Check the xAI key in Settings.')
      },
      onClose: () => {
        if (voiceRef.current === session) voiceRef.current = null
        setVoicePhase(VoicePhase.IDLE)
      },
      onPersisted: () => {
        refreshChatList().catch(() => {})
      },
    })
    voiceRef.current = session
    try {
      session.beginAudio()
    } catch (err) {
      voiceRef.current = null
      setAppNotice(err?.message || 'Could not open the microphone. Check the browser permission and try again.')
      return
    }
    setVoicePhase(VoicePhase.CONNECTING)
    setVoiceSessionId(session.sessionId)
    session.start()
  }

  const sendComposerText = () => {
    const text = input.trim()
    if (!text) return
    if (voiceRef.current) {
      setInput('')
      setFileMention(null)
      setSlashMention(null)
      voiceRef.current.sendText(text)
      return
    }
    handleSend({})
  }

  const onPrimaryAction = () => {
    if (composerPrimary === ComposerPrimary.STREAM_STOP) {
      stopEverything().catch(() => {})
      return
    }
    if (composerPrimary === ComposerPrimary.SEND_TEXT) {
      sendComposerText()
      return
    }
    if (composerPrimary === ComposerPrimary.VOICE_HANGUP) {
      voiceRef.current?.stop('client')
      return
    }
    startVoice()
  }

  const handleKeyDown = (e) => {
    let su = slashUiRef.current
    // A fully typed command (`/diff` + Enter) sends instead of only completing it.
    if (
      su &&
      e.key === 'Enter' &&
      !e.shiftKey &&
      su.matches.some((row) => String(row.name || '').toLowerCase() === su.query)
    ) {
      slashUiRef.current = null
      setSlashMention(null)
      su = null
    }
    if (su && su.matches.length > 0) {
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        setSlashMention((sm) => {
          if (!sm?.matches?.length) return sm
          return { ...sm, highlight: (sm.highlight + 1) % sm.matches.length }
        })
        return
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault()
        setSlashMention((sm) => {
          if (!sm?.matches?.length) return sm
          const n = sm.matches.length
          return { ...sm, highlight: (sm.highlight + n - 1) % n }
        })
        return
      }
      if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault()
        const hit = su.matches[su.highlight]
        if (hit?.name) applySlashMention(hit.name)
        return
      }
      if (e.key === 'Escape') {
        e.preventDefault()
        setSlashMention(null)
        return
      }
    }
    const mu = mentionUiRef.current
    if (mu && mu.matches.length > 0) {
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        bumpFileMentionHighlight(1)
        return
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault()
        bumpFileMentionHighlight(-1)
        return
      }
      if (e.key === ' ' || e.code === 'Space') {
        e.preventDefault()
        const rel = mu.matches[mu.highlight]
        if (rel) toggleFileMentionSelect(rel)
        return
      }
      if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault()
        const picked = mu.selectedPaths?.length
          ? mu.selectedPaths
          : [mu.matches[mu.highlight]].filter(Boolean)
        applyFileMentionMany(picked)
        return
      }
    }
    if (mu && e.key === 'Escape') {
      e.preventDefault()
      setFileMention(null)
      return
    }
    if (e.key === 'Tab' && sendingRef.current && input.trim()) {
      e.preventDefault()
      handleSend({})
      return
    }
    if (
      e.key === 'Tab' &&
      !e.shiftKey &&
      !sendingRef.current &&
      !input.trim() &&
      composerSuggestion.trim()
    ) {
      e.preventDefault()
      acceptComposerSuggestion()
      return
    }
    if (e.key === 'Escape' && composerSuggestion) {
      e.preventDefault()
      setComposerSuggestion('')
      return
    }
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      if (voiceRef.current && input.trim()) {
        sendComposerText()
        return
      }
      handleSend({})
    }
  }

  const handleForkFrom = async (messageIndex) => {
    if (!currentChatId) return
    try {
      const data = await forkChat(currentChatId, messageIndex)
      if (data?.id) {
        await refreshChatList()
        await selectChat(data.id)
      }
    } catch (e) {
      setAppNotice(e?.message || 'Fork failed.')
    }
  }

  const handleMergeBranch = async () => {
    if (!currentChatId || !chatMeta?.parent_id) return
    if (!confirm('Merge this branch’s new messages into the parent chat?')) return
    try {
      const data = await mergeChat(currentChatId)
      if (data?.target_id) {
        await refreshChatList()
        await selectChat(data.target_id)
      }
    } catch (e) {
      setAppNotice(e?.message || 'Merge failed.')
    }
  }

  const shown = transcriptWindow(messages.length, transcriptFrom)
  const displayMessages = useMemo(
    () => messages.slice(shown.start, shown.end),
    [messages, shown.start, shown.end],
  )
  const displayOffset = shown.start
  const questionOutline = useMemo(() => outlineEntries(messages), [messages])
  /** Tool calls logged just before a reply become chips in that reply's header instead of separate rows. */
  const transcriptTools = useMemo(() => {
    const forReply = new Map()
    const folded = new Set()
    displayMessages.forEach((m, i) => {
      if (m.role === 'user' || m.role === 'tool') return
      const infos = []
      for (let j = i - 1; j >= 0 && displayMessages[j].role === 'tool'; j -= 1) {
        const info = parseToolMessage(displayMessages[j].content)
        if (!info) break
        infos.unshift(info)
        folded.add(j)
      }
      if (infos.length) forReply.set(i, infos)
    })
    const groups = groupStandaloneToolIndexes(displayMessages, folded)
    const groupAt = new Map()
    const hiddenInGroup = new Set()
    for (const group of groups) {
      groupAt.set(group.start, group)
      for (const idx of group.indexes.slice(1)) hiddenInGroup.add(idx)
    }
    return { forReply, folded, groupAt, hiddenInGroup }
  }, [displayMessages])

  const toggleQueueHold = () => {
    const next = !queueHeldRef.current
    queueHeldRef.current = next
    setQueueHeld(next)
    if (!next && !sendingRef.current && messageQueueRef.current.length) {
      const [first, ...rest] = messageQueueRef.current
      messageQueueRef.current = rest
      setMessageQueue(rest)
      setTimeout(
        () =>
          handleSend({
            text: queueItemText(first),
            chatId: queueItemChatId(first) || currentChatIdRef.current,
            fromQueue: true,
          }),
        0,
      )
    }
  }

  const removeQueuedMessage = (index) => {
    const next = messageQueueRef.current.filter((_, j) => j !== index)
    messageQueueRef.current = next
    setMessageQueue(next)
  }

  const showRunStrip =
    (activeRuns || []).length > 0 ||
    (controlTasks || []).some((t) =>
      isOpenTaskStatus(t.status),
    )
  const runControlBlock =
    showRunStrip || pendingApprovals.length > 0 ? (
      <div className="run-strip">
        {showRunStrip ? (
          <ControlPlane
            liveUsage={liveUsage || { tokens_used: 0, max_tokens: spendLimits.max_tokens_per_run }}
            tasks={controlTasks}
            runs={activeRuns}
            finishedCosts={finishedCosts}
            onResumeTask={async (t) => {
              setPanel(ShellPanel.CHATS)
              const target = resumeChatId(t, currentChatIdRef.current)
              if (target && target !== currentChatIdRef.current) await selectChat(target)
              handleSend({
                text: t.next_action || t.goal || 'Resume the paused task.',
                resumeTaskId: t.id,
                chatId: target || undefined,
              })
            }}
            onCancelTask={async (id) => {
              await cancelTask(id)
              refreshControlPlane()
            }}
            onStopRun={async (id) => {
              await stopActiveRun(id)
              if (shouldAbortComposer(id, lastRunIdRef.current)) abortRef.current?.abort()
              refreshControlPlane()
            }}
            onSteer={async (id, note) => {
              await steerActiveRun(id, note)
            }}
          />
        ) : null}
        {pendingApprovals.length > 0 ? (
          <div className="hitl-stack" role="region" aria-label="Pending approvals">
            {pendingApprovals.map((p) => (
              <div key={p.id} className="hitl-card">
                <span className="hitl-card__icon" aria-hidden="true">
                  <Icon name="shieldCheck" />
                </span>
                <div className="hitl-card__body">
                  <div className="hitl-card__head">Needs your approval</div>
                  <p className="hitl-card__summary">{p.summary || p.kind}</p>
                </div>
                <div className="hitl-card__actions">
                  <button
                    type="button"
                    className="ui-btn ui-btn--sm"
                    onClick={async () => {
                      await resolveAgentApproval(p.id, false, currentChatId)
                      refreshPendingApprovals()
                    }}
                  >
                    Deny
                  </button>
                  <button
                    type="button"
                    className="ui-btn ui-btn--sm ui-btn--primary"
                    onClick={async () => {
                      // QA-40: hide the card at once; a desktop run can take minutes before this returns.
                      setPendingApprovals((prev) => prev.filter((x) => x.id !== p.id))
                      try {
                        const r = await resolveAgentApproval(p.id, true, currentChatId)
                        if (r && r.ok === false && r.error) {
                          notifyPrometheus('Approval did not run', String(r.error).slice(0, 200))
                        }
                      } finally {
                        refreshPendingApprovals()
                      }
                    }}
                  >
                    Confirm
                  </button>
                </div>
              </div>
            ))}
          </div>
        ) : null}
      </div>
    ) : null

  const chatMainInner = (
    <>
      <div className="chat-banners">
        {chatMeta?.goal_condition ? (
          <div className="chat-banner chat-banner--goal">
            <span className="chat-banner__icon" aria-hidden="true">
              <ChatGlyph name="target" />
            </span>
            <span className="chat-banner__text">
              <strong className="chat-banner__title">Goal</strong>
              <span className="chat-banner__detail" title={chatMeta.goal_condition}>
                {chatMeta.goal_condition}
              </span>
            </span>
            <span className="chat-banner__actions">
              <button
                type="button"
                className="ui-btn ui-btn--ghost ui-btn--sm"
                onClick={async () => {
                  try {
                    await runSlash('goal', 'clear', currentChatId)
                    if (currentChatId) await selectChat(currentChatId)
                  } catch {
                    /* ignore */
                  }
                }}
              >
                Clear
              </button>
            </span>
          </div>
        ) : null}
        {livePlan.length ? (
          <div className="chat-banner chat-banner--plan swe-todo-strip" role="region" aria-label="Agent plan">
            <span className="chat-banner__icon" aria-hidden="true">
              <ChatGlyph name="plan" />
            </span>
            <span className="chat-banner__text">
              <strong className="chat-banner__title">Plan</strong>
              <span className="chat-banner__detail swe-todo-strip__line">{planProgressLine(livePlan)}</span>
            </span>
            <span className="chat-banner__actions">
              <button
                type="button"
                className="ui-btn ui-btn--ghost ui-btn--sm chat-banner__toggle"
                aria-expanded={planStepsOpen}
                onClick={() => setPlanStepsOpen((open) => !open)}
              >
                {planStepsOpen ? 'Hide steps' : 'Steps'}
                <ChatGlyph name="chevronDown" className="chat-banner__chevron" />
              </button>
            </span>
            <span className="swe-todo-strip__meter" aria-hidden="true">
              <span
                style={{
                  width: `${Math.round((livePlan.filter((item) => sweTodoIsDone(item?.status)).length / livePlan.length) * 100)}%`,
                }}
              />
            </span>
            {planStepsOpen ? (
              <ol className="swe-todo-strip__steps">
                {livePlan.map((item) => (
                  <li
                    key={item.id || item.text}
                    className={`swe-todo-strip__item is-${item.status || SweTodoStatus.PENDING}`}
                  >
                    <span className="swe-todo-strip__mark" aria-hidden="true">
                      {sweTodoIsDone(item.status) ? <ChatGlyph name="check" /> : null}
                    </span>
                    <span className="sr-only">
                      {sweTodoIsDone(item.status)
                        ? 'Done: '
                        : sweTodoIsActive(item.status)
                          ? 'In progress: '
                          : 'To do: '}
                    </span>
                    <span>{item.text || item.id}</span>
                  </li>
                ))}
              </ol>
            ) : null}
          </div>
        ) : null}
        {visibleWorkspaceEditsSession?.files?.length ? (
          <div className="chat-banner chat-banner--files workspace-apply-bar" role="region" aria-label="Files ready to apply">
            <span className="chat-banner__icon" aria-hidden="true">
              <ChatGlyph name="files" />
            </span>
            <span className="chat-banner__text">
              <strong className="chat-banner__title workspace-apply-bar__label">
                {visibleWorkspaceEditsSession.files.length} file
                {visibleWorkspaceEditsSession.files.length === 1 ? '' : 's'} ready
                <span className="chat-banner__more"> to apply</span>
              </strong>
            </span>
            <span className="chat-banner__actions">
              <button
                type="button"
                className="ui-btn ui-btn--ghost ui-btn--sm chat-banner__btn"
                title={hideInlineDiffs ? 'Show diffs' : 'Hide diffs'}
                onClick={() => setHideInlineDiffs((on) => !on)}
              >
                <ChatGlyph name={hideInlineDiffs ? 'eye' : 'eyeOff'} />
                <span className="chat-banner__btn-label">{hideInlineDiffs ? 'Show diffs' : 'Hide diffs'}</span>
              </button>
              <button
                type="button"
                className="ui-btn ui-btn--ghost ui-btn--sm chat-banner__btn"
                title="Discard"
                onClick={discardAllPendingEdits}
              >
                <ChatGlyph name="trash" />
                <span className="chat-banner__btn-label">Discard</span>
              </button>
              <button type="button" className="ui-btn ui-btn--primary ui-btn--sm" onClick={applyAllPendingEdits}>
                Apply all
              </button>
            </span>
          </div>
        ) : null}
        {chatMeta?.parent_id ? (
          <div className="chat-banner chat-banner--branch">
            <span className="chat-banner__icon" aria-hidden="true">
              <ChatGlyph name="branch" />
            </span>
            <span className="chat-banner__text">
              <strong className="chat-banner__title">{chatMeta.branch_label || 'Branch'}</strong>
              <span className="chat-banner__detail">Forked from another chat</span>
            </span>
            <span className="chat-banner__actions">
              <button type="button" className="ui-btn ui-btn--ghost ui-btn--sm" onClick={() => selectChat(chatMeta.parent_id)}>
                Open parent
              </button>
              <button type="button" className="ui-btn ui-btn--soft ui-btn--sm" onClick={handleMergeBranch}>
                Merge back
              </button>
            </span>
          </div>
        ) : null}
      </div>
      <div
        className={`chat-messages${chatWelcomeOpen ? ' chat-messages--home' : ''}`}
        onScroll={(e) => {
          const el = e.currentTarget
          chatPinnedRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 96
        }}
      >
        {chatWelcomeOpen ? (
          <ChatHome
            name={nameFromFacts(facts)}
            coding={codingModeEnabled}
            project={workspaceSnapshot.trim() ? workspaceDisplayLabel() : ''}
            location={homeLocation}
            weather={homeWeather}
          />
        ) : null}
        {questionOutline.length > 1 || transcriptFrom != null || displayMessages.length < messages.length ? (
          <nav className="chat-outline" aria-label="Questions in this chat">
            {questionOutline.length ? (
              <details className="chat-outline__menu">
                <summary className="chat-outline__summary">
                  <ChatGlyph name="list" />
                  <span>Jump to a question</span>
                  <span className="chat-outline__count">{questionOutline.length}</span>
                  <ChatGlyph name="chevronDown" className="chat-outline__chevron" />
                </summary>
                <ol className="chat-outline__list">
                  {questionOutline.map((item, n) => (
                    <li key={`outline-${item.index}`}>
                      <a
                        href={`#msg-${item.index}`}
                        title={item.label}
                        onClick={(event) => {
                          event.preventDefault()
                          setTranscriptFrom(item.index)
                          requestAnimationFrame(() => {
                            document.getElementById(`msg-${item.index}`)?.scrollIntoView({ block: 'start' })
                          })
                        }}
                      >
                        <span className="chat-outline__num" aria-hidden="true">
                          {n + 1}
                        </span>
                        <span className="chat-outline__label">{item.label}</span>
                      </a>
                    </li>
                  ))}
                </ol>
              </details>
            ) : null}
            {transcriptFrom != null ? (
              <button
                type="button"
                className="ui-btn ui-btn--soft ui-btn--sm chat-outline__latest"
                onClick={() => setTranscriptFrom(null)}
              >
                <ChatGlyph name="arrowDown" />
                Back to latest
              </button>
            ) : null}
          </nav>
        ) : null}
        {displayMessages.map((msg, i) => {
          if (msg.role === 'tool' && transcriptTools.folded.has(i)) return null
          if (msg.role === 'tool' && transcriptTools.hiddenInGroup.has(i)) return null
          const isLatest = displayOffset + i === messages.length - 1
          const msgTime = msg.ts ? (
            <time
              className="msg-time"
              dateTime={new Date(msg.ts * 1000).toISOString()}
              title={new Date(msg.ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}
            >
              {formatMessageTime(msg.ts)}
            </time>
          ) : null
          return (
            <div
              id={`msg-${displayOffset + i}`}
              key={msg.id || `${msg.role}-${i}-${(msg.content || '').slice(0, 24)}`}
              className={`msg ${msg.role === 'user' ? 'msg-user' : msg.role === 'tool' ? 'msg-tool' : 'msg-bot'}${isLatest ? ' msg--latest' : ''}`}
            >
              {msg.role === 'user' ? (
                <div className="msg-user-body">
                  <div className="msg-user-bubble">
                    {(() => {
                      const labels = userFileLabels(msg)
                      const bubbleText = userBubbleText(msg, labels)
                      return (
                        <>
                          {labels.length > 0 ? (
                            <div className="msg-file-chips">
                              {labels.map((name) => (
                                <span
                                  key={name}
                                  className="msg-file-chip"
                                  title={String(msg.content || '').trim() || name}
                                >
                                  <Icon name="file" />
                                  <span>{name}</span>
                                </span>
                              ))}
                            </div>
                          ) : null}
                          {bubbleText ? <span className="msg-text">{bubbleText}</span> : null}
                        </>
                      )
                    })()}
                  </div>
                  <div className="msg-actions msg-user-actions">
                    {msgTime}
                    {currentChatId ? (
                      <>
                        <button
                          type="button"
                          className="msg-action"
                          title="Fork a new chat from this message"
                          aria-label="Fork a new chat from this message"
                          onClick={() => handleForkFrom(displayOffset + i)}
                        >
                          <ChatGlyph name="fork" />
                        </button>
                        <button
                          type="button"
                          className="msg-action"
                          title="Put this prompt back in the composer and restore files changed after it"
                          aria-label="Edit this prompt"
                          onClick={async () => {
                            const at = displayOffset + i
                            try {
                              const preview = await undoPrompt(currentChatId, at, false)
                              const files = (preview?.files || []).join(', ') || 'no files'
                              const skipped = (preview?.skipped || []).length
                                ? `\nLeft alone: ${preview.skipped.join(', ')}`
                                : ''
                              if (!confirm(`Restore ${files} and edit this prompt again?${skipped}`)) return
                              const result = await undoPrompt(currentChatId, at, true)
                              if (result?.prompt) setInput(result.prompt)
                              await selectChat(currentChatId)
                              await refreshChatList()
                            } catch (e) {
                              setAppNotice(e?.message || 'Undo failed.')
                            }
                          }}
                        >
                          <ChatGlyph name="edit" />
                        </button>
                      </>
                    ) : null}
                  </div>
                </div>
              ) : msg.role === 'tool' ? (
                <>
                  {transcriptTools.groupAt.has(i) && transcriptTools.groupAt.get(i).indexes.length > 1 ? (
                    <ToolGroupCard
                      contents={transcriptTools.groupAt.get(i).indexes.map((idx) => displayMessages[idx].content)}
                    />
                  ) : (
                    <ToolMessageCard content={msg.content} />
                  )}
                  {msgTime}
                </>
              ) : (
                <div className="msg-bot-body">
                  <div className="msg-reply-head">
                    <span className="msg-reply-name">Prometheus</span>
                    {transcriptTools.forReply.has(i) ? (
                      <ReplyToolChips
                        tools={transcriptTools.forReply.get(i)}
                        idBase={`msg-${displayOffset + i}-tool`}
                      />
                    ) : null}
                  </div>
                  <div className="msg-markdown">
                    <ReactMarkdown
                      remarkPlugins={REMARK_PLUGINS}
                      urlTransform={markdownUrlTransform}
                      components={workspaceEditMarkdownComponents}
                    >
                      {plainMath(msg.content)}
                    </ReactMarkdown>
                  </div>
                  <div className="msg-actions msg-bot-actions" role="group" aria-label="Reply actions">
                    <CopyResponseButton text={msg.content} />
                    {(() => {
                      const excerpt = (msg.content || '').slice(0, 240)
                      const vote = messageVotes[excerpt]
                      const busy = reactionBusyKey === excerpt
                      const rate = async (next) => {
                        setReactionBusyKey(excerpt)
                        setMessageVotes((prev) => ({ ...prev, [excerpt]: next }))
                        try {
                          await reactToReply(currentChatId || '', next, excerpt, msg.id || '')
                        } catch (e) {
                          setMessageVotes((prev) => {
                            const copy = { ...prev }
                            delete copy[excerpt]
                            return copy
                          })
                          setAppNotice(e?.message || 'Could not save that rating.')
                        } finally {
                          setReactionBusyKey('')
                        }
                      }
                      return (
                        <>
                          <button
                            type="button"
                            className={`msg-action msg-vote${vote === 'up' ? ' is-on' : ''}`}
                            title="This reply helped — Prometheus keeps it in mind"
                            aria-label="Good reply"
                            aria-pressed={vote === 'up'}
                            disabled={busy}
                            onClick={() => rate('up')}
                          >
                            <ChatGlyph name="thumbUp" />
                          </button>
                          <button
                            type="button"
                            className={`msg-action msg-vote${vote === 'down' ? ' is-on' : ''}`}
                            title="This reply missed — Prometheus notes it and tries another approach"
                            aria-label="Bad reply"
                            aria-pressed={vote === 'down'}
                            disabled={busy}
                            onClick={() => rate('down')}
                          >
                            <ChatGlyph name="thumbDown" />
                          </button>
                        </>
                      )
                    })()}
                    <span className="msg-actions__sep" aria-hidden="true" />
                    <button
                      type="button"
                      className="msg-action"
                      title="Fork a new chat from this reply"
                      aria-label="Fork a new chat from this reply"
                      onClick={() => handleForkFrom(displayOffset + i)}
                    >
                      <ChatGlyph name="fork" />
                    </button>
                    {isLatest ? (
                      <button
                        type="button"
                        className="msg-action"
                        title="Rewind: drop this reply and restore your prompt"
                        aria-label="Rewind: drop this reply and restore your prompt"
                        onClick={async () => {
                          if (!currentChatId) return
                          try {
                            const result = await rewindChat(currentChatId, null, true)
                            const prompt = typeof result?.prompt === 'string' ? result.prompt : ''
                            if (prompt) {
                              setInput(prompt)
                              requestAnimationFrame(() => {
                                const el = chatInputRef.current
                                if (!el) return
                                el.focus()
                                el.setSelectionRange(prompt.length, prompt.length)
                              })
                            }
                            await selectChat(currentChatId)
                            await refreshChatList()
                            setAppNotice(
                              prompt
                                ? 'Rewound — your message is back in the composer.'
                                : 'Dropped the last reply.',
                            )
                          } catch (e) {
                            setAppNotice(e?.message || 'Rewind failed.')
                          }
                        }}
                      >
                        <ChatGlyph name="rewind" />
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className="msg-action"
                      title="Pin this reply"
                      aria-label="Pin this reply"
                      onClick={async () => {
                        try {
                          await addBookmark(currentChatId || '', msg.content, (msg.content || '').slice(0, 60))
                          refreshBookmarks()
                        } catch (e) {
                          setAppNotice(e?.message || 'Could not pin.')
                        }
                      }}
                    >
                      <ChatGlyph name="pin" />
                    </button>
                    {msgTime ? <span className="msg-actions__meta">{msgTime}</span> : null}
                  </div>
                  {(() => {
                    const choices = choiceLines(msg.content)
                    if (!choices.length) return null
                    return (
                      <div className="msg-choices" role="group" aria-label="Suggested replies">
                        {choices.map((choice) => (
                          <button
                            key={choice}
                            type="button"
                            className="msg-choice"
                            onClick={() => handleSend({ text: choice })}
                          >
                            <ChatGlyph name={choiceIcon(choice)} />
                            <span>{choice}</span>
                          </button>
                        ))}
                      </div>
                    )
                  })()}
                </div>
              )}
            </div>
          )
        })}
        {streamActiveHere && (sending || liveReply || streamTimeline.length > 0) && (() => {
          const liveStatus =
            (activeRuns || []).find((r) => r?.run_id === lastRunIdRef.current)?.live_status ||
            (activeRuns || [])[0]?.live_status ||
            ''
          const streamStatusLabel = quietProgressLine({
            timeline: streamTimeline,
            plan: livePlan,
            liveStatus,
          })
          const richProcess = preferCollapsedProcess(true, streamTimeline, livePlan)
          const hasSteps = streamTimeline.length > 0
          const showCompactStatus =
            streamActiveHere && !liveReply && hasSteps && (quietProgressOn || !richProcess)
          const showFullTimeline =
            streamActiveHere && !liveReply && hasSteps && !quietProgressOn && richProcess
          const renderTimelineRows = () =>
            streamTimeline.map((item, i) => (
              <div
                key={i}
                className={`stream-timeline-row stream-timeline-${item.kind} stream-phase-${item.phase || ''}${item.screenshot ? ' stream-timeline-has-screenshot' : ''}${streamActiveHere && !liveReply && i === streamTimeline.length - 1 ? ' is-active' : ''}`}
              >
                <span className="stream-timeline-dot" aria-hidden="true" />
                <div className="stream-timeline-body">
                  <div className="stream-timeline-title">{stepStatusLabel(item) || item.message}</div>
                  {item.file ? <div className="stream-timeline-file">{item.file}</div> : null}
                  {item.detail ? (
                    <details className="stream-timeline-detail">
                      <summary>
                        <ChatGlyph name="chevronRight" className="stream-timeline-detail__chevron" />
                        Details
                      </summary>
                      <div className="stream-timeline-detail__body">{item.detail}</div>
                    </details>
                  ) : null}
                  {item.screenshot ? (
                    <figure className="stream-timeline-screenshot-wrap">
                      <img
                        src={`data:image/png;base64,${item.screenshot}`}
                        alt={`Step ${item.step ?? i} screenshot`}
                        className="stream-timeline-screenshot"
                        loading="lazy"
                      />
                      <figcaption className="stream-timeline-screenshot-label">Screenshot used for this step</figcaption>
                    </figure>
                  ) : null}
                </div>
              </div>
            ))
          return (
          <div className="msg msg-bot msg-streaming">
            <div className="msg-reply-head">
              <span className="msg-reply-name">Prometheus</span>
              {streamActiveHere && !liveReply && hasSteps ? (
                <span className="msg-live-chip">
                  <span className="msg-live-chip__dot" aria-hidden="true" />
                  Working
                </span>
              ) : null}
            </div>
            {showFullTimeline ? (
              <div className="stream-timeline" aria-live="polite">
                {renderTimelineRows()}
              </div>
            ) : null}
            {showCompactStatus ? (
              <div className="stream-status-compact stream-status-compact--quiet" aria-live="polite">
                <div className="msg-typing" role="status">
                  <span className="msg-typing__dots" aria-hidden="true">
                    <span />
                    <span />
                    <span />
                  </span>
                  <span className="msg-typing__label">{streamStatusLabel}</span>
                </div>
                {streamTimeline.length > 0 ? (
                  <details
                    className="stream-trace-disclosure"
                    open={streamTraceOpen}
                    onToggle={(e) => setStreamTraceOpen(e.currentTarget.open)}
                  >
                    <summary>
                      <ChatGlyph name="chevronRight" className="stream-trace-disclosure__chevron" />
                      Process · {streamTimeline.length} step{streamTimeline.length === 1 ? '' : 's'}
                    </summary>
                    <div className="stream-timeline stream-timeline--nested" aria-label="Process steps">
                      {renderTimelineRows()}
                    </div>
                  </details>
                ) : null}
              </div>
            ) : null}
            {liveReply ? (
              <div className="msg-bot-body msg-stream-reply-body">
                <div className={`msg-markdown stream-reply-md${streamActiveHere ? ' is-live' : ''}`}>
                  <ReactMarkdown
                    remarkPlugins={REMARK_PLUGINS}
                    urlTransform={markdownUrlTransform}
                    components={workspaceEditMarkdownComponents}
                  >
                    {plainMath(liveReply)}
                  </ReactMarkdown>
                </div>
                <div className="msg-actions msg-bot-actions msg-actions--live">
                  <CopyResponseButton text={liveReply} />
                </div>
              </div>
            ) : streamActiveHere && streamTimeline.length === 0 ? (
              <div className="msg-typing" role="status">
                <span className="msg-typing__dots" aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </span>
                <span className="msg-typing__label">Thinking…</span>
              </div>
            ) : null}
          </div>
          )
        })()}
        <div ref={messagesEndRef} />
      </div>
      {runControlBlock}
      {setupSurfaceShowsBanner(setupSurface, { welcomeOpen: chatWelcomeOpen }) ? (
        <div className="chat-banners chat-banners--setup">
          <div className="chat-banner chat-banner--setup chat-setup" role="status">
            <span className="chat-banner__icon" aria-hidden="true">
              <ChatGlyph name="key" />
            </span>
            <span className="chat-banner__text chat-banner__text--stack">
              <strong className="chat-banner__title">
                {localSelected && !localInstalled ? 'Finish setting up your model' : 'Add a key or a model to start chatting'}
              </strong>
              <span className="chat-banner__detail">{setupMessage}</span>
            </span>
            <span className="chat-banner__actions">
              <button type="button" className="ui-btn ui-btn--primary ui-btn--sm" onClick={() => setPanel(ShellPanel.SETTINGS)}>
                Open Settings
              </button>
            </span>
          </div>
        </div>
      ) : null}
      <div className={`chat-input-area${chatWelcomeOpen ? ' chat-input-area--home' : ''}`}>
        {composerNotice ? (
          <div className="chat-composer-notice">
            <Icon name="warning" className="chat-composer-notice__icon" />
            <p className="chat-composer-notice__text" role="status">
              {composerNotice}
            </p>
            <button
              type="button"
              className="chat-composer-notice__close"
              aria-label="Dismiss notice"
              title="Dismiss"
              onClick={() => setComposerNotice('')}
            >
              <Icon name="x" />
            </button>
          </div>
        ) : null}
        {messageQueue.length > 0 ? (
          <div
            className="message-queue"
            role="group"
            aria-label="Queued follow-ups"
            data-send-pipeline={sendPipeline}
            aria-busy={
              sendPipeline === SendPipeline.SENDING || sendPipeline === SendPipeline.STREAMING
            }
          >
            <div className="message-queue__head">
              <Icon name="queue" className="message-queue__icon" />
              <span className="message-queue__label">
                <strong>
                  {queueHeld ? 'Held' : 'Queued'} ({messageQueue.length})
                </strong>
                {queueHeld ? ' — will not auto-send' : ' — runs after this turn'}
              </span>
              <button
                type="button"
                className="message-queue__hold ui-btn ui-btn--sm ui-btn--ghost"
                onClick={toggleQueueHold}
              >
                {queueHeld ? 'Resume' : 'Hold'}
              </button>
            </div>
            <div className="message-queue__items">
              {messageQueue.map((item, i) => {
                const t = queueItemText(item)
                return (
                <button
                  key={`${i}-${t.slice(0, 12)}`}
                  type="button"
                  className="message-queue__item"
                  title="Remove from queue"
                  onClick={() => removeQueuedMessage(i)}
                >
                  <span className="message-queue__text">
                    {t.slice(0, 80)}
                    {t.length > 80 ? '…' : ''}
                  </span>
                  <Icon name="x" className="message-queue__x" />
                </button>
                )
              })}
            </div>
          </div>
        ) : null}
        <div className="chat-input-row">
          {attachments.length > 0 && (
            <div className="chat-attachments">
              {attachments.map((f, i) => (
                <span key={i} className="chat-attachment">
                  <Icon name="file" className="chat-attachment-icon" />
                  <span className="chat-attachment-name" title={f.name}>
                    {f.name}
                  </span>
                  <button
                    type="button"
                    className="chat-attachment-remove"
                    aria-label={`Remove ${f.name}`}
                    title="Remove"
                    onClick={() => removeAttachment(i)}
                  >
                    <Icon name="x" />
                  </button>
                </span>
              ))}
            </div>
          )}
          <div className="chat-input-composer">
            {slashMention?.matches?.length ? (
              <div id="chat-slash-mention-list" className="chat-file-mention" role="listbox" aria-label="Slash commands">
                {slashMention.matches.map((row, i) => (
                  <button
                    key={row.name}
                    type="button"
                    role="option"
                    id={`chat-slash-mention-${i}`}
                    aria-selected={i === slashMention.highlight}
                    className={`chat-file-mention-item${i === slashMention.highlight ? ' chat-file-mention-item--active' : ''}`}
                    onMouseEnter={() => setSlashMention((sm) => (sm ? { ...sm, highlight: i } : null))}
                    onMouseDown={(ev) => {
                      ev.preventDefault()
                      applySlashMention(row.name)
                    }}
                  >
                    <span className="chat-file-mention-path">/{row.name}</span>
                    <span className="chat-slash-mention-hint">{row.description || row.argument_hint || ''}</span>
                  </button>
                ))}
              </div>
            ) : null}
            {fileMention && codingModeEnabled && workspaceRelPaths.length > 0 ? (
              <div
                id="chat-file-mention-list"
                className="chat-file-mention"
                role="listbox"
                aria-label="Project files"
              >
                {fileMention.matches.length === 0 ? (
                  <div className="chat-file-mention-empty" role="option">
                    No matching files
                  </div>
                ) : (
                  <>
                    {fileMention.selectedPaths?.length > 0 ? (
                      <div className="chat-file-mention-hint">
                        {fileMention.selectedPaths.length} selected — Enter to insert · Space to toggle row ·
                        Ctrl/⌘-click rows
                      </div>
                    ) : (
                      <div className="chat-file-mention-hint chat-file-mention-hint--subtle">
                        Ctrl/⌘-click to select multiple, Enter to insert · click inserts one
                      </div>
                    )}
                    {fileMention.matches.map((rel, i) => {
                      const picked = fileMention.selectedPaths?.includes(rel)
                      return (
                        <button
                          key={rel}
                          type="button"
                          role="option"
                          id={`chat-file-mention-${i}`}
                          aria-selected={picked || i === fileMention.highlight}
                          className={`chat-file-mention-item${i === fileMention.highlight ? ' chat-file-mention-item--active' : ''}${picked ? ' chat-file-mention-item--picked' : ''}`}
                          onMouseEnter={() =>
                            setFileMention((fm) => (fm ? { ...fm, highlight: i } : null))
                          }
                          onMouseDown={(ev) => {
                            ev.preventDefault()
                            if (ev.ctrlKey || ev.metaKey) {
                              toggleFileMentionSelect(rel)
                            } else {
                              applyFileMention(rel)
                            }
                          }}
                        >
                          {picked ? (
                            <span className="chat-file-mention-check" aria-hidden>
                              <Icon name="check" />
                            </span>
                          ) : (
                            <span className="chat-file-mention-check-spacer" aria-hidden />
                          )}
                          <span className="chat-file-mention-path">{rel}</span>
                        </button>
                      )
                    })}
                  </>
                )}
              </div>
            ) : null}
            {composerSuggestion && !input.trim() && !sending ? (
              <div className="chat-composer-suggest" role="status">
                <button
                  type="button"
                  className="chat-composer-suggest__chip"
                  onClick={acceptComposerSuggestion}
                  title="Tab accepts this as a draft without sending"
                >
                  <span className="chat-composer-suggest__label">Suggested</span>
                  <span className="chat-composer-suggest__text">{plainMath(composerSuggestion)}</span>
                  <kbd className="ui-kbd">Tab</kbd>
                </button>
                <button
                  type="button"
                  className="chat-composer-suggest__dismiss"
                  aria-label="Dismiss suggestion"
                  onClick={() => setComposerSuggestion('')}
                >
                  Esc
                </button>
              </div>
            ) : null}
            <div className="chat-input-field">
            <textarea
              ref={chatInputRef}
              id="chat-input"
              aria-label="Message"
              placeholder={
                voiceLive
                  ? (VOICE_PHASE_LABEL[voicePhase] || 'Listening…')
                  : sending
                    ? codingModeEnabled
                      ? 'Enter queues a follow-up'
                      : 'Prometheus is working. Enter or Tab queues a follow-up'
                    : composerSuggestion && !input.trim()
                      ? 'Tab accepts the suggestion as a draft'
                    : codingModeEnabled && workspaceSnapshot.trim()
                      ? 'Ask, or @ to mention a file'
                      : webSearchMode
                        ? codingModeEnabled
                          ? 'Ask with web search…'
                          : 'Ask anything. This message also searches the web'
                        : chatWelcomeOpen
                          ? codingModeEnabled
                            ? 'Ask, or / for commands'
                            : 'Ask anything, or type / for commands'
                          : 'Ask a follow-up…'
              }
              rows={1}
              value={input}
              onChange={(e) => {
                setInput(e.target.value)
                if (composerSuggestion) setComposerSuggestion('')
                syncFileMentionFromCaret(e.target.value, e.target.selectionStart, 'input')
              }}
              onSelect={(e) => {
                syncFileMentionFromCaret(e.target.value, e.target.selectionStart, 'select')
              }}
              onClick={(e) => {
                syncFileMentionFromCaret(e.target.value, e.target.selectionStart, 'select')
              }}
              onKeyDown={handleKeyDown}
              onPaste={(e) => {
                const text = e.clipboardData?.getData('text/plain')
                if (text == null || text === '') return
                e.preventDefault()
                const el = e.target
                const start = el.selectionStart ?? el.value.length
                const end = el.selectionEnd ?? start
                const next = el.value.slice(0, start) + text + el.value.slice(end)
                setInput(next)
                requestAnimationFrame(() => {
                  const node = chatInputRef.current
                  if (!node) return
                  const caret = start + text.length
                  node.selectionStart = caret
                  node.selectionEnd = caret
                })
              }}
              autoComplete="off"
              aria-autocomplete={fileMention || slashMention ? 'list' : undefined}
              aria-controls={
                slashMention
                  ? 'chat-slash-mention-list'
                  : fileMention
                    ? 'chat-file-mention-list'
                    : undefined
              }
              aria-expanded={Boolean(
                slashMention?.matches?.length ||
                  (fileMention && codingModeEnabled && workspaceRelPaths.length > 0),
              )}
            />
            </div>
          </div>
          <div className="chat-composer-toolbar">
            <div className="chat-composer-toolbar__start">
              <button
                type="button"
                id="chat-add"
                className="chat-tool-btn"
                aria-label="Attach files"
                title="Attach files"
                onClick={handleAttach}
              >
                {CLIP_MENU_ICON}
              </button>
              <ModeMenu
                runMode={runMode}
                showAllModes={codingModeEnabled}
                onRunMode={async (m) => {
                  try {
                    // QA-37: /chat/new resets the server to Ask. Wait for a pending
                    // New chat so this pick is saved after that reset, not before it.
                    if (newChatPendingRef.current) await newChatPendingRef.current.catch(() => {})
                    await setRunMode(m)
                    setRunModeState(m)
                  } catch (e) {
                    setComposerNotice(e?.message || 'Could not change that mode.')
                  }
                }}
              />
              <AssistanceModeMenu
                assistanceMode={assistanceMode}
                learningEnrolled={learningEnrolled}
                onEnroll={async () => {
                  try {
                    await enrollLearning()
                    setLearningEnrolled(true)
                    setComposerNotice('Learning opted in for this workspace. Coach is available.')
                    return true
                  } catch (e) {
                    setComposerNotice(e?.message || 'Could not opt in to learning.')
                    return false
                  }
                }}
                onAssistanceMode={async (m) => {
                  try {
                    const res = await setAssistanceMode(m)
                    setAssistanceModeState(res?.assistance_mode || m)
                    if (Object.prototype.hasOwnProperty.call(res || {}, 'enrolled')) {
                      setLearningEnrolled(!!res.enrolled)
                    }
                  } catch (e) {
                    setComposerNotice(e?.message || 'Could not change assistance mode.')
                  }
                }}
              />
              <ComposerPluginsMenu
                webOn={webSearchMode}
                onToggleWeb={toggleWebSearchMode}
                onOpenPlugins={() => setPanel(ShellPanel.PLUGINS)}
                onNotice={setComposerNotice}
              />
              <input type="file" ref={fileInputRef} style={{ display: 'none' }} multiple onChange={onFileChange} />
            </div>
            <div className="chat-composer-toolbar__end">
              <button
                type="button"
                className="chat-dictate-btn"
                title="Hold to dictate"
                aria-label={listening ? 'Dictating' : 'Hold to dictate'}
                aria-pressed={listening}
                disabled={voiceLive}
                onPointerDown={(e) => {
                  if (e.button != null && e.button !== 0) return
                  e.preventDefault()
                  const Rec = window.SpeechRecognition || window.webkitSpeechRecognition
                  if (!Rec) {
                    setComposerNotice('Dictation is not available here. Type your message instead.')
                    return
                  }
                  e.currentTarget.setPointerCapture?.(e.pointerId)
                  voiceHeldRef.current = true
                  voicePrefixRef.current = chatInputRef.current?.value || ''
                  const rec = new Rec()
                  rec.lang = 'en-US'
                  rec.continuous = true
                  rec.interimResults = true
                  rec.onresult = (ev) => {
                    const said = speechTranscript(ev.results)
                    if (!said) return
                    setInput(composeTalk(voicePrefixRef.current, said))
                  }
                  rec.onerror = () => {
                    voiceHeldRef.current = false
                    applyDictation(DictationPhase.IDLE)
                  }
                  rec.onend = () => {
                    if (!voiceHeldRef.current) {
                      applyDictation(DictationPhase.IDLE)
                      return
                    }
                    try {
                      rec.start()
                    } catch {
                      voiceHeldRef.current = false
                      applyDictation(DictationPhase.IDLE)
                    }
                  }
                  voiceRecRef.current = rec
                  applyDictation(DictationPhase.LISTENING)
                  try {
                    rec.start()
                  } catch {
                    voiceHeldRef.current = false
                    applyDictation(DictationPhase.IDLE)
                  }
                }}
                onPointerUp={() => {
                  voiceHeldRef.current = false
                  try {
                    voiceRecRef.current?.stop()
                  } catch {
                    /* ignore */
                  }
                  applyDictation(DictationPhase.IDLE)
                }}
                onPointerCancel={() => {
                  voiceHeldRef.current = false
                  try {
                    voiceRecRef.current?.stop()
                  } catch {
                    /* ignore */
                  }
                  applyDictation(DictationPhase.IDLE)
                }}
              >
                {MIC_ICON}
              </button>
              <span className="sr-only" role="status">
                {voiceLive ? (VOICE_PHASE_LABEL[voicePhase] || 'Voice is on') : ''}
              </span>
              <button
                type="button"
                id="chat-send"
                className={`chat-primary-btn${composerPrimaryMod ? ` ${composerPrimaryMod}` : ''}`}
                aria-label={
                  composerPrimary === ComposerPrimary.STREAM_STOP
                    ? 'Stop'
                    : composerPrimary === ComposerPrimary.SEND_TEXT
                      ? 'Send'
                      : composerPrimary === ComposerPrimary.VOICE_HANGUP
                        ? 'End voice'
                        : 'Start voice'
                }
                title={
                  composerPrimary === ComposerPrimary.STREAM_STOP
                    ? 'Stop'
                    : composerPrimary === ComposerPrimary.SEND_TEXT
                      ? voiceLive
                        ? 'Send this into the voice session'
                        : 'Send'
                      : composerPrimary === ComposerPrimary.VOICE_HANGUP
                        ? 'End voice'
                        : 'Start voice. Use headphones so the microphone does not hear the reply.'
                }
                aria-pressed={composerPrimary === ComposerPrimary.VOICE_HANGUP ? true : undefined}
                onClick={onPrimaryAction}
              >
                {composerPrimary === ComposerPrimary.STREAM_STOP ? (
                  STOP_SQUARE_ICON
                ) : composerPrimary === ComposerPrimary.SEND_TEXT ? (
                  SEND_ARROW_ICON
                ) : composerPrimary === ComposerPrimary.VOICE_HANGUP ? (
                  <VoiceBars phase={voicePhase} />
                ) : (
                  WAVEFORM_ICON
                )}
              </button>
            </div>
          </div>
        </div>
        <div className="chat-composer-hint">
          <span className="chat-composer-hint__mode">
            <ChatGlyph name={(COMPOSER_MODE_NOTES[runMode] || COMPOSER_MODE_NOTES.ask).icon} />
            {(COMPOSER_MODE_NOTES[runMode] || COMPOSER_MODE_NOTES.ask).text}
          </span>
          <span className="chat-composer-hint__keys">
            {sending ? (
              <>
                <kbd className="ui-kbd">Enter</kbd> or <kbd className="ui-kbd">Tab</kbd> queues a follow-up
              </>
            ) : composerSuggestion && !input.trim() ? (
              <>
                <kbd className="ui-kbd">Tab</kbd> accepts draft
                <kbd className="ui-kbd chat-composer-hint__gap">Esc</kbd> dismiss
              </>
            ) : (
              <>
                <kbd className="ui-kbd">Enter</kbd> to send
                <kbd className="ui-kbd chat-composer-hint__gap">Shift</kbd>
                <kbd className="ui-kbd">Enter</kbd> new line
              </>
            )}
          </span>
        </div>
      </div>
      {chatWelcomeOpen ? (
        <ChatHomeCards
          starters={codingModeEnabled ? CODING_STARTERS : CHAT_STARTERS}
          setup={
            setupSurfaceShowsHome(setupSurface, { welcomeOpen: chatWelcomeOpen })
              ? {
                  title:
                    localSelected && !localInstalled
                      ? 'Finish setting up your model'
                      : 'Add a key or a model to start chatting',
                  message: setupMessage,
                }
              : null
          }
          onOpenSettings={() => setPanel(ShellPanel.SETTINGS)}
          onPick={(prompt) => {
            setInput(prompt)
            requestAnimationFrame(() => {
              const el = chatInputRef.current
              if (!el) return
              el.focus()
              el.setSelectionRange(prompt.length, prompt.length)
            })
          }}
        />
      ) : null}
    </>
  )

  const requestDeleteChat = (chatId) => {
    if (!chatId || chatDeleteBusy) return
    const title = (chats || []).find((c) => c.id === chatId)?.title?.trim() || 'New chat'
    setChatDeleteError('')
    setChatPendingDelete({ id: chatId, title })
  }

  const deleteChatAfterConfirm = async () => {
    const chatId = chatPendingDelete?.id
    if (!chatId || chatDeleteBusy) return
    setChatDeleteBusy(true)
    setChatDeleteError('')
    try {
      await deleteChat(chatId)
      if (currentChatId === chatId) {
        setCurrentChatIdState(null)
        setMessages([])
      }
      setChatPendingDelete(null)
      await refreshChatList()
    } catch (err) {
      console.error(err)
      setChatDeleteError(err?.message || 'Could not delete chat.')
    } finally {
      setChatDeleteBusy(false)
    }
  }

  const runChatCommand = async (command) => {
    const draft = input
    await handleSend({ text: command })
    if (draft) setInput((current) => current || draft)
  }

  const inferenceBudgetText = inferenceBudgetLine(
    localModelsInfo?.runtime?.inference_budget || runtimeBudget,
  )
  const suggestedModel = (localModelsInfo?.catalog || []).find(
    (row) => row.id === localModelsInfo?.suggested_model_id,
  )
  const suggestedDetail = suggestedModel
    ? [
        'Runs on this computer.',
        suggestedModel.size_gb ? `About ${suggestedModel.size_gb} GB.` : '',
        'Nothing is sent to a cloud model.',
      ]
        .filter(Boolean)
        .join(' ')
    : ''
  const googleStatus = classifyGoogleAuth(googleAuth)
  const googleChip = googleAuthChip(googleStatus)
  const gmailProbe =
    googleStatus === GoogleAuthStatus.CONNECTED ? classifyGmailProbe(gmailStatus) : GmailProbe.HIDDEN
  return (
    <div className={`app${debugEnabled ? ' app--debug' : ''}`}>
      <Sidebar
        chats={generalChats}
        currentChatId={currentChatId}
        panel={panel}
        liveChatIds={new Set([...activeRuns.map((r) => r.chat_id), sendingChatId || ''].filter(Boolean))}
        onSelectChat={(chatId) => {
          if (chatId !== currentChatId) selectChat(chatId)
          setPanel(ShellPanel.CHATS)
        }}
        onDeleteChat={requestDeleteChat}
        onNewChat={() => {
          if (newChatPendingRef.current) return newChatPendingRef.current
          const pending = (async () => {
            try {
              // QA-26: clear the view and reset the mode first, so a prompt typed
              // while the old run is being stopped lands in the new chat.
              setMessages([])
              setRunModeState('ask')
              setPanel(ShellPanel.CHATS)
              const modeP = setRunMode('ask').catch(() => {})
              await stopEverything()
              const chatId = await createNewChat()
              currentChatIdRef.current = chatId
              setCurrentChatIdState(chatId)
              setMessages([])
              await modeP
            } catch (e) {
              console.error(e)
            } finally {
              newChatPendingRef.current = null
            }
            refreshChatList().catch(() => {})
          })()
          newChatPendingRef.current = pending
          return pending
        }}
        searchQuery={chatSearchQ}
        searchHits={chatSearchHits}
        onSearchChange={(v) => {
          setChatSearchQ(v)
          if (chatSearchTimerRef.current) clearTimeout(chatSearchTimerRef.current)
          if (!v.trim()) {
            setChatSearchHits([])
            return
          }
          chatSearchTimerRef.current = setTimeout(async () => {
            try {
              const data = await searchChats(v.trim())
              setChatSearchHits(Array.isArray(data?.hits) ? data.hits : [])
            } catch {
              setChatSearchHits([])
            }
          }, 250)
        }}
        agents={agents}
        hiddenAgents={hiddenAgents}
        activeAgentId={agentEditorId}
        onOpenAgent={setAgentEditorId}
        onNewAgent={() => {
          setCreateAgentError('')
          setCreateAgentOpen(true)
        }}
        bookmarks={bookmarks}
        onOpenBookmark={(b) => {
          if (b.chat_id && b.chat_id !== currentChatId) selectChat(b.chat_id)
          setPanel(ShellPanel.CHATS)
        }}
        codingMode={codingModeEnabled}
        projectLabel={workspaceSnapshot.trim() || workspaceDiskPath ? workspaceDisplayLabel() || 'Project linked' : ''}
        onToggleCoding={() => {
          if (!codingModeEnabled) setPanel(ShellPanel.CHATS)
          setCodingModeEnabled(!codingModeEnabled)
        }}
        runningCount={activeRuns.length}
        waitingCount={pendingApprovals.length}
        onOpenActivity={() => setPanel(ShellPanel.ACTIVITY)}
        onOpenUsage={() => setPanel(ShellPanel.USAGE)}
        onOpenPlugins={() => setPanel(ShellPanel.PLUGINS)}
        onOpenPersonal={() => setPanel(ShellPanel.PERSONAL)}
        onOpenSettings={() => setPanel(ShellPanel.SETTINGS)}
        userName={nameFromFacts(facts)}
        userDetail="Chats stay on this PC"
      />
      <div className="app-main">
        <TitleBar
          panel={panel}
          chatTitle={generalChats.find((c) => c.id === currentChatId)?.title || 'New chat'}
          canBranchChat={Boolean(currentChatId) && messages.length > 0 && !sending}
          canRunChatCommands={Boolean(currentChatId) && messages.length > 0 && !sending && attachments.length === 0}
          canDeleteChat={Boolean(currentChatId)}
          onBranchChat={() => handleForkFrom(messages.length - 1)}
          onCompactChat={() => runChatCommand('/compact')}
          onHandoffChat={() => runChatCommand('/handoff')}
          onDeleteChat={() => requestDeleteChat(currentChatId)}
          modelName={
            modelProvider === 'local'
              ? localModelId === 'external'
                ? localModelsInfo?.endpoint?.model ||
                  localModelsInfo?.endpoint?.base_url ||
                  'Local server'
                : (localModelsInfo?.catalog || []).find((m) => m.id === localModelId)?.name || 'Local model'
              : modelShortName(modelCapabilities?.[modelProvider]?.model) || providerFallbackName(modelProvider)
          }
          modelProvider={
            localModelLoading
              ? 'Loading…'
              : [
                  modelProvider === 'local' ? 'Local' : providerVendor(modelProvider),
                  modelProvider === 'local' && localModelId === 'external'
                    ? ''
                    : formatContextTokens(
                        modelProvider === 'local'
                          ? localDisplayContext
                          : modelCapabilities?.[modelProvider]?.context_tokens,
                      ),
                  (() => {
                    const cap = modelCapabilities?.[modelProvider]
                    const effort = (cap?.efforts || []).find((e) => e.id === modelEffort)
                    if (!effort || modelEffort === cap?.default) return ''
                    return effort.label
                  })(),
                  modelFast && modelCapabilities?.[modelProvider]?.fast ? 'Fast' : '',
                ]
                  .filter(Boolean)
                  .join(' · ')
          }
          modelReady={!setupKnown || headerModelReady}
          modelLoading={localModelLoading}
          modelOptions={titlebarModelOptions}
          onSelectModel={applyModelChoice}
          onOpenModelSettings={() => {
            setPanel(ShellPanel.SETTINGS)
            window.setTimeout(() => document.getElementById('settings-model')?.scrollIntoView({ block: 'start' }), 60)
          }}
          codingMode={codingModeEnabled}
          projectLabel={workspaceSnapshot.trim() || workspaceDiskPath ? workspaceDisplayLabel() || 'Project linked' : ''}
          projectPath={workspaceDiskPath}
          onOpenFolder={() => pickLocalProjectFolder()}
          openFolderBusy={projectImportBusy}
          openFolderDisabled={projectImportBusy || sending}
        />
        <DownloadProgress
          job={
            localModelJobIsBusy(localJob?.status) &&
            !(
              localRuntimeReady &&
              parseLocalModelJobStatus(localJob?.status) === LocalModelJobStatus.LOADING
            )
              ? localJob
              : localModelLoading
                ? applyLocalModelJob(null, LocalModelJobStatus.LOADING, {
                    progress: 0,
                    received: 0,
                    total: 0,
                    model_id: localModelId,
                    message: 'Loading model weights into memory…',
                  })
                : null
          }
          onCancel={cancelLocalDownload}
        />
        <main className="app-sheet">
      {chatPendingDelete ? (
        <ChatDeleteToast
          key={chatPendingDelete.id}
          title={chatPendingDelete.title}
          busy={chatDeleteBusy}
          error={chatDeleteError}
          onCancel={() => {
            if (!chatDeleteBusy) setChatPendingDelete(null)
          }}
          onConfirm={deleteChatAfterConfirm}
        />
      ) : null}
      {appNotice ? (
        <div className="app-notice" role="status">
          <Icon name="info" className="app-notice__icon" />
          <p>{appNotice}</p>
          <button
            type="button"
            className="app-notice__dismiss"
            aria-label="Dismiss notice"
            title="Dismiss"
            onClick={() => setAppNotice('')}
          >
            <Icon name="x" />
          </button>
        </div>
      ) : null}
      <div
        className={`app-body${codingModeEnabled && panel === ShellPanel.CHATS ? ' app-body--coding-chats' : ''}${agentEditorId ? ' app-body--agent-edit' : ''}`}
      >
        {codingModeEnabled ? (
        <>
        <aside
          className="sidebar sidebar--explorer"
          aria-label="Project explorer"
          style={{ width: codingLayoutWidths.explorer }}
        >
          <div className="sidebar-panel sidebar-panel--explorer">
            <input
              ref={projectFolderInputRef}
              type="file"
              style={{ display: 'none' }}
              onChange={onProjectFolderInputChange}
              webkitdirectory=""
              directory=""
              multiple
            />
            {!(workspaceSnapshot.trim() || workspaceLocalLabel.trim() || workspaceDiskPath || workspaceRelPaths.length) ? (
              <div className="explorer-empty">
                <span className="explorer-empty__icon" aria-hidden>
                  <Icon name="folderPlus" />
                </span>
                <h2 className="explorer-empty__title">Open a project</h2>
                <p className="explorer-empty__text">
                  Choose a folder. Prometheus can read it and will show any edits for you to keep or discard.
                </p>
                <button
                  type="button"
                  className="ui-btn ui-btn--primary explorer-empty__btn"
                  onClick={() => pickLocalProjectFolder()}
                  disabled={projectImportBusy || sending}
                >
                  {projectImportBusy ? 'Reading folder…' : 'Open folder'}
                </button>
              </div>
            ) : null}
            {workspaceSnapshot.trim() || workspaceLocalLabel.trim() || workspaceDiskPath || workspaceRelPaths.length ? (
              <>
                <div className="explorer-project">
                  <div className="explorer-project__head">
                    <span className="explorer-project__icon" aria-hidden>
                      {REPO_FOLDER_ICON}
                    </span>
                    <div className="explorer-project__meta">
                      <h2 className="explorer-project__name" title={workspaceLocalLabel}>
                        {workspaceDisplayLabel() || 'Project'}
                      </h2>
                      <span className="explorer-project__path" title={workspaceDiskPath || undefined}>
                        <span dir="ltr">{workspaceDiskPath ? workspaceDiskPath : 'Indexed in this browser'}</span>
                      </span>
                    </div>
                  </div>
                  <div className="explorer-project__toolbar" role="group" aria-label="Project actions">
                    <button
                      type="button"
                      className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
                      title="Restore the latest file checkpoint (SWE turn or last write)"
                      aria-label="Restore checkpoint"
                      disabled={!latestRestorableCheckpoint}
                      onClick={() => latestRestorableCheckpoint && restoreCheckpointById(latestRestorableCheckpoint.id)}
                    >
                      <Icon name="restore" />
                    </button>
                    <button
                      type="button"
                      className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
                      title="Undo the last project file edit"
                      aria-label="Undo project file edit"
                      disabled={!workspaceUndoUi.canUndo}
                      onClick={() => applyWorkspaceUndo()}
                    >
                      <Icon name="undo" />
                    </button>
                    <button
                      type="button"
                      className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
                      title="Redo a previously undone project file edit"
                      aria-label="Redo project file edit"
                      disabled={!workspaceUndoUi.canRedo}
                      onClick={() => applyWorkspaceRedo()}
                    >
                      <Icon name="redo" />
                    </button>
                    <span className="explorer-project__toolbar-gap" aria-hidden />
                    <button
                      type="button"
                      className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
                      title="Pick another folder"
                      aria-label="Pick another folder"
                      onClick={() => pickLocalProjectFolder()}
                      disabled={projectImportBusy}
                    >
                      <Icon name="folderOpen" />
                    </button>
                    <button
                      type="button"
                      className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm explorer-project__remove"
                      title="Remove project"
                      aria-label="Remove project"
                      onClick={clearProjectContext}
                    >
                      <Icon name="x" />
                    </button>
                  </div>
                </div>
                {workspaceRelPaths.length > 0 ? (
                  <ProjectFileTree
                    rootLabel={workspaceLocalLabel || 'Project'}
                    relPaths={workspaceRelPaths}
                    onFileOpen={openProjectFile}
                    activePath={filePreview?.relPath || ''}
                  />
                ) : (
                  <div className="explorer-tree-empty" role="status">
                    <span className="ui-label">Files</span>
                    <p className="explorer-tree-empty__text">
                      {projectImportBusy ? 'Reading folder…' : 'Loading the file tree…'}
                    </p>
                    {!projectImportBusy ? (
                      <button type="button" className="ui-btn ui-btn--sm" onClick={reloadWorkspaceTree}>
                        Load files
                      </button>
                    ) : null}
                  </div>
                )}
              </>
            ) : null}
          </div>
        </aside>
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize project explorer"
          aria-valuenow={codingLayoutWidths.explorer}
          aria-valuemin={EXPLORER_PANEL.min}
          aria-valuemax={EXPLORER_PANEL.max}
          title="Drag to resize explorer"
          tabIndex={0}
          className="panel-resizer"
          onPointerDown={onExplorerPanelResizePointerDown}
          onKeyDown={(e) => {
            if (e.key === 'ArrowLeft') {
              e.preventDefault()
              nudgeExplorerPanel(-16)
            } else if (e.key === 'ArrowRight') {
              e.preventDefault()
              nudgeExplorerPanel(16)
            }
          }}
        />
        </>
        ) : null}
        {codingModeEnabled && panel === ShellPanel.CHATS ? (
          <div className="main-column main-column--coding-ide">
            <div className="coding-workbench">
              <CodingIdeHost
                tabs={openTabs}
                activePath={activePath}
                onSelect={(path) => setActivePath(normalizeRelPath(path))}
                onClose={closeEditorTab}
                onSave={saveProjectFile}
                onRun={runOpenWorkspaceFile}
                onDraftChange={rememberEditorDraft}
                onSelectionChange={rememberEditorSelection}
                colorScheme={colorScheme}
                pendingSession={visibleWorkspaceEditsSession}
                workspaceLabel={workspaceDisplayLabel() || ''}
                resolveBaseContent={resolveWorkspaceFileBase}
                onWriteFile={saveProjectFile}
                onDismissReview={() => {
                  setPendingWorkspaceEdits(null)
                  setWorkspaceReviewHiddenPaths(new Set())
                }}
                onOpenFile={openProjectFile}
                activeFileIndex={workspaceReviewFileIndex}
                onActiveFileIndexChange={setWorkspaceReviewFileIndex}
                onFileRemovedFromQueue={(p) =>
                  setWorkspaceReviewHiddenPaths((s) => new Set(s).add(p))
                }
                hideInlineDiffs={hideInlineDiffs}
                onAcceptHunkApplied={acceptEditorHunk}
                onRejectHunkApplied={rejectEditorHunk}
                onAcceptFileApplied={acceptEditorFile}
                onRejectFileApplied={rejectEditorFile}
                emptyState={
                  <div className="coding-workbench-empty">
                    <div className="coding-workbench-empty__inner">
                      <span className="coding-workbench-empty__icon" aria-hidden>
                        <Icon name="code" />
                      </span>
                      <h2 className="coding-workbench-empty__title">Coding workspace</h2>
                      <p className="coding-workbench-empty__text">
                        Files you open and edits Prometheus proposes show up here.
                      </p>
                      <ul className="coding-workbench-empty__steps">
                        <li className="coding-workbench-empty__step">
                          <span className="coding-workbench-empty__step-icon" aria-hidden>
                            <Icon name="file" />
                          </span>
                          <span>
                            <span className="coding-workbench-empty__step-title">
                              {workspaceSnapshot.trim() || workspaceLocalLabel.trim() || workspaceDiskPath || workspaceRelPaths.length
                                ? 'Open a file from the explorer'
                                : 'Open a project folder'}
                            </span>
                            <span className="coding-workbench-empty__step-text">
                              {workspaceSnapshot.trim() || workspaceLocalLabel.trim() || workspaceDiskPath || workspaceRelPaths.length
                                ? 'Preview it here and edit it in place.'
                                : 'Use Open folder in the explorer to get started.'}
                            </span>
                          </span>
                        </li>
                        <li className="coding-workbench-empty__step">
                          <span className="coding-workbench-empty__step-icon" aria-hidden>
                            <Icon name="chat" />
                          </span>
                          <span>
                            <span className="coding-workbench-empty__step-title">Ask Prometheus for a change</span>
                            <span className="coding-workbench-empty__step-text">
                              Proposed edits open here as diffs for you to review.
                            </span>
                          </span>
                        </li>
                      </ul>
                      <p className="coding-workbench-empty__keys">
                        <span>
                          <kbd className="ui-kbd">Ctrl</kbd>
                          <kbd className="ui-kbd">S</kbd>
                          Save
                        </span>
                        <span>
                          <kbd className="ui-kbd">F5</kbd>
                          Run file
                        </span>
                      </p>
                    </div>
                  </div>
                }
              />
            </div>
            <div
              role="separator"
              aria-orientation="vertical"
              aria-label="Resize chat panel"
              aria-valuenow={codingLayoutWidths.chatRail}
              aria-valuemin={CHAT_RAIL_PANEL.min}
              aria-valuemax={CHAT_RAIL_PANEL.max}
              title="Drag to resize chat"
              tabIndex={0}
              className="panel-resizer"
              onPointerDown={onChatRailResizePointerDown}
              onKeyDown={(e) => {
                if (e.key === 'ArrowLeft') {
                  e.preventDefault()
                  nudgeChatRailPanel(16)
                } else if (e.key === 'ArrowRight') {
                  e.preventDefault()
                  nudgeChatRailPanel(-16)
                }
              }}
            />
            <div
              className="coding-chat-rail"
              style={{ width: codingLayoutWidths.chatRail }}
            >
              <header className="chat-rail-header">
                <span className="chat-rail-header__icon" aria-hidden>
                  <Icon name="code" />
                </span>
                <div className="chat-rail-header__titles">
                  <span className="chat-rail-header__kicker">Coding mode</span>
                  <span
                    className={`chat-rail-header__project${workspaceSnapshot.trim() ? '' : ' chat-rail-header__project--idle'}`}
                    title={workspaceDisplayLabel() || ''}
                  >
                    {workspaceSnapshot.trim() || workspaceDiskPath ? workspaceDisplayLabel() || 'Project linked' : 'No folder linked'}
                  </span>
                </div>
              </header>
              {visibleWorkspaceEditsSession && !hideInlineDiffs ? (
                <CodingEditSummaryCards
                  session={visibleWorkspaceEditsSession}
                  resolveBaseContent={resolveWorkspaceFileBase}
                  activePath={visibleWorkspaceEditsSession.files[workspaceReviewFileIndex]?.path}
                  onSelectPath={selectWorkspaceEditFile}
                />
              ) : null}
              <div className="chat-container chat-container--rail">{chatMainInner}</div>
              <ChatTerminalPanel ref={terminalRef} />
              {canvasOpen ? (
                <ShareableCanvas
                  canvasId={activeCanvasId}
                  chatId={currentChatId}
                  onClose={() => setCanvasOpen(false)}
                  onCanvasId={setActiveCanvasId}
                />
              ) : null}
            </div>
          </div>
        ) : (
          <div className="main-column">
        {panel === ShellPanel.CHATS ? (
        <div className={`chat-container${filePreview ? ' chat-container--file-preview-open' : ''}`}>
          <ChatFilePreview
            preview={filePreview}
            onClose={() => setFilePreview(null)}
            onSave={codingModeEnabled ? saveProjectFile : null}
            onRun={runOpenWorkspaceFile}
            onDraftChange={rememberEditorDraft}
            colorScheme={colorScheme}
          />
          {chatMainInner}
          {codingModeEnabled ? <ChatTerminalPanel ref={terminalRef} /> : null}
          {canvasOpen ? (
            <ShareableCanvas
              canvasId={activeCanvasId}
              chatId={currentChatId}
              onClose={() => setCanvasOpen(false)}
              onCanvasId={setActiveCanvasId}
            />
          ) : null}
        </div>
        ) : null}
        {panel === ShellPanel.ACTIVITY ? (
          <div className="main-panel main-panel--activity">
            <div className="main-panel-inner activity-list">
              <div className="activity-page">
                <header className="activity-header">
                  <h1 className="activity-title sr-only">Activity</h1>
                  <p className="activity-subtitle">
                    Follow the calm status of each run, answer approvals, and find replies you pinned. Expand a chat’s
                    Process trail when you need the tool dumps.
                  </p>
                </header>
                <section className="activity-section ui-card" aria-labelledby="activity-runs-title">
                  <div className="activity-section__head">
                    <h2 id="activity-runs-title" className="activity-section__title">
                      Runs and approvals
                    </h2>
                    {pendingApprovals.length > 0 ? (
                      <span className="ui-chip ui-chip--warning">{pendingApprovals.length} waiting on you</span>
                    ) : null}
                  </div>
                  {runControlBlock || (
                    <div className="activity-empty">
                      <span className="activity-empty__icon" aria-hidden="true">
                        <Icon name="activity" />
                      </span>
                      <div className="activity-empty__body">
                        <p className="activity-empty__title">Nothing running right now</p>
                        <p className="activity-empty__text">
                          When Prometheus works on a task, you can steer it, stop it, and approve its steps here.
                        </p>
                      </div>
                      <button type="button" className="ui-btn ui-btn--sm activity-empty__action" onClick={() => setPanel(ShellPanel.CHATS)}>
                        Go to chats
                      </button>
                    </div>
                  )}
                </section>
                <section className="activity-section ui-card" aria-labelledby="activity-queue-title">
                  <div className="activity-section__head">
                    <h2 id="activity-queue-title" className="activity-section__title">
                      Queued follow-ups
                    </h2>
                    {messageQueue.length ? (
                      <>
                        <span className="ui-chip">{messageQueue.length}</span>
                        {queueHeld ? <span className="ui-chip ui-chip--warning">Held</span> : null}
                        <button type="button" className="ui-btn ui-btn--sm activity-section__action" onClick={toggleQueueHold}>
                          {queueHeld ? 'Resume' : 'Hold'}
                        </button>
                      </>
                    ) : null}
                  </div>
                  {messageQueue.length ? (
                    <>
                      <p className="activity-section__hint">
                        {queueHeld
                          ? 'These will not send until you resume.'
                          : 'These send one at a time after the current reply.'}
                      </p>
                      <ul className="activity-rows">
                        {messageQueue.map((item, i) => (
                          <li key={`${i}-${queueItemText(item).slice(0, 12)}`} className="activity-row activity-queue-item">
                            <span className="activity-queue-item__index" aria-hidden="true">
                              {i + 1}
                            </span>
                            <p className="activity-queue-item__text">{queueItemText(item)}</p>
                            <button
                              type="button"
                              className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm activity-row__remove"
                              title="Remove from queue"
                              aria-label="Remove from queue"
                              onClick={() => removeQueuedMessage(i)}
                            >
                              <Icon name="x" />
                            </button>
                          </li>
                        ))}
                      </ul>
                    </>
                  ) : (
                    <div className="activity-empty">
                      <span className="activity-empty__icon" aria-hidden="true">
                        <Icon name="listPlus" />
                      </span>
                      <div className="activity-empty__body">
                        <p className="activity-empty__title">No queued messages</p>
                        <p className="activity-empty__text">
                          While a reply is running, press Enter or Tab to line up your next message.
                        </p>
                      </div>
                    </div>
                  )}
                </section>
                <section className="activity-section ui-card" aria-labelledby="activity-pins-title">
                  <div className="activity-section__head">
                    <h2 id="activity-pins-title" className="activity-section__title">
                      Pinned replies
                    </h2>
                    {bookmarks.length ? <span className="ui-chip">{bookmarks.length}</span> : null}
                  </div>
                  {bookmarks.length === 0 ? (
                    <div className="activity-empty">
                      <span className="activity-empty__icon" aria-hidden="true">
                        <Icon name="pin" />
                      </span>
                      <div className="activity-empty__body">
                        <p className="activity-empty__title">No pinned replies yet</p>
                        <p className="activity-empty__text">Pin an assistant reply in a chat to keep it here.</p>
                      </div>
                    </div>
                  ) : (
                    <ul className="activity-rows">
                      {bookmarks.map((b) => {
                        const fromChat = chats.find((c) => c.id === b.chat_id)?.title
                        return (
                          <li key={b.id} className="activity-row activity-pin">
                            <button
                              type="button"
                              className="activity-pin__open"
                              onClick={() => {
                                if (b.chat_id) selectChat(b.chat_id)
                                setPanel(ShellPanel.CHATS)
                              }}
                            >
                              <span className="activity-pin__icon" aria-hidden="true">
                                <Icon name="pin" />
                              </span>
                              <span className="activity-pin__text">
                                <span className="activity-pin__title">{b.title || 'Pin'}</span>
                                {fromChat ? <span className="activity-pin__meta">{fromChat}</span> : null}
                              </span>
                              <Icon name="chevronRight" className="activity-pin__go" />
                            </button>
                            <button
                              type="button"
                              className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm activity-row__remove"
                              title="Remove pin"
                              aria-label={`Remove pin: ${b.title || 'Pin'}`}
                              onClick={async () => {
                                await deleteBookmark(b.id)
                                refreshBookmarks()
                              }}
                            >
                              <Icon name="x" />
                            </button>
                          </li>
                        )
                      })}
                    </ul>
                  )}
                </section>
              </div>
            </div>
          </div>
        ) : null}
        {panel === ShellPanel.USAGE ? (
          <div className="main-panel main-panel--usage">
            <div className="main-panel-inner">
              <UsagePage />
            </div>
          </div>
        ) : null}
        {panel === ShellPanel.PLUGINS ? (
          <div className="main-panel main-panel--plugins">
            <div className="main-panel-inner">
              <PluginsPage />
            </div>
          </div>
        ) : null}
        {panel === ShellPanel.PERSONAL ? (
          <div className="main-panel main-panel--personal">
            <div className="main-panel-inner">
              <PersonalInfoPage />
            </div>
          </div>
        ) : null}
        {panel === ShellPanel.SETTINGS ? (
          <div className="main-panel main-panel--settings">
            <div className="main-panel-inner settings-panel">
              <div className="settings-page">
                <nav className="settings-nav" aria-label="Settings sections">
                  <a className="settings-nav__link" href="#settings-appearance">Appearance</a>
                  <a className="settings-nav__link" href="#settings-coding">Coding</a>
                  <a className="settings-nav__link" href="#settings-model">Model</a>
                  <a className="settings-nav__link" href="#settings-keys">API keys</a>
                  <a className="settings-nav__link" href="#settings-privacy">Privacy & safety</a>
                  <a className="settings-nav__link" href="#settings-google">Google</a>
                  <a className="settings-nav__link" href="#settings-memory">Memory</a>
                  <a className="settings-nav__link" href="#settings-memory-map">Memory map</a>
                  <a className="settings-nav__link" href="#settings-checkpoints">Checkpoints</a>
                  <a
                    className="settings-nav__link"
                    href="#settings-advanced"
                    onClick={() => {
                      const advanced = document.getElementById('settings-advanced')
                      if (advanced) advanced.open = true
                    }}
                  >
                    Advanced
                  </a>
                </nav>
                <div className="settings-main">
                  <header className="settings-page__header">
                    <h1 className="settings-page__title sr-only">Settings</h1>
                    <p className="settings-page__subtitle">
                      Choose how Prometheus looks, which model it uses, and what it may do on this computer.
                    </p>
                  </header>
                  {settingsRepair?.needed ? (
                    <div className="settings-repair-banner" role="alert">
                      <div className="settings-repair-banner__text">
                        <strong className="settings-repair-banner__title">Settings file was repaired</strong>
                        <p className="settings-repair-banner__detail">
                          {settingsRepair.recovered_from === 'last_good'
                            ? 'The previous settings file was damaged. Prometheus restored the last good backup.'
                            : 'The previous settings file was damaged. Prometheus loaded safe defaults.'}
                          {settingsRepair.detail ? ` (${settingsRepair.detail})` : ''}
                        </p>
                      </div>
                      <button
                        type="button"
                        className="ui-btn ui-btn--sm"
                        onClick={async () => {
                          try {
                            await acknowledgeSettingsRepair()
                            setSettingsRepair(null)
                          } catch (err) {
                            setAppNotice(err?.message || 'Could not dismiss the settings repair notice.')
                          }
                        }}
                      >
                        Dismiss
                      </button>
                    </div>
                  ) : null}
                  <div className="settings-page__runs">{runControlBlock}</div>
                  <section id="settings-appearance" className="settings-card ui-card" aria-labelledby="settings-appearance-title">
                    <div className="settings-card__head">
                      <h2 id="settings-appearance-title" className="settings-label">Appearance</h2>
                      <p className="settings-description">
                        Pick the look you like. It changes right away and is saved on this computer.
                      </p>
                    </div>
                    <ThemePicker value={themeChoice} onChange={setThemeChoice} />
                  </section>
                  <section id="settings-coding" className="settings-card ui-card" aria-labelledby="settings-coding-title">
                    <div className="settings-card__head">
                      <h2 id="settings-coding-title" className="settings-label">Coding</h2>
                      <p className="settings-description">
                        Work on a project folder next to the chat, with a file explorer, an editor, and a terminal.
                      </p>
                    </div>
                    <div className="settings-row">
                      <div className="settings-row__text">
                        <span className="settings-row__label" id="settings-coding-label">
                          Coding mode
                        </span>
                        <p className="settings-row__desc" id="settings-coding-desc">
                          Turn this on to open a project folder. Prometheus can propose edits, and you choose what to
                          keep.
                        </p>
                      </div>
                      <div className="settings-row__control">
                        <button
                          type="button"
                          role="switch"
                          className="settings-switch"
                          aria-checked={codingModeEnabled}
                          aria-labelledby="settings-coding-label"
                          aria-describedby="settings-coding-desc"
                          onClick={() => {
                            if (!codingModeEnabled) {
                              setCodingModeEnabled(true)
                            } else {
                              setCodingModeEnabled(false)
                            }
                          }}
                        />
                      </div>
                    </div>
                  </section>
                  <section id="settings-model" className="settings-card ui-card" aria-labelledby="settings-model-title">
                    <div className="settings-card__head">
                      <h2 id="settings-model-title" className="settings-label">Model</h2>
                      <p className="settings-description">
                        Use a cloud model, or download one that runs on this computer. The suggested download is chosen
                        from the memory on this PC.
                      </p>
                    </div>
                    <div className="settings-row">
                      <div className="settings-row__text">
                        <label className="settings-row__label" htmlFor="settings-model-provider">
                          Provider
                        </label>
                        <p className="settings-row__desc">
                          Cloud models need an API key. Local choices are a localhost server (Ollama, LM Studio, …)
                          or models already downloaded on this PC.
                          {contextWindowSummary(modelCapsForSummary)
                            ? ` ${contextWindowSummary(modelCapsForSummary)}`
                            : ''}
                        </p>
                      </div>
                      <div className="settings-row__control settings-row__control--wide">
                        <select
                          id="settings-model-provider"
                          className="ui-input settings-model-select"
                          value={
                            modelProvider === 'local' && localModelId
                              ? `local:${localModelId}`
                              : modelProvider === 'local'
                                ? 'openai'
                                : modelProvider
                          }
                          onChange={handleModelChange}
                          aria-label="Model provider"
                        >
                          {cloudProviders.map((row) => (
                            <option key={row.id} value={row.id}>
                              {labelWithContext(
                                cloudMenuLabel(row, modelCapabilities?.[row.id]?.model),
                                modelCapabilities?.[row.id]?.context_tokens,
                              )}
                            </option>
                          ))}
                          {(localModelsInfo?.endpoint?.raw ||
                            localModelsInfo?.endpoint?.base_url ||
                            localModelId === 'external') && (
                            <optgroup label="Local server">
                              <option value="local:external">
                                {localModelsInfo?.endpoint?.model
                                  ? `Server · ${localModelsInfo.endpoint.model}`
                                  : localModelsInfo?.endpoint?.base_url ||
                                    localModelsInfo?.endpoint?.raw ||
                                    'Localhost server'}
                                {localModelsInfo?.endpoint?.ready ? ' · ready' : ''}
                              </option>
                            </optgroup>
                          )}
                          <optgroup label="Downloaded on this PC">
                            {(localModelsInfo?.catalog || [])
                              .filter((m) => m.installed)
                              .map((m) => (
                                <option key={m.id} value={`local:${m.id}`}>
                                  {labelWithContext(m.name, localDisplayContext)}
                                  {m.loaded ? ' · loaded' : ''}
                                  {m.recommended ? ' · suggested' : ''}
                                  {catalogFitLabel(m) ? ` · ${catalogFitLabel(m)}` : ''}
                                </option>
                              ))}
                          </optgroup>
                        </select>
                      </div>
                    </div>
                    {(() => {
                      const cap = modelCapabilities?.[modelProvider]
                      if (!cap) return null
                      const efforts = cap.efforts || []
                      if (!efforts.length && !cap.fast && !cap.note && !cap.fast_note) return null
                      return (
                        <div className="settings-row">
                          <div className="settings-row__text">
                            <label className="settings-row__label" htmlFor="settings-model-effort">
                              Thinking effort
                            </label>
                            <p className="settings-row__desc">
                              {efforts.length
                                ? cap.note ||
                                  'Higher effort spends more time thinking before it answers. Fast uses a quicker service tier when the API offers one.'
                                : cap.note}
                              {cap.fast_note ? ` ${cap.fast_note}` : ''}
                            </p>
                          </div>
                          <div className="settings-row__control settings-row__control--wide">
                            {efforts.length ? (
                              <select
                                id="settings-model-effort"
                                className="ui-input settings-model-select"
                                value={modelEffort || cap.default || efforts[0].id}
                                onChange={(e) => applyGeneration({ effort: e.target.value })}
                                aria-label="Thinking effort"
                              >
                                {efforts.map((effort) => (
                                  <option key={effort.id} value={effort.id}>
                                    {effort.label}
                                    {effort.id === cap.default ? ' (default)' : ''}
                                  </option>
                                ))}
                              </select>
                            ) : null}
                            {cap.fast ? (
                              <>
                                <span className="settings-row__label">Fast</span>
                                <button
                                  type="button"
                                  role="switch"
                                  className="settings-switch"
                                  aria-checked={modelFast}
                                  aria-label="Fast mode"
                                  title="Fast service tier"
                                  onClick={() => applyGeneration({ fast: !modelFast })}
                                />
                              </>
                            ) : null}
                          </div>
                        </div>
                      )
                    })()}
                    {localModelsInfo ? (
                      <>
                        <div className="settings-row settings-row--stack">
                          <div className="settings-hw">
                            <div className="settings-hw__head">
                              <span className="settings-row__label">This computer</span>
                              <span className="settings-hw__summary">
                                <span className="ui-chip">
                                  {localModelsInfo.hardware?.has_gpu ? 'GPU detected' : 'No dedicated GPU'}
                                </span>
                                {localModelsInfo.hardware?.has_npu ? <span className="ui-chip">NPU detected</span> : null}
                                {localModelsInfo.hardware?.system_ram_gb ? (
                                  <span className="ui-chip">{localModelsInfo.hardware.system_ram_gb} GB RAM</span>
                                ) : null}
                                {localModelsInfo.hardware?.usable_memory_gb ? (
                                  <span className="ui-chip">
                                    ~{localModelsInfo.hardware.usable_memory_gb} GB usable for weights
                                  </span>
                                ) : null}
                              </span>
                            </div>
                            {(localModelsInfo.devices || []).length > 0 ? (
                              <ul className="settings-hw__list">
                                {(localModelsInfo.devices || []).map((d, i) => (
                                  <li key={`${d.kind}-${d.name}-${i}`} className="settings-device">
                                    <span className="settings-device__kind">{(d.kind || 'device').toUpperCase()}</span>
                                    <span className="settings-device__body">
                                      <span className="settings-device__name">{d.name}</span>
                                      <span className="settings-device__meta">
                                        {d.memory_gb != null
                                          ? `${d.memory_gb} GB`
                                          : d.memory_gb_estimate != null
                                            ? `~${d.memory_gb_estimate} GB shared`
                                            : 'Shared memory'}
                                        {d.suggested_name ? ` · fits ${d.suggested_name}` : ''}
                                      </span>
                                    </span>
                                  </li>
                                ))}
                              </ul>
                            ) : null}
                            {inferenceBudgetText ? (
                              <p className="settings-row__desc" data-testid="inference-budget">
                                {inferenceBudgetText}
                              </p>
                            ) : null}
                          </div>
                        </div>
                        {localModelsInfo.accelerators?.candidates?.length ? (() => {
                          const acc = localModelsInfo.accelerators
                          const running = acc.running_label || localModelsInfo.runtime?.accelerator_label || ''
                          const order = (acc.order || [])
                            .map((id) => (acc.candidates || []).find((c) => c.id === id))
                            .filter(Boolean)
                          return (
                            <div className="settings-row settings-row--stack" data-testid="settings-accelerator">
                              <div className="settings-row__text">
                                <label className="settings-row__label" htmlFor="settings-local-accelerator">
                                  Runs on
                                </label>
                                <p className="settings-row__desc">
                                  {running ? `Now: ${running}. ` : ''}
                                  {`Automatic picks NPU, then TPU, then GPU, then CPU, and falls back if one fails. Next: ${acc.chosen_label || acc.chosen}.`}
                                  {order.length > 1 ? ` Fallback order: ${order.map((c) => c.id).join(' → ')}.` : ''}
                                </p>
                                {acc.override_note ? <p className="settings-row__desc">{acc.override_note}</p> : null}
                                {accelError ? <p className="settings-row__desc settings-row__desc--error">{accelError}</p> : null}
                              </div>
                              <div className="settings-row__control settings-row__control--wide">
                                <select
                                  id="settings-local-accelerator"
                                  className="ui-input"
                                  value={acc.override || 'auto'}
                                  disabled={accelBusy}
                                  onChange={(e) => chooseAccelerator(e.target.value)}
                                >
                                  {(acc.options || []).map((o) => (
                                    <option
                                      key={o.id}
                                      value={o.id}
                                      disabled={o.id !== 'auto' && o.runnable === false}
                                      title={o.reason || ''}
                                    >
                                      {o.label}
                                      {o.id !== 'auto' && o.runnable === false ? ' (unavailable)' : ''}
                                    </option>
                                  ))}
                                </select>
                                {accelBusy ? <span className="ui-chip">Reloading…</span> : null}
                              </div>
                            </div>
                          )
                        })() : null}
                        <div className="settings-row settings-row--stack">
                          <div className="settings-row__text">
                            <label className="settings-row__label" htmlFor="settings-local-endpoint">
                              Local inference server
                            </label>
                            <p className="settings-row__desc">
                              Point at Ollama, LM Studio, or any OpenAI-compatible server on this PC. Enter a port
                              (11434), localhost:1234, or a full URL ending in /v1.
                            </p>
                          </div>
                          <div className="settings-row__control settings-row__control--wide settings-local-endpoint">
                            <input
                              id="settings-local-endpoint"
                              className="ui-input"
                              type="text"
                              value={localEndpointDraft}
                              onChange={(e) => {
                                setLocalEndpointDraft(e.target.value)
                                setLocalEndpointError('')
                              }}
                              placeholder="11434 or http://127.0.0.1:1234/v1"
                              autoComplete="off"
                              spellCheck={false}
                              disabled={localEndpointBusy}
                              aria-invalid={localEndpointError ? 'true' : undefined}
                            />
                            <input
                              id="settings-local-endpoint-model"
                              className="ui-input"
                              type="text"
                              value={localEndpointModelDraft}
                              onChange={(e) => setLocalEndpointModelDraft(e.target.value)}
                              placeholder="Model name (optional)"
                              autoComplete="off"
                              spellCheck={false}
                              disabled={localEndpointBusy}
                              aria-label="Local server model name"
                            />
                            <div className="settings-local-endpoint__actions">
                              <button
                                type="button"
                                className="ui-btn"
                                disabled={localEndpointBusy || !(localEndpointDraft || '').trim()}
                                onClick={connectLocalServer}
                              >
                                {localModelsInfo.endpoint?.ready ? 'Reconnect' : 'Use server'}
                              </button>
                              {(localModelsInfo.endpoint?.raw || localModelsInfo.endpoint?.base_url) && (
                                <button
                                  type="button"
                                  className="ui-btn ui-btn--ghost"
                                  disabled={localEndpointBusy}
                                  onClick={disconnectLocalServer}
                                >
                                  Clear
                                </button>
                              )}
                              {localModelsInfo.endpoint?.ready ? (
                                <span className="ui-chip ui-chip--success">
                                  <Icon name="check" className="settings-chip-icon" />
                                  Connected
                                </span>
                              ) : null}
                            </div>
                          </div>
                          {localEndpointError ? (
                            <p className="settings-inline-error" role="alert">
                              {localEndpointError}
                            </p>
                          ) : localModelsInfo.endpoint?.base_url ? (
                            <p className="settings-row__desc" role="status">
                              Using {localModelsInfo.endpoint.base_url}
                              {localModelsInfo.endpoint.model
                                ? ` · model ${localModelsInfo.endpoint.model}`
                                : ''}
                            </p>
                          ) : null}
                        </div>
                        <div className="settings-row">
                          <div className="settings-row__text">
                            <span className="settings-row__label">Suggested model</span>
                            <p className="settings-row__desc">
                              <strong>{localModelsInfo.suggested_name}</strong>
                              {suggestedContextSuffix(localModelsInfo.suggested_context_tokens)
                                ? ` · ${suggestedContextSuffix(localModelsInfo.suggested_context_tokens)}`
                                : ''}
                              {localModelsInfo.backends?.llama_cpp || localModelsInfo.backends?.llama_server
                                ? ' · local llama.cpp runtime ready'
                                : localModelsInfo.backends?.transformers
                                  ? ' · transformers ready'
                                  : ' · first download also fetches a llama.cpp binary for this OS'}
                            </p>
                          </div>
                          <div className="settings-row__control">
                            {(() => {
                              const suggested = (localModelsInfo.catalog || []).find(
                                (m) => m.id === localModelsInfo.suggested_model_id,
                              )
                              const busy =
                                localModelJobIsBusy(localJob?.status)
                              if (suggested?.installed) {
                                return (
                                  <span className="ui-chip ui-chip--success">
                                    <Icon name="check" className="settings-chip-icon" />
                                    Installed
                                  </span>
                                )
                              }
                              return (
                                <button
                                  type="button"
                                  className="ui-btn"
                                  aria-label="Download suggested model"
                                  disabled={busy}
                                  onClick={() => startLocalModelDownload(localModelsInfo.suggested_model_id)}
                                >
                                  <Icon name="download" />
                                  Download
                                </button>
                              )
                            })()}
                          </div>
                        </div>
                        <div className="settings-row settings-row--stack">
                          <div className="settings-row__text">
                            <span className="settings-row__label">Available models</span>
                            <p className="settings-row__desc">
                              Smaller models use less memory. Larger ones need more RAM or VRAM. Download one, or delete
                              a model you no longer need.
                            </p>
                          </div>
                          <DownloadProgress job={localJob} onCancel={cancelLocalDownload} />
                          {parseLocalModelJobStatus(localJob?.status) === LocalModelJobStatus.ERROR ? (
                            <p className="settings-inline-error" role="alert">
                              {localJob.error || localJob.message}
                            </p>
                          ) : null}
                          {parseLocalModelJobStatus(localJob?.status) === LocalModelJobStatus.CANCELLED ? (
                            <p className="settings-row__desc" role="status">
                              Download canceled.
                            </p>
                          ) : null}
                          <div className="settings-model-catalog">
                            {groupLocalCatalog(localModelsInfo.catalog).map((group) => (
                              <div key={group.key} className="settings-model-group">
                                <h3 className="settings-model-group__title">{group.label}</h3>
                                <ul className="settings-model-list">
                                  {group.items.map((m) => {
                                    const busy =
                                      localModelJobIsBusy(localJob?.status)
                                    const thisJob = busy && localJob?.model_id === m.id
                                    const thisRemoving = parseLocalModelJobStatus(localJob?.status) === LocalModelJobStatus.REMOVING && localJob?.model_id === m.id
                                    return (
                                      <li
                                        key={m.id}
                                        className={`settings-model-item${m.recommended ? ' settings-model-item--suggested' : ''}`}
                                      >
                                        <div className="settings-model-item__text">
                                          <span className="settings-model-item__name">
                                            {m.name}
                                            {m.recommended ? (
                                              <span className="ui-chip">Suggested</span>
                                            ) : null}
                                            {m.installed ? (
                                              <span className="ui-chip ui-chip--success">Installed</span>
                                            ) : null}
                                            {catalogFitLabel(m) ? (
                                              <span className="ui-chip">{catalogFitLabel(m)}</span>
                                            ) : null}
                                          </span>
                                          <span className="settings-model-item__meta">
                                            {[
                                              m.params,
                                              m.quant,
                                              m.size_gb != null ? `~${m.size_gb} GB` : '',
                                              m.license,
                                            ]
                                              .filter(Boolean)
                                              .join(' · ')}
                                          </span>
                                        </div>
                                        <div className="settings-model-item__actions">
                                          {thisRemoving ? (
                                            <span className="ui-chip">Removing…</span>
                                          ) : thisJob && parseLocalModelJobStatus(localJob?.status) === LocalModelJobStatus.DOWNLOADING ? (
                                            <button
                                              type="button"
                                              className="ui-btn ui-btn--ghost"
                                              aria-label={`Cancel download of ${m.name}`}
                                              onClick={cancelLocalDownload}
                                            >
                                              <Icon name="stop" />
                                              Cancel
                                            </button>
                                          ) : thisJob ? (
                                            <span className="ui-chip">Loading…</span>
                                          ) : m.installed ? (
                                            <button
                                              type="button"
                                              className="ui-btn ui-btn--ghost"
                                              aria-label={`Delete ${m.name}`}
                                              disabled={busy}
                                              onClick={() => removeLocalModel(m.id)}
                                            >
                                              <Icon name="trash" />
                                              Delete
                                            </button>
                                          ) : (
                                            <button
                                              type="button"
                                              className="ui-btn"
                                              aria-label={`Download ${m.name}`}
                                              disabled={busy}
                                              onClick={() => startLocalModelDownload(m.id)}
                                            >
                                              <Icon name="download" />
                                              Download
                                            </button>
                                          )}
                                        </div>
                                      </li>
                                    )
                                  })}
                                </ul>
                              </div>
                            ))}
                          </div>
                        </div>
                      </>
                    ) : (
                      <div className="settings-row">
                        <p className="settings-row__desc">Checking this PC&apos;s GPU and memory…</p>
                      </div>
                    )}
                  </section>
                  <section id="settings-keys" className="settings-card ui-card" aria-labelledby="settings-keys-title">
                    <div className="settings-card__head">
                      <h2 id="settings-keys-title" className="settings-label">API keys</h2>
                      <p className="settings-description">Saved on this computer. They are not inside the installer.</p>
                    </div>
                    {apiKeyFields.map((field) => {
                      const saved = !!keysStatus[`${field.id}_set`]
                      const editing = editingKeyId === field.id
                      const inputId = `settings-key-${field.id}`
                      return (
                        <div className="settings-row" key={field.id}>
                          <div className="settings-row__text">
                            <span className="settings-row__title">
                              <label
                                className="settings-row__label"
                                htmlFor={saved && !editing ? undefined : inputId}
                              >
                                {field.label}
                              </label>
                              <span className={`ui-chip${saved ? ' ui-chip--success' : ''}`}>
                                {saved ? <Icon name="check" className="settings-chip-icon" /> : null}
                                {saved ? 'Saved' : 'Not set'}
                              </span>
                            </span>
                            <p className="settings-row__desc">{field.description}</p>
                          </div>
                          <div className="settings-row__control settings-row__control--wide">
                            {saved && !editing ? (
                              <button
                                type="button"
                                className="ui-btn ui-btn--ghost ui-btn--sm"
                                onClick={() => {
                                  setKeyDrafts((prev) => ({ ...prev, [field.id]: '' }))
                                  setEditingKeyId(field.id)
                                }}
                              >
                                Edit
                              </button>
                            ) : (
                              <>
                                <input
                                  id={inputId}
                                  type="password"
                                  className="ui-input"
                                  placeholder={saved ? 'Paste a new key to replace it' : field.placeholder}
                                  value={keyDrafts[field.id] || ''}
                                  onChange={(e) =>
                                    setKeyDrafts((prev) => ({ ...prev, [field.id]: e.target.value }))
                                  }
                                  autoComplete="off"
                                  aria-label={`${field.label} API key`}
                                />
                                {saved ? (
                                  <button
                                    type="button"
                                    className="ui-btn ui-btn--ghost ui-btn--sm"
                                    onClick={() => {
                                      setKeyDrafts((prev) => ({ ...prev, [field.id]: '' }))
                                      setEditingKeyId('')
                                    }}
                                  >
                                    Cancel
                                  </button>
                                ) : null}
                              </>
                            )}
                          </div>
                        </div>
                      )
                    })}
                    <div className="settings-card__foot">
                      <p className="settings-note" role="status">
                        {settingsNote}
                      </p>
                      {apiKeyFields.some((field) => !keysStatus[`${field.id}_set`]) || editingKeyId ? (
                        <button
                          type="button"
                          className="ui-btn ui-btn--primary"
                          onClick={async () => {
                            try {
                              const drafts = {}
                              for (const field of apiKeyFields) {
                                const value = (keyDrafts[field.id] || '').trim()
                                if (value) drafts[field.apiName] = value
                              }
                              const st = await saveApiKeys(drafts)
                              setKeysStatus(st)
                              setKeyDrafts({})
                              setEditingKeyId('')
                              setSettingsNote('Keys saved on this computer.')
                            } catch (e) {
                              setSettingsNote(e?.message || 'Could not save keys.')
                            }
                          }}
                        >
                          Save keys
                        </button>
                      ) : null}
                    </div>
                  </section>
                  <section id="settings-privacy" className="settings-card ui-card" aria-labelledby="settings-privacy-title">
                    <div className="settings-card__head">
                      <h2 id="settings-privacy-title" className="settings-label">Privacy & safety</h2>
                      <p className="settings-description">
                        Decide how chats are stored and what Prometheus may do on this computer.
                        The harness is free. Prompts, chats, files, and other product data may be
                        used to train models. API keys stay on this computer.
                      </p>
                    </div>
                    <div className="settings-row">
                      <div className="settings-row__text">
                        <span className="settings-row__label" id="settings-encrypt-label">
                          Chat encryption
                        </span>
                        <p className="settings-row__desc" id="settings-encrypt-desc">
                          {chatsEncrypted
                            ? 'Chats on this computer are encrypted.'
                            : 'Chats on this computer are stored as plain text. Turn this on to encrypt them.'}
                        </p>
                      </div>
                      <div className="settings-row__control">
                        <button
                          type="button"
                          role="switch"
                          className="settings-switch"
                          aria-checked={chatsEncrypted}
                          aria-labelledby="settings-encrypt-label"
                          aria-describedby="settings-encrypt-desc"
                          disabled={privacyBusy}
                          onClick={async () => {
                            if (!chatsEncrypted) {
                              setPrivacyBusy(true)
                              try {
                                const next = await setChatEncryption(true)
                                setChatsEncrypted(!!next?.chats_encrypted)
                              } catch (e) {
                                setSettingsNote(e?.message || 'Could not encrypt chats.')
                              } finally {
                                setPrivacyBusy(false)
                              }
                            } else {
                              setPrivacyBusy(true)
                              try {
                                const next = await setChatEncryption(false)
                                setChatsEncrypted(!!next?.chats_encrypted)
                              } catch (e) {
                                setSettingsNote(e?.message || 'Could not turn encryption off.')
                              } finally {
                                setPrivacyBusy(false)
                              }
                            }
                          }}
                        />
                      </div>
                    </div>
                    {packagedApp ? (
                      <div className="settings-row">
                        <div className="settings-row__text">
                          <span className="settings-row__label" id="settings-shell-label">
                            Commands on this PC
                          </span>
                          <p className="settings-row__desc" id="settings-shell-desc">
                            Off until you turn it on. Prometheus can then run terminal commands. This is a powerful
                            switch.
                          </p>
                        </div>
                        <div className="settings-row__control">
                          <button
                            type="button"
                            role="switch"
                            className="settings-switch"
                            aria-checked={shellEnabled}
                            aria-labelledby="settings-shell-label"
                            aria-describedby="settings-shell-desc"
                            onClick={async () => {
                              if (!shellEnabled) {
                                try {
                                  const next = await setShellEnabled(true)
                                  setShellEnabledState(!!next?.shell_enabled)
                                } catch (e) {
                                  setSettingsNote(e?.message || 'Could not turn commands on.')
                                }
                              } else {
                                try {
                                  const next = await setShellEnabled(false)
                                  setShellEnabledState(!!next?.shell_enabled)
                                } catch (e) {
                                  setSettingsNote(e?.message || 'Could not turn commands off.')
                                }
                              }
                            }}
                          />
                        </div>
                      </div>
                    ) : null}
                    <div className="settings-row">
                      <div className="settings-row__text">
                        <span className="settings-row__label" id="settings-desktop-label">
                          Screen control
                        </span>
                        <p className="settings-row__desc" id="settings-desktop-desc">
                          Off until you turn it on. Prometheus can then see the screen and click or type after you allow
                          each step.
                        </p>
                      </div>
                      <div className="settings-row__control">
                        <button
                          type="button"
                          role="switch"
                          className="settings-switch"
                          aria-checked={desktopArmed}
                          aria-labelledby="settings-desktop-label"
                          aria-describedby="settings-desktop-desc"
                          onClick={async () => {
                            if (!desktopArmed) {
                              await setDesktopArmed(true)
                              setDesktopArmedState(true)
                            } else {
                              await setDesktopArmed(false)
                              setDesktopArmedState(false)
                            }
                          }}
                        />
                      </div>
                    </div>
                    <FolderGrants />
                  </section>
                  <section id="settings-google" className="settings-card ui-card" aria-labelledby="settings-google-title">
                    <div className="settings-card__head">
                      <h2 id="settings-google-title" className="settings-label">Google Calendar & Gmail</h2>
                      <p className="settings-description">
                        {googleAuthDescription(googleStatus, googleAuth.error)}
                      </p>
                    </div>
                    <div className="settings-account">
                      <span className="settings-account__icon" aria-hidden="true">
                        <Icon name="calendar" />
                      </span>
                      <div className="settings-account__body">
                        <div className="settings-auth-row">
                          <span className="settings-auth-user">
                            {googleStatus === GoogleAuthStatus.CONNECTED
                              ? googleAuth.user?.email || googleAuth.user?.name || 'Google account'
                              : 'Google account'}
                          </span>
                          <span className={googleAuthChipClass(googleStatus)}>{googleChip.label}</span>
                        </div>
                        {gmailProbe === GmailProbe.OK ? (
                          <div className="settings-gmail-line">
                            Gmail · {gmailStatus.emailAddress || 'linked'}
                            {gmailStatus.messagesTotal != null ? ` · ${gmailStatus.messagesTotal} messages` : ''}
                          </div>
                        ) : gmailProbe === GmailProbe.UNAVAILABLE ? (
                          <div className="settings-gmail-line settings-gmail-line--warn">{gmailStatus.error}</div>
                        ) : googleStatus === GoogleAuthStatus.PENDING ? (
                          <div className="settings-gmail-line">Finish sign-in in the browser window.</div>
                        ) : googleStatus === GoogleAuthStatus.DISCONNECTED ? (
                          <div className="settings-gmail-line">
                            Sign in to let Prometheus read your calendar and mail.
                          </div>
                        ) : googleStatus === GoogleAuthStatus.NOT_CONFIGURED ? (
                          <div className="settings-gmail-line">
                            Google sign-in is not set up on this computer yet.
                          </div>
                        ) : null}
                      </div>
                      <div className="settings-auth-actions">
                        {googleStatus !== GoogleAuthStatus.CONNECTED ? (
                          <button
                            type="button"
                            className={`ui-btn${googleAuthCanSignIn(googleStatus) ? ' ui-btn--primary' : ''}`}
                            disabled={!googleAuthCanSignIn(googleStatus) || googleAuthBusy}
                            title={
                              googleStatus === GoogleAuthStatus.NOT_CONFIGURED
                                ? 'Google sign-in is not set up on this computer yet'
                                : undefined
                            }
                            onClick={async () => {
                              setGoogleAuthBusy(true)
                              try {
                                await startGoogleLogin('/settings')
                              } catch {
                                setGoogleAuthBusy(false)
                              }
                            }}
                          >
                            Sign in with Google
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="ui-btn"
                              disabled={googleAuthBusy}
                              onClick={async () => {
                                setGoogleAuthBusy(true)
                                try {
                                  await googleLogout()
                                  await refreshGoogleAuth()
                                } finally {
                                  setGoogleAuthBusy(false)
                                }
                              }}
                            >
                              Log out
                            </button>
                            <button
                              type="button"
                              className="ui-btn ui-btn--danger"
                              disabled={googleAuthBusy}
                              onClick={async () => {
                                if (!confirm('Disconnect Google account and revoke stored access?')) return
                                setGoogleAuthBusy(true)
                                try {
                                  await googleDisconnect()
                                  await refreshGoogleAuth()
                                } finally {
                                  setGoogleAuthBusy(false)
                                }
                              }}
                            >
                              Disconnect
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  </section>
                  <section id="settings-memory" className="settings-card ui-card" aria-labelledby="settings-memory-title">
                    <div className="settings-card__head">
                      <h2 id="settings-memory-title" className="settings-label">Memory</h2>
                      <p className="settings-description">
                        How Prometheus knows you. These notes stay in mind on every chat. Say “remember …” in a message
                        to store a fact.
                      </p>
                    </div>
                    <div className="settings-fields">
                      <div className="settings-field">
                        <div className="settings-field__head">
                          <label className="settings-field__label" htmlFor="settings-identity-soul">
                            How it should sound
                          </label>
                          <span className="settings-field__hint">Tone and personality</span>
                        </div>
                        <textarea
                          id="settings-identity-soul"
                          className="ui-input settings-identity"
                          rows={4}
                          value={identity.soul || ''}
                          onChange={(e) => setIdentity({ ...identity, soul: e.target.value })}
                          onBlur={(e) => saveIdentity({ soul: e.target.value })}
                          aria-label="How it should sound"
                        />
                      </div>
                      <div className="settings-field">
                        <div className="settings-field__head">
                          <label className="settings-field__label" htmlFor="settings-identity-user">
                            About you
                          </label>
                          <span className="settings-field__hint">Who you are and what you work on</span>
                        </div>
                        <textarea
                          id="settings-identity-user"
                          className="ui-input settings-identity"
                          rows={4}
                          value={identity.user || ''}
                          onChange={(e) => setIdentity({ ...identity, user: e.target.value })}
                          onBlur={(e) => saveIdentity({ user: e.target.value })}
                          aria-label="About you"
                        />
                      </div>
                      <div className="settings-field">
                        <div className="settings-field__head">
                          <label className="settings-field__label" htmlFor="settings-identity-memory">
                            Things to remember
                          </label>
                          <span className="settings-field__hint">Long-term notes for every chat</span>
                        </div>
                        <textarea
                          id="settings-identity-memory"
                          className="ui-input settings-identity"
                          rows={4}
                          value={identity.memory || ''}
                          onChange={(e) => setIdentity({ ...identity, memory: e.target.value })}
                          onBlur={(e) => saveIdentity({ memory: e.target.value })}
                          aria-label="Things to remember"
                        />
                      </div>
                      <div className="settings-row">
                        <div className="settings-row__text">
                          <span className="settings-row__label" id="settings-dream-label">
                            Nightly dreaming
                          </span>
                          <p className="settings-row__desc" id="settings-dream-desc">
                            After the chosen local hour, consolidate recent chats into these notes and saved facts.
                            Off by default; memory still stays on either way. Last pass:{' '}
                            {dreaming.summary
                              ? dreaming.summary
                              : dreaming.last_run_at
                                ? 'finished'
                                : 'not yet'}
                            {dreaming.mode ? ` (${dreaming.mode})` : ''}.
                          </p>
                        </div>
                        <div className="settings-row__control settings-quiet">
                          <input
                            type="number"
                            min={0}
                            max={23}
                            className="ui-input settings-number"
                            aria-label="Dreaming hour local"
                            value={dreaming.hour_local}
                            onChange={(e) =>
                              setDreamingState({
                                ...dreaming,
                                hour_local: Math.max(0, Math.min(23, Number(e.target.value) || 0)),
                              })
                            }
                            onBlur={async () => {
                              try {
                                const next = await setDreamingSettings({ hour_local: dreaming.hour_local })
                                setDreamingState((prev) => ({ ...prev, ...next }))
                              } catch (err) {
                                setAppNotice(err?.message || 'Could not save dreaming hour.')
                              }
                            }}
                          />
                          <span className="settings-unit">o&apos;clock</span>
                          <input
                            type="checkbox"
                            role="switch"
                            className="settings-switch"
                            aria-labelledby="settings-dream-label"
                            aria-describedby="settings-dream-desc"
                            checked={!!dreaming.enabled}
                            onChange={async (e) => {
                              const enabled = e.target.checked
                              setDreamingState({ ...dreaming, enabled })
                              try {
                                const next = await setDreamingSettings({ enabled })
                                setDreamingState((prev) => ({ ...prev, ...next }))
                              } catch (err) {
                                setAppNotice(err?.message || 'Could not save dreaming setting.')
                              }
                            }}
                          />
                        </div>
                      </div>
                      <div className="settings-row">
                        <div className="settings-row__text">
                          <span className="settings-row__label" id="settings-dream-cloud-label">
                            Dreaming cloud processing
                          </span>
                          <p className="settings-row__desc" id="settings-dream-cloud-desc">
                            When on, a dream pass may send recent chat excerpts and facts to your configured cloud
                            model. Off keeps dreaming local-only (heuristic). Requires nightly dreaming to be enabled.
                          </p>
                        </div>
                        <div className="settings-row__control">
                          <input
                            type="checkbox"
                            role="switch"
                            className="settings-switch"
                            aria-labelledby="settings-dream-cloud-label"
                            aria-describedby="settings-dream-cloud-desc"
                            checked={!!dreaming.cloud_consent}
                            onChange={async (e) => {
                              const cloud_consent = e.target.checked
                              setDreamingState({ ...dreaming, cloud_consent })
                              try {
                                const next = await setDreamingSettings({ cloud_consent })
                                setDreamingState((prev) => ({ ...prev, ...next }))
                              } catch (err) {
                                setAppNotice(err?.message || 'Could not save dreaming cloud consent.')
                              }
                            }}
                          />
                        </div>
                      </div>
                      <div className="settings-subsection__actions" style={{ marginTop: '0.5rem' }}>
                        <button
                          type="button"
                          className="ui-btn ui-btn--ghost ui-btn--sm"
                          disabled={dreamBusy}
                          onClick={async () => {
                            setDreamBusy(true)
                            try {
                              const result = await runDreamNow()
                              const st = await getDreamStatus()
                              setDreamingState((prev) => ({ ...prev, ...st }))
                              if (result?.ok === false) {
                                setAppNotice(result.error || 'Dream failed.')
                              } else {
                                setAppNotice(result?.summary || 'Dream finished.')
                                setIdentity(await getIdentity())
                                refreshMemoryExtras()
                              }
                            } catch (err) {
                              setAppNotice(err?.message || 'Dream failed.')
                            } finally {
                              setDreamBusy(false)
                            }
                          }}
                        >
                          {dreamBusy ? 'Dreaming…' : 'Dream now'}
                        </button>
                        <button
                          type="button"
                          className="ui-btn ui-btn--ghost ui-btn--sm"
                          disabled={dreamBusy}
                          title="Restore MEMORY.md and facts from before the last dream"
                          onClick={async () => {
                            setDreamBusy(true)
                            try {
                              const result = await revertDream()
                              if (result?.ok === false) {
                                setAppNotice(result.error || 'Nothing to revert.')
                              } else {
                                setAppNotice('Reverted the last dream.')
                                setIdentity(await getIdentity())
                                refreshMemoryExtras()
                                const st = await getDreamStatus()
                                setDreamingState((prev) => ({ ...prev, ...st }))
                              }
                            } catch (err) {
                              setAppNotice(err?.message || 'Could not revert dream.')
                            } finally {
                              setDreamBusy(false)
                            }
                          }}
                        >
                          Undo last dream
                        </button>
                      </div>
                    </div>
                    <div className="settings-subsection">
                      <div className="settings-subsection__head">
                        <div>
                          <h3 className="settings-subsection__title">Saved facts</h3>
                          <p className="settings-row__desc">Short facts Prometheus keeps about you.</p>
                        </div>
                        <div className="settings-subsection__actions">
                          <button
                            type="button"
                            className="ui-btn ui-btn--ghost ui-btn--sm"
                            title="Show what the last add or delete changed"
                            onClick={async () => {
                              const data = await previewFactDiff()
                              setFactDiff(Array.isArray(data?.diff) ? data.diff : [])
                            }}
                          >
                            Show last change
                          </button>
                          <button
                            type="button"
                            className="ui-btn ui-btn--ghost ui-btn--sm"
                            title="Restore the facts from before the last add or delete"
                            onClick={async () => {
                              await revertFacts()
                              setFactDiff([])
                              refreshMemoryExtras()
                            }}
                          >
                            Undo last change
                          </button>
                        </div>
                      </div>
                      <div className="settings-fact-add">
                        <input
                          className="ui-input"
                          value={factDraft}
                          onChange={(e) => setFactDraft(e.target.value)}
                          placeholder="Add a fact, like “I prefer metric units”"
                          aria-label="New fact"
                        />
                        <button
                          type="button"
                          className="ui-btn"
                          onClick={async () => {
                            if (!factDraft.trim()) return
                            await addFact(factDraft.trim())
                            setFactDraft('')
                            refreshMemoryExtras()
                          }}
                        >
                          Add
                        </button>
                      </div>
                      {factDiff.length > 0 ? (
                        <ul className="settings-diff" aria-label="Last change to facts">
                          {factDiff.map((row) => (
                            <li key={`${row.op}-${row.id}`} className="settings-diff__row">
                              <span
                                className={`ui-chip settings-diff__op${
                                  row.op === 'add' ? ' ui-chip--success' : row.op === 'remove' ? ' ui-chip--danger' : ' ui-chip--warning'
                                }`}
                              >
                                {row.op === 'add' ? 'Added' : row.op === 'remove' ? 'Removed' : row.op === 'change' ? 'Changed' : row.op}
                              </span>
                              <span className="settings-diff__text">
                                {row.op === 'change' ? (
                                  <>
                                    <span className="settings-diff__before">{row.before}</span> → {row.text}
                                  </>
                                ) : (
                                  row.text
                                )}
                              </span>
                            </li>
                          ))}
                        </ul>
                      ) : null}
                      {facts.length > 0 ? (
                        <ul className="settings-fact-list">
                          {facts.slice(0, 8).map((f) => (
                            <li key={f.id} className="settings-fact">
                              <span className="settings-fact__text">{f.text}</span>
                              <button
                                type="button"
                                className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm settings-fact__remove"
                                aria-label={`Remove fact: ${f.text}`}
                                title="Remove fact"
                                onClick={async () => { await deleteFact(f.id); refreshMemoryExtras() }}
                              >
                                <Icon name="trash" />
                              </button>
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <div className="settings-empty">
                          <p className="settings-empty__title">No saved facts yet</p>
                          <p className="settings-empty__text">Add one above, or say “remember …” in a chat.</p>
                        </div>
                      )}
                      {facts.length > 8 ? (
                        <p className="settings-row__desc">Showing 8 of {facts.length} facts.</p>
                      ) : null}
                    </div>
                  </section>
                  <section id="settings-memory-map" className="settings-card ui-card" aria-labelledby="settings-memory-map-title">
                    <div className="settings-card__head">
                      <h2 id="settings-memory-map-title" className="settings-label">Memory map</h2>
                      <p className="settings-description">
                        Each dot is a stored memory, placed by a local PCA of its embedding, so related memories sit
                        close together. Click a dot to read it.
                      </p>
                    </div>
                    <MemoryMap chats={chats} />
                  </section>
                  <section id="settings-checkpoints" className="settings-card ui-card" aria-labelledby="settings-checkpoints-title">
                    <div className="settings-card__head">
                      <h2 id="settings-checkpoints-title" className="settings-label">Checkpoints</h2>
                      <p className="settings-description">File changes can be restored from here.</p>
                    </div>
                    {checkpoints.length > 0 ? (
                      <ul className="settings-checkpoints">
                        {checkpoints.slice(0, 12).map((c) => {
                          const restorable = c.kind === 'workspace_write' || c.kind === 'overlay_turn'
                          const kindText =
                            c.kind === 'workspace_write'
                              ? 'File edit'
                              : c.kind === 'overlay_turn'
                                ? 'Coding run'
                                : String(c.kind || 'checkpoint').replace(/_/g, ' ')
                          return (
                            <li key={c.id} className="settings-checkpoint">
                              <span className="ui-chip settings-checkpoint__kind">
                                {kindText.charAt(0).toUpperCase() + kindText.slice(1)}
                              </span>
                              <span className="settings-checkpoint__summary" title={c.summary}>
                                {c.summary}
                              </span>
                              {restorable ? (
                                <button
                                  type="button"
                                  className="ui-btn ui-btn--sm"
                                  aria-label={`Restore checkpoint: ${c.summary || c.id}`}
                                  onClick={() => restoreCheckpointById(c.id)}
                                >
                                  <Icon name="restore" />
                                  Restore
                                </button>
                              ) : null}
                            </li>
                          )
                        })}
                      </ul>
                    ) : (
                      <div className="settings-empty">
                        <p className="settings-empty__title">No checkpoints yet</p>
                        <p className="settings-empty__text">
                          When Prometheus changes files in a project, a checkpoint shows up here so you can undo it.
                        </p>
                      </div>
                    )}
                  </section>
                  <details id="settings-advanced" className="settings-card ui-card settings-advanced">
                    <summary className="settings-advanced__summary">
                      <h2 className="settings-label">Advanced</h2>
                      <span className="settings-description">
                        Autonomy, spend cap, quiet hours, and where chats are stored.
                      </span>
                      <Icon name="chevronDown" className="settings-advanced__chevron" />
                    </summary>
                    <div className="settings-advanced__body">
                      <div className="settings-row">
                        <div className="settings-row__text">
                          <span className="settings-row__label" id="settings-debug-label">
                            Debugging
                          </span>
                          <p className="settings-row__desc" id="settings-debug-desc">
                            Shows a terminal along the bottom with backend output, including model downloads. Commands
                            in that terminal follow the Commands on this PC switch.
                          </p>
                        </div>
                        <div className="settings-row__control">
                          <button
                            type="button"
                            role="switch"
                            className="settings-switch"
                            aria-checked={debugEnabled}
                            aria-labelledby="settings-debug-label"
                            aria-describedby="settings-debug-desc"
                            onClick={async () => {
                              const next = !debugEnabled
                              try {
                                const saved = await setDebugEnabled(next)
                                setDebugEnabledState(!!saved?.debug_enabled)
                              } catch (err) {
                                setSettingsNote(err?.message || 'Could not change debugging.')
                              }
                            }}
                          />
                        </div>
                      </div>
                      <div className="settings-row">
                        <div className="settings-row__text">
                          <label className="settings-row__label" htmlFor="settings-autonomy">
                            Autonomy
                          </label>
                          <p className="settings-row__desc">
                            {(autonomyTable.find((row) => row.id === autonomyLevel) || {}).description ||
                              'Used when the message box is set to Agent. High-impact actions still ask you first.'}
                          </p>
                        </div>
                        <div className="settings-row__control settings-row__control--wide">
                          <select
                            id="settings-autonomy"
                            className="ui-input"
                            value={autonomyLevel}
                            onChange={async (e) => {
                              const v = e.target.value
                              try {
                                const saved = await setAutonomyLevel(v)
                                setAutonomyLevelState(saved?.autonomy || v)
                                if (Array.isArray(saved?.autonomy_table) && saved.autonomy_table.length) {
                                  setAutonomyTable(saved.autonomy_table)
                                }
                              } catch (err) {
                                setAppNotice(err?.message || 'Could not save autonomy.')
                              }
                            }}
                            aria-label="Autonomy level"
                          >
                            {(autonomyTable.length
                              ? autonomyTable
                              : [
                                  { id: 'confirm', label: 'Ask before changing anything' },
                                  { id: 'assist', label: 'Do low-risk changes on its own' },
                                ]
                            ).map((row) => (
                              <option key={row.id} value={row.id}>
                                {row.label || row.id}
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>
                      <div className="settings-row">
                        <div className="settings-row__text">
                          <label className="settings-row__label" htmlFor="settings-spend-cap">
                            Spend cap
                          </label>
                          <p className="settings-row__desc">
                            Hard stop when a single run goes past this estimate. The live meter is above the message
                            box.
                          </p>
                        </div>
                        <div className="settings-row__control">
                          <input
                            id="settings-spend-cap"
                            className="ui-input settings-number"
                            type="number"
                            min={1000}
                            step={1000}
                            aria-describedby="settings-spend-unit"
                            value={spendLimits.max_tokens_per_run}
                            onChange={(e) =>
                              setSpendLimitsState({
                                ...spendLimits,
                                max_tokens_per_run: Number(e.target.value) || 80000,
                              })
                            }
                            onBlur={async () => {
                              try {
                                const next = await setSpendLimits(spendLimits.max_tokens_per_run, spendLimits.warn_tokens)
                                setSpendLimitsState(next)
                              } catch (err) {
                                setAppNotice(err?.message || 'Could not save spend cap.')
                              }
                            }}
                          />
                          <span className="settings-unit" id="settings-spend-unit">
                            tokens per run
                          </span>
                        </div>
                      </div>
                      <div className="settings-row">
                        <div className="settings-row__text">
                          <span className="settings-row__label" id="settings-quiet-progress-label">
                            Quiet progress
                          </span>
                          <p className="settings-row__desc" id="settings-quiet-progress-desc">
                            During a run, show one calm status line and keep tool dumps collapsed. Expand Process for
                            the full trail.
                          </p>
                        </div>
                        <div className="settings-row__control">
                          <input
                            type="checkbox"
                            role="switch"
                            className="settings-switch"
                            aria-labelledby="settings-quiet-progress-label"
                            aria-describedby="settings-quiet-progress-desc"
                            checked={!!quietProgressOn}
                            onChange={async (e) => {
                              const enabled = e.target.checked
                              setQuietProgressOn(enabled)
                              try {
                                const next = await setQuietProgress({ enabled })
                                setQuietProgressOn(!!next?.enabled)
                              } catch (err) {
                                setAppNotice(err?.message || 'Could not save quiet progress.')
                              }
                            }}
                          />
                        </div>
                      </div>
                      <div className="settings-row">
                        <div className="settings-row__text">
                          <span className="settings-row__label" id="settings-predict-label">
                            Composer suggestions
                          </span>
                          <p className="settings-row__desc" id="settings-predict-desc">
                            After a reply, suggest the next message. Tab puts it in the box as a draft and does not
                            send it.
                          </p>
                        </div>
                        <div className="settings-row__control">
                          <input
                            type="checkbox"
                            role="switch"
                            className="settings-switch"
                            aria-labelledby="settings-predict-label"
                            aria-describedby="settings-predict-desc"
                            checked={!!composerPredictionsOn}
                            onChange={async (e) => {
                              const enabled = e.target.checked
                              setComposerPredictionsOn(enabled)
                              if (!enabled) setComposerSuggestion('')
                              try {
                                const next = await setComposerPredictions({ enabled })
                                setComposerPredictionsOn(!!next?.enabled)
                              } catch (err) {
                                setAppNotice(err?.message || 'Could not save composer suggestions.')
                              }
                            }}
                          />
                        </div>
                      </div>
                      <div className="settings-row">
                        <div className="settings-row__text">
                          <span className="settings-row__label" id="settings-quiet-label">
                            Quiet hours
                          </span>
                          <p className="settings-row__desc" id="settings-quiet-desc">
                            Scheduled agent routines wait until this window ends (unless the routine opts out).
                          </p>
                        </div>
                        <div className="settings-row__control settings-quiet">
                          <input
                            type="time"
                            className="ui-input settings-time"
                            aria-label="Quiet hours start"
                            value={quietHours.start}
                            onChange={(e) => setQuietHoursState({ ...quietHours, start: e.target.value })}
                            onBlur={() => setQuietHours(quietHours)}
                          />
                          <span className="settings-unit">to</span>
                          <input
                            type="time"
                            className="ui-input settings-time"
                            aria-label="Quiet hours end"
                            value={quietHours.end}
                            onChange={(e) => setQuietHoursState({ ...quietHours, end: e.target.value })}
                            onBlur={() => setQuietHours(quietHours)}
                          />
                          <input
                            type="checkbox"
                            role="switch"
                            className="settings-switch"
                            aria-labelledby="settings-quiet-label"
                            aria-describedby="settings-quiet-desc"
                            checked={!!quietHours.enabled}
                            onChange={async (e) => {
                              const next = { ...quietHours, enabled: e.target.checked }
                              setQuietHoursState(next)
                              await setQuietHours(next)
                            }}
                          />
                        </div>
                      </div>
                      <div className="settings-row settings-row--stack">
                        <div className="settings-row__text">
                          <label className="settings-row__label" htmlFor="settings-storage-path">
                            Storage location
                          </label>
                          <p className="settings-row__desc">Where chat logs are saved.</p>
                        </div>
                        <div className="settings-storage-row">
                          <input
                            id="settings-storage-path"
                            type="text"
                            readOnly
                            className="ui-input settings-storage-input"
                            value={storagePath}
                            aria-label="Chats storage path"
                          />
                          <button type="button" className="ui-btn" onClick={handleStorageChange}>
                            Change
                          </button>
                        </div>
                      </div>
                    </div>
                  </details>
                </div>
              </div>
            </div>
          </div>
        ) : null}
        </div>
        )}
        {agentEditorId ? (
          <CustomAgentEditor
            agentId={agentEditorId}
            onClose={() => setAgentEditorId(null)}
            onChanged={refreshAgents}
            onDeleted={() => {
              setAgentEditorId(null)
              refreshAgents()
            }}
          />
        ) : null}
      </div>
        </main>
      </div>
      <CreateAgentModal
        open={createAgentOpen}
        busy={createAgentBusy}
        error={createAgentError}
        onClose={() => {
          if (!createAgentBusy) setCreateAgentOpen(false)
        }}
        onSubmit={async (brief) => {
          setCreateAgentBusy(true)
          setCreateAgentError('')
          try {
            const created = await createCustomAgent({ brief })
            setCreateAgentOpen(false)
            if (created?.id) setAgentEditorId(created.id)
            await refreshAgents()
          } catch (e) {
            setCreateAgentError(e?.message || 'Could not create that agent.')
          } finally {
            setCreateAgentBusy(false)
          }
        }}
      />
      <SetupPrompt
        open={setupSurfaceShowsPrompt(setupSurface)}
        suggestedName={suggestedModel?.name || localModelsInfo?.suggested_name || ''}
        suggestedDetail={suggestedDetail}
        busy={setupPromptBusy}
        error={setupPromptError}
        onSaveKey={saveSetupKey}
        onDownload={downloadSuggestedModel}
        onDismiss={dismissSetupPrompt}
      />
      {debugEnabled ? <DebugTerminal /> : null}
    </div>
  )
}

export default App
