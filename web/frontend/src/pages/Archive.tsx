import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { getBriefings, getClaimsIndex, getSpecialReports } from '../lib/api'
import { formatDateTime } from '../lib/date'
import type { BriefingMetadata, ClaimListItem, SpecialReportLink } from '../types'

export function Archive() {
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab')
  const activeTab = tab === 'claims' || tab === 'reports' ? tab : 'articles'
  const [reports, setReports] = useState<SpecialReportLink[]>([])
  const [reportsError, setReportsError] = useState('')
  const [briefings, setBriefings] = useState<BriefingMetadata[]>([])
  const [claims, setClaims] = useState<ClaimListItem[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    getSpecialReports().then(setReports).catch((reason: Error) => setReportsError(reason.message))
    Promise.all([getBriefings(), getClaimsIndex()])
      .then(([briefingItems, claimItems]) => {
        setBriefings(briefingItems)
        setClaims(claimItems)
      })
      .catch((loadError) => {
        setError(loadError instanceof Error ? loadError.message : 'Unable to load archive.')
      })
  }, [])

  const visibleClaims = useMemo(
    () => claims.filter((item) => item.status === 'completed' || item.status === 'queued' || item.status === 'researching'),
    [claims],
  )

  const activeError = activeTab === 'reports' ? reportsError : error

  return (
    <section>
      <h1 className="page-heading">Archiv</h1>
      <div className="archive-tabs" role="tablist" aria-label="Archivansichten">
        <button
          aria-selected={activeTab === 'articles'}
          className={`archive-tab ${activeTab === 'articles' ? 'archive-tab--active' : ''}`}
          onClick={() => setParams({})}
          role="tab"
          type="button"
        >
          Ausgaben
        </button>
        <button
          aria-selected={activeTab === 'reports'}
          className={`archive-tab ${activeTab === 'reports' ? 'archive-tab--active' : ''}`}
          onClick={() => setParams({ tab: 'reports' })}
          role="tab"
          type="button"
        >
          Sonderreports
        </button>
        <button
          aria-selected={activeTab === 'claims'}
          className={`archive-tab ${activeTab === 'claims' ? 'archive-tab--active' : ''}`}
          onClick={() => setParams({ tab: 'claims' })}
          role="tab"
          type="button"
        >
          Recherchen
        </button>
      </div>
      <div className="archive-list">
        {activeError ? <p role="alert">{activeError}</p> : null}
        {activeTab === 'reports' ? reports.map((item) => (
          <article className="archive-item" key={item.id}>
            <time className="archive-item__date" dateTime={item.published_at}>{formatDateTime(item.published_at)}</time>
            <div className="archive-item__body">
              <Link className="archive-item__title" to={`/reports/${item.id}`}>{item.title}</Link>
              <p className="archive-item__summary">{item.summary}</p>
            </div>
          </article>
        )) : activeTab === 'articles'
          ? briefings.map((item) => (
              <article className="archive-item" key={item.date}>
                <div className="archive-item__date">{item.date}</div>
                <div className="archive-item__body">
                  <Link className="archive-item__title" to={`/briefing/${item.date}`}>
                    {item.title}
                  </Link>
                  <p className="archive-item__summary">{item.summary}</p>
                </div>
                <div className="archive-item__claims">{item.claim_count > 0 ? `${item.claim_count} Aussagen` : null}</div>
              </article>
            ))
          : visibleClaims.map((item) => (
              <article className="archive-item archive-item--claim" key={`${item.date}-${item.id}`}>
                <div className="archive-item__date">{item.date}</div>
                <div className="archive-item__body">
                  <Link className="archive-item__title" state={{ from: '/archive' }} to={`/claim/${item.date}/${item.id}`}>
                    {item.text}
                  </Link>
                  <p className="archive-item__summary">
                    {item.speaker} · {item.source_title}
                  </p>
                </div>
                <div className="archive-item__claims">{item.status === 'completed' ? 'abgeschlossen' : 'in Arbeit'}</div>
              </article>
            ))}
        {activeTab === 'reports' && !activeError && reports.length === 0 ? (
          <p className="empty-state">Noch keine Sonderreports aus dem Chat veröffentlicht.</p>
        ) : null}
        {activeTab === 'articles' && briefings.length === 0 ? <p className="empty-state">Es sind noch keine Ausgaben vorhanden.</p> : null}
        {activeTab === 'claims' && visibleClaims.length === 0 ? (
          <p className="empty-state">Es sind noch keine Recherchen vorhanden.</p>
        ) : null}
      </div>
    </section>
  )
}
