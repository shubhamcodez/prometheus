import assert from 'node:assert/strict'
import test from 'node:test'
import {
  MemoryMapMode,
  MemoryMapView,
  classifyMemoryMapView,
  ontologyItemCount,
  resolveMemoryMapMode,
} from './memoryMapLifecycle.js'
import { entityColor, formatClaimLine, layoutOntologyGraph } from './memoryMapOntology.js'

test('classifyMemoryMapView stays empty without points or ontology and ready with ontology-only facts', () => {
  assert.equal(classifyMemoryMapView({ error: 'boom', data: null, pointCount: 0 }), MemoryMapView.ERROR)
  assert.equal(classifyMemoryMapView({ error: '', data: null, pointCount: 0 }), MemoryMapView.LOADING)
  assert.equal(
    classifyMemoryMapView({ error: '', data: { points: [], unprojected: 0 }, pointCount: 0 }),
    MemoryMapView.EMPTY,
  )
  const ontOnly = {
    points: [],
    unprojected: 1,
    ontology: {
      entities: [{ entity_id: 'owner:self', kind: 'owner', canonical_name: 'Self' }],
      claims: [{ claim_id: 'c1', subject_id: 'owner:self', predicate: 'role', object_value: 'Engineer', active: true }],
      edges: [],
      unprojected_facts: [{ id: 'fact_role', text: 'My role is Engineer' }],
    },
  }
  assert.equal(ontologyItemCount(ontOnly), 3)
  assert.equal(classifyMemoryMapView({ error: '', data: ontOnly, pointCount: 0 }), MemoryMapView.READY)
  assert.equal(
    resolveMemoryMapMode({ requestedMode: MemoryMapMode.PCA, pointCount: 0, ontologyCount: 3 }),
    MemoryMapMode.ONTOLOGY,
  )
  assert.equal(
    resolveMemoryMapMode({ requestedMode: MemoryMapMode.PCA, pointCount: 4, ontologyCount: 3 }),
    MemoryMapMode.PCA,
  )
  assert.equal(
    resolveMemoryMapMode({ requestedMode: MemoryMapMode.ONTOLOGY, pointCount: 4, ontologyCount: 3 }),
    MemoryMapMode.ONTOLOGY,
  )
})

test('layoutOntologyGraph places owner:self at center, filters superseded claims when toggled, and is deterministic', () => {
  const payload = {
    entities: [
      { entity_id: 'project:atlas', kind: 'project', canonical_name: 'Atlas', aliases: ['Project Atlas'] },
      { entity_id: 'owner:self', kind: 'owner', canonical_name: 'Self', aliases: ['me'] },
      { entity_id: 'service:auth_gateway', kind: 'service', canonical_name: 'auth-gateway', aliases: [] },
    ],
    claims: [
      {
        claim_id: 'clm_old',
        subject_id: 'service:auth_gateway',
        predicate: 'port',
        object_value: '8080',
        active: false,
        polarity: 1,
      },
      {
        claim_id: 'clm_new',
        subject_id: 'service:auth_gateway',
        predicate: 'port',
        object_value: '9095',
        active: true,
        polarity: 1,
      },
      {
        claim_id: 'clm_rel',
        subject_id: 'owner:self',
        predicate: 'maintains',
        object_value: 'Atlas',
        object_entity_id: 'project:atlas',
        active: true,
        polarity: 1,
      },
    ],
    edges: [
      {
        id: 'clm_rel',
        source: 'owner:self',
        target: 'project:atlas',
        predicate: 'maintains',
        active: true,
        polarity: 1,
      },
      {
        id: 'clm_sup_edge',
        source: 'project:atlas',
        target: 'service:auth_gateway',
        predicate: 'depends_on',
        active: false,
        polarity: 1,
      },
    ],
    unprojected_facts: [{ id: 'fact_1', text: 'auth-gateway port is 9095' }],
  }

  const activeOnly = layoutOntologyGraph(payload, { showSuperseded: false })
  const withHistory = layoutOntologyGraph(payload, { showSuperseded: true })
  const repeat = layoutOntologyGraph(payload, { showSuperseded: true })

  assert.deepEqual(withHistory, repeat)
  assert.equal(activeOnly.nodes[0].id, 'owner:self')
  assert.equal(activeOnly.nodes[0].x, 50)
  assert.equal(activeOnly.nodes[0].y, 50)
  assert.equal(activeOnly.edges.length, 1)
  assert.equal(withHistory.edges.length, 2)
  assert.equal(activeOnly.activeClaimCount, 2)
  assert.equal(activeOnly.supersededClaimCount, 1)

  const gwActive = activeOnly.nodes.find((n) => n.id === 'service:auth_gateway')
  const gwHistory = withHistory.nodes.find((n) => n.id === 'service:auth_gateway')
  assert.equal(gwActive.claims.length, 1)
  assert.equal(gwHistory.claims.length, 2)
  assert.equal(formatClaimLine(gwHistory.claims[0]), 'port: 8080 [superseded]')
  assert.equal(formatClaimLine(gwHistory.claims[1]), 'port: 9095')
  assert.equal(entityColor('project'), 'var(--chart-1)')
})
