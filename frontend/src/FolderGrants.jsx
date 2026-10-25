import { useEffect, useState } from 'react'
import { addFolderGrant, listFolderGrants, pickWorkspaceFolderNative, removeFolderGrant } from './api'

export default function FolderGrants() {
  const [grants, setGrants] = useState([])
  const [path, setPath] = useState('')
  const [mode, setMode] = useState('read')
  const [note, setNote] = useState('')

  async function refresh() {
    const data = await listFolderGrants()
    setGrants(Array.isArray(data?.grants) ? data.grants : [])
  }

  useEffect(() => {
    let cancelled = false
    listFolderGrants()
      .then((data) => {
        if (!cancelled) setGrants(Array.isArray(data?.grants) ? data.grants : [])
      })
      .catch((e) => {
        if (!cancelled) setNote(e?.message || 'Could not load folders.')
      })
    return () => {
      cancelled = true
    }
  }, [])

  async function onAdd() {
    let chosen = path.trim()
    if (!chosen) {
      chosen = (await pickWorkspaceFolderNative()) || ''
    }
    if (!chosen) {
      setNote('Enter a folder path, or pick one from the desktop app.')
      return
    }
    try {
      const result = await addFolderGrant(chosen, mode)
      if (!result?.ok) {
        setNote(result?.error || 'Could not grant that folder.')
        return
      }
      setPath('')
      setNote(mode === 'read_write' ? 'Folder granted with read and write.' : 'Folder granted as read only.')
      await refresh()
    } catch (e) {
      setNote(e?.message || 'Could not grant that folder.')
    }
  }

  return (
    <div className="settings-row settings-row--stack">
      <div className="settings-row__text">
        <span className="settings-row__label" id="settings-grants-label">
          Folders agents may use
        </span>
        <p className="settings-row__desc" id="settings-grants-desc">
          The linked project stays separate. Add another folder here when an agent should read it, or read and write it.
          Drive roots and your whole home folder are refused.
        </p>
      </div>
      <div className="folder-grants">
        {grants.length === 0 ? <p className="settings-note">No extra folders yet.</p> : null}
        <ul className="folder-grants__list">
          {grants.map((grant) => (
            <li key={grant.path} className="folder-grants__item">
              <span className="folder-grants__path">{grant.path}</span>
              <span className="ui-chip">{grant.mode === 'read_write' ? 'Read and write' : 'Read'}</span>
              <button
                type="button"
                className="ui-btn ui-btn--ghost ui-btn--sm"
                onClick={async () => {
                  try {
                    await removeFolderGrant(grant.path)
                    await refresh()
                  } catch (e) {
                    setNote(e?.message || 'Could not remove that folder.')
                  }
                }}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
        <div className="folder-grants__add">
          <input
            className="ui-input"
            aria-labelledby="settings-grants-label"
            placeholder="C:\\Users\\you\\Documents\\notes"
            value={path}
            onChange={(e) => setPath(e.target.value)}
          />
          <select className="ui-input" aria-label="Access" value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="read">Read</option>
            <option value="read_write">Read and write</option>
          </select>
          <button type="button" className="ui-btn ui-btn--soft" onClick={onAdd}>
            Grant folder
          </button>
        </div>
        <p className="settings-note" role="status">
          {note}
        </p>
      </div>
    </div>
  )
}
