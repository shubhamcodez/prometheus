import { useEffect, useState } from 'react'
import { client } from '../../apiClient'

export function AgentsView() {
  const [agents, setAgents] = useState([])
  const [name, setName] = useState('')
  const [brief, setBrief] = useState('')

  const refresh = () => client.listCustomAgents().then((r) => setAgents(r.agents || [])).catch(() => {})
  useEffect(() => { refresh() }, [])

  const create = async (e) => {
    e.preventDefault()
    if (!name.trim()) return
    await client.createCustomAgent({ name: name.trim(), brief: brief.trim() })
    setName('')
    setBrief('')
    refresh()
  }

  return (
    <div className="p5-scroll">
      <div className="p5-container">
        <div className="p5-card">
          <h3 className="p5-card__title">Create Custom Agent</h3>
          <p className="p5-card__sub">Define a recurring specialist with standing memory and tool boundaries.</p>
          <form onSubmit={create} className="p5-grid-2">
            <div className="p5-field">
              <label className="p5-label">Name</label>
              <input className="p5-input" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Morning Briefing Agent" />
            </div>
            <div className="p5-field">
              <label className="p5-label">Outcome & Boundary</label>
              <input className="p5-input" value={brief} onChange={(e) => setBrief(e.target.value)} placeholder="Summarize unread priority items daily at 8am, read-only" />
            </div>
            <div>
              <button type="submit" className="p5-btn p5-btn--primary">Create Agent</button>
            </div>
          </form>
        </div>

        <div className="p5-grid-2">
          {agents.map((a) => (
            <div key={a.id} className="p5-card">
              <div className="p5-card__head">
                <h4 className="p5-card__title">{a.name}</h4>
                <button type="button" className="p5-btn p5-btn--sm" onClick={() => client.deleteCustomAgent(a.id).then(refresh)}>Delete</button>
              </div>
              <p className="p5-card__sub">{a.brief || 'Custom standing agent'}</p>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

export function PluginsView() {
  const [plugins, setPlugins] = useState([])
  const refresh = () => client.listPlugins().then((r) => setPlugins(r.plugins || [])).catch(() => {})
  useEffect(() => { refresh() }, [])

  return (
    <div className="p5-scroll">
      <div className="p5-container">
        <div className="p5-card">
          <h3 className="p5-card__title">Personal Plugins (MCP)</h3>
          <p className="p5-card__sub">Enable approved local connectors exposed to the skill subagent.</p>
          {plugins.length === 0 ? (
            <span className="p5-label">No plugins discovered in plugins/catalog.json.</span>
          ) : (
            plugins.map((p) => (
              <div key={p.id} className="p5-card__head" style={{ padding: '10px 0', borderTop: '1px solid var(--border)' }}>
                <div>
                  <strong>{p.name || p.id}</strong>
                  <p className="p5-card__sub">{p.description || ''}</p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={!!p.enabled}
                  className={`p5-switch${p.enabled ? ' p5-switch--on' : ''}`}
                  onClick={() => client.togglePlugin(p.id, !p.enabled).then(refresh)}
                >
                  <span className="p5-switch__knob" />
                </button>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  )
}
