/**
 * Memory map exclusive view (loading | error | empty | ready).
 */

export const MemoryMapView = Object.freeze({
  LOADING: 'loading',
  ERROR: 'error',
  EMPTY: 'empty',
  READY: 'ready',
})

export function classifyMemoryMapView({ error, data, pointCount }) {
  if (error) return MemoryMapView.ERROR
  if (!data) return MemoryMapView.LOADING
  if (!pointCount) return MemoryMapView.EMPTY
  return MemoryMapView.READY
}
