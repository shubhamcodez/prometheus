import { useEffect, useId, useRef, useState } from 'react'
import {
  addPluginMcp,
  createPlugin,
  deletePlugin,
  installCatalogConnector,
  listPluginTools,
  listPlugins,
  updatePlugin,
  uploadPluginArchive,
} from './api'
import { Icon } from './icons'

const SURFACES = { chatgpt: 'ChatGPT', claude: 'Claude', grok: 'Grok' }

function surfaceLabel(surfaces) {
  const names = (surfaces || []).map((item) => SURFACES[item] || item).filter(Boolean)
  return names.join(' · ')
}

function PluginMark({ name }) {
  const letter = (name || '?').trim().charAt(0).toUpperCase() || '?'
  return (
    <span className="plugin-mark" aria-hidden="true">
      {letter}
    </span>
  )
}

function PluginForm({ mode, busy, onCancel, onSubmit }) {
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [url, setUrl] = useState('')
  const [command, setCommand] = useState('')
  const [argsText, setArgsText] = useState('')
  const [token, setToken] = useState('')
  const title = mode === 'mcp' ? 'Add custom MCP server' : 'Create plugin'
  const titleId = useId()

  return (
    <form
      className="plugins-form"
      aria-labelledby={titleId}
      onSubmit={(e) => {
        e.preventDefault()
        onSubmit({
          name: name.trim(),
          description: description.trim(),
          url: url.trim(),
          command: command.trim(),
          args: argsText.split(/\r?\n/).map((line) => line.trim()).filter(Boolean),
          token: token.trim(),
          transport: command.trim() && !url.trim() ? 'stdio' : 'http',
        })
      }}
    >
      <h2 id={titleId} className="plugins-section__title">
        {title}
      </h2>
      <input className="ui-input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" aria-label="Name" required />
      <input
        className="ui-input"
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        placeholder="What it does"
        aria-label="Description"
      />
      <input
        className="ui-input"
        value={url}
        onChange={(e) => setUrl(e.target.value)}
        placeholder="MCP address, https://…"
        aria-label="MCP address"
        inputMode="url"
      />
      <input
        className="ui-input"
        value={command}
        onChange={(e) => setCommand(e.target.value)}
        placeholder="Or a local command, such as npx"
        aria-label="Command"
        spellCheck={false}
      />
      <textarea
        className="ui-input"
        value={argsText}
        onChange={(e) => setArgsText(e.target.value)}
        placeholder={'Arguments, one per line'}
        aria-label="Arguments"
        rows={3}
        spellCheck={false}
      />
      <input
        className="ui-input"
        type="password"
        value={token}
        onChange={(e) => setToken(e.target.value)}
        placeholder="Token, if the server asks for one"
        aria-label="Token"
        autoComplete="off"
      />
      <p className="plugins-empty">It stays on this computer. Publishing to a store is not open yet.</p>
      <div className="plugins-form__row">
        <button type="submit" className="ui-btn ui-btn--primary ui-btn--sm" disabled={busy || !name.trim()}>
          {busy ? 'Saving…' : 'Save'}
        </button>
        <button type="button" className="ui-btn ui-btn--ghost ui-btn--sm" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  )
}

