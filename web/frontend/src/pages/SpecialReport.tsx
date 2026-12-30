import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { MarkdownRenderer } from '../components/MarkdownRenderer'
import { getSpecialReport } from '../lib/api'
import { formatDateTime } from '../lib/date'
import type { SpecialReport } from '../types'

export function SpecialReportPage() {
  const { id = '' } = useParams()
  return <Article id={id} key={id} />
}

function Article({ id }: { id: string }) {
  const [report, setReport] = useState<SpecialReport | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    getSpecialReport(id).then((value) => {
      if (active) setReport(value)
    }).catch((reason: Error) => {
      if (active) setError(reason.message)
    })
    return () => { active = false }
  }, [id])

  if (error) return <p role="alert">{error}</p>
  if (!report) return <p role="status">Sonderreport wird geladen …</p>
  return (
    <article className="special-report">
      <div className="control-row report-meta">
        <Link to="/archive?tab=reports">Sonderreports</Link>
        <span>Aus dem Chat</span>
        <time dateTime={report.published_at}>{formatDateTime(report.published_at)}</time>
      </div>
      <h1 className="briefing-headline">{report.title}</h1>
      <div className="briefing-copy">
        <div className="briefing-section"><p className="briefing-lead">{report.summary}</p></div>
        <MarkdownRenderer claims={[]} date={report.published_at} markdown={report.markdown} restricted />
      </div>
    </article>
  )
}
