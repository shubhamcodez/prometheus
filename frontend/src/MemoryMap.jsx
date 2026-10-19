import { useEffect, useState } from 'react'
import { getMemoryMap } from './api'

const KIND_COLOR = {
  episodic: '#5fd4a5',
  semantic: '#7aa2ff',
  summary: '#e6b35a',
  procedural: '#d58cff',
}

function place(point) {
  const x = 8 + ((Number(point.x) + 1) / 2) * 84
  const y = 8 + ((1 - Number(point.y)) / 2) * 84
  return { x, y }
}

export function MemoryMap() {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState(null)

  useEffect(() => {
    let cancel = false
    getMemoryMap()
      .then((payload) => {
        if (!cancel) {
          setData(payload || { points: [] })
          setError('')
        }
      })
      .catch((err) => {
        if (!cancel) setError(err?.message || 'Could not load the memory map.')
      })
    return () => {
      cancel = true
    }
  }, [])

  const points = Array.isArray(data?.points) ? data.points : []
  const kinds = [...new Set(points.map((point) => point.kind || 'episodic'))]

  return (
    <div className="memory-map">
      <p className="settings-description">
        Each dot is a stored memory. Position is a local PCA of that item&apos;s embedding
        {data?.method ? ` (${data.method})` : ''}. Click a dot to read it.
        {data?.unprojected ? ` ${data.unprojected} item${data.unprojected === 1 ? '' : 's'} have no embedding yet and are not plotted.` : ''}
      </p>
      {error ? <p className="memory-map-empty">{error}</p> : null}
      {!error && data && points.length === 0 ? (
        <p className="memory-map-empty">No embedded memories yet. Chat windows and facts show up here after they are stored with an embedding.</p>
      ) : null}
      {points.length > 0 ? (
        <>
          <div className="memory-map-legend">
            {kinds.map((kind) => (
              <span key={kind}>
                <i style={{ background: KIND_COLOR[kind] || '#9aa0a6' }} />
                {kind}
              </span>
            ))}
          </div>
          <svg className="memory-map-plot" viewBox="0 0 100 100" role="img" aria-label="Memory embedding map">
            {points.map((point) => {
              const { x, y } = place(point)
              const active = selected?.id === point.id
              return (
                <circle
                  key={point.id}
                  cx={x}
                  cy={y}
                  r={active ? 2.4 : 1.6}
                  fill={KIND_COLOR[point.kind] || '#9aa0a6'}
                  opacity={active ? 1 : 0.85}
                  style={{ cursor: 'pointer' }}
                  onClick={() => setSelected(point)}
                >
                  <title>{point.label || point.id}</title>
                </circle>
              )
            })}
          </svg>
          {selected ? (
            <div className="memory-map-detail">
              <div className="memory-map-detail-kind">{selected.kind || 'memory'}</div>
              <p>{selected.text || selected.label}</p>
              <p className="memory-map-meta">
                {selected.chat_id ? `chat ${selected.chat_id}` : selected.source_id || selected.id}
                {selected.created_at ? ` · ${new Date(Number(selected.created_at) * 1000).toLocaleString()}` : ''}
              </p>
            </div>
          ) : (
            <p className="memory-map-empty">Select a point to inspect the memory.</p>
          )}
        </>
      ) : null}
    </div>
  )
}
