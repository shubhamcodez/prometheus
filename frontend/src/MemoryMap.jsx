import { useEffect, useState } from 'react'
import { getMemoryMap } from './api'
import { Icon } from './icons'
import {
  MemoryMapMode,
  MemoryMapView,
  classifyMemoryMapView,
  ontologyItemCount,
  resolveMemoryMapMode,
} from './memoryMapLifecycle'
import { entityColor, formatClaimLine, layoutOntologyGraph } from './memoryMapOntology'

const KIND_COLOR = {
  episodic: 'var(--chart-1)',
  semantic: 'var(--chart-2)',
  summary: 'var(--chart-3)',
  procedural: 'var(--chart-4)',
}

const GRID_LINES = [10, 20, 30, 40, 60, 70, 80, 90]

function place(point) {
  const x = 8 + ((Number(point.x) + 1) / 2) * 84
  const y = 8 + ((1 - Number(point.y)) / 2) * 84
  return { x, y }
}

function kindOf(point) {
  return point?.kind || 'episodic'
}

function dotStyle(kind) {
  return { '--dot': KIND_COLOR[kind] || 'var(--text-muted)' }
}

function entityDotStyle(kind) {
  return { '--dot': entityColor(kind) }
}

/** Where a memory came from: its chat's title when the chat list has it, else the id. */
function sourceLabel(point, chats) {
  if (!point.chat_id) return point.source_id || point.id
  const title = chats.find((c) => c.id === point.chat_id)?.title
  return title ? `From “${title}”` : `Chat ${point.chat_id}`
}

function PlotGrid() {
  return (
    <g className="memory-map-grid" aria-hidden="true">
      {GRID_LINES.map((v) => (
        <g key={v}>
          <line x1={v} y1="0" x2={v} y2="100" />
          <line x1="0" y1={v} x2="100" y2={v} />
        </g>
      ))}
      <line className="memory-map-axis" x1="50" y1="0" x2="50" y2="100" />
      <line className="memory-map-axis" x1="0" y1="50" x2="100" y2="50" />
    </g>
  )
}

function MapMessage({ tone, title, children }) {
  return (
    <div className={`memory-map-state memory-map-state--${tone}`} role={tone === 'error' ? 'alert' : 'status'}>
      <span className="memory-map-state__icon">
        {tone === 'error' ? <Icon name="warning" size={20} /> : <Icon name="graph" size={20} />}
      </span>
      <p className="memory-map-state__title">{title}</p>
      {children ? <p className="memory-map-state__text">{children}</p> : null}
    </div>
  )
}