export function PluginsPage() {
  const [catalog, setCatalog] = useState([])
  const [plugins, setPlugins] = useState([])
  const [menuOpen, setMenuOpen] = useState(false)
  const [form, setForm] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [toolsFor, setToolsFor] = useState('')
  const [toolNames, setToolNames] = useState([])
  const fileRef = useRef(null)
  const menuRef = useRef(null)

  const load = async () => {
    const data = await listPlugins()
    setCatalog(Array.isArray(data?.catalog) ? data.catalog : [])
    setPlugins(Array.isArray(data?.plugins) ? data.plugins : [])
  }

  useEffect(() => {
    let cancel = false
    listPlugins()
      .then((data) => {
        if (cancel) return
        setCatalog(Array.isArray(data?.catalog) ? data.catalog : [])
        setPlugins(Array.isArray(data?.plugins) ? data.plugins : [])
        setError('')
      })
      .catch((err) => {
        if (!cancel) setError(err?.message || 'Could not load plugins.')
      })
    return () => {
      cancel = true
    }
  }, [])

  useEffect(() => {
    if (!menuOpen) return undefined
    const onPointer = (event) => {
      if (!menuRef.current?.contains(event.target)) setMenuOpen(false)
    }
    document.addEventListener('pointerdown', onPointer)
    return () => document.removeEventListener('pointerdown', onPointer)
  }, [menuOpen])

  const installed = new Map(plugins.filter((row) => row.catalog_id).map((row) => [row.catalog_id, row]))

  const run = async (action) => {
    setBusy(true)
    setError('')
    try {
      await action()
      await load()
    } catch (err) {
      setError(err?.message || 'Could not update plugins.')
    } finally {
      setBusy(false)
    }
  }

  const saveForm = (body) => {
    const action = form === 'mcp' ? addPluginMcp : createPlugin
    run(async () => {
      await action(body)
      setForm('')
    })
  }

  return (
    <div className="plugins-page">
      <header className="plugins-header">
        <div className="plugins-header__text">
          <h1 className="plugins-title">Plugins</h1>
          <p className="plugins-subtitle">
            Connectors from ChatGPT, Claude, and Grok, plus MCP servers you add yourself. A plugin you create or
            upload stays on this computer.
          </p>
        </div>
        <div className="plugins-menu" ref={menuRef}>
          <button
            type="button"
            className="ui-btn ui-btn--sm"
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((open) => !open)}
          >
            New
          </button>
          {menuOpen ? (
            <div className="plugins-menu__pop" role="menu" aria-label="Add a plugin">
              <button
                type="button"
                role="menuitem"
                className="plugins-menu__item"
                onClick={() => {
                  setMenuOpen(false)
                  setForm('create')
                }}
              >
                <Icon name="plus" />
                Create plugin
              </button>
              <button
                type="button"
                role="menuitem"
                className="plugins-menu__item"
                onClick={() => {
                  setMenuOpen(false)
                  fileRef.current?.click()
                }}
              >
                <Icon name="upload" />
                Upload plugin archive
              </button>
              <button
                type="button"
                role="menuitem"
                className="plugins-menu__item"
                onClick={() => {
                  setMenuOpen(false)
                  setForm('mcp')
                }}
              >
                <Icon name="plugins" />
                Add custom MCP server
              </button>
            </div>
          ) : null}
          <input
            ref={fileRef}
            type="file"
            accept=".zip,application/zip"
            hidden
            aria-hidden="true"
            onChange={(event) => {
              const file = event.target.files?.[0]
              event.target.value = ''
              if (!file) return
              run(() => uploadPluginArchive(file))
            }}
          />
        </div>
      </header>

      {error ? (
        <p className="plugins-error" role="alert">
          {error}
        </p>
      ) : null}
      {form ? <PluginForm mode={form} busy={busy} onCancel={() => setForm('')} onSubmit={saveForm} /> : null}

      <section className="plugins-section" aria-labelledby="plugins-catalog-title">
        <h2 id="plugins-catalog-title" className="plugins-section__title">
          Connectors
        </h2>
        {catalog.length === 0 ? (
          <p className="plugins-empty">
            The directory of ChatGPT, Claude, and Grok connectors is not loaded yet. You can still add your own MCP
            server.
          </p>
        ) : (
          <div className="plugins-grid">
            {catalog.map((row) => {
              const owned = installed.get(row.id)
              return (
                <article key={row.id} className="plugin-row">
                  <PluginMark name={row.name} />
                  <div className="plugin-row__text">
                    <span className="plugin-row__name">{row.name}</span>
                    <span className="plugin-row__desc">{row.description || 'MCP connector'}</span>
                    {row.surfaces?.length ? <span className="plugin-row__meta">{surfaceLabel(row.surfaces)}</span> : null}
                  </div>
                  <div className="plugin-row__actions">
                    {owned ? (
                      <button
                        type="button"
                        className="ui-btn ui-btn--ghost ui-btn--sm"
                        disabled={busy}
                        onClick={() => run(() => updatePlugin(owned.id, { enabled: !owned.enabled }))}
                      >
                        {owned.enabled ? 'On' : 'Off'}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
                        aria-label={`Add ${row.name}`}
                        title={`Add ${row.name}`}
                        disabled={busy}
                        onClick={() => run(() => installCatalogConnector(row.id))}
                      >
                        <Icon name="plus" />
                      </button>
                    )}
                  </div>
                </article>
              )
            })}
          </div>
        )}
      </section>

      <section className="plugins-section" aria-labelledby="plugins-yours-title">
        <h2 id="plugins-yours-title" className="plugins-section__title">
          On this computer
        </h2>
        {plugins.length === 0 ? (
          <p className="plugins-empty">Nothing saved here yet. Create one, upload a zip with plugin.json, or add an MCP server.</p>
        ) : (
          <div className="plugins-grid">
            {plugins.map((row) => (
              <article key={row.id} className="plugin-row">
                <PluginMark name={row.name} />
                <div className="plugin-row__text">
                  <span className="plugin-row__name">{row.name}</span>
                  <span className="plugin-row__desc">{row.description || row.url || row.command || 'Personal plugin'}</span>
                  <span className="plugin-row__meta">
                    {row.enabled ? 'On' : 'Off'}
                    {row.has_secret ? ' · token saved' : ''}
                    {' · personal'}
                  </span>
                  {toolsFor === row.id && toolNames.length ? (
                    <span className="plugin-tools">{toolNames.join(', ')}</span>
                  ) : null}
                </div>
                <div className="plugin-row__actions">
                  <button
                    type="button"
                    className="ui-btn ui-btn--ghost ui-btn--sm"
                    disabled={busy}
                    onClick={() => run(() => updatePlugin(row.id, { enabled: !row.enabled }))}
                  >
                    {row.enabled ? 'Disable' : 'Enable'}
                  </button>
                  {row.enabled ? (
                    <button
                      type="button"
                      className="ui-btn ui-btn--ghost ui-btn--sm"
                      disabled={busy}
                      onClick={() =>
                        run(async () => {
                          const data = await listPluginTools(row.id)
                          setToolsFor(row.id)
                          setToolNames(Array.isArray(data?.tools) ? data.tools : [])
                        })
                      }
                    >
                      Tools
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
                    aria-label={`Remove ${row.name}`}
                    title="Remove"
                    disabled={busy}
                    onClick={() => run(() => deletePlugin(row.id))}
                  >
                    <Icon name="trash" />
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
