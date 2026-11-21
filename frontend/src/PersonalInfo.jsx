import { useEffect, useId, useState } from 'react'
import {
  approvePluginTool,
  deletePersonalLogin,
  getPersonal,
  savePersonalLogin,
  savePersonalProfile,
  submitPersonalPost,
  uploadPersonalMedia,
} from './api'
import { Icon } from './icons'
import { postTargets } from './personalInfoLifecycle'

const EMPTY_PROFILE = { name: '', email: '', phone: '', timezone: '', about: '' }
const EMPTY_LOGIN = { channel: 'x', username: '', password: '', label: '', instance: '', community: '' }

function channelById(channels, id) {
  return (channels || []).find((row) => row.id === id) || null
}

export function PersonalInfoPage() {
  const formId = useId()
  const [data, setData] = useState(null)
  const [profile, setProfile] = useState(EMPTY_PROFILE)
  const [login, setLogin] = useState(EMPTY_LOGIN)
  const [text, setText] = useState('')
  const [selected, setSelected] = useState([])
  const [schedule, setSchedule] = useState(false)
  const [postAt, setPostAt] = useState('')
  const [file, setFile] = useState(null)
  const [fileKey, setFileKey] = useState(0)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let live = true
    getPersonal()
      .then((next) => {
        if (!live) return
        setData(next)
        setProfile({ ...EMPTY_PROFILE, ...(next.profile || {}) })
      })
      .catch((err) => {
        if (live) setError(err?.message || 'Could not load personal info.')
      })
    return () => {
      live = false
    }
  }, [])

  function apply(next, message) {
    setData(next)
    if (next.profile) setProfile({ ...EMPTY_PROFILE, ...next.profile })
    setError('')
    if (message) setNotice(message)
  }

  const channels = data?.channels || []
  const accounts = data?.accounts || []
  const posts = data?.posts || []
  const chosen = channelById(channels, login.channel) || channels[0]
  const targets = postTargets(channels, accounts)

  async function onProfile(event) {
    event.preventDefault()
    setBusy(true)
    setNotice('')
    try {
      apply(await savePersonalProfile(profile), 'Personal info saved.')
    } catch (err) {
      setError(err?.message || 'Could not save personal info.')
    } finally {
      setBusy(false)
    }
  }

  async function onLogin(event) {
    event.preventDefault()
    setBusy(true)
    setNotice('')
    try {
      apply(await savePersonalLogin(login), 'Login saved on this computer.')
      setLogin((cur) => ({ ...cur, password: '' }))
    } catch (err) {
      setError(err?.message || 'Could not save that login.')
    } finally {
      setBusy(false)
    }
  }

  async function onDelete(account) {
    const name = account.label || account.username || 'this login'
    if (!window.confirm(`Remove the saved login for ${name}?`)) return
    setBusy(true)
    setNotice('')
    try {
      apply(await deletePersonalLogin(account.id), 'Login removed.')
      setSelected((cur) => cur.filter((id) => id !== account.id))
    } catch (err) {
      setError(err?.message || 'Could not remove that login.')
    } finally {
      setBusy(false)
    }
  }

  function toggleTarget(id) {
    setSelected((cur) => (cur.includes(id) ? cur.filter((item) => item !== id) : [...cur, id]))
  }

  async function onPost(event) {
    event.preventDefault()
    setBusy(true)
    setNotice('')
    try {
      let mediaId = ''
      if (file) {
        const uploaded = await uploadPersonalMedia(file)
        mediaId = uploaded.id || ''
      }
      let when = ''
      if (schedule) {
        if (!postAt) throw new Error('Choose a time.')
        const parsed = new Date(postAt)
        if (Number.isNaN(parsed.getTime())) throw new Error('That schedule time is not valid.')
        when = parsed.toISOString()
      }
      const next = await submitPersonalPost({ text, accounts: selected, post_at: when, media_id: mediaId })
      const status = next.post?.status
      const message =
        status === 'scheduled' ? 'Post scheduled.' : status === 'posted' ? 'Posted.' : 'The post did not finish on every account.'
      apply(next, message)
      if (status === 'posted' || status === 'scheduled') {
        setText('')
        setFile(null)
        setFileKey((key) => key + 1)
      }
    } catch (err) {
      setError(err?.message || 'Could not post.')
    } finally {
      setBusy(false)
    }
  }

  async function onApprove(result) {
    setBusy(true)
    try {
      await approvePluginTool(result.server, result.tool)
      setNotice(`Approved ${result.tool}. Post again to publish.`)
      setError('')
    } catch (err) {
      setError(err?.message || 'Could not approve that tool.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="personal-page">
      <header className="personal-header">
        <h1 className="personal-title">Personal info</h1>
        <p className="personal-subtitle">
          Your name and the logins you use to post. A password stays on this computer. When a plugin is connected for a
          network, posts go through that plugin.
        </p>
      </header>
      {error ? (
        <p className="personal-banner personal-banner--error" role="alert">
          {error}
        </p>
      ) : null}
      {notice ? (
        <p className="personal-banner" role="status">
          {notice}
        </p>
      ) : null}

      <section className="personal-card ui-card" aria-labelledby={`${formId}-profile`}>
        <h2 id={`${formId}-profile`} className="personal-card__title">
          About you
        </h2>
        <form className="personal-form" onSubmit={onProfile}>
          <label className="personal-field">
            <span className="ui-label">Name</span>
            <input
              className="ui-input"
              value={profile.name}
              autoComplete="name"
              onChange={(event) => setProfile((cur) => ({ ...cur, name: event.target.value }))}
            />
          </label>
          <label className="personal-field">
            <span className="ui-label">Email</span>
            <input
              className="ui-input"
              type="email"
              value={profile.email}
              autoComplete="email"
              onChange={(event) => setProfile((cur) => ({ ...cur, email: event.target.value }))}
            />
          </label>
          <label className="personal-field">
            <span className="ui-label">Phone</span>
            <input
              className="ui-input"
              value={profile.phone}
              autoComplete="tel"
              onChange={(event) => setProfile((cur) => ({ ...cur, phone: event.target.value }))}
            />
          </label>
          <label className="personal-field">
            <span className="ui-label">Timezone</span>
            <input
              className="ui-input"
              value={profile.timezone}
              placeholder="America/Los_Angeles"
              onChange={(event) => setProfile((cur) => ({ ...cur, timezone: event.target.value }))}
            />
          </label>
          <label className="personal-field personal-field--wide">
            <span className="ui-label">About</span>
            <textarea
              className="ui-input"
              rows={3}
              value={profile.about}
              onChange={(event) => setProfile((cur) => ({ ...cur, about: event.target.value }))}
            />
          </label>
          <div className="personal-form__actions">
            <button type="submit" className="ui-btn ui-btn--primary" disabled={busy}>
              Save personal info
            </button>
          </div>
        </form>
      </section>

      <section className="personal-card ui-card" id="passwords" aria-labelledby={`${formId}-passwords`}>
        <div className="personal-card__head">
          <h2 id={`${formId}-passwords`} className="personal-card__title">
            Passwords
          </h2>
          <p className="personal-card__hint">
            Sign up on the network, then save the login here. Posting uses a plugin when one is enabled, and this
            password when it is not.
          </p>
        </div>
        <ul className="personal-networks">
          {channels
            .filter((channel) => channel.id !== 'other')
            .map((channel) => (
              <li key={channel.id} className="personal-networks__item">
                <span>{channel.name}</span>
                {channel.signup_url ? (
                  <a className="personal-networks__signup" href={channel.signup_url} target="_blank" rel="noreferrer">
                    Sign up
                    <Icon name="open" size={14} />
                  </a>
                ) : null}
              </li>
            ))}
        </ul>
        <form className="personal-form" onSubmit={onLogin}>
          <label className="personal-field">
            <span className="ui-label">Network</span>
            <select
              className="ui-input"
              value={login.channel}
              onChange={(event) => setLogin((cur) => ({ ...cur, channel: event.target.value }))}
            >
              {channels.map((channel) => (
                <option key={channel.id} value={channel.id}>
                  {channel.name}
                </option>
              ))}
            </select>
          </label>
          <label className="personal-field">
            <span className="ui-label">Label</span>
            <input
              className="ui-input"
              value={login.label}
              placeholder={login.channel === 'other' ? 'Site name' : 'Work'}
              onChange={(event) => setLogin((cur) => ({ ...cur, label: event.target.value }))}
            />
          </label>
          <label className="personal-field">
            <span className="ui-label">Username</span>
            <input
              className="ui-input"
              value={login.username}
              autoComplete="username"
              onChange={(event) => setLogin((cur) => ({ ...cur, username: event.target.value }))}
            />
          </label>
          <label className="personal-field">
            <span className="ui-label">Password</span>
            <input
              className="ui-input"
              type="password"
              value={login.password}
              autoComplete="current-password"
              onChange={(event) => setLogin((cur) => ({ ...cur, password: event.target.value }))}
            />
          </label>
          {login.channel === 'mastodon' ? (
            <label className="personal-field personal-field--wide">
              <span className="ui-label">Instance URL</span>
              <input
                className="ui-input"
                value={login.instance}
                placeholder="https://mastodon.social"
                onChange={(event) => setLogin((cur) => ({ ...cur, instance: event.target.value }))}
              />
            </label>
          ) : null}
          {login.channel === 'reddit' ? (
            <label className="personal-field">
              <span className="ui-label">Community</span>
              <input
                className="ui-input"
                value={login.community}
                placeholder="prometheus"
                onChange={(event) => setLogin((cur) => ({ ...cur, community: event.target.value }))}
              />
            </label>
          ) : null}
          {chosen?.password_help ? <p className="personal-help personal-field--wide">{chosen.password_help}</p> : null}
          <div className="personal-form__actions">
            <button type="submit" className="ui-btn ui-btn--primary" disabled={busy}>
              Save login
            </button>
          </div>
        </form>
        {accounts.length > 0 ? (
          <ul className="personal-logins">
            {accounts.map((account) => {
              const channel = channelById(channels, account.channel)
              return (
                <li key={account.id} className="personal-logins__row">
                  <div>
                    <p className="personal-logins__name">
                      {channel?.name || 'Login'}
                      {account.label ? ` · ${account.label}` : ''}
                    </p>
                    <p className="personal-logins__meta">
                      {account.username || 'Access token'}
                      {account.has_password ? ' · password saved' : ''}
                      {channel?.plugin ? ` · posts through ${channel.plugin.name}` : ''}
                    </p>
                  </div>
                  <button type="button" className="ui-btn ui-btn--sm" disabled={busy} onClick={() => onDelete(account)}>
                    Remove
                  </button>
                </li>
              )
            })}
          </ul>
        ) : (
          <p className="personal-empty">No logins saved yet.</p>
        )}
      </section>

      <section className="personal-card ui-card" aria-labelledby={`${formId}-post`}>
        <h2 id={`${formId}-post`} className="personal-card__title">
          Post
        </h2>
        <p className="personal-card__hint">
          X, LinkedIn, Facebook, Threads, and Reddit open a browser window and sign in with the saved password.
          Instagram and Pinterest need a picture. Bluesky and Mastodon post directly. TikTok and YouTube need a plugin
          for video.
        </p>
        <form className="personal-form" onSubmit={onPost}>
          <label className="personal-field personal-field--wide">
            <span className="ui-label">What do you want to say?</span>
            <textarea className="ui-input" rows={5} value={text} onChange={(event) => setText(event.target.value)} />
          </label>
          <div className="personal-targets personal-field--wide">
            {targets.length > 0 ? (
              targets.map((target) => (
                <label key={target.id} className="personal-target">
                  <input
                    type="checkbox"
                    checked={selected.includes(target.id)}
                    onChange={() => toggleTarget(target.id)}
                  />
                  <span>
                    {target.title}
                    <span className="personal-target__via">{target.via}</span>
                  </span>
                </label>
              ))
            ) : (
              <p className="personal-empty">Save a login, or enable a plugin, before posting.</p>
            )}
          </div>
          <label className="personal-field">
            <span className="ui-label">Picture</span>
            <input
              key={fileKey}
              className="ui-input"
              type="file"
              accept="image/png,image/jpeg,image/webp,image/gif"
              onChange={(event) => setFile(event.target.files?.[0] || null)}
            />
          </label>
          <label className="personal-check">
            <input type="checkbox" checked={schedule} onChange={(event) => setSchedule(event.target.checked)} />
            Post later
          </label>
          {schedule ? (
            <label className="personal-field">
              <span className="ui-label">When</span>
              <input className="ui-input" type="datetime-local" value={postAt} onChange={(event) => setPostAt(event.target.value)} />
            </label>
          ) : null}
          <div className="personal-form__actions">
            <button type="submit" className="ui-btn ui-btn--primary" disabled={busy || selected.length === 0 || !text.trim()}>
              {schedule ? 'Schedule post' : 'Post'}
            </button>
          </div>
        </form>
        {posts.length > 0 ? (
          <ul className="personal-posts">
            {posts.map((post) => (
              <li key={post.id} className="personal-posts__row">
                <p className="personal-posts__text">{post.text}</p>
                <p className="personal-posts__meta">{post.status}</p>
                {(post.results || []).map((result, index) => (
                <div key={`${post.id}-${index}`} className="personal-posts__result">
                    {result.channel ? `${result.channel}: ` : ''}
                    {result.detail}
                    {result.ask ? (
                      <button type="button" className="ui-btn ui-btn--sm" disabled={busy} onClick={() => onApprove(result)}>
                        Approve tool
                      </button>
                    ) : null}
                  </div>
                ))}
              </li>
            ))}
          </ul>
        ) : null}
      </section>
    </div>
  )
}
