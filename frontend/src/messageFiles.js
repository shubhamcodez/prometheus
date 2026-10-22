const DOC_PATH = /^[A-Za-z]:\\(?:[^\\/:*?"<>|\r\n]+\\)*[^\\/:*?"<>|\r\n]+\.(?:docx|pptx|xlsx|pdf|txt|md|csv)$/i

export function basename(path) {
  const text = String(path || '')
  const parts = text.split(/[/\\]/)
  return parts[parts.length - 1] || text
}

/** File names to show on a user bubble. A pasted document path counts. */
export function userFileLabels(msg) {
  const named = Array.isArray(msg?.files) ? msg.files.map((name) => String(name || '').trim()).filter(Boolean) : []
  if (named.length) return named
  const text = String(msg?.content || '').trim()
  if (DOC_PATH.test(text)) return [basename(text)]
  return []
}

/** Hide the bubble text when it is only the file name or the pasted path. */
export function userBubbleText(msg, labels) {
  const text = String(msg?.content || '').trim()
  if (!text) return ''
  if (labels.length === 1 && (text === labels[0] || (DOC_PATH.test(text) && basename(text) === labels[0]))) {
    return ''
  }
  return text
}
