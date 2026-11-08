import { useEffect, useId, useRef, useState } from 'react'
import {
  addPluginMcp,
  createPlugin,
  deletePlugin,
  installCatalogConnector,
  listPluginTools,
  approvePluginTool,
  listPlugins,
  updatePlugin,
  uploadPluginArchive,
} from './api'
import { Icon } from './icons'
import { PluginFormMode, parsePluginFormMode, setPluginFormMode } from './pluginsLifecycle'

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

function TokenField({ name, disabled, onSave }) {
  const [value, setValue] = useState('')
  return (
    <form
      className="plugin-address"
      onSubmit={(e) => {
        e.preventDefault()
        const token = value.trim()
        if (!token) return
        onSave(token)
        setValue('')
      }}
    >
      <input
        className="ui-input"
        type="password"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder="Bearer token, or MCP_AUTH_TOKEN for a local command"
        aria-label={`Token for ${name}`}
        autoComplete="off"
        disabled={disabled}
      />
      <button type="submit" className="ui-btn ui-btn--ghost ui-btn--sm" disabled={disabled || !value.trim()}>
        Save
      </button>
    </form>
  )
}

function AddressField({ name, url, disabled, onSave }) {
  const [value, setValue] = useState(url || '')
  return (
    <form
      className="plugin-address"
      onSubmit={(e) => {
        e.preventDefault()
        if (value.trim() !== (url || '')) onSave(value.trim())
      }}
    >
      <input
        className="ui-input"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder="MCP address"
        aria-label={`MCP address for ${name}`}
        disabled={disabled}
        spellCheck={false}
      />
      <button type="submit" className="ui-btn ui-btn--ghost ui-btn--sm" disabled={disabled || value.trim() === (url || '')}>
        Save
      </button>
    </form>
  )
}