export function MemoryMap({ chats = [] }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState(null)
  const [requestedMode, setRequestedMode] = useState(MemoryMapMode.PCA)
  const [showSuperseded, setShowSuperseded] = useState(true)
  const [selectedEntityId, setSelectedEntityId] = useState('')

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
  const unprojected = Number(data?.unprojected) || 0
  const ontCount = ontologyItemCount(data)
  const mode = resolveMemoryMapMode({
    requestedMode,
    pointCount: points.length,
    ontologyCount: ontCount,
  })

  const view = classifyMemoryMapView({ error, data, pointCount: points.length })
  if (view === MemoryMapView.ERROR) {
    return (
      <div className="memory-map">
        <MapMessage tone={MemoryMapView.ERROR} title="Couldn't load the memory map">
          {error}
        </MapMessage>
      </div>
    )
  }

  if (view === MemoryMapView.LOADING) {
    return (
      <div className="memory-map">
        <MapMessage tone={MemoryMapView.LOADING} title="Loading memories…" />
      </div>
    )
  }

  if (view === MemoryMapView.EMPTY) {
    return (
      <div className="memory-map">
        <MapMessage tone={MemoryMapView.EMPTY} title="No memories to map yet">
          Chats and saved facts show up here once they are stored with an embedding or ontology claim.
          {unprojected
            ? ` ${unprojected} item${unprojected === 1 ? ' is' : 's are'} still waiting for one.`
            : ''}
        </MapMessage>
      </div>
    )
  }

  const modeToggle = (
    <span className="memory-map-mode-toggle" role="group" aria-label="Memory visualization mode">
      <button
        type="button"
        className={`ui-btn ui-btn--sm${mode === MemoryMapMode.PCA ? '' : ' ui-btn--ghost'}`}
        disabled={points.length === 0}
        onClick={() => setRequestedMode(MemoryMapMode.PCA)}
      >
        Embedding Map
      </button>
      <button
        type="button"
        className={`ui-btn ui-btn--sm${mode === MemoryMapMode.ONTOLOGY ? '' : ' ui-btn--ghost'}`}
        disabled={ontCount === 0}
        onClick={() => setRequestedMode(MemoryMapMode.ONTOLOGY)}
      >
        Ontology Graph
      </button>
    </span>
  )

  if (mode === MemoryMapMode.ONTOLOGY) {
    const graph = layoutOntologyGraph(data?.ontology, { showSuperseded })
    const entityKinds = new Map()
    for (const node of graph.nodes) {
      entityKinds.set(node.kind, (entityKinds.get(node.kind) || 0) + 1)
    }
    const activeNodeIndex = selectedEntityId
      ? graph.nodes.findIndex((n) => n.id === selectedEntityId)
      : graph.nodes.length > 0
        ? 0
        : -1
    const activeNode = activeNodeIndex >= 0 ? graph.nodes[activeNodeIndex] : null

    const stepEntity = (delta) => {
      if (graph.nodes.length === 0) return
      const next =
        activeNodeIndex < 0
          ? 0
          : (activeNodeIndex + delta + graph.nodes.length) % graph.nodes.length
      setSelectedEntityId(graph.nodes[next].id)
    }

    return (
      <div className="memory-map">
        <div className="memory-map__toolbar">
          {modeToggle}
          <ul className="memory-map-legend" aria-label="Ontology entity kinds">
            {[...entityKinds.entries()].map(([kind, count]) => (
              <li key={kind} className="ui-chip memory-map-legend__chip">
                <i className="memory-map-swatch" style={entityDotStyle(kind)} aria-hidden="true" />
                {kind}
                <span className="memory-map-legend__count">{count}</span>
              </li>
            ))}
          </ul>
          <span className="memory-map-meta">
            {graph.nodes.length} entities · {graph.activeClaimCount} active claims
            {graph.supersededClaimCount > 0 ? ` · ${graph.supersededClaimCount} superseded` : ''}
          </span>
        </div>
        <div className="memory-map__body">
          <div className="memory-map__plot">
            <svg className="memory-map-plot" viewBox="0 0 100 100" role="img" aria-label="Ontology entity graph">
              <PlotGrid />
              {graph.edges.map((edge) => (
                <line
                  key={edge.id}
                  x1={edge.x1}
                  y1={edge.y1}
                  x2={edge.x2}
                  y2={edge.y2}
                  stroke={edge.active ? 'var(--chart-2)' : 'var(--text-muted)'}
                  strokeWidth={edge.active ? '0.45' : '0.3'}
                  strokeDasharray={edge.active ? undefined : '1.2 1.2'}
                  opacity={edge.active ? '0.7' : '0.4'}
                >
                  <title>{`${edge.source} —${edge.predicate}→ ${edge.target}`}</title>
                </line>
              ))}
              {graph.nodes.map((node) => {
                const isSelected = activeNode?.id === node.id
                return (
                  <g key={node.id} onClick={() => setSelectedEntityId(node.id)} style={{ cursor: 'pointer' }}>
                    {isSelected ? (
                      <circle
                        className="memory-map-ring"
                        cx={node.x}
                        cy={node.y}
                        r="4.6"
                        style={entityDotStyle(node.kind)}
                      />
                    ) : null}
                    <circle
                      className={`memory-map-dot${isSelected ? ' memory-map-dot--active' : ''}`}
                      cx={node.x}
                      cy={node.y}
                      r={isSelected ? 2.6 : 1.9}
                      style={entityDotStyle(node.kind)}
                    >
                      <title>{`${node.label} (${node.kind})`}</title>
                    </circle>
                  </g>
                )
              })}
            </svg>
          </div>
          <div className="memory-map-detail" aria-live="polite">
            {activeNode ? (
              <>
                <div className="memory-map-detail__head">
                  <span className="ui-chip memory-map-detail-kind">
                    <i className="memory-map-swatch" style={entityDotStyle(activeNode.kind)} aria-hidden="true" />
                    {activeNode.kind}
                  </span>
                  <span className="memory-map-detail__count">
                    {activeNodeIndex + 1} of {graph.nodes.length}
                  </span>
                  <span className="memory-map-detail__nav">
                    <button
                      type="button"
                      className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
                      onClick={() => stepEntity(-1)}
                      aria-label="Previous entity"
                      title="Previous entity"
                    >
                      <Icon>
                        <path d="M15 18l-6-6 6-6" />
                      </Icon>
                    </button>
                    <button
                      type="button"
                      className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
                      onClick={() => stepEntity(1)}
                      aria-label="Next entity"
                      title="Next entity"
                    >
                      <Icon>
                        <path d="M9 18l6-6-6-6" />
                      </Icon>
                    </button>
                  </span>
                </div>
                <p className="memory-map-detail__title">{activeNode.label}</p>
                {activeNode.claims.length > 0 ? (
                  <ul className="memory-map-claims">
                    {activeNode.claims.slice(0, 8).map((clm) => (
                      <li key={clm.claim_id} className="memory-map-meta">
                        {formatClaimLine(clm)}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="memory-map-meta">No direct subject claims recorded on this entity.</p>
                )}
                {graph.supersededClaimCount > 0 ? (
                  <button
                    type="button"
                    className="ui-btn ui-btn--ghost ui-btn--sm"
                    onClick={() => setShowSuperseded((prev) => !prev)}
                  >
                    {showSuperseded ? 'Hide superseded history' : 'Show superseded history'}
                  </button>
                ) : null}
              </>
            ) : graph.unprojectedFacts.length > 0 ? (
              <div>
                <p className="memory-map-detail__title">Unprojected semantic facts ({graph.unprojectedFacts.length})</p>
                <ul>
                  {graph.unprojectedFacts.slice(0, 8).map((fact) => (
                    <li key={fact.id} className="memory-map-meta">
                      {fact.text || fact.label}
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <div className="memory-map-detail__empty">
                <p className="memory-map-detail__title">No ontology entities recorded yet</p>
              </div>
            )}
          </div>
        </div>
      </div>
    )
  }

  const counts = new Map()
  for (const point of points) counts.set(kindOf(point), (counts.get(kindOf(point)) || 0) + 1)
  const selectedIndex = selected ? points.findIndex((point) => point.id === selected.id) : -1
  const active = selectedIndex >= 0 ? points[selectedIndex] : null
  const activePos = active ? place(active) : null

  const step = (delta) => {
    if (points.length === 0) return
    const next = selectedIndex < 0 ? 0 : (selectedIndex + delta + points.length) % points.length
    setSelected(points[next])
  }

  const renderDot = (point, isActive) => {
    const { x, y } = place(point)
    return (
      <circle
        key={point.id}
        className={`memory-map-dot${isActive ? ' memory-map-dot--active' : ''}`}
        cx={x}
        cy={y}
        r={isActive ? 2.4 : 1.6}
        style={dotStyle(kindOf(point))}
        onClick={() => setSelected(point)}
      >
        <title>{point.label || point.id}</title>
      </circle>
    )
  }

  return (
    <div className="memory-map">
      <div className="memory-map__toolbar">
        {ontCount > 0 ? modeToggle : null}
        <ul className="memory-map-legend" aria-label="Memory types">
          {[...counts.entries()].map(([kind, count]) => (
            <li key={kind} className="ui-chip memory-map-legend__chip">
              <i className="memory-map-swatch" style={dotStyle(kind)} aria-hidden="true" />
              {kind}
              <span className="memory-map-legend__count">{count}</span>
            </li>
          ))}
        </ul>
        <span className="memory-map-meta">
          {points.length} plotted
          {data.method ? ` · ${String(data.method).toUpperCase()}` : ''}
        </span>
      </div>
      <div className="memory-map__body">
        <div className="memory-map__plot">
          <svg className="memory-map-plot" viewBox="0 0 100 100" role="img" aria-label="Memory embedding map">
            <PlotGrid />
            {points.map((point) => (point === active ? null : renderDot(point, false)))}
            {active ? (
              <g>
                <circle
                  className="memory-map-ring"
                  cx={activePos.x}
                  cy={activePos.y}
                  r="4.4"
                  style={dotStyle(kindOf(active))}
                />
                {renderDot(active, true)}
              </g>
            ) : null}
          </svg>
        </div>
        <div className="memory-map-detail" aria-live="polite">
          {active ? (
            <>
              <div className="memory-map-detail__head">
                <span className="ui-chip memory-map-detail-kind">
                  <i className="memory-map-swatch" style={dotStyle(kindOf(active))} aria-hidden="true" />
                  {kindOf(active)}
                </span>
                <span className="memory-map-detail__count">
                  {selectedIndex + 1} of {points.length}
                </span>
                <span className="memory-map-detail__nav">
                  <button
                    type="button"
                    className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
                    onClick={() => step(-1)}
                    aria-label="Previous memory"
                    title="Previous memory"
                  >
                    <Icon>
                      <path d="M15 18l-6-6 6-6" />
                    </Icon>
                  </button>
                  <button
                    type="button"
                    className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
                    onClick={() => step(1)}
                    aria-label="Next memory"
                    title="Next memory"
                  >
                    <Icon>
                      <path d="M9 18l6-6-6-6" />
                    </Icon>
                  </button>
                </span>
              </div>
              <p className="memory-map-detail__text">{active.text || active.label}</p>
              <p className="memory-map-meta">
                {sourceLabel(active, chats)}
                {active.created_at
                  ? ` · ${new Date(Number(active.created_at) * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}`
                  : ''}
              </p>
            </>
          ) : (
            <div className="memory-map-detail__empty">
              <span className="memory-map-state__icon">
                <Icon>
                  <path d="M5 3.5l12.5 6.2-5.3 1.6-1.7 5.2z" />
                  <path d="M13 13l5.5 5.5" />
                </Icon>
              </span>
              <p className="memory-map-detail__title">Select a dot to read that memory</p>
              <p className="memory-map-meta">Or step through them one at a time.</p>
              <button type="button" className="ui-btn ui-btn--sm" onClick={() => step(1)}>
                Browse memories
              </button>
            </div>
          )}
        </div>
      </div>
      {unprojected ? (
        <p className="memory-map-meta">
          {unprojected} item{unprojected === 1 ? ' has' : 's have'} no embedding yet and{' '}
          {unprojected === 1 ? 'is' : 'are'} not plotted in PCA (switch to Ontology Graph to inspect structured claims).
        </p>
      ) : null}
    </div>
  )
}
