export function choiceLines(content) {
  const match = String(content || '').match(/```choices\s*\r?\n([\s\S]*?)```/)
  if (!match) return []
  return match[1]
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .slice(0, 8)
}
