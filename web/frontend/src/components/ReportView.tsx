import { Fragment, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { formatDateTime, formatReadableDate, formatTimestamp } from '../lib/date'
import type { BriefingResponse, EditionChart, EditionLink, SourceEvidence, StockFocus } from '../types'
import { MarkdownRenderer } from './MarkdownRenderer'

const quoteClock = new Intl.DateTimeFormat('de-DE', {
  timeZone: 'Europe/Berlin', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', timeZoneName: 'short',
})

const editionClock = new Intl.DateTimeFormat('de-DE', {
  timeZone: 'Europe/Berlin', hour: '2-digit', minute: '2-digit',
})

function editionLabel(link: EditionLink): string {
  if (link.title) return link.title
  if (link.kind === 'morning') return 'Morgenausgabe'
  const time = editionClock.format(new Date(link.time))
  return link.kind === 'supplement' ? `Nachtrag ${time}` : `Ausgabe ${time}`
}

const capitalCoverage = {
  optional: 'Capital IQ optional',
  unavailable: 'Capital IQ unvollständig',
  available: 'Capital IQ verfügbar',
  historical: 'Marktdaten aus dem Archiv',
}

function formatMarketPrice(amount: number, currency: string | null): string {
  const options: Intl.NumberFormatOptions = { maximumFractionDigits: 6 }
  if (currency && /^[A-Z]{3}$/.test(currency)) {
    options.style = 'currency'
    options.currency = currency
  }
  return new Intl.NumberFormat('de-DE', options).format(amount)
}

const historyDate = new Intl.DateTimeFormat('de-DE', {
  day: 'numeric', month: 'short', timeZone: 'Europe/Berlin',
})
const historyPercent = new Intl.NumberFormat('de-DE', {
  style: 'percent', signDisplay: 'exceptZero', maximumFractionDigits: 1,
})
const indexPercent = new Intl.NumberFormat('de-DE', {
  style: 'percent', signDisplay: 'exceptZero', minimumFractionDigits: 2, maximumFractionDigits: 2,
})
const indexPoints = new Intl.NumberFormat('de-DE', {
  minimumFractionDigits: 2, maximumFractionDigits: 2,
})

function QuoteHistory({ source }: { source: SourceEvidence }) {
  const history = source.price_history ?? []
  if (history.length < 2) return null

  const first = history[0]
  const last = history[history.length - 1]
  const prices = history.map(({ close }) => close)
  const low = Math.min(...prices)
  const high = Math.max(...prices)
  const span = high - low
  const firstTime = Date.parse(first.date)
  const lastTime = Date.parse(last.date)
  const elapsed = lastTime - firstTime
  if (!Number.isFinite(elapsed) || elapsed <= 0) return null

  const startLabel = historyDate.format(firstTime)
  const endLabel = historyDate.format(lastTime)
  const delta = historyPercent.format(last.close / first.close - 1)
  const x = (time: number) => 4 + (time - firstTime) / elapsed * 172
  const y = (price: number) => span === 0 ? 20 : 34 - (price - low) / span * 28
  const line = history.map(({ date, close }) => `${x(Date.parse(date))},${y(close)}`).join(' ')

  return (
    <figure className="market-history">
      <div className="market-history-summary">
        <span>{startLabel} bis {endLabel}</span>
        <strong className="data-value">{delta}</strong>
      </div>
      <svg viewBox="0 0 180 40" role="img"
        aria-label={`${source.title}, LSX-Tagesschlusskurse von ${startLabel} bis ${endLabel}, ${delta}`}>
        <line className="market-history-guide" x1="4" x2="176" y1="34" y2="34" />
        <polyline className="market-history-line" points={line} />
        <circle className="market-history-marker" cx={x(lastTime)} cy={y(last.close)} r="2.5" />
      </svg>
      <figcaption className="minor-text">
        LSX-Schlusskurse · {formatMarketPrice(low, source.currency)} bis {formatMarketPrice(high, source.currency)}
      </figcaption>
    </figure>
  )
}

function anchor(evidenceId: string) {
  return `beleg-${evidenceId}`
}

function TranscriptLink({ source }: { source: SourceEvidence }) {
  if (!source.video_id || source.revision_id === null) return null
  const params = new URLSearchParams({ revision: String(source.revision_id) })
  if (source.start_seconds !== null) params.set('t', String(source.start_seconds))
  return (
    <Link className="control-link" to={`/videos/${encodeURIComponent(source.video_id)}?${params}`}>
      {source.start_seconds === null ? 'Transkript öffnen' : `Transkript bei ${formatTimestamp(source.start_seconds)} öffnen`}
    </Link>
  )
}

function EvidenceCard({ source }: { source: SourceEvidence }) {
  const editorial = source.kind === 'video' || source.kind === 'primary' || source.kind === 'analysis'
  return (
    <li id={anchor(source.id)} tabIndex={-1}>
      <h3>{source.title}</h3>
      <p className="minor-text">{source.provider}{source.kind === 'analysis' ? ' · Externe Analyse' : ''}{source.instrument ? ` · ${source.instrument}` : ''}</p>
      {editorial ? <blockquote>{source.excerpt}</blockquote>
        : source.kind === 'quote' && source.bid !== null && source.ask !== null ? (
          <p>Geld <span className="data-value">{formatMarketPrice(source.bid, source.currency)}</span>
            {' · '}Brief <span className="data-value">{formatMarketPrice(source.ask, source.currency)}</span></p>
        ) : <p>{source.excerpt}</p>}
      {source.venue ? <p className="minor-text">{source.venue}</p> : null}
      {source.kind === 'quote' && source.price_history?.length ? (
        <p className="minor-text">Monatsverlauf aus {source.price_history.length} abgeschlossenen Tagesschlusskursen.</p>
      ) : null}
      {source.data_as_of ? (
        <p className="minor-text">
          {editorial ? 'Veröffentlicht' : 'Datenstand'}{' '}
          <span className="data-value">{source.kind === 'index' ? formatReadableDate(source.data_as_of)
            : editorial ? formatDateTime(source.data_as_of)
            : source.source_endpoint ? quoteClock.format(new Date(source.data_as_of)) : source.data_as_of}</span>
        </p>
      ) : null}
      {source.bid_at && source.ask_at && source.bid_at !== source.ask_at ? (
        <p className="minor-text">Geld {quoteClock.format(new Date(source.bid_at))}
          {' · '}Brief {quoteClock.format(new Date(source.ask_at))}</p>
      ) : null}
      {source.source_endpoint ? <p className="minor-text">Kursfeed <code>{source.source_endpoint}</code></p> : null}
      {source.observed_at ? <p className="minor-text">Abgerufen <span className="data-value">{formatDateTime(source.observed_at)}</span></p> : null}
      <div className="control-row">
        <TranscriptLink source={source} />
        <a href={source.url} rel="noreferrer" target="_blank">
          {source.source_endpoint ? 'Kursinformationen des Anbieters' : 'Originalquelle öffnen'}
        </a>
      </div>
    </li>
  )
}

function BriefingCitations({ ids, sources, onSelect }: {
  ids: string[]
  sources: ReadonlyMap<string, SourceEvidence>
  onSelect: (id: string) => void
}) {
  if (ids.length === 0) return null
  return (
    <details className="briefing-citations">
      <summary>{ids.length === 1 ? 'Quelle' : 'Quellen'}</summary>
      <div>
        {ids.map((id) => {
          const source = sources.get(id)
          return source ? (
            <button className="briefing-source-link" key={id} onClick={() => onSelect(id)} type="button"
              title={source.title} data-evidence-id={id}>
              {source.provider}{source.kind === 'index' ? ` · ${source.title}` : ''}
              {source.start_seconds === null ? '' : ` ${formatTimestamp(source.start_seconds)}`}
            </button>
          ) : null
        })}
      </div>
    </details>
  )
}

function IndexCloses({ indices, onSelect }: {
  indices: SourceEvidence[]
  onSelect: (id: string) => void
}) {
  return (
    <section className="index-closes" aria-labelledby="index-closes-title">
      <h2 id="index-closes-title">Leitindizes am letzten Handelstag</h2>
      <table aria-labelledby="index-closes-title">
        <thead>
          <tr><th scope="col">Index</th><th scope="col">Schluss · Punkte</th><th scope="col">Zum Vortag</th></tr>
        </thead>
        <tbody>
          {indices.map((source) => {
            const latest = source.price_history[source.price_history.length - 1]
            if (!latest || source.session_change_percent == null) return null
            return (
              <tr key={source.id}>
                <th scope="row">
                  <button className="briefing-source-link" onClick={() => onSelect(source.id)} type="button"
                    aria-label={`Kursbeleg für ${source.title} öffnen`}>{source.title}</button>
                  <time className="minor-text" dateTime={latest.date}>{historyDate.format(Date.parse(latest.date))}</time>
                </th>
                <td className="data-value">{indexPoints.format(latest.close)}</td>
                <td className="data-value">{indexPercent.format(source.session_change_percent / 100)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
      <p className="minor-text">Jeweils gegenüber dem vorherigen Handelsschluss · Yahoo Finance</p>
    </section>
  )
}

function FocusChart({ chart, onSelect }: { chart: EditionChart; onSelect: (id: string) => void }) {
  const scale = Math.max(...chart.points.map(({ change }) => Math.abs(change)))
  const hasLoss = chart.points.some(({ change }) => change < 0)
  const hasGain = chart.points.some(({ change }) => change > 0)
  const axis = hasLoss ? (hasGain ? 50 : 100) : 0
  const axisStyle = { left: `${axis}%` }

  return (
    <figure className="focus-chart" aria-labelledby="focus-chart-title">
      <h3 id="focus-chart-title">{chart.title}</h3>
      <ul>
        {chart.points.map(({ label, change, evidence_id }) => {
          const width = Math.abs(change) / scale * (hasLoss && hasGain ? 50 : 100)
          return (
            <li key={evidence_id}>
              <button className="briefing-source-link" onClick={() => onSelect(evidence_id)} type="button"
                aria-label={`Kursbeleg für ${label} öffnen`}>{label}</button>
              <span className="focus-chart-track" aria-hidden="true">
                <span className="focus-chart-axis" style={axisStyle} />
                <span className="focus-chart-bar" style={{ left: `${change < 0 ? axis - width : axis}%`, width: `${width}%` }} />
              </span>
              <span className="data-value">{historyPercent.format(change / 100)}</span>
            </li>
          )
        })}
      </ul>
      <figcaption className="minor-text">{chart.caption}</figcaption>
    </figure>
  )
}

function StocksInFocus({ stocks, chart, sources, onSelect }: {
  stocks: StockFocus[]
  chart: EditionChart | null
  sources: Map<string, SourceEvidence>
  onSelect: (id: string) => void
}) {
  return (
    <section className="stock-focus" aria-labelledby="stock-focus-title">
      <h2 id="stock-focus-title">Aktien im Fokus</h2>
      {chart?.points?.length ? <FocusChart chart={chart} onSelect={onSelect} /> : null}
      <ul className="stock-focus-list">
        {stocks.map((stock) => {
          const quote = stock.quote_id ? sources.get(stock.quote_id) : undefined
          return (
            <li key={stock.ticker}>
              <div>
                <h3>{stock.name} <span className="minor-text data-value">{stock.ticker}</span></h3>
                <p>{stock.reason}</p>
                <BriefingCitations ids={stock.evidence_ids} sources={sources} onSelect={onSelect} />
              </div>
              {quote ? (
                <div className="stock-focus-quote">
                  {quote.mid !== null ? (
                    <div>
                      <span className="market-price data-value">{formatMarketPrice(quote.mid, quote.currency)}</span>
                      {' '}<span className="minor-text">Geld-Brief-Mitte</span>
                    </div>
                  ) : null}
                  {quote.data_as_of ? (
                    <p className="minor-text quote-as-of">
                      <time dateTime={quote.data_as_of}>{quoteClock.format(new Date(quote.data_as_of))}</time>
                    </p>
                  ) : null}
                  <QuoteHistory source={quote} />
                  <button className="briefing-source-link" onClick={() => onSelect(quote.id)} type="button">
                    Kursbeleg · LSX
                  </button>
                </div>
              ) : <p className="minor-text">Kein LSX-Kursbeleg verfügbar.</p>}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

export function ReportView({ briefing }: { briefing: BriefingResponse }) {
  const [sourceView, setSourceView] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const [language, setLanguage] = useState(briefing.default_language)
  const edition = briefing.edition
  const sources = new Map(edition?.evidence.map((source) => [source.id, source]))
  const assessments = edition?.items.filter((item) => item.kind === 'assessment') ?? []
  const indices = edition?.evidence.filter((source) => source.kind === 'index') ?? []
  const leadDates = (assessments[0]?.evidence_ids ?? [])
    .map((id) => sources.get(id)?.data_as_of)
    .filter((value): value is string => !!value && Number.isFinite(Date.parse(value)))
    .sort((a, b) => Date.parse(b) - Date.parse(a))
  const leadDate = edition?.headline && leadDates[0]
  const chart = edition?.chart
  const chartIndex = assessments.findIndex((item) => item.evidence_ids.some((id) => chart?.evidence_ids.includes(id)))
  const market = (edition?.items ?? []).flatMap((item) => {
    if (item.kind === 'assessment') return []
    return item.evidence_ids.flatMap((id) => {
      const source = sources.get(id)
      return source ? [source] : []
    })
  })

  function showSource(id: string | null) {
    setSelected(id)
    setSourceView(true)
  }

  useEffect(() => {
    if (sourceView) {
      const evidence = document.getElementById(selected ? anchor(selected) : 'source-log-title')
      evidence?.focus({ preventScroll: true })
      evidence?.scrollIntoView({ block: 'nearest' })
    }
  }, [sourceView, selected])

  const editions = briefing.edition_links ?? []
  const stamp = editions.find((link) => link.version === edition?.version)
  const newestSupplement = editions
    .filter((link) => link.kind === 'supplement' && link.version > (edition?.version ?? 0))
    .sort((a, b) => b.version - a.version)[0]
  const marketProviders = [...new Set((edition?.sentiment?.market?.evidence_ids ?? []).flatMap((id) => {
    const source = sources.get(id)
    return source ? [source.provider] : []
  }))]
  const coverage = edition?.coverage
  const coverageText = coverage ? [
    `${coverage.transcripts}/${coverage.videos} Transkripte`,
    coverage.requested_quotes ? `${coverage.quotes}/${coverage.requested_quotes} Kurse` : null,
    `${coverage.primary} Primärmeldungen`,
    capitalCoverage[coverage.capital_iq],
  ].filter(Boolean).join(' · ') : null

  const figure = chart?.url ? (
    <figure className="briefing-figure" aria-label={chart.title ?? undefined}>
      <img src={chart.url} alt={chart.description} />
      <figcaption className="minor-text">
        {chart.caption}
        <BriefingCitations ids={chart.evidence_ids} sources={sources} onSelect={showSource} />
      </figcaption>
    </figure>
  ) : null

  const archiveLink = (version: number) => `/briefing/${briefing.date}?version=${version}`

  return (
    <article aria-labelledby="report-title">
      <h1 className={edition?.headline ? "briefing-headline" : "page-heading"} id="report-title">{edition?.headline || "Daily Report"}</h1>
      <div className="control-row report-meta">
        <time dateTime={briefing.date}>{formatReadableDate(briefing.date)}</time>
        {edition ? <span>Datenstand {formatDateTime(edition.cutoff)}</span> : null}
        {leadDate ? <span>Jüngster Beleg zur Titelgeschichte {leadDate.length === 10
          ? formatReadableDate(leadDate) : formatDateTime(leadDate)}</span> : null}
        {stamp?.kind === 'morning' || stamp?.kind === 'supplement' ? <strong>{editionLabel(stamp)}</strong> : null}
        {edition?.quality === 'partial' ? <strong>Teilweise Quellenabdeckung</strong> : null}
      </div>
      {coverageText ? <p className="minor-text">{coverageText}</p> : null}
      {newestSupplement ? <p className="minor-text"><Link to={archiveLink(newestSupplement.version)}>{editionLabel(newestSupplement)}</Link></p> : null}
      {edition?.article_markdown ? (
        <MarkdownRenderer claims={briefing.claims} date={briefing.date} markdown={edition.article_markdown} />
      ) : !edition ? (
        <>
          {briefing.available_languages.length > 1 ? (
            <div className="control-row" aria-label="Sprache">
              {briefing.available_languages.map((option) => (
                <button aria-pressed={language === option} className="control-button" key={option} onClick={() => setLanguage(option)} type="button">
                  {option.toUpperCase()}
                </button>
              ))}
            </div>
          ) : null}
          <MarkdownRenderer claims={briefing.claims} date={briefing.date} markdown={briefing.markdowns[language] ?? briefing.markdown} />
        </>
      ) : (
        <>
          {sourceView ? (
            <section aria-labelledby="source-log-title">
              <button className="briefing-source-link" onClick={() => setSourceView(false)} type="button">Zurück zum Briefing</button>
              <h2 id="source-log-title" tabIndex={-1}>Quellenprotokoll</h2>
              <ul className="source-list">
                {edition.evidence.map((source) => <EvidenceCard key={source.id} source={source} />)}
              </ul>
              <details className="run-log">
                <summary>Technischer Laufverlauf</summary>
                <ol>
                  {edition.events.map((event, index) => (
                    <li key={`${event.at}-${index}`}>
                      <time className="data-value" dateTime={event.at}>{formatDateTime(event.at)}</time>
                      {' · '}<strong>{event.stage}</strong>{' · '}{event.message}
                    </li>
                  ))}
                </ol>
              </details>
            </section>
          ) : (
            <div className="briefing-copy">
              {!edition.model && assessments.length > 0 ? <p className="minor-text">Originalauszüge aus Quellen</p> : null}
              {assessments.map((item, index) => (
                <Fragment key={`${index}-${item.evidence_ids[0]}`}>
                  <section className="briefing-section">
                    {item.heading ? <h2>{item.heading}</h2> : null}
                    <p className={edition.headline && index === 0 ? 'briefing-lead' : undefined}>{item.text}</p>
                    <BriefingCitations ids={item.evidence_ids} sources={sources} onSelect={showSource} />
                  </section>
                  {index === 0 && indices.length > 0 ? <IndexCloses indices={indices} onSelect={showSource} /> : null}
                  {index === chartIndex ? figure : null}
                </Fragment>
              ))}
              {edition.filing_items?.length ? (
                <section className="briefing-section" aria-labelledby="briefing-filings-title">
                  <h2 id="briefing-filings-title">Neu gemeldet</h2>
                  {edition.filing_items.map((item) => (
                    <div key={item.evidence_ids.join(':')}>
                      <p>{item.text}</p>
                      <BriefingCitations ids={item.evidence_ids} sources={sources} onSelect={showSource} />
                    </div>
                  ))}
                  <Link to="/filings">Zum Filings-Tracker</Link>
                </section>
              ) : null}
              {chartIndex === -1 ? figure : null}
              {edition.stock_focus?.length ? (
                <StocksInFocus stocks={edition.stock_focus} chart={edition.chart} sources={sources} onSelect={showSource} />
              ) : null}
              <section className="briefing-sentiment" aria-labelledby="briefing-sentiment-title">
                <h2 id="briefing-sentiment-title">Stimmung</h2>
                <div>
                  <h3>{marketProviders.length === 1 ? `Marktstimmung laut ${marketProviders[0]}` : 'Marktstimmung'}</h3>
                  {edition.sentiment?.market ? (
                    <>
                      <p>{edition.sentiment.market.text}</p>
                      <BriefingCitations ids={edition.sentiment.market.evidence_ids} sources={sources} onSelect={showSource} />
                    </>
                  ) : <p className="minor-text">Für diese Ausgabe ist keine belegte Marktstimmung verfügbar.</p>}
                </div>
                {edition.sentiment?.channels.length ? edition.sentiment.channels.map((channel) => (
                  <div key={channel.channel_id}>
                    <h3>{channel.channel_name}</h3>
                    {channel.video_title && channel.video_url && channel.video_published_at ? (
                      <p className="minor-text sentiment-video">
                        <a href={channel.video_url} rel="noreferrer" target="_blank">{channel.video_title}</a>
                        {' · '}<time dateTime={channel.video_published_at}>{formatDateTime(channel.video_published_at)}</time>
                      </p>
                    ) : null}
                    <p className={channel.evidence_ids.length ? undefined : 'minor-text'}>{channel.text}</p>
                    <BriefingCitations ids={channel.evidence_ids} sources={sources} onSelect={showSource} />
                  </div>
                )) : <p className="minor-text">Für diese Ausgabe sind keine Kanalperspektiven erfasst.</p>}
              </section>
              {market.length > 0 ? (
                <section className="briefing-market" aria-labelledby="briefing-market-title">
                  <h2 id="briefing-market-title">Marktstand</h2>
                  <dl>
                    {market.map((source) => (
                      <div key={source.id}>
                        <dt>{source.title}</dt>
                        <dd>
                          {source.mid === null ? source.excerpt : (
                            <>
                              <span className="market-price data-value">{formatMarketPrice(source.mid, source.currency)}</span>
                              <span className="minor-text">Geld-Brief-Mitte</span>
                              {source.data_as_of ? (
                                <p className="minor-text quote-as-of">
                                  Letzte LSX-Quote · <time dateTime={source.data_as_of}>{quoteClock.format(new Date(source.data_as_of))}</time>
                                </p>
                              ) : null}
                              <QuoteHistory source={source} />
                            </>
                          )}
                          <button className="briefing-source-link" onClick={() => showSource(source.id)} type="button">
                            {source.provider}
                          </button>
                        </dd>
                      </div>
                    ))}
                  </dl>
                </section>
              ) : null}
              <button className="briefing-source-link briefing-source-footer" onClick={() => showSource(null)} type="button">
                Quellenprotokoll öffnen
              </button>
            </div>
          )}
        </>
      )}
      {editions.length > 1 || (briefing.has_legacy && editions.length > 0) ? (
        <nav className="control-row edition-versions" aria-label="Ausgaben dieses Tages">
          {editions.map((link) => (
            <Link aria-current={edition?.version === link.version ? 'page' : undefined} key={link.version} to={archiveLink(link.version)}>
              {editionLabel(link)}
            </Link>
          ))}
          {briefing.has_legacy ? <Link aria-current={!edition ? 'page' : undefined} to={archiveLink(0)}>Frühere Ausgabe</Link> : null}
        </nav>
      ) : null}
    </article>
  )
}
