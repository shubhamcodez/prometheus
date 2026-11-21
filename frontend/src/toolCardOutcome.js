const CODING_OUTCOMES = ['verified', 'unverified', 'conflict', 'blocked', 'cancelled', 'failed']

/** The outcome word the coding tool card shows. Empty when the payload has none. */
export function toolCardOutcome(tool) {
  const word = String(tool?.outcome || '').trim()
  return CODING_OUTCOMES.includes(word) ? word : ''
}
