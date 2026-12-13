import { useEffect, useState } from 'react'
import { client } from '../../apiClient'

export function ActivityView() {
  const [tab, setTab] = useState('runs')
  const [runs, setRuns] = useState([])
  const [approvals, setApprovals] = useState([])
  const [usage, setUsage] = useState(null)
  const [facts, setFacts] = useState([])
  const [newFact, setNewFact] = useState('')
  const [mapData, setMapData] = useState(null)

  const refresh = async () => {
    const [r, u, f, m] = await Promise.allSettled([
      client.listRuns(),
      client.getUsageHistory('week'),
      client.listFacts(),
      client.memoryMap(),
    ])
    if (r.status === 'fulfilled') {
      setRuns(r.value.runs || [])
      setApprovals(r.value.approvals || [])
    }
    if (u.status === 'fulfilled') setUsage(u.value)
    if (f.status === 'fulfilled') setFacts(f.value.facts || [])
    if (m.status === 'fulfilled') setMapData(m.value)
  }

  useEffect(() => {
    refresh()
  }, [])

  const addFact = async (e) => {
    e.preventDefault()
    if (!newFact.trim()) return
    await client.addFact(newFact.trim())
    setNewFact('')
    refresh()
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
      <div className="p5-tabs">
        <button type="button" className={`p5-tab${tab === 'runs' ? ' p5-tab--active' : ''}`} onClick={() => setTab('runs')}>
          Runs & Approvals ({runs.length})
        </button>
        <button type="button" className={`p5-tab${tab === 'usage' ? ' p5-tab--active' : ''}`} onClick={() => setTab('usage')}>
          Usage & Metrics
        </button>
        <button type="button" className={`p5-tab${tab === 'memory' ? ' p5-tab--active' : ''}`} onClick={() => setTab('memory')}>
          Memory & Ontology ({facts.length})
        </button>
      </div>

      <div className="p5-scroll">
        <div className="p5-container">
          {tab === 'runs' ? (
            <>
              <div className="p5-card">
                <div className="p5-card__head">
                  <div>
                    <h3 className="p5-card__title">Pending Approvals</h3>
                    <p className="p5-card__sub">HITL write gates wait here until confirmed or denied.</p>
                  </div>
                  <button type="button" className="p5-btn p5-btn--sm" onClick={refresh}>Refresh</button>
                </div>
                {approvals.length === 0 ? (
                  <span className="p5-label">No actions waiting for approval.</span>
                ) : (
                  approvals.map((a) => (
                    <div key={a.id} className="p5-card__head" style={{ padding: '8px 0', borderTop: '1px solid var(--border)' }}>
                      <span>{a.summary || a.id}</span>
                      <div style={{ display: 'flex', gap: 6 }}>
                        <button type="button" className="p5-btn p5-btn--primary p5-btn--sm" onClick={() => client.resolveApproval(a.id, true).then(refresh)}>Confirm</button>
                        <button type="button" className="p5-btn p5-btn--sm" onClick={() => client.resolveApproval(a.id, false).then(refresh)}>Deny</button>
                      </div>
                    </div>
                  ))
                )}
              </div>

              <div className="p5-card">
                <h3 className="p5-card__title">Recent Runs</h3>
                {runs.length === 0 ? (
                  <span className="p5-label">No runs recorded in this session yet.</span>
                ) : (
                  runs.map((r) => (
                    <div key={r.run_id} className="p5-card__head" style={{ padding: '8px 0', borderTop: '1px solid var(--border)' }}>
                      <div>
                        <strong>{r.run_id}</strong> · <span className="p5-label">{r.route} · {r.status}</span>
                      </div>
                      {r.status === 'running' ? (
                        <button type="button" className="p5-btn p5-btn--sm" onClick={() => client.cancelRun(r.run_id).then(refresh)}>Stop</button>
                      ) : null}
                    </div>
                  ))
                )}
              </div>
            </>
          ) : null}

          {tab === 'usage' ? (
            <div className="p5-card">
              <h3 className="p5-card__title">Weekly Usage Summary</h3>
              <div className="p5-grid-3">
                <div className="p5-kpi">
                  <span className="p5-kpi__label">Requests</span>
                  <span className="p5-kpi__val">{usage?.totals?.requests ?? 0}</span>
                </div>
                <div className="p5-kpi">
                  <span className="p5-kpi__label">Input Tokens</span>
                  <span className="p5-kpi__val">{usage?.totals?.tokens_in ?? 0}</span>
                </div>
                <div className="p5-kpi">
                  <span className="p5-kpi__label">Output Tokens</span>
                  <span className="p5-kpi__val">{usage?.totals?.tokens_out ?? 0}</span>
                </div>
              </div>
            </div>
          ) : null}

          {tab === 'memory' ? (
            <>
              <div className="p5-card">
                <h3 className="p5-card__title">Semantic Memory & Ontology Graph</h3>
                <div className="p5-grid-3">
                  <div className="p5-kpi">
                    <span className="p5-kpi__label">Indexed Items</span>
                    <span className="p5-kpi__val">{mapData?.total_count ?? 0}</span>
                  </div>
                  <div className="p5-kpi">
                    <span className="p5-kpi__label">Ontology Entities</span>
                    <span className="p5-kpi__val">{mapData?.ontology?.counts?.entities ?? 0}</span>
                  </div>
                  <div className="p5-kpi">
                    <span className="p5-kpi__label">Active Claims</span>
                    <span className="p5-kpi__val">{mapData?.ontology?.counts?.claims ?? 0}</span>
                  </div>
                </div>
                <form onSubmit={addFact} style={{ display: 'flex', gap: 8 }}>
                  <input
                    className="p5-input"
                    value={newFact}
                    onChange={(e) => setNewFact(e.target.value)}
                    placeholder="Add an explicit fact to persistent memory..."
                  />
                  <button type="submit" className="p5-btn p5-btn--primary">Remember</button>
                </form>
                {facts.map((f) => (
                  <div key={f.id} className="p5-card__head" style={{ padding: '6px 0', borderTop: '1px solid var(--border)' }}>
                    <span>{f.key ? `[${f.key}] ` : ''}{f.text}</span>
                    <button type="button" className="p5-btn p5-btn--sm" onClick={() => client.deleteFact(f.id).then(refresh)}>Remove</button>
                  </div>
                ))}
              </div>
            </>
          ) : null}
        </div>
      </div>
    </div>
  )
}
