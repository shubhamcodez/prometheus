import { closedStreamError } from './streamClose.js'
import { extractWorkspaceFileEdits } from './workspaceFileEdits'

function detectDesktopShell() {
  if (typeof window === 'undefined') return false
  return Boolean(window.__TAURI_INTERNALS__ || window.__TAURI__)
}

let _apiToken = ''
let _authReady = null

export async function initApiAuth() {
  if (typeof window === 'undefined') return
  if (_apiToken) return
  if (!detectDesktopShell()) return
  if (!_authReady) {
    _authReady = (async () => {
      for (let i = 0; i < 20; i += 1) {
        try {
          const { invoke } = await import('@tauri-apps/api/core')
          const t = await invoke('api_token')
          if (typeof t === 'string' && t.trim()) {
            _apiToken = t.trim()
            return
          }
        } catch {
          /* browser / missing command */
        }
        await new Promise((r) => setTimeout(r, 200))
      }
    })()
  }
  await _authReady
  // QA-17: a cold first launch can outlast the 4 s window. Let the next call retry.
  if (!_apiToken) _authReady = null
}

export function authHeaders() {
  return _apiToken ? { 'X-Prometheus-Token': _apiToken } : {}
}

export function isDesktopShell() {
  return detectDesktopShell()
}

/** HTTP API origin. Vite proxy `/api` in the browser; Tauri talks to the localhost sidecar. */
export function getApiBase() {
  const env = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '')
  if (env) return env
  if (detectDesktopShell()) return 'http://127.0.0.1:8000'
  return '/api'
}

export function messageFromHttpBody(text, status) {
  const raw = String(text || '').trim()
  if (status === 502) return 'Prometheus is still starting. Wait a moment and try again.'
  if (!raw) return 'Something went wrong. Try again.'
  try {
    const data = JSON.parse(raw)
    const detail = data?.detail
    if (typeof detail === 'string' && detail.trim()) return detail.trim()
    if (Array.isArray(detail)) {
      const msg = detail.map((row) => (typeof row === 'string' ? row : row?.msg)).filter(Boolean).join(' ')
      if (msg) return msg
    }
  } catch {
    /* plain text */
  }
  if (/OPENAI_API_KEY|XAI_API_KEY|ANTHROPIC_API_KEY|DEEPSEEK_API_KEY|ZAI_API_KEY|GLM_API_KEY|MOONSHOT_API_KEY|KIMI_API_KEY|\.env file|poetry run uvicorn/i.test(raw)) {
    return 'Add an API key in Settings, download a local model, or connect a localhost server, before chatting.'
  }
  if (raw.length > 320) return 'Something went wrong. Try again.'
  return raw
}

async function request(path, options = {}) {
  await initApiAuth()
  const url = path.startsWith('http') ? path : `${getApiBase()}${path}`;
  const headers = { ...authHeaders(), ...(options.headers || {}) };
  if (options.body != null && !headers['Content-Type'] && !headers['content-type']) {
    headers['Content-Type'] = 'application/json';
  }
  const res = await fetch(url, {
    credentials: 'include',
    ...options,
    headers,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(messageFromHttpBody(text, res.status));
  }
  return res.json();
}

export async function chatbotResponse(message, attachmentPaths = null, webSearchQuery = null, signal = null) {
  const data = await request('/chat/response', {
    method: 'POST',
    body: JSON.stringify({
      message: message || '',
      attachment_paths: attachmentPaths,
      web_search_query: webSearchQuery || null,
    }),
    signal,
  });
  return data;
}

export async function sendMessage(
  message,
  attachmentPaths = null,
  chatId = null,
  webSearchQuery = null,
  codingMode = false,
  codingProjectSnapshot = null,
  customAgentId = null,
) {
  const { reply } = await request('/chat/send-message', {
    method: 'POST',
    body: JSON.stringify({
      message: message || '',
      attachment_paths: attachmentPaths,
      chat_id: chatId,
      web_search_query: webSearchQuery || null,
      coding_mode: !!codingMode,
      coding_project_snapshot: codingProjectSnapshot || null,
      custom_agent_id: customAgentId || null,
    }),
  });
  return reply;
}

/**
 * Stream send-message: calls onChunk(delta) as tokens arrive, then onDone(fullReply).
 * onStatus({ phase, message, ... }) for Prometheus / context / agent progress.
 * onAgentStep({ step, thought, action, description, result, done }) for each agent step (SSE omits screenshot; UI merges WS payloads into the same timeline row).
 * If the backend used a tool, calls onToolUsed(toolUsed) and returns { reply, tool_used }.
 */
export async function sendMessageStream(
  message,
  attachmentPaths,
  chatId,
  {
    onChunk,
    onDone,
    onToolUsed,
    onStatus,
    onAgentStep,
    onUsage,
    onRun = null,
    onAccepted = null,
    webSearchQuery = null,
    codingMode = false,
    codingProjectSnapshot = null,
    customAgentId = null,
    resumeTaskId = null,
    activeFile = null,
    signal = null,
  },
) {
  await initApiAuth()
  const base = getApiBase()
  const res = await fetch(base + '/chat/send-message/stream', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    signal,
    body: JSON.stringify({
      message: message || '',
      attachment_paths: attachmentPaths || null,
      chat_id: chatId || null,
      web_search_query: webSearchQuery || null,
      coding_mode: !!codingMode,
      coding_project_snapshot: codingProjectSnapshot || null,
      custom_agent_id: customAgentId || null,
      resume_task_id: resumeTaskId || null,
      active_file: activeFile || null,
    }),
  })
  if (!res.ok) throw new Error(messageFromHttpBody(await res.text(), res.status))
  const reader = res.body.getReader()
  if (signal) {
    const cancelReader = () => {
      reader.cancel().catch(() => {})
    }
    if (signal.aborted) cancelReader()
    else signal.addEventListener('abort', cancelReader, { once: true })
  }
  const decoder = new TextDecoder()
  let buffer = ''
  let full = ''
  let chunkBuf = ''
  let rafId = 0
  const flushChunks = () => {
    rafId = 0
    if (!chunkBuf) return
    const t = chunkBuf
    chunkBuf = ''
    onChunk?.(t)
  }
  const queueChunk = (delta) => {
    chunkBuf += delta
    if (rafId) return
    if (typeof requestAnimationFrame === 'function') {
      rafId = requestAnimationFrame(flushChunks)
    } else {
      flushChunks()
    }
  }
  const flushRemaining = () => {
    if (rafId && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(rafId)
      rafId = 0
    }
    flushChunks()
  }
  try {
  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop() || ''
    for (const line of lines) {
      if (line.startsWith('data: ')) {
        let data
        try {
          data = JSON.parse(line.slice(6))
        } catch {
          continue
        }
        try {
          if (data.type === 'run' && data.run_id) {
            onRun?.(data.run_id)
            continue
          }
          if (data.type === 'accepted') {
            // F09: durable user seq before tokens so mid-frame reconnect can use after_seq.
            onAccepted?.(data)
            continue
          }
          if (data.type === 'status') {
            onStatus?.(data)
            continue
          }
          if (data.type === 'agent_step') {
            onAgentStep?.(data)
            continue
          }
          if (data.type === 'usage') {
            onUsage?.(data)
            continue
          }
          if (data.delta != null) {
            full += data.delta
            queueChunk(data.delta)
          }
          if (data.done) {
            let reply = data.reply != null ? data.reply : full
            let edits = data.file_edits ?? null
            if (!edits?.length) {
              const parsed = extractWorkspaceFileEdits(data.reply != null ? data.reply : full)
              if (parsed.edits.length) {
                edits = parsed.edits
                if (data.reply == null) reply = parsed.clean
              }
            }
            if (data.error && !reply) reply = data.error
            full = reply || full
            if (data.tool_used) onToolUsed?.(data.tool_used)
            flushRemaining()
            onDone?.(reply || '', edits)
            return {
              reply: reply || '',
              tool_used: data.tool_used ?? null,
              file_edits: edits,
              pending_approvals: data.pending_approvals ?? null,
              run_id: data.run_id ?? null,
              task_id: data.task_id ?? null,
              server_committed: !!data.server_committed,
              chat_id: data.chat_id ?? null,
              user_message: data.user_message ?? null,
              assistant_message: data.assistant_message ?? null,
            }
          }
        } catch {
          /* skip a malformed stream line */
        }
      }
    }
  }
  flushRemaining()
  throw closedStreamError(signal)
  } catch (err) {
    if (rafId && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(rafId)
      rafId = 0
    }
    chunkBuf = ''
    if (err?.name === 'AbortError' || signal?.aborted) {
      const abortErr = err?.name === 'AbortError' ? err : new DOMException('Aborted', 'AbortError')
      throw abortErr
    }
    throw err
  }
}

