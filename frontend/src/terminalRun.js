/** Turn a coding-agent step result into terminal rows. */

export function recordsFromTerminalPayload(raw) {
  let parsed = raw
  if (typeof raw === 'string') {
    const text = raw.trim()
    if (!text.startsWith('{') || !text.includes('"terminal"')) return []
    try {
      parsed = JSON.parse(text)
    } catch {
      return []
    }
  }
  if (!parsed || parsed.terminal !== true) return []
  const list = Array.isArray(parsed.runs) ? parsed.runs : [parsed]
  return list.filter((item) => item && typeof item === 'object')
}
