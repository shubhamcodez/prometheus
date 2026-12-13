/**
 * Memory map exclusive view (loading | error | empty | ready) and mode selector.
 */

export const MemoryMapView = Object.freeze({
  LOADING: 'loading',
  ERROR: 'error',
  EMPTY: 'empty',
  READY: 'ready',
})

export const MemoryMapMode = Object.freeze({
  PCA: 'pca',
  ONTOLOGY: 'ontology',
})

export function ontologyItemCount(data) {
  const ont = data?.ontology
  if (!ont || typeof ont !== 'object') return 0
  const ents = Array.isArray(ont.entities) ? ont.entities.length : 0
  const claims = Array.isArray(ont.claims) ? ont.claims.length : 0
  const unproj = Array.isArray(ont.unprojected_facts) ? ont.unprojected_facts.length : 0
  return ents + claims + unproj
}

export function classifyMemoryMapView({ error, data, pointCount }) {
  if (error) return MemoryMapView.ERROR
  if (!data) return MemoryMapView.LOADING
  if (!pointCount && !ontologyItemCount(data)) return MemoryMapView.EMPTY
  return MemoryMapView.READY
}

export function resolveMemoryMapMode({ requestedMode, pointCount, ontologyCount }) {
  if (requestedMode === MemoryMapMode.ONTOLOGY && ontologyCount > 0) {
    return MemoryMapMode.ONTOLOGY
  }
  if (requestedMode === MemoryMapMode.PCA && pointCount > 0) {
    return MemoryMapMode.PCA
  }
  if (pointCount > 0) return MemoryMapMode.PCA
  if (ontologyCount > 0) return MemoryMapMode.ONTOLOGY
  return requestedMode === MemoryMapMode.ONTOLOGY ? MemoryMapMode.ONTOLOGY : MemoryMapMode.PCA
}
