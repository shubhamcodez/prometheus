/**
 * Prometheus v0.5.0 unified API client talking to the C++26 native backend (127.0.0.1:8000 / Vite /api).
 * Preserves Tauri sidecar X-Prometheus-Token auth.
 */
import { authHeaders, getApiBase, initApiAuth } from './api'

async function apiFetch(path, options = {}) {
  await initApiAuth()
  const base = getApiBase()
  const url = path.startsWith('http') ? path : `${base}${path}`
  const headers = { ...authHeaders(), ...(options.headers || {}) }
  if (options.body != null && !headers['Content-Type'] && !(options.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
  }
  const res = await fetch(url, { ...options, headers })
  const text = await res.text()
  let data = null
  try {
    data = text ? JSON.parse(text) : {}
  } catch {
    data = { raw: text }
  }
  if (!res.ok) {
    const msg = data?.error || data?.detail || `HTTP ${res.status}`
    const err = new Error(msg)
    err.status = res.status
    err.payload = data
    throw err
  }
  return data
}

export const client = {
  // Core health & runtime settings
  health: () => apiFetch('/health'),
  getRuntime: () => apiFetch('/settings/runtime'),
  updateRuntime: (patch) => apiFetch('/settings/runtime', { method: 'POST', body: JSON.stringify(patch) }),
  setDeveloperMode: (enabled) => apiFetch('/settings/developer-mode', { method: 'POST', body: JSON.stringify({ enabled: !!enabled }) }),
  saveProviderKey: (provider, key) => apiFetch('/settings/keys', { method: 'POST', body: JSON.stringify({ provider, key }) }),
  saveIdentity: (name, content) => apiFetch('/settings/identity', { method: 'POST', body: JSON.stringify({ name, content }) }),
  getLocalModels: () => apiFetch('/settings/local-models'),
  setLocalEndpoint: (url, model) => apiFetch('/settings/local-endpoint', { method: 'POST', body: JSON.stringify({ url, model }) }),

  // Chats
  listChats: () => apiFetch('/chat/list'),
  newChat: (title = 'New chat') => apiFetch('/chat/new', { method: 'POST', body: JSON.stringify({ title }) }),
  loadChat: (id) => apiFetch(`/chat/load/${encodeURIComponent(id)}`),
  deleteChat: (id) => apiFetch(`/chat/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  searchChats: (q) => apiFetch(`/chat/search?q=${encodeURIComponent(q)}`),
  sendMessage: (chat_id, message, coding_mode = false) =>
    apiFetch('/chat/send-message', { method: 'POST', body: JSON.stringify({ chat_id, message, coding_mode }) }),

  // Workspace, folder grants & shell
  workspaceStatus: () => apiFetch('/workspace/status'),
  setWorkspaceRoot: (path) => apiFetch('/workspace/root', { method: 'POST', body: JSON.stringify({ path }) }),
  workspaceTree: (dir = '') => apiFetch(`/workspace/tree?dir=${encodeURIComponent(dir)}`),
  readWorkspaceFile: (path) => apiFetch(`/workspace/file?path=${encodeURIComponent(path)}`),
  writeWorkspaceFile: (path, content) => apiFetch('/workspace/file', { method: 'POST', body: JSON.stringify({ path, content }) }),
  grepWorkspace: (q, dir = '') => apiFetch(`/workspace/grep?q=${encodeURIComponent(q)}&dir=${encodeURIComponent(dir)}`),
  listFolderGrants: () => apiFetch('/folders/grants'),
  addFolderGrant: (path, mode = 'read') => apiFetch('/folders/grants', { method: 'POST', body: JSON.stringify({ path, mode }) }),
  removeFolderGrant: (path) => apiFetch('/folders/grants', { method: 'DELETE', body: JSON.stringify({ path }) }),
  runShell: (command, cwd = '') => apiFetch('/shell/run', { method: 'POST', body: JSON.stringify({ command, cwd }) }),

  // Memory & Ontology
  memoryStatus: () => apiFetch('/memory/status'),
  listFacts: () => apiFetch('/memory/facts'),
  addFact: (text, key = '') => apiFetch('/memory/facts', { method: 'POST', body: JSON.stringify({ text, key }) }),
  deleteFact: (id) => apiFetch(`/memory/facts/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  memoryMap: () => apiFetch('/memory/map'),
  ontologySummary: () => apiFetch('/memory/ontology'),

  // Runs, approvals, custom agents, voice, plugins
  listRuns: () => apiFetch('/agent/runs'),
  cancelRun: (run_id) => apiFetch('/agent/cancel', { method: 'POST', body: JSON.stringify({ run_id }) }),
  steerRun: (run_id, note) => apiFetch('/agent/steer', { method: 'POST', body: JSON.stringify({ run_id, note }) }),
  resolveApproval: (id, approve) => apiFetch('/agent/approvals/resolve', { method: 'POST', body: JSON.stringify({ id, approve }) }),
  listCustomAgents: () => apiFetch('/custom-agents'),
  createCustomAgent: (spec) => apiFetch('/custom-agents', { method: 'POST', body: JSON.stringify(spec) }),
  deleteCustomAgent: (id) => apiFetch(`/custom-agents/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  startVoiceSession: (chat_id, web_search = false) =>
    apiFetch('/voice/session', { method: 'POST', body: JSON.stringify({ chat_id, web_search }) }),
  listPlugins: () => apiFetch('/plugins'),
  togglePlugin: (id, enabled) => apiFetch('/plugins/toggle', { method: 'POST', body: JSON.stringify({ id, enabled }) }),

  // Observability (Standard)
  getTelemetry: () => apiFetch('/observability/telemetry'),
  getUsageHistory: (range = 'week') => apiFetch(`/observability/usage/history?range=${encodeURIComponent(range)}`),
  getTraces: () => apiFetch('/observability/traces'),
  getSpans: (traceId = '') => apiFetch(`/observability/spans?trace_id=${encodeURIComponent(traceId)}`),
  getMetrics: () => apiFetch('/observability/metrics'),
  getOptimization: () => apiFetch('/observability/optimization'),
  getManifests: () => apiFetch('/observability/manifests'),

  // Developer Mode gated API (/dev/* — returns 403 unless Settings -> Developer Mode is ON)
  devStatus: () => apiFetch('/dev/status'),
  devMethods: () => apiFetch('/dev/methods'),
  devEvalTasks: () => apiFetch('/dev/eval-tasks'),
  devDatasets: () => apiFetch('/dev/datasets'),
  devQuantizeSpecs: () => apiFetch('/dev/quantize/specs'),
  devPlanInference: (payload) => apiFetch('/dev/inference/plan', { method: 'POST', body: JSON.stringify(payload) }),
  devStartTrain: (payload) => apiFetch('/dev/train/start', { method: 'POST', body: JSON.stringify(payload) }),
  devStartDistill: (payload) => apiFetch('/dev/distill/start', { method: 'POST', body: JSON.stringify(payload) }),
  devStartWsp: (payload) => apiFetch('/dev/wsp/start', { method: 'POST', body: JSON.stringify(payload) }),
  devStartEval: (payload) => apiFetch('/dev/evals/start', { method: 'POST', body: JSON.stringify(payload) }),
  devStartAnalysis: (payload) => apiFetch('/dev/analysis/start', { method: 'POST', body: JSON.stringify(payload) }),
  devStartQuantize: (payload) => apiFetch('/dev/quantize/start', { method: 'POST', body: JSON.stringify(payload) }),
  devListJobs: () => apiFetch('/dev/jobs'),
  devCancelJob: (job_id) => apiFetch('/dev/jobs/cancel', { method: 'POST', body: JSON.stringify({ job_id }) }),
  devGetHarness: () => apiFetch('/dev/harness'),
  devSaveHarness: (name, content) => apiFetch('/dev/harness', { method: 'POST', body: JSON.stringify({ name, content }) }),
}
