import { useEffect, useId, useRef, useState } from 'react'
import { LogoMark } from './LogoMark'
import { ShellIcon } from './ShellIcon'

const PAGE_TITLES = {
  settings: 'Settings',
  activity: 'Activity',
  usage: 'Usage',
  plugins: 'Plugins',
  personal: 'Personal info',
}

function MenuShell({
  buttonClassName,
  buttonLabel,
  buttonExtra,
  menuLabel,
  items,
  disabled,
  menuAlign = 'start',
}) {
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
        className={buttonClassName}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        disabled={disabled}
        title={typeof buttonLabel === 'string' ? buttonLabel : menuLabel}
        onClick={() => setOpen((v) => !v)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' && !open) {
            e.preventDefault()
            setOpen(true)
          }
        }}
      >
        {buttonExtra}
        <ShellIcon name="chevronDown" size={14} />
      </button>
      {open ? (
        <div
          ref={menuRef}
          id={menuId}
          className={`app-titlebar__menu${menuAlign === 'end' ? ' app-titlebar__menu--end' : ''}`}
          role="menu"
          aria-label={menuLabel}
          onKeyDown={onMenuKeyDown}
        >
          {items.map((item) =>
            item.separator ? (
              <div key={item.key} className="app-titlebar__menu-sep" role="separator" />
            ) : item.heading ? (
              <div key={item.key} className="app-titlebar__menu-heading" role="presentation">
                {item.label}
              </div>
            ) : (
              <button
                key={item.key}
                type="button"
                role="menuitem"
                className={`app-titlebar__menu-item${item.danger ? ' app-titlebar__menu-item--danger' : ''}${
                  item.active ? ' app-titlebar__menu-item--active' : ''
                }`}
                disabled={!item.enabled}
                title={item.title || undefined}
                aria-current={item.active ? 'true' : undefined}
                onClick={() => {
                  close(!item.danger)
                  item.run()
                }}
              >
                {item.icon ? <ShellIcon name={item.icon} size={16} /> : null}
                <span className="app-titlebar__menu-item-label">{item.label}</span>
                {item.hint ? <span className="app-titlebar__menu-item-hint">{item.hint}</span> : null}
              </button>
            ),
          )}
        </div>
      ) : null}
    </div>
  )
}

function ChatMenu({ title, items }) {
  return (
    <MenuShell
      buttonClassName="app-titlebar__title"
      buttonLabel={title}
      menuLabel="Chat"
      items={items}
      buttonExtra={
        <>
          <span className="app-titlebar__title-text">{title}</span>
        </>
      }
    />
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
  modelLoading,
  modelOptions = [],
  onSelectModel,
  onOpenModelSettings,
  codingMode,
  projectLabel,
  projectPath,
  onOpenFolder,
  openFolderBusy,
  openFolderDisabled,
}) {
  const pageTitle = PAGE_TITLES[panel] || ''
  const statusLabel = modelLoading ? 'Loading' : modelReady ? null : 'Not ready'
  const displayName = modelLoading ? `${modelName}` : modelName
  const displayProvider = modelLoading ? 'Loading…' : modelProvider

  const modelItems = []
  for (const opt of modelOptions) {
    if (opt.separator) {
      modelItems.push({ key: opt.key || `sep-${modelItems.length}`, separator: true })
      continue
    }
    if (opt.heading) {
      modelItems.push({ key: opt.key || `head-${opt.label}`, heading: true, label: opt.label })
      continue
    }
    modelItems.push({
      key: opt.key || opt.value,
      label: opt.label,
      hint: opt.hint || '',
      title: opt.title || '',
      enabled: opt.enabled !== false,
      active: !!opt.active,
      run: () => onSelectModel?.(opt.value),
    })
  }
  if (typeof onOpenModelSettings === 'function') {
    if (modelItems.length) modelItems.push({ key: 'sep-settings', separator: true })
    modelItems.push({
      key: 'manage',
      icon: 'settings',
      label: 'Manage models…',
      enabled: true,
      run: () => onOpenModelSettings(),
    })
  }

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
        {pageTitle ? null : modelItems.length ? (
          <MenuShell
            buttonClassName={`app-titlebar__model${modelLoading ? ' app-titlebar__model--loading' : ''}`}
            menuLabel="Model"
            menuAlign="end"
            items={modelItems}
            buttonExtra={
              <>
                <span
                  className={`app-titlebar__model-dot${
                    modelLoading ? ' app-titlebar__model-dot--loading' : modelReady ? '' : ' app-titlebar__model-dot--off'
                  }`}
                  aria-hidden="true"
                />
                <span className="sr-only">Model: </span>
                <span className="app-titlebar__model-name">{displayName}</span>
                {displayProvider ? <span className="app-titlebar__model-provider">{displayProvider}</span> : null}
                {statusLabel ? <span className="sr-only">, {statusLabel}</span> : null}
              </>
            }
          />
        ) : (
          <button
            type="button"
            className="app-titlebar__model"
            title="Change the model in Settings"
            onClick={onOpenModelSettings}
          >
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