/** Send message with file uploads (multipart). Use when user attached files. */
export async function sendMessageWithFiles(
  message,
  files = [],
  chatId = null,
  webSearchQuery = null,
  codingMode = false,
  codingProjectSnapshot = null,
  customAgentId = null,
  signal = null,
  resumeTaskId = null,
  activeFile = null,
) {
  const form = new FormData();
  form.append('message', message || '');
  form.append('chat_id', chatId ?? '');
  if (webSearchQuery) form.append('web_search_query', webSearchQuery);
  if (codingMode) form.append('coding_mode', 'true');
  if (activeFile) form.append('active_file', JSON.stringify(activeFile));
  if (codingProjectSnapshot) form.append('coding_project_snapshot', codingProjectSnapshot);
  if (customAgentId) form.append('custom_agent_id', customAgentId);
  if (resumeTaskId) form.append('resume_task_id', resumeTaskId);
  for (const f of files) {
    form.append('files', f);
  }
  await initApiAuth()
  const base = getApiBase();
  const url = base + '/chat/send-message-with-files';
  const res = await fetch(url, {
    method: 'POST',
    body: form,
    credentials: 'include',
    signal,
    headers: { ...authHeaders() },
  });
  if (!res.ok) throw new Error(messageFromHttpBody(await res.text(), res.status));
  return res.json();
}

export async function appendChatLog(role, content, chatId = null, files = null) {
  const body = { role, content, chat_id: chatId || undefined }
  if (Array.isArray(files) && files.length) body.files = files
  const data = await request('/chat/append', {
    method: 'POST',
    body: JSON.stringify(body),
  });
  return data?.chat_id || chatId || null
}

export async function listChats() {
  return request('/chat/list');
}

export async function setCurrentChat(chatId) {
  await request('/chat/set-current', {
    method: 'POST',
    body: JSON.stringify({ chat_id: chatId }),
  });
}

/** Create a new empty chat and set it as current. Returns the new chat_id. */
export async function createNewChat() {
  const { chat_id } = await request('/chat/new', { method: 'POST' });
  return chat_id;
}

/** Delete a chat by id. Returns { ok, deleted }. */
export async function deleteChat(chatId) {
  return request(`/chat/${encodeURIComponent(chatId)}`, { method: 'DELETE' });
}

export async function getCurrentChatId() {
  const { chat_id } = await request('/chat/current-id');
  return chat_id;
}

export async function readChatLog(chatId) {
  return request(`/chat/read/${encodeURIComponent(chatId)}`);
}

export async function getChatsStoragePath() {
  const { path } = await request('/storage/chats-path');
  return path || '';
}

export async function setChatsStoragePath(path) {
  await request('/storage/chats-path', {
    method: 'POST',
    body: JSON.stringify({ path }),
  });
}

