import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { ReportView } from '../components/ReportView'
import { ApiError, getLatestBriefing, getSpecialReports, getStatus, queuePipelineRun } from '../lib/api'
import { formatDateTime, formatReadableDate, todayInBerlin } from '../lib/date'
import type { BriefingResponse, PipelineJob, SpecialReportLink, StatusResponse } from '../types'

const states: Record<PipelineJob['status'], string> = {
  queued: 'In Warteschlange',
  running: 'In Bearbeitung',
  completed: 'Lauf abgeschlossen',
  failed: 'Lauf fehlgeschlagen',
}

const morningStates = {
  waiting: 'Wartet auf Veröffentlichung',
  published: 'Veröffentlicht',
  late: 'Verspätet veröffentlicht',
  failed: 'Fehlgeschlagen',
} as const

export function Home() {
  const [special, setSpecial] = useState<SpecialReportLink>()
  const [briefing, setBriefing] = useState<BriefingResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [queueError, setQueueError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [status, setStatus] = useState<StatusResponse | null>(null)
  const [queued, setQueued] = useState<PipelineJob | null>(null)

  useEffect(() => {
    let active = true
    async function refresh() {
      try {
        const result = await getStatus()
        if (active) setStatus(result)
      } catch {
        // A transient status error should not block the report.
      }
    }
    void refresh()
    const timer = window.setInterval(refresh, 4000)
    return () => { active = false; window.clearInterval(timer) }
  }, [])

  const lastRunAt = status?.pipeline.last_run_at

  useEffect(() => {
    let active = true
    getSpecialReports(1).then(([latest]) => {
      if (active) setSpecial(latest)
    }).catch(() => { /* Keep the daily report available independently. */ })
    getLatestBriefing().then((payload) => {
      if (!active) return
      setBriefing(payload)
      setLoadError('')
    }).catch((error: Error) => {
      if (active && !(error instanceof ApiError && error.status === 404)) setLoadError(error.message)
    }).finally(() => {
      if (active) setLoading(false)
    })
    return () => { active = false }
  }, [lastRunAt])

  async function runReport() {
    setSubmitting(true)
    setQueueError('')
    try {
      const payload = await queuePipelineRun(todayInBerlin())
      setQueued(payload.job)
    } catch (error) {
      setQueueError(error instanceof Error ? error.message : 'Der Lauf konnte nicht eingereiht werden.')
    } finally {
      setSubmitting(false)
    }
  }

  const recent = status?.manual_runs.latest ?? null
  const job = queued && (!recent || queued.created_at > recent.created_at) ? queued : recent
  const morning = status?.morning_run
  const busy = job?.status === 'queued' || job?.status === 'running'

  return (
    <>
      <div className="report-run control-row">
        <button className="control-button" disabled={submitting || busy} onClick={runReport} type="button">
          Daily Report erstellen
        </button>
        <span className="minor-text" role="status">{job ? states[job.status] : status?.pipeline.worker_running ? 'Worker bereit' : ''}</span>
        {status && !status.pipeline.worker_running && busy ? <span className="minor-text">Wartet auf den Worker.</span> : null}
        {job?.error || queueError ? <p role="alert">{queueError || job?.error}</p> : null}
      </div>
      {morning ? (
        <p className="minor-text" role={morning.status === 'failed' || morning.status === 'late' ? 'alert' : 'status'}>
          <strong>05:00-Lauf · {formatReadableDate(morning.date)}</strong>
          {' · '}{morningStates[morning.status]}
          {morning.finished_at && morning.version ? ` · ${formatDateTime(morning.finished_at)}` : ''}
          {morning.version ? <> · <Link to={`/briefing/${morning.date}?version=${morning.version}`}>Ausgabe öffnen</Link></> : null}
          {morning.error ? ` · ${morning.error}` : ''}
        </p>
      ) : null}
      {special ? (
        <aside className="special-link">
          <strong>Sonderreport · {formatDateTime(special.published_at)}</strong>
          <Link to={`/reports/${special.id}`}>{special.title}</Link>
          <Link to="/archive?tab=reports">Alle Sonderreports</Link>
        </aside>
      ) : null}
      {loadError ? <p role="alert">{loadError}</p> : null}
      {briefing ? <ReportView briefing={briefing} key={`${briefing.date}-${briefing.edition?.version}`} /> : (
        <section>
          <h1 className="page-heading">Daily Report</h1>
          {loading ? <p role="status">Ausgabe wird geladen …</p> : (
            <>
              <p>Es wurde noch kein Daily Report veröffentlicht.</p>
              <Link className="control-link" to="/settings">Quellen einrichten</Link>
            </>
          )}
        </section>
      )}
    </>
  )
}
