/**
 * Deterministic SVG layout and bi-temporal claim inspector helpers for the
 * Unified Ontology Entity Graph in MemoryMap.jsx.
 */

export const ENTITY_KIND_COLOR = Object.freeze({
  owner: 'var(--chart-2)',
  person: 'var(--chart-2)',
  project: 'var(--chart-1)',
  repository: 'var(--chart-1)',
  service: 'var(--chart-3)',
  file: 'var(--chart-4)',
  symbol: 'var(--chart-4)',
  preference: 'var(--chart-2)',
  constraint: 'var(--chart-3)',
  decision: 'var(--chart-3)',
  goal: 'var(--chart-1)',
  custom_agent: 'var(--chart-4)',
  skill_concept: 'var(--chart-1)',
  artifact: 'var(--text-muted)',
})

export function entityColor(kind) {
  return ENTITY_KIND_COLOR[String(kind || '').toLowerCase()] || 'var(--text-muted)'
}

/**
 * Deterministic radial/ring SVG coordinates in [12..88] x [12..88]:
 * - `owner:self` sits near the center (50, 50) when present.
 * - Remaining entities are placed on deterministic concentric rings sorted by
 *   `(kind, entity_id)` so re-renders never jitter.
 */
export function layoutOntologyGraph(ontologyPayload, { showSuperseded = false } = {}) {
  const rawEntities = Array.isArray(ontologyPayload?.entities) ? ontologyPayload.entities : []
  const rawClaims = Array.isArray(ontologyPayload?.claims) ? ontologyPayload.claims : []
  const rawEdges = Array.isArray(ontologyPayload?.edges) ? ontologyPayload.edges : []
  const unprojectedFacts = Array.isArray(ontologyPayload?.unprojected_facts)
    ? ontologyPayload.unprojected_facts
    : []

  const claimsBySubject = new Map()
  for (const claim of rawClaims) {
    if (!claim || !claim.subject_id) continue
    if (!showSuperseded && claim.active === false) continue
    if (!claimsBySubject.has(claim.subject_id)) claimsBySubject.set(claim.subject_id, [])
    claimsBySubject.get(claim.subject_id).push(claim)
  }

  const sorted = [...rawEntities].sort((a, b) => {
    const aOwner = a.entity_id === 'owner:self' ? 0 : 1
    const bOwner = b.entity_id === 'owner:self' ? 0 : 1
    if (aOwner !== bOwner) return aOwner - bOwner
    const kc = String(a.kind || '').localeCompare(String(b.kind || ''))
    if (kc !== 0) return kc
    return String(a.entity_id || '').localeCompare(String(b.entity_id || ''))
  })

  const nodes = []
  const byId = new Map()
  const hasCenter = sorted.length > 0 && sorted[0].entity_id === 'owner:self'
  const orbit = hasCenter ? sorted.slice(1) : sorted

  if (hasCenter) {
    const root = sorted[0]
    const rootClaims = claimsBySubject.get(root.entity_id) || []
    const rootNode = {
      id: root.entity_id,
      kind: root.kind || 'owner',
      label: root.canonical_name || 'Self',
      aliases: Array.isArray(root.aliases) ? root.aliases : [],
      x: 50,
      y: 50,
      claims: rootClaims,
      activeClaimCount: rootClaims.filter((c) => c.active !== false).length,
      supersededClaimCount: rootClaims.filter((c) => c.active === false).length,
    }
    nodes.push(rootNode)
    byId.set(rootNode.id, rootNode)
  }

  const ringCap = 8
  orbit.forEach((ent, idx) => {
    const ringIndex = Math.floor(idx / ringCap)
    const posInRing = idx % ringCap
    const totalInRing = Math.min(ringCap, orbit.length - ringIndex * ringCap)
    const radius = hasCenter
      ? Math.min(39, 25 + ringIndex * 12)
      : orbit.length === 1
        ? 0
        : Math.min(38, 28 + ringIndex * 10)
    const angle =
      totalInRing <= 1 && !hasCenter
        ? 0
        : -Math.PI / 2 + (2 * Math.PI * posInRing) / Math.max(1, totalInRing) + ringIndex * 0.35
    const x = Number((50 + radius * Math.cos(angle)).toFixed(3))
    const y = Number((50 + radius * Math.sin(angle)).toFixed(3))
    const entClaims = claimsBySubject.get(ent.entity_id) || []
    const node = {
      id: ent.entity_id,
      kind: ent.kind || 'artifact',
      label: ent.canonical_name || ent.entity_id,
      aliases: Array.isArray(ent.aliases) ? ent.aliases : [],
      x,
      y,
      claims: entClaims,
      activeClaimCount: entClaims.filter((c) => c.active !== false).length,
      supersededClaimCount: entClaims.filter((c) => c.active === false).length,
    }
    nodes.push(node)
    byId.set(node.id, node)
  })

  const edges = []
  for (const edge of rawEdges) {
    if (!edge) continue
    if (!showSuperseded && edge.active === false) continue
    const src = byId.get(edge.source)
    const dst = byId.get(edge.target)
    if (!src || !dst) continue
    edges.push({
      id: edge.id || `${edge.source}->${edge.target}:${edge.predicate}`,
      source: edge.source,
      target: edge.target,
      predicate: edge.predicate || 'related_to',
      active: edge.active !== false,
      polarity: typeof edge.polarity === 'number' ? edge.polarity : 1,
      x1: src.x,
      y1: src.y,
      x2: dst.x,
      y2: dst.y,
    })
  }

  return {
    nodes,
    edges,
    unprojectedFacts,
    activeClaimCount: rawClaims.filter((c) => c && c.active !== false).length,
    supersededClaimCount: rawClaims.filter((c) => c && c.active === false).length,
  }
}

export function formatClaimLine(claim) {
  if (!claim) return ''
  const pred = String(claim.predicate || '').replace(/_/g, ' ')
  const neg = Number(claim.polarity) < 0 && claim.predicate !== 'avoids' ? 'NOT ' : ''
  const status = claim.active === false ? ' [superseded]' : ''
  return `${pred}: ${neg}${claim.object_value || ''}${status}`.trim()
}