/** Current LLM provider: openai, xai, anthropic, deepseek, glm, kimi, or local. */
export async function getModelSetting() {
  const data = await request('/settings/model');
  return {
    provider: data?.provider || 'openai',
    local_model_id: data?.local_model_id || '',
    effort: data?.effort || '',
    fast: !!data?.fast,
    capabilities: data?.capabilities || null,
  };
}

const PROVIDER_IDS = {
  openai: 'openai',
  xai: 'xai',
  anthropic: 'anthropic',
  claude: 'anthropic',
  deepseek: 'deepseek',
  glm: 'glm',
  zai: 'glm',
  kimi: 'kimi',
  moonshot: 'kimi',
  local: 'local',
  npu: 'npu',
}

function resolveProvider(provider, localModelId) {
  if (typeof provider === 'string' && provider.startsWith('local:')) {
    return { p: 'local', mid: provider.slice(6) }
  }
  const p = PROVIDER_IDS[provider] || 'openai'
  return { p, mid: localModelId }
}

export async function setModelSetting(provider, localModelId = null) {
  const { p, mid } = resolveProvider(provider, localModelId)
  await request('/settings/model', {
    method: 'POST',
    body: JSON.stringify({ provider: p === 'npu' ? 'local' : p, local_model_id: mid || null }),
  });
  return p === 'npu' ? 'local' : p;
}

/** Mid-conversation switch: blocks while a run/tool is live; returns text handoff (no KV). */
export async function switchModelSetting(provider, { chatId = null, runId = null, localModelId = null, force = false } = {}) {
  const { p, mid } = resolveProvider(provider, localModelId)
  return request('/settings/model/switch', {
    method: 'POST',
    body: JSON.stringify({
      provider: p,
      chat_id: chatId || null,
      run_id: runId || null,
      local_model_id: mid || null,
      force: !!force,
    }),
  })
}

