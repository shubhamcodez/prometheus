/** True when this computer has no OpenAI key, no xAI key, and no downloaded local model. */

export function needsModelSetup(keys, models, job) {
  if (!keys || !models) return false
  if (keys.openai_set || keys.xai_set) return false
  if (models.loaded_model_id) return false
  if (models.endpoint?.base_url || models.endpoint?.ready || models.endpoint?.raw) return false
  const status = job?.status || models.job?.status
  if (status === 'downloading' || status === 'loading' || status === 'ready') return false
  const catalog = Array.isArray(models.catalog) ? models.catalog : []
  if (catalog.some((row) => row && (row.installed || row.loaded))) return false
  return true
}