function PluginForm({ mode, busy, onCancel, onSubmit }) {
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [url, setUrl] = useState('')
  const [command, setCommand] = useState('')
  const [argsText, setArgsText] = useState('')
  const [token, setToken] = useState('')
  const title = mode === PluginFormMode.MCP ? 'Add custom MCP server' : 'Create plugin'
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
        placeholder="Bearer token, or MCP_AUTH_TOKEN for a local command"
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
  const [form, setFormState] = useState(() => parsePluginFormMode(PluginFormMode.NONE))
  const setForm = (next) => setFormState((cur) => setPluginFormMode(cur, next))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [ready, setReady] = useState(false)
  const [query, setQuery] = useState('')
  const [surface, setSurface] = useState('all')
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
        setReady(true)
      })
      .catch((err) => {
        if (!cancel) {
          setError(err?.message || 'Could not load plugins.')
          setReady(true)
        }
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
  const needle = query.trim().toLowerCase()
  const visibleCatalog = catalog.filter((row) => {
    if (surface !== 'all' && !(row.surfaces || []).includes(surface)) return false
    if (!needle) return true
    const hay = `${row.name} ${row.description} ${row.category} ${row.publisher}`.toLowerCase()
    return hay.includes(needle)
  })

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
    const action = form === PluginFormMode.MCP ? addPluginMcp : createPlugin
    run(async () => {
      await action(body)
      setForm(PluginFormMode.NONE)
    })
  }

  return (
    <div className="plugins-page">
      <header className="plugins-header">
        <div className="plugins-header__text">
          <h1 className="plugins-title">Plugins</h1>
          <p className="plugins-subtitle">
            Browse every listed connector (Stripe, Zillow, GitHub, Slack, and hundreds more), then add the ones
            you want on this computer. Custom MCP servers stay local. Publishing to a store is not open yet.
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
                  setForm(PluginFormMode.CREATE)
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
                  setForm(PluginFormMode.MCP)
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
      {form ? (
        <PluginForm
          mode={form}
          busy={busy}
          onCancel={() => setForm(PluginFormMode.NONE)}
          onSubmit={saveForm}
        />
      ) : null}

      <section className="plugins-section" aria-labelledby="plugins-catalog-title">
        <div className="plugins-section__head">
          <h2 id="plugins-catalog-title" className="plugins-section__title">
            All connectors
            <span className="plugins-section__count">
              {visibleCatalog.length}
              {visibleCatalog.length === catalog.length ? '' : ` of ${catalog.length}`}
              {catalog.length ? ` · ${catalog.length} total` : ''}
              {' · '}
              {catalog.filter((item) => item.url).length} with an address
            </span>
          </h2>
          <div className="plugins-filters" role="group" aria-label="Which assistant lists the connector">
            {[
              ['all', 'All'],
              ['chatgpt', 'ChatGPT'],
              ['claude', 'Claude'],
              ['grok', 'Grok'],
            ].map(([id, label]) => (
              <button
                key={id}
                type="button"
                className={`ui-btn ui-btn--ghost ui-btn--sm${surface === id ? ' is-on' : ''}`}
                aria-pressed={surface === id}
                onClick={() => setSurface(id)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        <input
          className="ui-input"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search Stripe, Zillow, GitHub…"
          aria-label="Search connectors"
        />
        {!ready && !error ? (
          <p className="plugins-empty">Loading connectors…</p>
        ) : visibleCatalog.length === 0 ? (
          <p className="plugins-empty">
            {catalog.length === 0
              ? 'No connectors are available from the backend yet.'
              : 'No connector matches that filter.'}
          </p>
        ) : (
          <div className="plugins-grid">
            {visibleCatalog.map((row) => {
              const owned = installed.get(row.id)
              return (
                <article key={row.id} className="plugin-row">
                  <PluginMark name={row.name} />
                  <div className="plugin-row__text">
                    <span className="plugin-row__name">{row.name}</span>
                    <span className="plugin-row__desc">{row.description || row.note || 'Listed without a sentence on the source page.'}</span>
                    <span className="plugin-row__meta">
                      {surfaceLabel(row.surfaces)}
                      {row.url ? '' : row.installable === false ? ' · built in' : ' · no public address'}
                      {(row.tools || []).length ? ` · ${row.tools.length} tools listed` : ''}
                    </span>
                    {typeof row.source === 'string' && /^https?:\/\//.test(row.source) ? (
                      <a className="plugin-row__source" href={row.source} target="_blank" rel="noreferrer">
                        Source
                      </a>
                    ) : null}
                  </div>
                  <div className="plugin-row__actions">
                    {row.installable === false ? null : owned ? (
                      <button
                        type="button"
                        className="ui-btn ui-btn--ghost ui-btn--sm"
                        disabled={busy || (!owned.enabled && !owned.url && !owned.command)}
                        title={owned.url || owned.command || owned.enabled ? undefined : 'Add an MCP address on this plugin first'}
                        onClick={() => run(() => updatePlugin(owned.id, { enabled: !owned.enabled }))}
                      >
                        {owned.enabled ? 'On' : 'Off'}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="ui-btn ui-btn--ghost ui-btn--icon ui-btn--sm"
                        aria-label={`Add ${row.name}`}
                        title={row.url ? `Add ${row.name}` : `Add ${row.name}. You will need its MCP address.`}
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
        <p className="plugins-empty">
          Agent and Draft can call an enabled plugin after you approve the tool. Ask, Plan, and Architect do not.
        </p>
        {plugins.length === 0 ? (
          <p className="plugins-empty">
            Nothing saved here yet. Use + on a connector above, or create / upload / add an MCP server.
          </p>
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
                    {row.catalog_id
                      ? ` · from ${catalog.find((item) => item.id === row.catalog_id)?.name || 'the directory'}`
                      : ' · personal'}
                  </span>
                  {(row.tools || []).length ? (
                    <span className="plugin-row__meta">Select a tool to approve it. Only an approved tool can run.</span>
                  ) : null}
                  {row.transport !== 'stdio' ? (
                    <AddressField
                      key={`${row.id}:${row.url}`}
                      name={row.name}
                      url={row.url}
                      disabled={busy}
                      onSave={(url) => run(() => updatePlugin(row.id, { url }))}
                    />
                  ) : null}
                  <TokenField
                    name={row.name}
                    disabled={busy}
                    onSave={(token) => run(() => updatePlugin(row.id, { token }))}
                  />
                  {(row.tools || []).length ? (
                    <span className="plugin-tools">
                      {row.tools.map((name) => {
                        const approved = (row.approved || []).includes(name)
                        return approved ? (
                          <span key={name} className="plugin-tool plugin-tool--on">
                            {name}
                          </span>
                        ) : (
                          <button
                            key={name}
                            type="button"
                            className="plugin-tool"
                            disabled={busy}
                            title={`Approve ${name}`}
                            onClick={() => run(() => approvePluginTool(row.id, name))}
                          >
                            {name}
                          </button>
                        )
                      })}
                    </span>
                  ) : null}
                </div>
                <div className="plugin-row__actions">
                  <button
                    type="button"
                    className="ui-btn ui-btn--ghost ui-btn--sm"
                    disabled={busy || (!row.enabled && !row.url && !row.command)}
                    title={row.url || row.command || row.enabled ? undefined : 'Add an MCP address or a command first'}
                    onClick={() => run(() => updatePlugin(row.id, { enabled: !row.enabled }))}
                  >
                    {row.enabled ? 'Disable' : 'Enable'}
                  </button>
                  {row.enabled && (row.url || row.command) ? (
                    <button
                      type="button"
                      className="ui-btn ui-btn--ghost ui-btn--sm"
                      disabled={busy}
                      onClick={() => run(() => listPluginTools(row.id))}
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
