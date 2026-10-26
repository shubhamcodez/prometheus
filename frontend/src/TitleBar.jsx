import { useEffect, useId, useRef, useState } from 'react'
import { LogoMark } from './LogoMark'
import { ShellIcon } from './ShellIcon'

const PAGE_TITLES = { settings: 'Settings', activity: 'Activity', usage: 'Usage', plugins: 'Plugins' }

function ChatMenu({ title, items }) {
  const [open, setOpen] = useState(false)
  const wrapRef = useRef(null)
  const buttonRef = useRef(null)
  const menuRef = useRef(null)
  const menuId = useId()

  useEffect(() => {
    if (!open) return undefined
    menuRef.current?.querySelector('[role="menuitem"]:not(:disabled)')?.focus()
    const onPointerDown = (e) => {
      if (!wrapRef.current?.contains(e.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', onPointerDown)
    return () => document.removeEventListener('pointerdown', onPointerDown)
  }, [open])

  const close = (refocus) => {
    setOpen(false)
    if (refocus) buttonRef.current?.focus()
  }

  const onMenuKeyDown = (e) => {
    const enabled = [...(menuRef.current?.querySelectorAll('[role="menuitem"]:not(:disabled)') || [])]
    const at = enabled.indexOf(document.activeElement)
    let next = null
    if (e.key === 'ArrowDown') next = enabled[(at + 1) % enabled.length]
    else if (e.key === 'ArrowUp') next = enabled[(at - 1 + enabled.length) % enabled.length]
    else if (e.key === 'Home') next = enabled[0]
    else if (e.key === 'End') next = enabled[enabled.length - 1]
    else if (e.key === 'Escape') {
      e.preventDefault()
      close(true)
      return
    } else if (e.key === 'Tab') {
      setOpen(false)
      return
    }
    if (next) {
      e.preventDefault()
      next.focus()
    }
  }

  return (
    <div ref={wrapRef} className="app-titlebar__menu-wrap">
      <button
        ref={buttonRef}
        type="button"
        className="app-titlebar__title"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        title={title}
        onClick={() => setOpen((v) => !v)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' && !open) {
            e.preventDefault()
            setOpen(true)
          }
        }}
      >
        <span className="app-titlebar__title-text">{title}</span>
        <ShellIcon name="chevronDown" size={14} />
      </button>
      {open ? (
        <div ref={menuRef} id={menuId} className="app-titlebar__menu" role="menu" aria-label="Chat" onKeyDown={onMenuKeyDown}>
          {items.map((item) =>
            item.separator ? (
              <div key={item.key} className="app-titlebar__menu-sep" role="separator" />
            ) : (
              <button
                key={item.key}
                type="button"
                role="menuitem"
                className={`app-titlebar__menu-item${item.danger ? ' app-titlebar__menu-item--danger' : ''}`}
                disabled={!item.enabled}
                onClick={() => {
                  close(!item.danger)
                  item.run()
                }}
              >
                <ShellIcon name={item.icon} size={16} />
                <span>{item.label}</span>
              </button>
            ),
          )}
        </div>
      ) : null}
    </div>
  )
}

export function TitleBar({
  panel,
  chatTitle,
  canBranchChat,
  canRunChatCommands,
  canDeleteChat,
  onBranchChat,
  onCompactChat,
  onHandoffChat,
  onDeleteChat,
  modelName,
  modelProvider,
  modelReady,
  onOpenModel,
  codingMode,
  projectLabel,
  projectPath,
  onOpenFolder,
  openFolderBusy,
  openFolderDisabled,
}) {
  const pageTitle = PAGE_TITLES[panel] || ''

  return (
    <header className="app-titlebar">
      <span className="app-titlebar__logo" aria-hidden="true">
        <LogoMark />
      </span>
      <div className="app-titlebar__start">
        {pageTitle ? (
          <span className="app-titlebar__page">{pageTitle}</span>
        ) : (
          <ChatMenu
            title={chatTitle}
            items={[
              { key: 'branch', icon: 'branch', label: 'Branch this chat', enabled: canBranchChat, run: onBranchChat },
              { key: 'compact', icon: 'shrink', label: 'Compact history', enabled: canRunChatCommands, run: onCompactChat },
              { key: 'handoff', icon: 'clipboard', label: 'Copy handoff', enabled: canRunChatCommands, run: onHandoffChat },
              { key: 'sep', separator: true },
              { key: 'delete', icon: 'trash', label: 'Delete chat', enabled: canDeleteChat, run: onDeleteChat, danger: true },
            ]}
          />
        )}
      </div>
      <div className="app-titlebar__end">
        {codingMode ? (
          <>
            <span
              className={`app-titlebar__project${projectLabel ? '' : ' app-titlebar__project--idle'}`}
              title={projectPath || projectLabel || undefined}
            >
              <ShellIcon name="folder" size={15} />
              <span className="app-titlebar__project-name">{projectLabel || 'No folder linked'}</span>
            </span>
            <button type="button" className="app-titlebar__btn" onClick={onOpenFolder} disabled={openFolderDisabled}>
              <ShellIcon name="folderOpen" size={16} />
              <span>{openFolderBusy ? 'Reading…' : 'Open folder'}</span>
            </button>
            {pageTitle ? null : <span className="app-titlebar__sep" aria-hidden="true" />}
          </>
        ) : null}
        {pageTitle ? null : (
          <button type="button" className="app-titlebar__model" title="Change the model in Settings" onClick={onOpenModel}>
            <span className={`app-titlebar__model-dot${modelReady ? '' : ' app-titlebar__model-dot--off'}`} aria-hidden="true" />
            <span className="sr-only">Model: </span>
            <span className="app-titlebar__model-name">{modelName}</span>
            {modelProvider ? <span className="app-titlebar__model-provider">{modelProvider}</span> : null}
            {modelReady ? null : <span className="sr-only">, not set up</span>}
            <ShellIcon name="chevronDown" size={14} />
          </button>
        )}
      </div>
    </header>
  )
}