/** Thinking effort and fast tier for the current provider. */
export async function setModelGeneration({ effort, fast } = {}) {
  const body = {}
  if (effort != null) body.effort = effort
  if (fast != null) body.fast = fast
  return request('/settings/model', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export async function getLocalModels() {
  return request('/settings/local-models')
}

export async function getLocalModelJob() {
  return request('/settings/local-models/status')
}

export async function downloadLocalModel(modelId) {
  return request('/settings/local-models/download', {
    method: 'POST',
    body: JSON.stringify({ model_id: modelId }),
  })
}

export async function cancelLocalModelDownload() {
  return request('/settings/local-models/cancel', { method: 'POST' })
}

export async function deleteLocalModel(modelId) {
  return request('/settings/local-models/delete', {
    method: 'POST',
    body: JSON.stringify({ model_id: modelId }),
  })
}

export async function loadLocalModel(modelId) {
  return request('/settings/local-models/load', {
    method: 'POST',
    body: JSON.stringify({ model_id: modelId }),
  })
}

/** Pin where local models run: "auto" or an accelerator id (qnn-npu, cuda, vulkan, cpu, ...). */
export async function setLocalAccelerator(backend) {
  return request('/settings/local-models/accelerator', {
    method: 'POST',
    body: JSON.stringify({ backend: backend || 'auto' }),
  })
}

/** Probe an OpenAI-compatible localhost server (Ollama, LM Studio, …) without saving. */
export async function probeLocalEndpoint(endpoint, model = null) {
  return request('/settings/local-models/endpoint/probe', {
    method: 'POST',
    body: JSON.stringify({ endpoint, model: model || null }),
  })
}

/** Connect chat to a localhost OpenAI-compatible inference server. */
export async function connectLocalEndpoint(endpoint, model = null) {
  return request('/settings/local-models/endpoint', {
    method: 'POST',
    body: JSON.stringify({ endpoint, model: model || null }),
  })
}

export async function clearLocalEndpoint() {
  return request('/settings/local-models/endpoint/clear', { method: 'POST' })
}

/** WebSocket URL for agent steps (use wsOrigin for WS) */
export function agentStepsWsUrl() {
  const base = getApiBase() === '/api' ? (import.meta.env.VITE_API_URL || '') : getApiBase();
  let url
  if (base.startsWith('http://')) {
    url = base.replace('http://', 'ws://') + '/ws/agent-steps';
  } else if (base.startsWith('https://')) {
    url = base.replace('https://', 'wss://') + '/ws/agent-steps';
  } else {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const host = window.location.host;
    url = `${proto}//${host}/ws/agent-steps`;
  }
  if (_apiToken) {
    url += (url.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(_apiToken)
  }
  return url
}

export async function getGoogleAuthStatus() {
  return request('/auth/google/status');
}

/** Gmail profile for current session; does not throw on HTTP errors (returns { ok: false, error }). */
export async function getGmailProfile() {
  const base = getApiBase();
  const res = await fetch(`${base}/integrations/gmail/profile`, {
    credentials: 'include',
    headers: { ...authHeaders() },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    return { ok: false, error: data.error || `HTTP ${res.status}`, detail: data.detail };
  }
  return data;
}

export async function startGoogleLogin(nextPath = '/settings') {
  const path = nextPath && nextPath.startsWith('/') ? nextPath : '/settings'
  const data = await request(`/auth/google/login?next=${encodeURIComponent(path)}&handoff=1`)
  const url = typeof data?.url === 'string' ? data.url : ''
  if (!url.startsWith('https://accounts.google.com/')) {
    throw new Error('Google sign-in did not return an address.')
  }
  window.location.assign(url)
}

export async function googleLogout() {
  return request('/auth/google/logout', { method: 'POST' });
}

export async function googleDisconnect() {
  return request('/auth/google/disconnect', { method: 'POST' });
}

/** @returns {Promise<object>} User profile (see `backend/memory/user_profile.json`). */
export async function getUserProfile() {
  return request('/memory/user-profile', { method: 'GET' });
}

/**
 * Current conditions for a city. `brief` is the short home-screen summary.
 * @param {string} location
 * @param {'celsius'|'fahrenheit'} [unit]
 */
export async function getWeather(location, unit = 'celsius') {
  const q = new URLSearchParams({ location: location || '', unit })
  return request(`/tools/weather?${q}`)
}

/**
 * Current conditions for a device coordinate. `brief.place` is the nearest city.
 * @param {number} latitude
 * @param {number} longitude
 * @param {'celsius'|'fahrenheit'} [unit]
 */
export async function getWeatherAt(latitude, longitude, unit = 'celsius') {
  const q = new URLSearchParams({
    latitude: String(latitude),
    longitude: String(longitude),
    unit,
  })
  return request(`/tools/weather?${q}`)
}

/** @param {object} profile — full profile object */
export async function saveUserProfile(profile) {
  return request('/memory/user-profile', {
    method: 'PUT',
    body: JSON.stringify(profile),
  });
}

/**
 * Run one command on the API host (shell on by default; Windows defaults to PowerShell).
 * @param {string} command
 * @param {number} [timeoutSec]
 * @returns {Promise<{ ok: boolean, returncode?: number, stdout?: string, stderr?: string, error?: string, shell?: string|null }>}
 */
export async function runHostShellCommand(command, timeoutSec = 120) {
  return request('/tools/shell', {
    method: 'POST',
    body: JSON.stringify({
      command: command || '',
      timeout_sec: timeoutSec,
    }),
  })
}

/** Open one host shell (ConPTY/Unix PTY when available) and keep it for later lines. */
export async function startShellSession({ cols = 80, rows = 24 } = {}) {
  return request('/shell/session', {
    method: 'POST',
    body: JSON.stringify({ cols, rows }),
  })
}

/** Write the next line to an open shell session. */
export async function writeShellSession(sessionId, command) {
  return request(`/shell/session/${encodeURIComponent(sessionId)}`, {
    method: 'POST',
    body: JSON.stringify({ command: command || '' }),
  })
}

/** Raw keystrokes into a live PTY session. */
export async function writeShellSessionRaw(sessionId, data) {
  return request(`/shell/session/${encodeURIComponent(sessionId)}/raw`, {
    method: 'POST',
    body: JSON.stringify({ data: data || '' }),
  })
}

/** Stream new PTY/pipe output since `after`. */
export async function pollShellSession(sessionId, after = 0) {
  const q = new URLSearchParams({ after: String(after || 0) })
  return request(`/shell/session/${encodeURIComponent(sessionId)}/poll?${q}`)
}

/** Resize a ConPTY/Unix PTY session. */
export async function resizeShellSession(sessionId, cols, rows) {
  return request(`/shell/session/${encodeURIComponent(sessionId)}/resize`, {
    method: 'POST',
    body: JSON.stringify({ cols, rows }),
  })
}

/** Stop an open shell session. */
export async function stopShellSession(sessionId) {
  return request(`/shell/session/${encodeURIComponent(sessionId)}`, {
    method: 'DELETE',
  })
}

export async function getRuntimeSettings() {
  return request('/settings/runtime')
}

export async function acknowledgeSettingsRepair() {
  return request('/settings/repair/acknowledge', { method: 'POST', body: '{}' })
}

export async function setAutonomyLevel(autonomy) {
  return request('/settings/autonomy', {
    method: 'POST',
    body: JSON.stringify({ autonomy }),
  })
}

export async function setDesktopArmed(armed) {
  return request('/settings/desktop-armed', {
    method: 'POST',
    body: JSON.stringify({ armed: !!armed }),
  })
}

export async function setChatEncryption(enabled) {
  return request('/settings/chat-encryption', {
    method: 'POST',
    body: JSON.stringify({ enabled: !!enabled }),
  })
}

export async function setShellEnabled(enabled) {
  return request('/settings/shell', {
    method: 'POST',
    body: JSON.stringify({ enabled: !!enabled }),
  })
}

export async function setDebugEnabled(enabled) {
  return request('/settings/debug', {
    method: 'POST',
    body: JSON.stringify({ enabled: !!enabled }),
  })
}

export async function getDebugOutput(after = 0) {
  return request(`/debug/output?after=${encodeURIComponent(after)}`)
}

export async function getApiKeysStatus() {
  return request('/settings/keys-status')
}

const API_KEY_BODY = {
  openaiApiKey: 'openai_api_key',
  xaiApiKey: 'xai_api_key',
  anthropicApiKey: 'anthropic_api_key',
  deepseekApiKey: 'deepseek_api_key',
  glmApiKey: 'glm_api_key',
  kimiApiKey: 'kimi_api_key',
}

export async function saveApiKeys(drafts) {
  const body = {}
  for (const [camel, snake] of Object.entries(API_KEY_BODY)) {
    const value = drafts?.[camel]
    if (value != null && value !== '') body[snake] = value
  }
  return request('/settings/keys', { method: 'POST', body: JSON.stringify(body) })
}

export async function getWorkspaceStatus() {
  return request('/workspace/status')
}

export async function linkWorkspace(path) {
  return request('/workspace/link', {
    method: 'POST',
    body: JSON.stringify({ path }),
  })
}

export async function listFolderGrants() {
  return request('/folders/grants')
}

export async function addFolderGrant(path, mode = 'read') {
  return request('/folders/grants', {
    method: 'POST',
    body: JSON.stringify({ path, mode }),
  })
}

export async function removeFolderGrant(path) {
  return request('/folders/grants/remove', {
    method: 'POST',
    body: JSON.stringify({ path }),
  })
}

export async function unlinkWorkspace() {
  return request('/workspace/unlink', { method: 'POST' })
}

export async function fetchWorkspaceSnapshot() {
  return request('/workspace/snapshot', { method: 'POST' })
}

export async function listWorkspaceFiles() {
  return request('/workspace/list')
}

export async function workspaceTreeStamp() {
  return request('/workspace/tree-stamp')
}

export async function readWorkspaceFile(relPath) {
  const q = encodeURIComponent(relPath || '')
  return request(`/workspace/file?rel_path=${q}`)
}

export async function writeWorkspaceFile(relPath, content) {
  return request('/workspace/file', {
    method: 'PUT',
    body: JSON.stringify({ rel_path: relPath, content }),
  })
}

/**
 * Run one file under the linked workspace (VS Code–style Run).
 * Uses the file's interpreter; does not require the host shell to be enabled.
 * @param {string} relPath
 * @param {number} [timeoutSec]
 */
export async function runWorkspaceFile(relPath, timeoutSec = 120) {
  return request('/workspace/run', {
    method: 'POST',
    body: JSON.stringify({
      rel_path: relPath || '',
      timeout_sec: timeoutSec,
    }),
  })
}

/**
 * Ghost completion at the cursor. Returns `{ ok, completion?, error? }`.
 * @param {{ path?: string, prefix: string, suffix: string, language?: string, signal?: AbortSignal }} args
 */
export async function requestCodingComplete({ path, prefix, suffix, language, signal } = {}) {
  return request('/coding/complete', {
    method: 'POST',
    signal,
    body: JSON.stringify({
      path: path || null,
      prefix: prefix || '',
      suffix: suffix || '',
      language: language || null,
    }),
  })
}

export async function listPendingApprovals(chatId = null) {
  const q = chatId ? `?chat_id=${encodeURIComponent(chatId)}` : ''
  return request(`/agent/pending${q}`)
}

export async function resolveAgentApproval(approvalId, approve, chatId = null) {
  return request('/agent/approve', {
    method: 'POST',
    body: JSON.stringify({
      approval_id: approvalId,
      approve: !!approve,
      chat_id: chatId || undefined,
    }),
  })
}

export async function searchChats(q) {
  const query = encodeURIComponent(q || '')
  return request(`/chat/search?q=${query}`)
}

/** Server-owned `/search-memory` turn (commits user+assistant). */
export async function postSearchMemory(chatId, query, runId = '') {
  return request('/chat/search-memory', {
    method: 'POST',
    body: JSON.stringify({
      chat_id: chatId || '',
      query: query || '',
      run_id: runId || '',
    }),
  })
}

/** Server-owned `/btw` / `/side` turn (chat-only reply + durable commit). */
export async function postSideTurn(chatId, message, command = 'side', runId = '', signal = null) {
  return request('/chat/side', {
    method: 'POST',
    body: JSON.stringify({
      chat_id: chatId || '',
      message: message || '',
      command: command || 'side',
      run_id: runId || '',
    }),
    signal,
  })
}

/** Restore a checkpoint and server-commit the `/undo` chat turn. */
export async function postUndoRestore(chatId, checkpointId, userContent = '/undo', runId = '') {
  return request('/chat/undo-restore', {
    method: 'POST',
    body: JSON.stringify({
      chat_id: chatId || '',
      checkpoint_id: checkpointId || '',
      user_content: userContent || '/undo',
      run_id: runId || '',
    }),
  })
}

/** Replay messages with seq > afterSeq (F09 disconnect recovery). */
export async function fetchMessagesAfterSeq(chatId, afterSeq = 0) {
  const q = new URLSearchParams({ after_seq: String(afterSeq || 0) })
  return request(`/chat/messages/${encodeURIComponent(chatId)}?${q}`)
}

export async function compactChat(chatId) {
  return request('/chat/compact', {
    method: 'POST',
    body: JSON.stringify({ chat_id: chatId }),
  })
}

/** Server-owned /help turn (commits user+assistant). */
export async function postChatHelp(chatId = '') {
  return request('/chat/help', {
    method: 'POST',
    body: JSON.stringify({ chat_id: chatId || '' }),
  })
}

/** Atomic server commit for client-authored local turns (introduce wizard). */
export async function postSurfaceTurn({
  chatId = '',
  userContent = '',
  assistantContent = '',
  surface = 'surface',
  runId = '',
} = {}) {
  return request('/chat/surface-turn', {
    method: 'POST',
    body: JSON.stringify({
      chat_id: chatId || '',
      user_content: userContent || '',
      assistant_content: assistantContent || '',
      surface: surface || 'surface',
      run_id: runId || '',
    }),
  })
}

export async function getChatHandoff(chatId) {
  return request(`/chat/handoff/${encodeURIComponent(chatId)}`)
}

/** Server-owned /handoff turn (commits user+assistant). */
export async function postChatHandoff(chatId) {
  return request('/chat/handoff', {
    method: 'POST',
    body: JSON.stringify({ chat_id: chatId }),
  })
}

export async function getChatRecap(chatId) {
  return request(`/chat/recap/${encodeURIComponent(chatId)}`)
}

/** Server-owned /recap turn (commits user+assistant). */
export async function postChatRecap(chatId) {
  return request('/chat/recap', {
    method: 'POST',
    body: JSON.stringify({ chat_id: chatId }),
  })
}

export async function forkChat(chatId, messageIndex, label = '') {
  return request('/chat/fork', {
    method: 'POST',
    body: JSON.stringify({ chat_id: chatId, message_index: messageIndex, label }),
  })
}

export async function listChatBranches(chatId) {
  return request(`/chat/branches/${encodeURIComponent(chatId)}`)
}

export async function getChatMeta(chatId) {
  return request(`/chat/meta/${encodeURIComponent(chatId)}`)
}

export async function mergeChat(sourceId, targetId = '') {
  return request('/chat/merge', {
    method: 'POST',
    body: JSON.stringify({ source_id: sourceId, target_id: targetId || '' }),
  })
}

export async function reactToReply(chatId, vote, excerpt = '', messageId = '') {
  return request('/chat/reaction', {
    method: 'POST',
    body: JSON.stringify({ chat_id: chatId || '', vote, excerpt, message_id: messageId || '' }),
  })
}

export async function listChatReactions(chatId) {
  const q = encodeURIComponent(chatId || '')
  return request(`/chat/reactions?chat_id=${q}`)
}

export async function listBookmarks() {
  return request('/bookmarks')
}

export async function addBookmark(chatId, content, title = '') {
  return request('/bookmarks', {
    method: 'POST',
    body: JSON.stringify({ chat_id: chatId || '', content, title }),
  })
}

export async function deleteBookmark(id) {
  return request(`/bookmarks/${encodeURIComponent(id)}`, { method: 'DELETE' })
}

export async function getUsageStats() {
  return request('/observability/usage')
}

export async function getUsageHistory(range = 'week') {
  const q = new URLSearchParams({ range: range || 'week' })
  return request(`/observability/usage/history?${q}`)
}

export async function runSlash(command, args = '', chatId = '') {
  return request('/chat/slash', {
    method: 'POST',
    body: JSON.stringify({ command, args: args || '', chat_id: chatId || '' }),
  })
}

export async function undoPrompt(chatId, index = null, apply = true) {
  return request('/chat/undo-prompt', {
    method: 'POST',
    body: JSON.stringify({
      chat_id: chatId,
      index: index == null ? null : index,
      apply,
    }),
  })
}

export async function rewindChat(chatId, keepCount = null, restorePrompt = false) {
  return request('/chat/rewind', {
    method: 'POST',
    body: JSON.stringify({
      chat_id: chatId,
      keep_count: keepCount == null ? null : keepCount,
      restore_prompt: Boolean(restorePrompt),
    }),
  })
}

export async function getSlashCatalog() {
  return request('/workspace/slash-catalog')
}

export async function getObservabilitySpans(limit = 200, traceId) {
  const q = new URLSearchParams({ limit: String(limit) })
  if (traceId) q.set('trace_id', traceId)
  return request(`/observability/spans?${q}`)
}

export async function getObservabilityMetrics() {
  return request('/observability/metrics')
}

export async function getObservabilityLogs(limit = 200) {
  return request(`/observability/logs?limit=${limit}`)
}

export async function getObservabilityActions(limit = 200, traceId) {
  const q = new URLSearchParams({ limit: String(limit) })
  if (traceId) q.set('trace_id', traceId)
  return request(`/observability/actions?${q}`)
}

export async function getMemoryStatus() {
  return request('/memory/status')
}

export async function getMemoryMap() {
  return request('/memory/map')
}

export async function getMemoryOntology(includeSuperseded = true) {
  const q = new URLSearchParams({ include_superseded: includeSuperseded ? 'true' : 'false' })
  return request(`/memory/ontology?${q}`)
}

export async function listCanvases(chatId = '', limit = 40) {
  const q = new URLSearchParams()
  if (chatId) q.set('chat_id', chatId)
  q.set('limit', String(limit))
  return request(`/canvases?${q}`)
}

export async function getCanvas(canvasId) {
  return request(`/canvases/${encodeURIComponent(canvasId)}`)
}

export async function createCanvas({ title = 'Canvas', kind = 'html', body = '', chatId = '', canvasId = '' } = {}) {
  return request('/canvases', {
    method: 'POST',
    body: JSON.stringify({
      title,
      kind,
      body,
      chat_id: chatId || '',
      canvas_id: canvasId || '',
    }),
  })
}

export async function updateCanvas(canvasId, { title, kind, body } = {}) {
  const payload = {}
  if (title !== undefined) payload.title = title
  if (kind !== undefined) payload.kind = kind
  if (body !== undefined) payload.body = body
  return request(`/canvases/${encodeURIComponent(canvasId)}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export async function deleteCanvas(canvasId) {
  return request(`/canvases/${encodeURIComponent(canvasId)}`, { method: 'DELETE' })
}

export async function shareCanvas(canvasId) {
  return request(`/canvases/${encodeURIComponent(canvasId)}/share`, { method: 'POST', body: '{}' })
}

export async function revokeCanvasShare(canvasId) {
  return request(`/canvases/${encodeURIComponent(canvasId)}/share`, { method: 'DELETE' })
}

/** Build a downloadable HTML blob for a canvas (client-side export). */
export function exportCanvasBlob(kind, body, title = 'Canvas') {
  const text = String(body ?? '')
  const k = (kind || 'html').toLowerCase()
  let html = text
  if (k === 'html' && !/<html[\s>]/i.test(text) && !/<!doctype/i.test(text)) {
    html = `<!doctype html><html><head><meta charset="utf-8"><title>${escapeHtml(title)}</title></head><body>${text}</body></html>`
  } else if (k === 'svg' || text.trim().startsWith('<svg')) {
    html = `<!doctype html><html><head><meta charset="utf-8"><title>${escapeHtml(title)}</title></head><body>${text}</body></html>`
  } else if (k !== 'html') {
    html = `<!doctype html><html><head><meta charset="utf-8"><title>${escapeHtml(title)}</title>
<style>body{font:14px/1.45 system-ui;margin:24px;white-space:pre-wrap}</style></head>
<body><h1>${escapeHtml(title)}</h1><pre>${escapeHtml(text)}</pre></body></html>`
  }
  return new Blob([html], { type: 'text/html;charset=utf-8' })
}

function escapeHtml(value) {
  return String(value || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

export async function pickWorkspaceFolderNative() {
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    const path = await invoke('pick_workspace_folder')
    return path || null
  } catch {
    return null
  }
}

export async function listCustomAgents(includeHidden = true) {
  const q = includeHidden ? '?include_hidden=true' : '?include_hidden=false'
  return request(`/custom-agents${q}`)
}

export async function getCustomAgent(agentId) {
  return request(`/custom-agents/${encodeURIComponent(agentId)}`)
}

export async function createCustomAgent(nameOrFields = 'New Agent') {
  const body =
    nameOrFields && typeof nameOrFields === 'object'
      ? {
          name: nameOrFields.name || 'New Agent',
          brief: nameOrFields.brief || '',
          title: nameOrFields.title || null,
          description: nameOrFields.description || null,
          emoji: nameOrFields.emoji || null,
        }
      : { name: nameOrFields || 'New Agent' }
  return request('/custom-agents', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export async function patchCustomAgent(agentId, patch) {
  return request(`/custom-agents/${encodeURIComponent(agentId)}`, {
    method: 'PATCH',
    body: JSON.stringify(patch || {}),
  })
}

export async function duplicateCustomAgent(agentId) {
  return request(`/custom-agents/${encodeURIComponent(agentId)}/duplicate`, { method: 'POST' })
}

export async function deleteCustomAgent(agentId) {
  return request(`/custom-agents/${encodeURIComponent(agentId)}`, { method: 'DELETE' })
}

export async function saveCustomAgentMemory(agentId, content) {
  return request(`/custom-agents/${encodeURIComponent(agentId)}/memory`, {
    method: 'PUT',
    body: JSON.stringify({ content: content || '' }),
  })
}

export async function saveCustomAgentSkill(agentId, { name, description, body, skillId }) {
  return request(`/custom-agents/${encodeURIComponent(agentId)}/skills`, {
    method: 'PUT',
    body: JSON.stringify({
      name,
      description,
      body,
      skill_id: skillId || null,
    }),
  })
}

export async function deleteCustomAgentSkill(agentId, skillId) {
  return request(
    `/custom-agents/${encodeURIComponent(agentId)}/skills/${encodeURIComponent(skillId)}`,
    { method: 'DELETE' },
  )
}

export async function uploadCustomAgentKnowledge(agentId, files) {
  const form = new FormData()
  for (const f of files || []) form.append('files', f)
  const base = getApiBase()
  const res = await fetch(`${base}/custom-agents/${encodeURIComponent(agentId)}/knowledge`, {
    method: 'POST',
    body: form,
    credentials: 'include',
    headers: { ...authHeaders() },
  })
  if (!res.ok) throw new Error(messageFromHttpBody(await res.text(), res.status))
  return res.json()
}

export async function deleteCustomAgentKnowledge(agentId, filename) {
  return request(
    `/custom-agents/${encodeURIComponent(agentId)}/knowledge/${encodeURIComponent(filename)}`,
    { method: 'DELETE' },
  )
}

export async function saveCustomAgentRoutine(agentId, routine, routineId = null) {
  const path = routineId
    ? `/custom-agents/${encodeURIComponent(agentId)}/routines/${encodeURIComponent(routineId)}`
    : `/custom-agents/${encodeURIComponent(agentId)}/routines`
  return request(path, {
    method: routineId ? 'PUT' : 'POST',
    body: JSON.stringify(routine),
  })
}

export async function deleteCustomAgentRoutine(agentId, routineId) {
  return request(
    `/custom-agents/${encodeURIComponent(agentId)}/routines/${encodeURIComponent(routineId)}`,
    { method: 'DELETE' },
  )
}

export async function testCustomAgentRoutine(agentId, routineId) {
  return request(
    `/custom-agents/${encodeURIComponent(agentId)}/routines/${encodeURIComponent(routineId)}/test`,
    { method: 'POST' },
  )
}

export async function getCustomAgentToolCatalog() {
  return request('/custom-agents/tools')
}

export async function setRunMode(runMode) {
  return request('/settings/run-mode', {
    method: 'POST',
    body: JSON.stringify({ run_mode: runMode }),
  })
}

/** Assistance preference (Do / Collaborate / Coach) — orthogonal to run mode. */
export async function setAssistanceMode(assistanceMode, opts = {}) {
  return request('/settings/assistance-mode', {
    method: 'POST',
    body: JSON.stringify({
      assistance_mode: assistanceMode,
      owner_id: opts.ownerId || undefined,
      scope_id: opts.scopeId || undefined,
    }),
  })
}

export async function getLearningStatus() {
  return request('/learning/status')
}

export async function getLearningPilot() {
  return request('/learning/pilot')
}

export async function enrollLearning(opts = {}) {
  return request('/learning/enroll', {
    method: 'POST',
    body: JSON.stringify({
      owner_id: opts.ownerId || undefined,
      scope_id: opts.scopeId || undefined,
      capture_categories: opts.captureCategories || undefined,
    }),
  })
}

export async function revokeLearning(opts = {}) {
  return request('/learning/revoke', {
    method: 'POST',
    body: JSON.stringify({
      owner_id: opts.ownerId || undefined,
      scope_id: opts.scopeId || undefined,
    }),
  })
}

export async function getLearningProgress(ownerId) {
  const q = ownerId ? `?owner_id=${encodeURIComponent(ownerId)}` : ''
  return request(`/learning/progress${q}`)
}

export async function deleteLearningData(ownerId) {
  const q = ownerId ? `?owner_id=${encodeURIComponent(ownerId)}` : ''
  return request(`/learning/data${q}`, { method: 'DELETE' })
}

export async function setSpendLimits(maxTokens, warnTokens) {
  return request('/settings/spend', {
    method: 'POST',
    body: JSON.stringify({
      max_tokens_per_run: maxTokens,
      warn_tokens: warnTokens,
    }),
  })
}

export async function setQuietHours(payload) {
  return request('/settings/quiet-hours', {
    method: 'POST',
    body: JSON.stringify(payload || {}),
  })
}

export async function setDreamingSettings(payload) {
  return request('/settings/dreaming', {
    method: 'POST',
    body: JSON.stringify(payload || {}),
  })
}

export async function getDreamStatus() {
  return request('/memory/dream')
}

export async function runDreamNow() {
  return request('/memory/dream', { method: 'POST' })
}

export async function revertDream() {
  return request('/memory/dream/revert', { method: 'POST', body: '{}' })
}

export async function setComposerPredictions(payload) {
  return request('/settings/composer-predictions', {
    method: 'POST',
    body: JSON.stringify(payload || {}),
  })
}

export async function setQuietProgress(payload) {
  return request('/settings/quiet-progress', {
    method: 'POST',
    body: JSON.stringify(payload || {}),
  })
}

export async function predictNextMessage(chatId, composerText = '') {
  return request('/chat/predict-next', {
    method: 'POST',
    body: JSON.stringify({ chat_id: chatId, composer_text: composerText || '' }),
  })
}

export async function listTasks(chatId = null, openOnly = false) {
  const q = new URLSearchParams()
  if (chatId) q.set('chat_id', chatId)
  if (openOnly) q.set('open_only', 'true')
  const suffix = q.toString() ? `?${q}` : ''
  return request(`/tasks${suffix}`)
}

export async function cancelTask(taskId) {
  return request(`/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' })
}

export async function listActiveRuns(chatId = null) {
  const q = chatId ? `?chat_id=${encodeURIComponent(chatId)}` : ''
  return request(`/agent/runs${q}`)
}

export async function stopActiveRun(runId) {
  return request(`/agent/runs/${encodeURIComponent(runId)}/stop`, { method: 'POST' })
}

export async function steerActiveRun(runId, note) {
  return request(`/agent/runs/${encodeURIComponent(runId)}/steer`, {
    method: 'POST',
    body: JSON.stringify({ note }),
  })
}

export async function listCheckpoints(runId = null) {
  const q = runId ? `?run_id=${encodeURIComponent(runId)}` : ''
  return request(`/agent/checkpoints${q}`)
}

export async function restoreCheckpoint(checkpointId) {
  return request('/agent/checkpoints/restore', {
    method: 'POST',
    body: JSON.stringify({ checkpoint_id: checkpointId }),
  })
}

export async function listFacts() {
  return request('/memory/facts')
}

export async function previewFactDiff() {
  return request('/memory/facts/diff')
}

export async function revertFacts() {
  return request('/memory/facts/revert', { method: 'POST', body: '{}' })
}

export async function addFact(text, key = '') {
  return request('/memory/facts', {
    method: 'POST',
    body: JSON.stringify({ text, key: key || null }),
  })
}

export async function deleteFact(factId) {
  return request(`/memory/facts/${encodeURIComponent(factId)}`, { method: 'DELETE' })
}

export async function getIdentity() {
  return request('/memory/identity')
}

export async function saveIdentity(payload) {
  return request('/memory/identity', {
    method: 'PUT',
    body: JSON.stringify(payload || {}),
  })
}

export function listPlugins() {
  return request('/plugins')
}

export function createPlugin(body) {
  return request('/plugins', {
    method: 'POST',
    body: JSON.stringify(body || {}),
  })
}

export function addPluginMcp(body) {
  return request('/plugins/mcp', {
    method: 'POST',
    body: JSON.stringify(body || {}),
  })
}

export function installCatalogConnector(connectorId) {
  return request(`/plugins/catalog/${encodeURIComponent(connectorId)}/install`, { method: 'POST' })
}

export function updatePlugin(pluginId, body) {
  return request(`/plugins/${encodeURIComponent(pluginId)}`, {
    method: 'PATCH',
    body: JSON.stringify(body || {}),
  })
}

export function deletePlugin(pluginId) {
  return request(`/plugins/${encodeURIComponent(pluginId)}`, { method: 'DELETE' })
}

export function listPluginTools(pluginId) {
  return request(`/plugins/${encodeURIComponent(pluginId)}/tools`, { method: 'POST' })
}

export function approvePluginTool(pluginId, tool) {
  return request('/mcp/approve', {
    method: 'POST',
    body: JSON.stringify({ server: pluginId, tool }),
  })
}

export function getPersonal() {
  return request('/personal')
}

export function savePersonalProfile(body) {
  return request('/personal/profile', {
    method: 'PUT',
    body: JSON.stringify(body || {}),
  })
}

export function savePersonalLogin(body) {
  return request('/personal/logins', {
    method: 'POST',
    body: JSON.stringify(body || {}),
  })
}

export function deletePersonalLogin(accountId) {
  return request(`/personal/logins/${encodeURIComponent(accountId)}`, { method: 'DELETE' })
}

export function submitPersonalPost(body) {
  return request('/personal/posts', {
    method: 'POST',
    body: JSON.stringify(body || {}),
  })
}

export async function uploadPersonalMedia(file) {
  const data = new FormData()
  data.append('file', file)
  const res = await fetch(`${getApiBase()}/personal/media`, {
    method: 'POST',
    credentials: 'include',
    headers: authHeaders(),
    body: data,
  })
  if (!res.ok) {
    const text = await res.text()
    throw new Error(messageFromHttpBody(text, res.status))
  }
  return res.json()
}

export async function uploadPluginArchive(file) {
  const data = new FormData()
  data.append('file', file)
  const res = await fetch(`${getApiBase()}/plugins/archive`, {
    method: 'POST',
    credentials: 'include',
    headers: authHeaders(),
    body: data,
  })
  if (!res.ok) {
    const text = await res.text()
    throw new Error(messageFromHttpBody(text, res.status))
  }
  return res.json()
}
