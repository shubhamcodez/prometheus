import { useEffect, useState } from 'react'
import { ThemePicker } from '../../ThemePicker'
import { client } from '../../apiClient'

const PROVIDERS = ['openai', 'xai', 'anthropic', 'deepseek', 'glm', 'kimi', 'huggingface']

export function SettingsView({
  themeChoice,
  onThemeChange,
  runtime,
  onRefreshRuntime,
  onOpenDevLab,
}) {
  const [keyProvider, setKeyProvider] = useState('openai')
  const [keyValue, setKeyValue] = useState('')
  const [endpointUrl, setEndpointUrl] = useState(runtime?.local_endpoint || '')
  const [endpointModel, setEndpointModel] = useState(runtime?.local_endpoint_model || '')
  const [identity, setIdentity] = useState({ 'SOUL.md': '', 'USER.md': '', 'MEMORY.md': '' })
  const [activeIdTab, setActiveIdTab] = useState('SOUL.md')
  const [grants, setGrants] = useState([])
  const [grantPath, setGrantPath] = useState('')
  const [grantMode, setGrantMode] = useState('read')
  const [note, setNote] = useState('')

  useEffect(() => {
    if (runtime?.identity) setIdentity(runtime.identity)
    client.listFolderGrants().then((r) => setGrants(r.grants || [])).catch(() => {})
  }, [runtime])

  const flash = (msg) => {
    setNote(msg)
    setTimeout(() => setNote(''), 3000)
  }

  const toggleDevMode = async () => {
    const next = !runtime?.developer_mode
    await client.setDeveloperMode(next)
    await onRefreshRuntime()
    flash(next ? 'Developer Mode enabled — Model Lab unlocked in sidebar.' : 'Developer Mode disabled.')
  }

  const saveKey = async (e) => {
    e.preventDefault()
    await client.saveProviderKey(keyProvider, keyValue.trim())
    setKeyValue('')
    await onRefreshRuntime()
    flash(`Saved DPAPI-sealed key for ${keyProvider}.`)
  }

  const saveEndpoint = async (e) => {
    e.preventDefault()
    await client.setLocalEndpoint(endpointUrl.trim(), endpointModel.trim())
    await onRefreshRuntime()
    flash(endpointUrl.trim() ? 'Connected local inference server.' : 'Cleared local endpoint.')
  }

  const saveIdentity = async () => {
    await client.saveIdentity(activeIdTab, identity[activeIdTab] || '')
    await onRefreshRuntime()
    flash(`Saved ${activeIdTab}.`)
  }

  const addGrant = async (e) => {
    e.preventDefault()
    try {
      const r = await client.addFolderGrant(grantPath.trim(), grantMode)
      setGrants(r.grants || [])
      setGrantPath('')
      flash('Folder grant added.')
    } catch (err) {
      flash(err.message)
    }
  }

  const devOn = !!runtime?.developer_mode
  const hw = runtime?.inference?.hardware
  const budget = runtime?.inference?.budget

  return (
    <div className="p5-scroll">
      <div className="p5-container">
        {note ? (
          <div className="p5-pill p5-pill--accent" style={{ alignSelf: 'flex-start' }}>
            <span className="p5-dot" />
            {note}
          </div>
        ) : null}

        {/* Appearance — Preserving all 7 JARVIS Themes */}
        <section className="p5-card">
          <div className="p5-card__head">
            <div>
              <h3 className="p5-card__title">Appearance & Themes</h3>
              <p className="p5-card__sub">All 7 Prometheus / JARVIS themes apply across Chat, Coding, and Developer Lab.</p>
            </div>
          </div>
          <ThemePicker value={themeChoice} onChange={onThemeChange} />
        </section>

        {/* Device-Style Developer Mode Toggle */}
        <section
          className="p5-card"
          style={{
            borderColor: devOn ? 'color-mix(in srgb, var(--accent) 55%, var(--border))' : 'var(--border)',
          }}
        >
          <div className="p5-card__head">
            <div>
              <h3 className="p5-card__title">Developer Mode</h3>
              <p className="p5-card__sub">
                Off by default for standard users. Turning this on unlocks Model Lab (post-training SFT/DPO/GRPO/WSP/distillation, evals & benchmarks, representation analysis, quantization/deploy, inference engine overrides, and raw observability/harness tools).
              </p>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={devOn}
              aria-label="Toggle Developer Mode"
              className={`p5-switch${devOn ? ' p5-switch--on' : ''}`}
              onClick={toggleDevMode}
            >
              <span className="p5-switch__knob" />
            </button>
          </div>
          {devOn ? (
            <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
              <span className="p5-pill p5-pill--accent">Developer options unlocked (C++26 gate open)</span>
              <button type="button" className="p5-btn p5-btn--primary p5-btn--sm" onClick={onOpenDevLab}>
                Open Model Lab
              </button>
            </div>
          ) : null}
        </section>

        {/* Models, Providers & Unified Inference Engine */}
        <section className="p5-card">
          <h3 className="p5-card__title">Models, Providers & Unified Inference</h3>
          <div className="p5-grid-3">
            <div className="p5-kpi">
              <span className="p5-kpi__label">Detected Machine</span>
              <span className="p5-kpi__val" style={{ fontSize: 'var(--text-base)' }}>
                {hw ? `${hw.os} ${hw.arch} · ${hw.system_ram_gb} GB RAM` : 'Probing...'}
              </span>
            </div>
            <div className="p5-kpi">
              <span className="p5-kpi__label">Planned Runtime</span>
              <span className="p5-kpi__val" style={{ fontSize: 'var(--text-base)' }}>
                {budget ? `${budget.runtime} (${budget.context_tokens} ctx)` : 'auto'}
              </span>
            </div>
            <div className="p5-kpi">
              <span className="p5-kpi__label">Active Provider</span>
              <select
                className="p5-select"
                value={runtime?.llm_provider || 'openai'}
                onChange={(e) => client.updateRuntime({ llm_provider: e.target.value }).then(onRefreshRuntime)}
              >
                <option value="openai">OpenAI</option>
                <option value="xai">xAI (Grok)</option>
                <option value="anthropic">Anthropic Claude</option>
                <option value="deepseek">DeepSeek</option>
                <option value="glm">GLM</option>
                <option value="kimi">Kimi</option>
                <option value="local">Local Inference Engine</option>
              </select>
            </div>
          </div>

          <form onSubmit={saveKey} className="p5-grid-3" style={{ alignItems: 'end' }}>
            <div className="p5-field">
              <label className="p5-label">Provider Key (DPAPI sealed)</label>
              <select className="p5-select" value={keyProvider} onChange={(e) => setKeyProvider(e.target.value)}>
                {PROVIDERS.map((p) => (
                  <option key={p} value={p}>
                    {p} {runtime?.providers?.[p]?.configured ? '(configured)' : ''}
                  </option>
                ))}
              </select>
            </div>
            <div className="p5-field">
              <label className="p5-label">API Key (leave blank to clear)</label>
              <input className="p5-input" type="password" value={keyValue} onChange={(e) => setKeyValue(e.target.value)} placeholder="sk-... / xai-... / hf_..." />
            </div>
            <button type="submit" className="p5-btn p5-btn--primary">Save Key</button>
          </form>

          <form onSubmit={saveEndpoint} className="p5-grid-3" style={{ alignItems: 'end' }}>
            <div className="p5-field">
              <label className="p5-label">Localhost Server URL (llama.cpp / Ollama / vLLM / GenieX)</label>
              <input className="p5-input" value={endpointUrl} onChange={(e) => setEndpointUrl(e.target.value)} placeholder="http://127.0.0.1:1234/v1" />
            </div>
            <div className="p5-field">
              <label className="p5-label">Model Name</label>
              <input className="p5-input" value={endpointModel} onChange={(e) => setEndpointModel(e.target.value)} placeholder="local" />
            </div>
            <button type="submit" className="p5-btn">Connect Endpoint</button>
          </form>
        </section>

        {/* Safety & Execution Policy */}
        <section className="p5-card">
          <h3 className="p5-card__title">Safety & Execution Policy</h3>
          <div className="p5-grid-3">
            <div className="p5-field">
              <label className="p5-label">Default Run Mode</label>
              <select
                className="p5-select"
                value={runtime?.run_mode || 'ask'}
                onChange={(e) => client.updateRuntime({ run_mode: e.target.value }).then(onRefreshRuntime)}
              >
                <option value="ask">Ask (read-only default)</option>
                <option value="plan">Plan</option>
                <option value="architect">Architect</option>
                <option value="draft">Draft (HITL approval)</option>
                <option value="agent">Agent</option>
              </select>
            </div>
            <div className="p5-field">
              <label className="p5-label">Autonomy Level</label>
              <select
                className="p5-select"
                value={runtime?.autonomy || 'draft'}
                onChange={(e) => client.updateRuntime({ autonomy: e.target.value }).then(onRefreshRuntime)}
              >
                <option value="recommend">Recommend</option>
                <option value="draft">Draft</option>
                <option value="gated">Gated</option>
                <option value="low_risk_auto">Low-risk Auto</option>
                <option value="limited_auto">Limited Auto</option>
              </select>
            </div>
            <div className="p5-field">
              <label className="p5-label">Desktop Screen Control</label>
              <select
                className="p5-select"
                value={runtime?.screen_control || 'disarmed'}
                onChange={(e) => client.updateRuntime({ screen_control: e.target.value }).then(onRefreshRuntime)}
              >
                <option value="disarmed">Disarmed (safe default)</option>
                <option value="armed">Armed</option>
              </select>
            </div>
          </div>
        </section>

        {/* Identity Files & Folder Grants */}
        <section className="p5-card">
          <div className="p5-card__head">
            <h3 className="p5-card__title">Identity Files</h3>
            <div style={{ display: 'flex', gap: 6 }}>
              {['SOUL.md', 'USER.md', 'MEMORY.md'].map((f) => (
                <button
                  key={f}
                  type="button"
                  className={`p5-btn p5-btn--sm${activeIdTab === f ? ' p5-btn--primary' : ''}`}
                  onClick={() => setActiveIdTab(f)}
                >
                  {f}
                </button>
              ))}
            </div>
          </div>
          <textarea
            className="p5-textarea"
            value={identity[activeIdTab] || ''}
            onChange={(e) => setIdentity((prev) => ({ ...prev, [activeIdTab]: e.target.value }))}
          />
          <div>
            <button type="button" className="p5-btn p5-btn--primary p5-btn--sm" onClick={saveIdentity}>Save {activeIdTab}</button>
          </div>
        </section>

        <section className="p5-card">
          <h3 className="p5-card__title">Folder Grants</h3>
          <form onSubmit={addGrant} className="p5-grid-3" style={{ alignItems: 'end' }}>
            <div className="p5-field">
              <label className="p5-label">Folder Path (drive roots and home refused)</label>
              <input className="p5-input" value={grantPath} onChange={(e) => setGrantPath(e.target.value)} placeholder="D:\Projects\my-repo" />
            </div>
            <div className="p5-field">
              <label className="p5-label">Access Mode</label>
              <select className="p5-select" value={grantMode} onChange={(e) => setGrantMode(e.target.value)}>
                <option value="read">Read-only</option>
                <option value="read_write">Read & Write</option>
              </select>
            </div>
            <button type="submit" className="p5-btn">Add Grant</button>
          </form>
          {grants.map((g) => (
            <div key={g.path} className="p5-card__head" style={{ padding: '6px 0', borderTop: '1px solid var(--border)' }}>
              <span>{g.path} <span className="p5-label">({g.mode})</span></span>
              <button type="button" className="p5-btn p5-btn--sm" onClick={() => client.removeFolderGrant(g.path).then(() => client.listFolderGrants().then((r) => setGrants(r.grants || [])))}>
                Revoke
              </button>
            </div>
          ))}
        </section>
      </div>
    </div>
  )
}
