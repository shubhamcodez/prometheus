import { useEffect, useEffectEvent, useId, useMemo, useRef, useState } from 'react'
import { ShellIcon } from './ShellIcon'
import { useAppUpdate } from './useAppUpdate'

const COLLAPSED_KEY = 'prometheus-sidebar-collapsed'
const CODING_COLLAPSED_KEY = 'prometheus-sidebar-collapsed-coding'
const AGENTS_OPEN_KEY = 'prometheus-sidebar-agents-open'
const PINNED_LIMIT = 6
const STACK_LIMIT = 3
const DAY_GROUPS = ['Today', 'Yesterday', 'Previous 7 days', 'Older']

function readFlag(key, fallback) {
  try {
    const v = localStorage.getItem(key)
    if (v === '1') return true
    if (v === '0') return false
  } catch {
    /* ignore */
  }
  return fallback
}

function writeFlag(key, value) {
  try {
    localStorage.setItem(key, value ? '1' : '0')
  } catch {
    /* ignore */
  }
}

/** Chat ids begin with their creation time in Unix seconds, e.g. `1792622144_01e215ae`. */
function chatCreatedAt(id) {
  const m = /^(\d{9,11})_/.exec(String(id || ''))
  return m ? Number(m[1]) * 1000 : null
}

/** The list API has no last-activity time, so chats are grouped by the local day they were created. */
function groupChatsByDay(chats, now) {
  const d = new Date(now)
  const dayStart = (back) => new Date(d.getFullYear(), d.getMonth(), d.getDate() - back).getTime()
  const bounds = [dayStart(0), dayStart(1), dayStart(7)]
  const groups = DAY_GROUPS.map((label) => ({ label, chats: [] }))
  for (const chat of chats) {
    const at = chatCreatedAt(chat.id)
    const i = at == null ? -1 : bounds.findIndex((start) => at >= start)
    groups[i < 0 ? DAY_GROUPS.length - 1 : i].chats.push(chat)
  }
  return groups.filter((g) => g.chats.length > 0)
}

function agentGlyph(agent) {
  return agent.emoji || (agent.name?.trim() || 'A').charAt(0).toUpperCase()
}

/** The composer when a chat is open, otherwise the page; the sheet is focusable only until it loses focus. */
function skipToContent() {
  const input = document.getElementById('chat-input')
  if (input) {
    input.focus()
    return
  }
  const sheet = document.querySelector('.app-sheet')
  if (!sheet) return
  sheet.setAttribute('tabindex', '-1')
  sheet.addEventListener('blur', () => sheet.removeAttribute('tabindex'), { once: true })
  sheet.focus()
}

