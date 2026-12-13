import { useCallback, useEffect, useState } from 'react'
import { LogoMark } from './LogoMark'
import {
  applyThemeToDocument,
  readStoredThemeChoice,
  resolveThemeId,
  storeThemeChoice,
  SYSTEM_THEME_ID,
} from './themes'
import { client } from './apiClient'
import { ChatWorkspace } from './features/chat/ChatWorkspace'
import { ActivityView } from './features/activity/ActivityView'
import { AgentsView, PluginsView } from './features/agents/AgentsAndPluginsView'
import { SettingsView } from './features/settings/SettingsView'
import { DeveloperLab } from './features/dev/DeveloperLab'
import './styles/redesign.css'

const PANELS = {
  CHATS: 'chats',
  AGENTS: 'agents',
  ACTIVITY: 'activity',
  PLUGINS: 'plugins',
  SETTINGS: 'settings',
  DEV_LAB: 'dev_lab',
}

export default function App() {
  const [themeChoice, setThemeChoice] = useState(readStoredThemeChoice)
  const [collapsed, setCollapsed] = useState(false)
  const [panel, setPanel] = useState(PANELS.CHATS)
  const [codingMode, setCodingMode] = useState(false)
  const [runtime, setRuntime] = useState(null)
  const [chats, setChats] = useState([])
  const [activeChat, setActiveChat] = useState(null)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [paletteQuery, setPaletteQuery] = useState('')
  const [backendOnline, setBackendOnline] = useState(false)

  // Apply one of JARVIS's 7 themes + system listener.
  useEffect(() => {
    const syncTheme = () => applyThemeToDocument(resolveThemeId(themeChoice))
    syncTheme()
    if (themeChoice !== SYSTEM_THEME_ID) return undefined
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    mq.addEventListener?.('change', syncTheme)
    return () => mq.removeEventListener?.('change', syncTheme)
  }, [themeChoice])

  const handleThemeChange = (next) => {
    setThemeChoice(next)
    storeThemeChoice(next)
  }

  const refreshRuntime = useCallback(async () => {
    try {
      const rt = await client.getRuntime()
      setRuntime(rt)
      setBackendOnline(true)
      if (!rt.developer_mode && panel === PANELS.DEV_LAB) {
        setPanel(PANELS.CHATS)
      }
    } catch {
      setBackendOnline(false)
    }
  }, [panel])

  const loadChat = useCallback(async (id) => {
    if (!id) return
    try {
      const loaded = await client.loadChat(id)
      setActiveChat(loaded)
      const list = await client.listChats()
      setChats(list.chats || [])
    } catch {
      /* ignore */
    }
  }, [])

  const createNewChat = useCallback(async () => {
    try {
      const created = await client.newChat('New chat')
      setActiveChat(created)
      const list = await client.listChats()
      setChats(list.chats || [])
      setPanel(PANELS.CHATS)
    } catch {
      /* ignore */
    }
  }, [])

  useEffect(() => {
    ;(async () => {
      await refreshRuntime()
      try {
        const list = await client.listChats()
        const rows = list.chats || []
        setChats(rows)
        if (rows.length > 0) {
          const loaded = await client.loadChat(rows[0].id)
          setActiveChat(loaded)
        } else {
          const created = await client.newChat('New chat')
          setActiveChat(created)
          setChats([created])
        }
      } catch {
        /* backend offline */
      }
    })()
  }, [refreshRuntime])

  // Global Ctrl+K command palette shortcut
  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setPaletteOpen((v) => !v)
        setPaletteQuery('')
      } else if (e.key === 'Escape') {
        setPaletteOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const updateRuntime = async (patch) => {
    await client.updateRuntime(patch)
    await refreshRuntime()
  }

  const devMode = !!runtime?.developer_mode

  const commands = [
    { id: 'new-chat', label: 'New chat', run: createNewChat },
    { id: 'toggle-code', label: codingMode ? 'Close Coding Workbench' : 'Open Coding Workbench', run: () => { setCodingMode((v) => !v); setPanel(PANELS.CHATS) } },
    { id: 'agents', label: 'Open Agents', run: () => setPanel(PANELS.AGENTS) },
    { id: 'activity', label: 'Open Activity, Usage & Memory', run: () => setPanel(PANELS.ACTIVITY) },
    { id: 'plugins', label: 'Open Plugins', run: () => setPanel(PANELS.PLUGINS) },
    { id: 'settings', label: 'Open Settings', run: () => setPanel(PANELS.SETTINGS) },
    ...(devMode ? [{ id: 'dev-lab', label: 'Open Developer Model Lab', run: () => setPanel(PANELS.DEV_LAB) }] : []),
  ].filter((c) => c.label.toLowerCase().includes(paletteQuery.toLowerCase()))

  const titleMap = {
    [PANELS.CHATS]: activeChat?.title || 'Chat',
    [PANELS.AGENTS]: 'Custom Agents',
    [PANELS.ACTIVITY]: 'Activity, Usage & Memory',
    [PANELS.PLUGINS]: 'Personal Plugins',
    [PANELS.SETTINGS]: 'Settings',
    [PANELS.DEV_LAB]: 'Model Lab (Developer Mode)',
  }

  return (
    <div className={`p5-app${collapsed ? ' p5-app--collapsed' : ''}`}>
      <aside className="p5-rail" aria-label="Primary navigation">
        <div className="p5-rail__brand">
          <div className="p5-rail__brand-id">
            <span className="p5-rail__logo"><LogoMark /></span>
            {!collapsed ? (
              <>
                <span className="p5-rail__title">Prometheus</span>
                <span className="p5-rail__ver">0.5.0</span>
              </>
            ) : null}
          </div>
          <button
            type="button"
            className="p5-btn p5-btn--icon"
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            onClick={() => setCollapsed((v) => !v)}
          >
            {collapsed ? '»' : '«'}
          </button>
        </div>

        <button type="button" className="p5-btn p5-btn--primary" onClick={createNewChat} title="New chat">
          {collapsed ? '+' : '+ New chat'}
        </button>

        <nav className="p5-rail__nav">
          <button
            type="button"
            className={`p5-nav-btn${panel === PANELS.CHATS && !codingMode ? ' p5-nav-btn--active' : ''}`}
            onClick={() => { setCodingMode(false); setPanel(PANELS.CHATS) }}
          >
            <span>💬</span>{!collapsed ? 'Chats' : null}
          </button>
          <button
            type="button"
            className={`p5-nav-btn${panel === PANELS.CHATS && codingMode ? ' p5-nav-btn--active' : ''}`}
            onClick={() => { setCodingMode((v) => (panel === PANELS.CHATS ? !v : true)); setPanel(PANELS.CHATS) }}
          >
            <span>⌨</span>{!collapsed ? 'Coding' : null}
          </button>
          <button
            type="button"
            className={`p5-nav-btn${panel === PANELS.AGENTS ? ' p5-nav-btn--active' : ''}`}
            onClick={() => setPanel(PANELS.AGENTS)}
          >
            <span>◎</span>{!collapsed ? 'Agents' : null}
          </button>
          <button
            type="button"
            className={`p5-nav-btn${panel === PANELS.ACTIVITY ? ' p5-nav-btn--active' : ''}`}
            onClick={() => setPanel(PANELS.ACTIVITY)}
          >
            <span>◈</span>{!collapsed ? 'Activity & Memory' : null}
          </button>
          <button
            type="button"
            className={`p5-nav-btn${panel === PANELS.PLUGINS ? ' p5-nav-btn--active' : ''}`}
            onClick={() => setPanel(PANELS.PLUGINS)}
          >
            <span>⊞</span>{!collapsed ? 'Plugins' : null}
          </button>

          {/* Unlocked ONLY when Settings -> Developer Mode is enabled */}
          {devMode ? (
            <button
              type="button"
              className={`p5-nav-btn p5-nav-btn--dev${panel === PANELS.DEV_LAB ? ' p5-nav-btn--active' : ''}`}
              onClick={() => setPanel(PANELS.DEV_LAB)}
            >
              <span>⚗</span>
              {!collapsed ? (
                <>
                  Model Lab
                  <span className="p5-nav-btn__badge">DEV</span>
                </>
              ) : null}
            </button>
          ) : null}
        </nav>

        {!collapsed ? (
          <>
            <div className="p5-rail__section">Recent Chats</div>
            <div className="p5-rail__chats">
              {chats.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  className={`p5-chat-row${panel === PANELS.CHATS && activeChat?.id === c.id ? ' p5-chat-row--active' : ''}`}
                  onClick={() => { loadChat(c.id); setPanel(PANELS.CHATS) }}
                >
                  <span className="p5-chat-row__title">{c.title || 'Untitled'}</span>
                </button>
              ))}
            </div>
          </>
        ) : <div style={{ flex: 1 }} />}

        <div className="p5-rail__footer">
          <button
            type="button"
            className={`p5-nav-btn${panel === PANELS.SETTINGS ? ' p5-nav-btn--active' : ''}`}
            onClick={() => setPanel(PANELS.SETTINGS)}
          >
            <span>⚙</span>{!collapsed ? 'Settings' : null}
          </button>
        </div>
      </aside>

      <main className="p5-main">
        <header className="p5-topbar">
          <div className="p5-topbar__left">
            <span className="p5-topbar__title">{titleMap[panel]}</span>
            {devMode ? <span className="p5-pill p5-pill--accent">Developer Mode</span> : null}
          </div>
          <div className="p5-topbar__right">
            <button type="button" className="p5-btn p5-btn--sm" onClick={() => setPaletteOpen(true)}>
              Command Palette (Ctrl K)
            </button>
            <span className="p5-pill">
              <span className="p5-dot" style={{ opacity: backendOnline ? 1 : 0.35 }} />
              {backendOnline ? `C++26 · v${runtime?.version || '0.5.0'}` : 'Connecting...'}
            </span>
          </div>
        </header>

        <div className="p5-body">
          {panel === PANELS.CHATS ? (
            <ChatWorkspace
              chat={activeChat}
              runtime={runtime}
              codingMode={codingMode}
              onToggleCoding={() => setCodingMode((v) => !v)}
              onRefreshChat={loadChat}
              onUpdateRuntime={updateRuntime}
            />
          ) : null}
          {panel === PANELS.AGENTS ? <AgentsView /> : null}
          {panel === PANELS.ACTIVITY ? <ActivityView /> : null}
          {panel === PANELS.PLUGINS ? <PluginsView /> : null}
          {panel === PANELS.SETTINGS ? (
            <SettingsView
              themeChoice={themeChoice}
              onThemeChange={handleThemeChange}
              runtime={runtime}
              onRefreshRuntime={refreshRuntime}
              onOpenDevLab={() => setPanel(PANELS.DEV_LAB)}
            />
          ) : null}
          {panel === PANELS.DEV_LAB && devMode ? <DeveloperLab /> : null}
        </div>
      </main>

      {paletteOpen ? (
        <div className="p5-modal-backdrop" onClick={() => setPaletteOpen(false)}>
          <div className="p5-palette" onClick={(e) => e.stopPropagation()}>
            <div style={{ padding: 12, borderBottom: '1px solid var(--border)' }}>
              <input
                className="p5-input"
                autoFocus
                value={paletteQuery}
                onChange={(e) => setPaletteQuery(e.target.value)}
                placeholder="Jump to view or action..."
              />
            </div>
            <div className="p5-palette__list">
              {commands.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  className="p5-nav-btn"
                  onClick={() => { setPaletteOpen(false); c.run() }}
                >
                  {c.label}
                </button>
              ))}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  )
}
