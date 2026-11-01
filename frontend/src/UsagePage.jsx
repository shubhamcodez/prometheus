import { useEffect, useRef, useState } from 'react'
import { getRuntimeSettings, getUsageHistory } from './api'

const FALLBACK_RANGES = [
  { id: 'day', label: 'Today' },
  { id: 'week', label: '7 days' },
  { id: 'month', label: '30 days' },
  { id: 'quarter', label: '90 days' },
  { id: 'year', label: 'Year' },
  { id: 'all', label: 'All' },
]

function formatCount(value) {
  const n = Number(value) || 0
  const abs = Math.abs(n)
  if (abs >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`
  if (abs >= 10_000) return `${(n / 1000).toFixed(1)}k`
  return new Intl.NumberFormat().format(n)
}

function formatPct(value) {
  if (value == null || Number.isNaN(Number(value))) return '—'
  return `${Number(value).toFixed(1)}%`
}

function formatGb(value) {
  if (value == null || Number.isNaN(Number(value))) return '—'
  return `${Number(value).toFixed(1)} GB`
}

function formatUsd(value, digits = 4) {
  if (value == null || Number.isNaN(Number(value))) return '—'
  const n = Number(value)
  if (n >= 1) return `$${n.toFixed(2)}`
  return `$${n.toFixed(digits)}`
}

function dayLabel(iso) {
  const [y, m, d] = String(iso || '').split('-').map(Number)
  if (!y || !m || !d) return String(iso || '')
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

function Meter({ label, count, max }) {
  const width = max > 0 && count > 0 ? Math.max(4, (count / max) * 100) : 0
  return (
    <div className="usage-meter">
      <div className="usage-meter__row">
        <span className="usage-meter__label">{label}</span>
        <span className="usage-meter__count">{formatCount(count)}</span>
      </div>
      <div className="usage-meter__track" aria-hidden="true">
        <span className="usage-meter__fill" style={{ width: `${width}%` }} />
      </div>
    </div>
  )
}

function DailyPlot({ series, field, label, tone }) {
  const rows = Array.isArray(series) ? series : []
  const max = rows.reduce((peak, row) => Math.max(peak, Number(row?.[field]) || 0), 0)
  const dense = rows.length > 31
  return (
    <div className={`usage-plot${dense ? ' usage-plot--dense' : ''}`} role="img" aria-label={label}>
      {rows.map((row) => {
        const value = Number(row?.[field]) || 0
        const height = max > 0 && value > 0 ? Math.max(4, (value / max) * 100) : 0
        const title = `${dayLabel(row.date)}: ${formatCount(value)}`
        return (
          <div key={row.date} className="usage-plot__col" title={title}>
            <div className={`usage-plot__bar usage-plot__bar--${tone}`} style={{ height: `${height}%` }} />
            {rows.length <= 14 ? <span className="usage-plot__tick">{dayLabel(row.date).split(' ').pop()}</span> : null}
          </div>
        )
      })}
    </div>
  )
}

function RequestPlot({ series }) {
  const rows = Array.isArray(series) ? series : []
  const max = rows.reduce((peak, row) => Math.max(peak, Number(row?.requests) || 0), 0)
  const dense = rows.length > 31
  return (
    <div className={`usage-plot${dense ? ' usage-plot--dense' : ''}`} role="img" aria-label="Requests per day, split into succeeded and failed">
      {rows.map((row) => {
        const requests = Number(row?.requests) || 0
        const success = Number(row?.success) || 0
        const failure = Number(row?.failure) || 0
        const height = max > 0 && requests > 0 ? Math.max(4, (requests / max) * 100) : 0
        const title = `${dayLabel(row.date)}: ${formatCount(success)} succeeded, ${formatCount(failure)} failed`
        return (
          <div key={row.date} className="usage-plot__col" title={title}>
            <div className="usage-plot__stack" style={{ height: `${height}%` }}>
              {failure > 0 ? <span className="usage-plot__fail" style={{ flex: failure }} /> : null}
              {success > 0 ? <span className="usage-plot__ok" style={{ flex: success }} /> : null}
            </div>
            {rows.length <= 14 ? <span className="usage-plot__tick">{dayLabel(row.date).split(' ').pop()}</span> : null}
          </div>
        )
      })}
    </div>
  )
}

function LiveValue({ value, hint }) {
  return (
    <>
      <p className="usage-stat__value">{value}</p>
      {hint ? <p className="usage-stat__hint">{hint}</p> : null}
    </>
  )
}

export function UsagePage() {
  const [range, setRange] = useState('week')
  const [report, setReport] = useState(null)
  const [allowance, setAllowance] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const requestId = useRef(0)

  useEffect(() => {
    const id = requestId.current + 1
    requestId.current = id
    let cancel = false
    getUsageHistory(range)
      .then((data) => {
        if (cancel || requestId.current !== id) return
        setReport(data)
        setError('')
      })
      .catch((err) => {
        if (cancel || requestId.current !== id) return
        setError(err?.message || 'Could not load usage.')
      })
      .finally(() => {
        if (!cancel && requestId.current === id) setLoading(false)
      })
    getRuntimeSettings()
      .then((rt) => {
        if (cancel) return
        const spend = rt?.spend || {}
        setAllowance({
          max_tokens_per_run: Number(spend.max_tokens_per_run) || 80000,
          warn_tokens: Number(spend.warn_tokens) || 40000,
        })
      })
      .catch(() => {
        if (!cancel) setAllowance(null)
      })
    return () => {
      cancel = true
    }
  }, [range])

  const ranges = report?.ranges?.length ? report.ranges : FALLBACK_RANGES
  const totals = report?.totals || {}
  const resources = report?.resources || {}
  const now = report?.now || {}
  const categories = Array.isArray(report?.categories) ? report.categories : []
  const languages = Array.isArray(report?.languages) ? report.languages : []
  const steps = report?.steps || {}
  const series = Array.isArray(report?.series) ? report.series : []
  const categoryMax = categories.reduce((peak, row) => Math.max(peak, Number(row.count) || 0), 0)
  const languageMax = languages.reduce((peak, row) => Math.max(peak, Number(row.count) || 0), 0)
  const stepMax = (steps.buckets || []).reduce((peak, row) => Math.max(peak, Number(row.count) || 0), 0)
  const difficulty = report?.difficulty || {}
  const difficultyMax = Math.max(Number(difficulty.easy) || 0, Number(difficulty.medium) || 0, Number(difficulty.hard) || 0)
  const gpus = Array.isArray(now.gpus) ? now.gpus : []
  const periodGpus = Array.isArray(resources.gpus) ? resources.gpus : []
  const rangeLabel = report?.label || 'This range'

  return (
    <div className="usage-page">
      <header className="usage-header">
        <div className="usage-header__text">
          <h1 className="usage-title">Usage</h1>
          <p className="usage-subtitle">
            {report?.notes?.daily || 'Turns, tokens, and this computer, kept by calendar day.'}
            {report?.start ? ` ${dayLabel(report.start)} – ${dayLabel(report.end)}.` : ''}
          </p>
        </div>
        <div className="usage-ranges" role="tablist" aria-label="Usage range">
          {ranges.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={range === item.id}
              className={`ui-btn ui-btn--sm usage-range${range === item.id ? ' usage-range--on' : ''}`}
              onClick={() => {
                if (item.id === range) return
                setLoading(true)
                setError('')
                setRange(item.id)
              }}
            >
              {item.label}
            </button>
          ))}
        </div>
      </header>

      {error ? (
        <p className="usage-error" role="alert">
          {error}
        </p>
      ) : null}
      {loading && !report ? <p className="usage-loading">Loading usage…</p> : null}

      <section className="usage-section ui-card" aria-labelledby="usage-live-title">
        <div className="usage-section__head">
          <h2 id="usage-live-title" className="usage-section__title">This computer</h2>
          <span className="ui-chip">{loading ? 'Refreshing' : 'Now'}</span>
        </div>
        <div className="usage-stats">
          <article className="usage-stat">
            <p className="usage-stat__label">CPU</p>
            <LiveValue
              value={formatPct(now.cpu_percent)}
              hint={resources.cpu_percent_avg == null ? 'No samples in this range yet' : `${rangeLabel} avg ${formatPct(resources.cpu_percent_avg)} · max ${formatPct(resources.cpu_percent_max)}`}
            />
          </article>
          <article className="usage-stat">
            <p className="usage-stat__label">Memory</p>
            <LiveValue
              value={formatPct(now.mem_percent)}
              hint={now.mem_total_gb == null ? 'Memory counters are not available here' : `${formatGb(now.mem_used_gb)} of ${formatGb(now.mem_total_gb)}`}
            />
            {resources.mem_percent_avg != null ? (
              <p className="usage-stat__hint">{rangeLabel} avg {formatPct(resources.mem_percent_avg)} · max {formatPct(resources.mem_percent_max)}</p>
            ) : null}
          </article>
          <article className="usage-stat usage-stat--wide">
            <p className="usage-stat__label">GPU</p>
            {gpus.length === 0 ? (
              <LiveValue value="—" hint="No GPU reported" />
            ) : (
              <ul className="usage-gpus">
                {gpus.map((gpu) => {
                  const logged = periodGpus.find((row) => row.name === gpu.name)
                  return (
                    <li key={gpu.name}>
                      <span className="usage-gpus__name">{gpu.name}</span>
                      <span className="usage-gpus__value">{formatPct(gpu.util_percent)}</span>
                      <span className="usage-gpus__meta">
                        {gpu.mem_used_gb != null ? `${formatGb(gpu.mem_used_gb)} of ${formatGb(gpu.mem_total_gb)}` : gpu.mem_total_gb != null ? formatGb(gpu.mem_total_gb) : 'Util not sampled yet'}
                        {logged?.util_avg != null ? ` · ${rangeLabel} avg ${formatPct(logged.util_avg)}` : ''}
                      </span>
                    </li>
                  )
                })}
              </ul>
            )}
          </article>
        </div>
      </section>

      {allowance ? (
        <section className="usage-section ui-card" aria-labelledby="usage-allowance-title">
          <div className="usage-section__head">
            <h2 id="usage-allowance-title" className="usage-section__title">Run allowance</h2>
            <span className="ui-chip">Per turn</span>
          </div>
          <div className="usage-stats">
            <article className="usage-stat">
              <p className="usage-stat__label">Cap</p>
              <p className="usage-stat__value">{formatCount(allowance.max_tokens_per_run)}</p>
              <p className="usage-stat__hint">Max tokens for one agent run (`/effort` or Settings)</p>
            </article>
            <article className="usage-stat">
              <p className="usage-stat__label">Warn at</p>
              <p className="usage-stat__value">{formatCount(allowance.warn_tokens)}</p>
              <p className="usage-stat__hint">Live meter turns caution past this mark</p>
            </article>
            <article className="usage-stat">
              <p className="usage-stat__label">Est. cost at cap</p>
              <p className="usage-stat__value">
                {formatUsd((allowance.max_tokens_per_run * 0.5) / 1_000_000)}
              </p>
              <p className="usage-stat__hint">If the whole allowance were input tokens at $0.50/M</p>
            </article>
          </div>
          <p className="usage-note">
            The run strip shows used / cap and tokens left while a turn is live. Change the cap under Settings → Spend, or
            with `/effort low|medium|high`.
          </p>
        </section>
      ) : null}

      <section className="usage-section ui-card" aria-labelledby="usage-tasks-title">
        <div className="usage-section__head">
          <h2 id="usage-tasks-title" className="usage-section__title">Tasks</h2>
          {report?.logged_days != null ? <span className="ui-chip">{report.logged_days} days logged</span> : null}
        </div>
        <div className="usage-stats">
          <article className="usage-stat">
            <p className="usage-stat__label">Requests</p>
            <p className="usage-stat__value">{formatCount(totals.requests)}</p>
            <p className="usage-stat__hint">Agent turns in this range</p>
          </article>
          <article className="usage-stat">
            <p className="usage-stat__label">Succeeded</p>
            <p className="usage-stat__value">{formatCount(totals.success)}</p>
            <p className="usage-stat__hint">{totals.success_rate == null ? 'No turns yet' : `${formatPct(totals.success_rate)} of turns`}</p>
          </article>
          <article className="usage-stat">
            <p className="usage-stat__label">Failed</p>
            <p className="usage-stat__value">{formatCount(totals.failure)}</p>
            <p className="usage-stat__hint">Turns that ended in an error</p>
          </article>
          <article className="usage-stat">
            <p className="usage-stat__label">Tokens</p>
            <p className="usage-stat__value">{formatCount(totals.tokens)}</p>
            <p className="usage-stat__hint">In {formatCount(totals.tokens_in)} · out {formatCount(totals.tokens_out)}</p>
          </article>
          <article className="usage-stat">
            <p className="usage-stat__label">Estimated cost</p>
            <p className="usage-stat__value">{formatUsd(totals.cost_usd)}</p>
            <p className="usage-stat__hint">
              {totals.cost_per_request_usd == null
                ? 'No turns yet'
                : `${formatUsd(totals.cost_per_request_usd)} per turn`}
            </p>
          </article>
          <article className="usage-stat">
            <p className="usage-stat__label">Per finished task</p>
            <p className="usage-stat__value">{formatUsd(totals.cost_per_finished_task_usd)}</p>
            <p className="usage-stat__hint">Total estimate ÷ successful turns</p>
          </article>
          <article className="usage-stat">
            <p className="usage-stat__label">Steps</p>
            <p className="usage-stat__value">{steps.avg == null ? '—' : Number(steps.avg).toFixed(1)}</p>
            <p className="usage-stat__hint">{report?.notes?.steps || 'Average steps per task'}</p>
          </article>
          <article className="usage-stat">
            <p className="usage-stat__label">Time</p>
            <p className="usage-stat__value">{totals.duration_avg == null ? '—' : `${Number(totals.duration_avg).toFixed(1)}s`}</p>
            <p className="usage-stat__hint">Average turn length</p>
          </article>
        </div>
        {report?.notes?.tokens ? <p className="usage-note">{report.notes.tokens}</p> : null}
        {report?.notes?.cost ? <p className="usage-note">{report.notes.cost}</p> : null}
      </section>

      <section className="usage-section ui-card" aria-labelledby="usage-days-title">
        <div className="usage-section__head">
          <h2 id="usage-days-title" className="usage-section__title">By day</h2>
          <span className="usage-legend"><span className="usage-legend__ok" /> Succeeded</span>
          <span className="usage-legend"><span className="usage-legend__fail" /> Failed</span>
        </div>
        {series.length === 0 ? (
          <p className="usage-empty">Nothing logged in this range yet.</p>
        ) : (
          <div className="usage-charts">
            <div>
              <p className="usage-chart__label">Requests</p>
              <RequestPlot series={series} />
            </div>
            <div>
              <p className="usage-chart__label">Tokens</p>
              <DailyPlot series={series} field="tokens" label="Tokens per day" tone="tokens" />
            </div>
            <div>
              <p className="usage-chart__label">Estimated cost ($)</p>
              <DailyPlot series={series} field="cost_usd" label="Estimated cost per day" tone="tokens" />
            </div>
          </div>
        )}
      </section>

      <div className="usage-split">
        <section className="usage-section ui-card" aria-labelledby="usage-category-title">
          <div className="usage-section__head">
            <h2 id="usage-category-title" className="usage-section__title">Task category</h2>
          </div>
          <div className="usage-meters">
            {categories.map((row) => (
              <Meter key={row.id} label={row.label} count={row.count} max={categoryMax} />
            ))}
          </div>
        </section>
        <section className="usage-section ui-card" aria-labelledby="usage-difficulty-title">
          <div className="usage-section__head">
            <h2 id="usage-difficulty-title" className="usage-section__title">Difficulty</h2>
          </div>
          <div className="usage-meters">
            <Meter label="Easy" count={difficulty.easy || 0} max={difficultyMax} />
            <Meter label="Medium" count={difficulty.medium || 0} max={difficultyMax} />
            <Meter label="Hard" count={difficulty.hard || 0} max={difficultyMax} />
          </div>
          <p className="usage-note">{report?.notes?.difficulty}</p>
        </section>
      </div>

      <div className="usage-split">
        <section className="usage-section ui-card" aria-labelledby="usage-language-title">
          <div className="usage-section__head">
            <h2 id="usage-language-title" className="usage-section__title">Languages</h2>
          </div>
          {languages.length === 0 ? (
            <p className="usage-empty">{report?.notes?.languages || 'No language named in this range yet.'}</p>
          ) : (
            <>
              <div className="usage-meters">
                {languages.map((row) => (
                  <Meter key={row.id} label={row.label} count={row.count} max={languageMax} />
                ))}
              </div>
              <p className="usage-note">{report?.notes?.languages}</p>
            </>
          )}
        </section>
        <section className="usage-section ui-card" aria-labelledby="usage-steps-title">
          <div className="usage-section__head">
            <h2 id="usage-steps-title" className="usage-section__title">Steps per task</h2>
          </div>
          <div className="usage-meters">
            {(steps.buckets || []).map((row) => (
              <Meter key={row.id} label={row.label} count={row.count} max={stepMax} />
            ))}
          </div>
          <p className="usage-note">
            {steps.tasks ? `${formatCount(steps.total)} steps across ${formatCount(steps.tasks)} tasks.` : 'Steps show up after the next turn.'}
          </p>
        </section>
      </div>
    </div>
  )
}