export function Sidebar({
  chats,
  currentChatId,
  panel,
  liveChatIds,
  onSelectChat,
  onDeleteChat,
  onNewChat,
  searchQuery,
  searchHits,
  onSearchChange,
  agents,
  hiddenAgents,
  activeAgentId,
  onOpenAgent,
  onNewAgent,
  bookmarks,
  onOpenBookmark,
  codingMode,
  projectLabel,
  onToggleCoding,
  runningCount,
  waitingCount,
  onOpenActivity,
  onOpenUsage,
  onOpenPlugins,
  onOpenPersonal,
  onOpenSettings,
  userName,
  userDetail,
}) {
  const [collapsedChat, setCollapsedChat] = useState(() => readFlag(COLLAPSED_KEY, false))
  const [collapsedCoding, setCollapsedCoding] = useState(() => readFlag(CODING_COLLAPSED_KEY, true))
  const [agentsOpen, setAgentsOpen] = useState(() => readFlag(AGENTS_OPEN_KEY, false))
  const [now, setNow] = useState(() => Date.now())
  const collapsed = codingMode ? collapsedCoding : collapsedChat
  const rootRef = useRef(null)
  const toggleRef = useRef(null)
  const searchRef = useRef(null)
  const listRef = useRef(null)
  const pendingFocusRef = useRef('')
  const revealedChatRef = useRef('')
  const uid = useId()
  const appUpdate = useAppUpdate()

  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 60_000)
    return () => window.clearInterval(t)
  }, [])

  useEffect(() => {
    const target = pendingFocusRef.current
    if (!target) return
    pendingFocusRef.current = ''
    if (target === 'search') searchRef.current?.focus()
    else toggleRef.current?.focus()
  }, [collapsed])

  // Reveal the open chat once each time it changes; later list refreshes leave the user's scroll alone.
  useEffect(() => {
    if (collapsed) {
      revealedChatRef.current = ''
      return
    }
    const list = listRef.current
    const row = list?.querySelector('.app-sidebar__chat.is-active')
    if (!row || revealedChatRef.current === currentChatId) return
    revealedChatRef.current = currentChatId
    const view = list.getBoundingClientRect()
    const box = row.getBoundingClientRect()
    const fade = 48
    if (box.top < view.top) list.scrollTop -= view.top - box.top + 8
    else if (box.bottom > view.bottom - fade) list.scrollTop += box.bottom - view.bottom + fade
  }, [currentChatId, chats, panel, collapsed])

  const setCollapsed = (next) => {
    if (codingMode) {
      setCollapsedCoding(next)
      writeFlag(CODING_COLLAPSED_KEY, next)
    } else {
      setCollapsedChat(next)
      writeFlag(COLLAPSED_KEY, next)
    }
  }

  const toggleCollapsed = () => {
    if (!collapsed && rootRef.current?.contains(document.activeElement)) pendingFocusRef.current = 'toggle'
    setCollapsed(!collapsed)
  }

  const openSearch = () => {
    if (collapsed) {
      pendingFocusRef.current = 'search'
      setCollapsed(false)
      return
    }
    searchRef.current?.focus()
    searchRef.current?.select()
  }

  const setAgentsExpanded = (next) => {
    setAgentsOpen(next)
    writeFlag(AGENTS_OPEN_KEY, next)
  }

  const showAgents = () => {
    setAgentsExpanded(true)
    setCollapsed(false)
  }

  const onShortcut = useEffectEvent((e) => {
    if (e.defaultPrevented || e.repeat || e.altKey || e.shiftKey || !(e.ctrlKey || e.metaKey)) return
    const key = e.key.toLowerCase()
    if (key !== 'n' && key !== 'k' && key !== 'b') return
    if (document.querySelector('[aria-modal="true"]')) return
    e.preventDefault()
    if (key === 'n') onNewChat()
    else if (key === 'k') openSearch()
    else toggleCollapsed()
  })

  useEffect(() => {
    const onKey = (e) => onShortcut(e)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const groups = useMemo(() => groupChatsByDay(chats, now), [chats, now])
  const searching = searchQuery.trim().length > 0
  const pinned = [
    ...agents.filter((a) => a.pinned).map((agent) => ({ agent })),
    ...bookmarks.map((bookmark) => ({ bookmark })),
  ].slice(0, PINNED_LIMIT)
  const stack = agents.slice(0, STACK_LIMIT)
  const moreAgents = agents.length - stack.length
  const activityNote = runningCount > 0 ? `${runningCount} running` : waitingCount > 0 ? `${waitingCount} waiting` : ''
  const chatTitle = (id) => chats.find((c) => c.id === id)?.title || ''

  const chatRow = (chat, deletable) => {
    const active = panel === 'chats' && chat.id === currentChatId
    const title = chat.title || 'New chat'
    return (
      <li key={chat.id} className={`app-sidebar__chat${active ? ' is-active' : ''}`}>
        <button
          type="button"
          className="app-sidebar__chat-open"
          aria-current={active ? 'page' : undefined}
          title={chat.snippet || title}
          onClick={() => onSelectChat(chat.id)}
        >
          {chat.parent_id ? <ShellIcon name="branch" size={15} /> : null}
          <span className="app-sidebar__chat-title">
            {chat.parent_id ? <span className="sr-only">Branch: </span> : null}
            {title}
          </span>
          {liveChatIds.has(chat.id) ? (
            <span className="app-sidebar__live">
              <span className="sr-only">, working</span>
            </span>
          ) : null}
        </button>
        {deletable ? (
          <button
            type="button"
            className="app-sidebar__chat-delete"
            aria-label={`Delete chat: ${title}`}
            title="Delete chat"
            onClick={() => onDeleteChat(chat.id)}
          >
            <ShellIcon name="trash" size={15} />
          </button>
        ) : null}
      </li>
    )
  }

  const agentRow = (agent, hidden) => {
    const current = agent.id === activeAgentId
    return (
      <li key={agent.id}>
        <button
          type="button"
          className={`app-sidebar__row${current ? ' is-current' : ''}${hidden ? ' app-sidebar__row--hidden' : ''}`}
          aria-current={current ? 'true' : undefined}
          title={hidden ? 'Open to show it in the menu again' : undefined}
          onClick={() => onOpenAgent(agent.id)}
        >
          <span className="app-sidebar__emoji" aria-hidden="true">
            {agentGlyph(agent)}
          </span>
          <span className="app-sidebar__row-title">{agent.name || 'Agent'}</span>
        </button>
      </li>
    )
  }

  return (
    <aside
      ref={rootRef}
      className={`app-sidebar${collapsed ? ' app-sidebar--collapsed' : ''}${codingMode ? ' app-sidebar--coding' : ''}`}
      aria-label="Sidebar"
    >
      <button type="button" className="app-sidebar__skip" onClick={skipToContent}>
        Skip to content
      </button>
      <div className="app-sidebar__head">
        <span className="app-sidebar__wordmark">Prometheus</span>
        <button
          ref={toggleRef}
          type="button"
          className="app-sidebar__icon-btn app-sidebar__toggle"
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          aria-keyshortcuts="Control+B"
          title={collapsed ? 'Expand sidebar (Ctrl B)' : 'Collapse sidebar (Ctrl B)'}
          onClick={toggleCollapsed}
        >
          <ShellIcon name="panelLeft" />
        </button>
      </div>

      <button
        type="button"
        className="app-sidebar__new"
        aria-keyshortcuts="Control+N"
        title={collapsed ? 'New chat (Ctrl N)' : undefined}
        onClick={onNewChat}
      >
        <ShellIcon name="squarePen" />
        <span className="app-sidebar__label">New chat</span>
        <kbd className="ui-kbd app-sidebar__kbd" aria-hidden="true">
          Ctrl N
        </kbd>
      </button>

      {collapsed ? (
        <button
          type="button"
          className="app-sidebar__item"
          aria-keyshortcuts="Control+K"
          title="Search chats (Ctrl K)"
          onClick={openSearch}
        >
          <ShellIcon name="search" />
          <span className="app-sidebar__label">Search chats</span>
        </button>
      ) : (
        <div className="app-sidebar__search" role="search">
          <ShellIcon name="search" />
          <input
            ref={searchRef}
            type="search"
            className="app-sidebar__search-input"
            placeholder="Search chats"
            aria-label="Search chats"
            aria-keyshortcuts="Control+K"
            spellCheck={false}
            autoComplete="off"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && searchHits.length > 0) {
                e.preventDefault()
                onSelectChat(searchHits[0].id)
              } else if (e.key === 'Escape' && !e.currentTarget.value) {
                e.currentTarget.blur()
              }
            }}
          />
          {searchQuery ? null : (
            <kbd className="ui-kbd app-sidebar__kbd" aria-hidden="true">
              Ctrl K
            </kbd>
          )}
        </div>
      )}

      <nav className="app-sidebar__nav" aria-label="Main">
        <button
          type="button"
          className="app-sidebar__item"
          aria-expanded={collapsed ? undefined : agentsOpen}
          aria-controls={collapsed ? undefined : `${uid}-agents`}
          title={collapsed ? 'Agents' : undefined}
          onClick={collapsed ? showAgents : () => setAgentsExpanded(!agentsOpen)}
        >
          <ShellIcon name="bot" />
          <span className="app-sidebar__label">Agents</span>
          {stack.length > 0 ? (
            <span className="app-sidebar__stack" aria-hidden="true">
              {stack.map((agent) => (
                <span key={agent.id} className="app-sidebar__stack-item">
                  {agentGlyph(agent)}
                </span>
              ))}
              {moreAgents > 0 ? <span className="app-sidebar__stack-more">+{moreAgents}</span> : null}
            </span>
          ) : null}
          <ShellIcon name="chevronRight" size={14} className="app-sidebar__disclosure" />
        </button>
        {!collapsed && agentsOpen ? (
          <div id={`${uid}-agents`} className="app-sidebar__agents">
            {agents.length === 0 && hiddenAgents.length === 0 ? (
              <p className="app-sidebar__hint">Create one for a job you repeat, like a morning briefing.</p>
            ) : null}
            {agents.length > 0 ? <ul className="app-sidebar__rows">{agents.map((agent) => agentRow(agent, false))}</ul> : null}
            <button type="button" className="app-sidebar__row app-sidebar__row--add" onClick={onNewAgent}>
              <span className="app-sidebar__emoji app-sidebar__emoji--add" aria-hidden="true">
                <ShellIcon name="plus" size={14} />
              </span>
              <span className="app-sidebar__row-title">New agent</span>
            </button>
            {hiddenAgents.length > 0 ? (
              <details className="app-sidebar__hidden">
                <summary className="app-sidebar__hidden-summary">
                  <ShellIcon name="chevronRight" size={14} className="app-sidebar__hidden-chevron" />
                  Hidden
                  <span className="app-sidebar__count">{hiddenAgents.length}</span>
                </summary>
                <ul className="app-sidebar__rows">{hiddenAgents.map((agent) => agentRow(agent, true))}</ul>
              </details>
            ) : null}
          </div>
        ) : null}
        <button
          type="button"
          className="app-sidebar__item"
          aria-pressed={codingMode}
          title={collapsed ? 'Coding mode' : undefined}
          onClick={onToggleCoding}
        >
          <ShellIcon name="code" />
          <span className="app-sidebar__label">Coding</span>
          {codingMode && projectLabel ? <span className="app-sidebar__meta">{projectLabel}</span> : null}
        </button>
        <button
          type="button"
          className="app-sidebar__item"
          aria-current={panel === 'activity' ? 'page' : undefined}
          title={collapsed ? 'Activity' : undefined}
          onClick={onOpenActivity}
        >
          <ShellIcon name="activity" />
          <span className="app-sidebar__label">Activity</span>
          {activityNote ? (
            <span className={`app-sidebar__badge${runningCount > 0 ? ' app-sidebar__badge--live' : ' app-sidebar__badge--wait'}`}>
              <span className="app-sidebar__badge-dot" aria-hidden="true" />
              <span className="app-sidebar__badge-text">{activityNote}</span>
            </span>
          ) : null}
        </button>
        <button
          type="button"
          className="app-sidebar__item"
          aria-current={panel === 'usage' ? 'page' : undefined}
          title={collapsed ? 'Usage' : undefined}
          onClick={onOpenUsage}
        >
          <ShellIcon name="barChart" />
          <span className="app-sidebar__label">Usage</span>
        </button>
        <button
          type="button"
          className="app-sidebar__item"
          aria-current={panel === 'plugins' ? 'page' : undefined}
          title={collapsed ? 'Plugins' : undefined}
          onClick={onOpenPlugins}
        >
          <ShellIcon name="plugins" />
          <span className="app-sidebar__label">Plugins</span>
        </button>
        <button
          type="button"
          className="app-sidebar__item"
          aria-current={panel === 'personal' ? 'page' : undefined}
          title={collapsed ? 'Personal info' : undefined}
          onClick={onOpenPersonal}
        >
          <ShellIcon name="user" />
          <span className="app-sidebar__label">Personal info</span>
        </button>
      </nav>

      {collapsed ? (
        <div className="app-sidebar__spacer" />
      ) : (
        <nav ref={listRef} className="app-sidebar__scroll" aria-label="Chats">
          {searching ? (
            <section className="app-sidebar__group" aria-labelledby={`${uid}-results`}>
              <h2 id={`${uid}-results`} className="app-sidebar__group-label">
                Results
              </h2>
              {searchHits.length > 0 ? (
                <ul className="app-sidebar__rows">{searchHits.map((hit) => chatRow(hit, false))}</ul>
              ) : (
                <div className="app-sidebar__empty">
                  <p className="app-sidebar__empty-title">No matching chats</p>
                  <p className="app-sidebar__empty-hint">Try a different word or a shorter phrase.</p>
                </div>
              )}
            </section>
          ) : (
            <>
              {pinned.length > 0 ? (
                <section className="app-sidebar__group" aria-labelledby={`${uid}-pinned`}>
                  <h2 id={`${uid}-pinned`} className="app-sidebar__group-label">
                    Pinned
                  </h2>
                  <ul className="app-sidebar__rows">
                    {pinned.map((item) =>
                      item.agent ? (
                        agentRow(item.agent, false)
                      ) : (
                        <li key={`reply-${item.bookmark.id}`}>
                          <button
                            type="button"
                            className="app-sidebar__row"
                            title={chatTitle(item.bookmark.chat_id) || undefined}
                            onClick={() => onOpenBookmark(item.bookmark)}
                          >
                            <span className="app-sidebar__pin" aria-hidden="true">
                              <ShellIcon name="pin" size={14} />
                            </span>
                            <span className="app-sidebar__row-title">{item.bookmark.title || 'Pinned reply'}</span>
                          </button>
                        </li>
                      ),
                    )}
                  </ul>
                </section>
              ) : null}
              {groups.length > 0 ? (
                groups.map((group, i) => (
                  <section key={group.label} className="app-sidebar__group" aria-labelledby={`${uid}-day-${i}`}>
                    <h2 id={`${uid}-day-${i}`} className="app-sidebar__group-label">
                      {group.label}
                    </h2>
                    <ul className="app-sidebar__rows">{group.chats.map((chat) => chatRow(chat, true))}</ul>
                  </section>
                ))
              ) : (
                <div className="app-sidebar__empty">
                  <p className="app-sidebar__empty-title">No chats yet</p>
                  <p className="app-sidebar__empty-hint">Start one with New chat and it will show up here.</p>
                </div>
              )}
            </>
          )}
        </nav>
      )}

      <div className="app-sidebar__foot">
        <span className="app-sidebar__avatar" aria-hidden="true">
          {userName ? userName.charAt(0).toUpperCase() : <ShellIcon name="user" size={16} />}
        </span>
        <span className="app-sidebar__who">
          <span className="app-sidebar__name">{userName || 'You'}</span>
          <span className="app-sidebar__detail" title={userDetail}>
            {userDetail}
          </span>
        </span>
        <button
          type="button"
          className="app-sidebar__icon-btn app-sidebar__settings"
          aria-label="Settings"
          aria-current={panel === 'settings' ? 'page' : undefined}
          title="Settings"
          onClick={onOpenSettings}
        >
          <ShellIcon name="settings" />
        </button>
        <button
          type="button"
          className={`app-sidebar__icon-btn app-sidebar__update${appUpdate.available ? ' is-available' : ''}${appUpdate.busy ? ' is-busy' : ''}`}
          aria-label={appUpdate.label}
          title={appUpdate.label}
          aria-busy={appUpdate.busy ? 'true' : undefined}
          onClick={() => {
            void appUpdate.activate()
          }}
        >
          {appUpdate.percentLabel ? (
            <span className="app-sidebar__update-pct">{appUpdate.percentLabel}</span>
          ) : (
            <ShellIcon name="update" size={16} />
          )}
        </button>
      </div>
    </aside>
  )
}
