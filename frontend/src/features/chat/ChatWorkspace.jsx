import { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { client } from '../../apiClient'

const RUN_MODES = [
  { id: 'ask', label: 'Ask', hint: 'Read-only answers; keeps finance data' },
  { id: 'agent', label: 'Agent', hint: 'Follows autonomy policy in Settings' },
  { id: 'plan', label: 'Plan', hint: 'Inspects and explains without writing' },
  { id: 'architect', label: 'Architect', hint: 'Writes proposal without editing project' },
  { id: 'draft', label: 'Draft', hint: 'Waits for approval before writes' },
]

export function ChatWorkspace({
  chat,
  runtime,
  codingMode,
  onToggleCoding,
  onRefreshChat,
  onUpdateRuntime,
}) {
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [voiceNote, setVoiceNote] = useState('')
  const [tree, setTree] = useState([])
  const [activeFile, setActiveFile] = useState('')
  const [fileContent, setFileContent] = useState('')
  const [saveMsg, setSaveMsg] = useState('')
  const [shellCmd, setShellCmd] = useState('git status --short')
  const [shellOut, setShellOut] = useState('')
  const [runningCmd, setRunningCmd] = useState(false)
  const endRef = useRef(null)

  const messages = chat?.messages || []
  const runMode = runtime?.run_mode || 'ask'

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length, sending])

  useEffect(() => {
    if (!codingMode) return
    client.workspaceTree().then((r) => setTree(r.entries || [])).catch(() => {})
  }, [codingMode])

  const openFile = async (relPath) => {
    setActiveFile(relPath)
    setSaveMsg('')
    try {
      const r = await client.readWorkspaceFile(relPath)
      setFileContent(r.content || '')
    } catch (e) {
      setFileContent(`// ${e.message}`)
    }
  }

  const saveFile = async () => {
    if (!activeFile) return
    try {
      await client.writeWorkspaceFile(activeFile, fileContent)
      setSaveMsg('Saved')
      setTimeout(() => setSaveMsg(''), 2000)
    } catch (e) {
      setSaveMsg(e.message)
    }
  }

  const runShell = async (e) => {
    e.preventDefault()
    if (!shellCmd.trim()) return
    setRunningCmd(true)
    try {
      const r = await client.runShell(shellCmd)
      setShellOut((r.stdout || '') + (r.stderr ? `\n${r.stderr}` : '') || `(exit ${r.exit_code})`)
    } catch (err) {
      setShellOut(err.message)
    } finally {
      setRunningCmd(false)
    }
  }

  const handleSend = async (e) => {
    e?.preventDefault()
    const text = input.trim()
    if (!text || sending || !chat?.id) return
    setInput('')
    setSending(true)
    try {
      await client.sendMessage(chat.id, text, codingMode)
      await onRefreshChat(chat.id)
    } catch (err) {
      setVoiceNote(err.message)
    } finally {
      setSending(false)
    }
  }

  const startVoice = async () => {
    setVoiceNote('Connecting voice session...')
    try {
      const r = await client.startVoiceSession(chat?.id || '', !!runtime?.web_search_enabled)
      if (!r.ok) setVoiceNote(r.error || 'Voice unavailable')
      else setVoiceNote(`Voice ready (${r.session_id})`)
    } catch (err) {
      setVoiceNote(err.message)
    }
  }

  return (
    <div className="p5-chat-layout">
      {codingMode ? (
        <section className="p5-coding-pane" aria-label="Coding workbench">
          <div className="p5-file-tree">
            <div className="p5-rail__section">Workspace Files</div>
            {tree.filter((e) => e.kind === 'file').slice(0, 120).map((item) => (
              <button
                key={item.path}
                type="button"
                className={`p5-file-item${activeFile === item.path ? ' p5-file-item--active' : ''}`}
                onClick={() => openFile(item.path)}
                title={item.path}
              >
                {item.path}
              </button>
            ))}
          </div>
          <div className="p5-editor-pane">
            <div className="p5-topbar" style={{ height: 40, padding: '0 12px' }}>
              <span className="p5-label">{activeFile || 'Select a file to inspect or edit'}</span>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                {saveMsg ? <span className="p5-label">{saveMsg}</span> : null}
                <button type="button" className="p5-btn p5-btn--sm" onClick={saveFile} disabled={!activeFile}>
                  Save
                </button>
              </div>
            </div>
            <textarea
              className="p5-editor-code"
              value={fileContent}
              onChange={(e) => setFileContent(e.target.value)}
              spellCheck={false}
              placeholder="File content appears here..."
            />
            <div className="p5-terminal-box">
              <form onSubmit={runShell} style={{ display: 'flex', gap: 6, padding: 6, borderBottom: '1px solid var(--border)' }}>
                <input
                  className="p5-input"
                  style={{ height: 28, fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)' }}
                  value={shellCmd}
                  onChange={(e) => setShellCmd(e.target.value)}
                  placeholder="Sandboxed shell command (Agent/Draft mode)..."
                />
                <button type="submit" className="p5-btn p5-btn--sm" disabled={runningCmd}>
                  {runningCmd ? 'Running...' : 'Run'}
                </button>
              </form>
              <pre className="p5-terminal-out">{shellOut || 'Job-Object sandboxed terminal ready.'}</pre>
            </div>
          </div>
        </section>
      ) : null}

      <section className="p5-chat-col" aria-label="Conversation">
        <div className="p5-messages">
          {messages.length === 0 ? (
            <div className="p5-card" style={{ maxWidth: 680, margin: 'auto' }}>
              <h2 className="p5-card__title">Prometheus v0.5.0</h2>
              <p className="p5-card__sub">
                C++26 native runtime active. Ask a question, toggle Coding Workbench for repo edits, or enable Developer Mode in Settings for post-training, evals, and representation analysis.
              </p>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <button type="button" className="p5-btn p5-btn--sm" onClick={() => setInput('Summarize the architecture of this repository.')}>
                  Inspect repo architecture
                </button>
                <button type="button" className="p5-btn p5-btn--sm" onClick={onToggleCoding}>
                  {codingMode ? 'Close Coding Workbench' : 'Open Coding Workbench'}
                </button>
              </div>
            </div>
          ) : (
            messages.map((m, idx) => (
              <div key={idx} className={`p5-msg p5-msg--${m.role === 'user' ? 'user' : 'assistant'}`}>
                <div className="p5-msg__role">{m.role === 'user' ? 'You' : 'Prometheus'}</div>
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{String(m.content || '')}</ReactMarkdown>
              </div>
            ))
          )}
          <div ref={endRef} />
        </div>

        <form className="p5-composer-wrap" onSubmit={handleSend}>
          <div className="p5-composer">
            <textarea
              id="chat-input"
              className="p5-composer__input"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  handleSend()
                }
              }}
              placeholder={voiceNote || 'Message Prometheus... (Enter to send, Shift+Enter for newline)'}
            />
            <div className="p5-composer__bar">
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <select
                  className="p5-select"
                  style={{ width: 'auto', height: 28, padding: '0 8px', fontSize: 'var(--text-xs)' }}
                  value={runMode}
                  aria-label="Run mode"
                  onChange={(e) => onUpdateRuntime({ run_mode: e.target.value })}
                >
                  {RUN_MODES.map((m) => (
                    <option key={m.id} value={m.id} title={m.hint}>
                      Mode: {m.label}
                    </option>
                  ))}
                </select>
                <button type="button" className="p5-btn p5-btn--sm" onClick={onToggleCoding}>
                  {codingMode ? 'Hide Code IDE' : 'Code IDE'}
                </button>
                <span className="p5-label">Provider: {runtime?.llm_provider || 'openai'}</span>
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                {!input.trim() ? (
                  <button type="button" className="p5-btn p5-btn--sm" onClick={startVoice} title="Start Grok realtime voice">
                    Voice
                  </button>
                ) : null}
                <button type="submit" className="p5-btn p5-btn--primary p5-btn--sm" disabled={sending || !input.trim()}>
                  {sending ? 'Thinking...' : 'Send'}
                </button>
              </div>
            </div>
          </div>
        </form>
      </section>
    </div>
  )
}
