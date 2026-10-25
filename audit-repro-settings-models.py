from pathlib import Path

p = Path(r"d:\JARVIS\frontend\src\App.jsx")
text = p.read_text(encoding="utf-8")
needle = 'settings-row__label">Suggested model</span>'
start_mark = text.find(needle)
print("needle", start_mark)
# walk back to the opening settings-row for suggested
start = text.rfind('<div className="settings-row">', 0, start_mark)
end_marker = "Checking this PC"
end_frag = text.find(end_marker, start_mark)
# find the </> before the ternary else
end = text.rfind("                      </>", start_mark, end_frag)
print("start", start, "end", end)
print("snippet head:\n", text[start : start + 120])
print("snippet tail:\n", text[end - 60 : end + 20])

new_block = r'''                        <div className="settings-row">
                          <div className="settings-row__text">
                            <span className="settings-row__label">Suggested model</span>
                            <p className="settings-row__desc">
                              <strong>{localModelsInfo.suggested_name}</strong>
                              {localModelsInfo.backends?.llama_cpp || localModelsInfo.backends?.llama_server
                                ? ' · local llama.cpp runtime ready'
                                : localModelsInfo.backends?.transformers
                                  ? ' · transformers ready'
                                  : ' · first download also fetches a llama.cpp binary for this OS'}
                            </p>
                          </div>
                          <div className="settings-row__control">
                            {(() => {
                              const suggested = (localModelsInfo.catalog || []).find(
                                (m) => m.id === localModelsInfo.suggested_model_id,
                              )
                              const busy =
                                localJob?.status === 'downloading' || localJob?.status === 'loading'
                              if (suggested?.installed) {
                                return (
                                  <span className="ui-chip ui-chip--success">
                                    <Icon name="check" className="settings-chip-icon" />
                                    Installed
                                  </span>
                                )
                              }
                              return (
                                <button
                                  type="button"
                                  className="ui-btn"
                                  aria-label="Download suggested model"
                                  disabled={busy}
                                  onClick={() => startLocalModelDownload(localModelsInfo.suggested_model_id)}
                                >
                                  <Icon name="download" />
                                  Download
                                </button>
                              )
                            })()}
                          </div>
                        </div>
                        <div className="settings-row settings-row--stack">
                          <div className="settings-row__text">
                            <span className="settings-row__label">Available models</span>
                            <p className="settings-row__desc">
                              Smaller models use less memory. Larger ones need more RAM or VRAM. Download one, or delete
                              a model you no longer need.
                            </p>
                          </div>
                          <DownloadProgress job={localJob} onCancel={cancelLocalDownload} />
                          {localJob?.status === 'error' ? (
                            <p className="settings-inline-error" role="alert">
                              {localJob.error || localJob.message}
                            </p>
                          ) : null}
                          {localJob?.status === 'cancelled' ? (
                            <p className="settings-row__desc" role="status">
                              Download canceled.
                            </p>
                          ) : null}
                          <div className="settings-model-catalog">
                            {groupLocalCatalog(localModelsInfo.catalog).map((group) => (
                              <div key={group.key} className="settings-model-group">
                                <h3 className="settings-model-group__title">{group.label}</h3>
                                <ul className="settings-model-list">
                                  {group.items.map((m) => {
                                    const busy =
                                      localJob?.status === 'downloading' || localJob?.status === 'loading'
                                    const thisJob = busy && localJob?.model_id === m.id
                                    return (
                                      <li
                                        key={m.id}
                                        className={`settings-model-item${m.recommended ? ' settings-model-item--suggested' : ''}`}
                                      >
                                        <div className="settings-model-item__text">
                                          <span className="settings-model-item__name">
                                            {m.name}
                                            {m.recommended ? (
                                              <span className="ui-chip">Suggested</span>
                                            ) : null}
                                            {m.installed ? (
                                              <span className="ui-chip ui-chip--success">Installed</span>
                                            ) : null}
                                            {!m.fits ? (
                                              <span className="ui-chip">Large for this PC</span>
                                            ) : null}
                                          </span>
                                          <span className="settings-model-item__meta">
                                            {[
                                              m.params,
                                              m.quant,
                                              m.size_gb != null ? `~${m.size_gb} GB` : '',
                                              m.license,
                                            ]
                                              .filter(Boolean)
                                              .join(' · ')}
                                          </span>
                                        </div>
                                        <div className="settings-model-item__actions">
                                          {thisJob ? (
                                            <button
                                              type="button"
                                              className="ui-btn ui-btn--ghost"
                                              aria-label={`Cancel download of ${m.name}`}
                                              onClick={cancelLocalDownload}
                                            >
                                              <Icon name="stop" />
                                              Cancel
                                            </button>
                                          ) : m.installed ? (
                                            <button
                                              type="button"
                                              className="ui-btn ui-btn--ghost"
                                              aria-label={`Delete ${m.name}`}
                                              disabled={busy}
                                              onClick={() => removeLocalModel(m.id)}
                                            >
                                              <Icon name="trash" />
                                              Delete
                                            </button>
                                          ) : (
                                            <button
                                              type="button"
                                              className="ui-btn"
                                              aria-label={`Download ${m.name}`}
                                              disabled={busy}
                                              onClick={() => startLocalModelDownload(m.id)}
                                            >
                                              <Icon name="download" />
                                              Download
                                            </button>
                                          )}
                                        </div>
                                      </li>
                                    )
                                  })}
                                </ul>
                              </div>
                            ))}
                          </div>
                        </div>
'''

if start < 0 or end < 0:
    raise SystemExit("markers not found")
updated = text[:start] + new_block + text[end:]
p.write_text(updated, encoding="utf-8")
print("wrote", p, "delta", len(updated) - len(text))
