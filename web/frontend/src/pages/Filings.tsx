import { ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react'
import { useDeferredValue, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'

import { getFilingPortfolio, getFilings, getFilingTrades, getPendingFilings } from '../lib/api'
import { formatDateTime, formatReadableDate } from '../lib/date'
import type { FilingManager, FilingPortfolio, FilingSource, FilingTrades, FilingsOverview } from '../types'
import './filings.css'

const pageSize = 25
const number = new Intl.NumberFormat('de-DE')
const usd = new Intl.NumberFormat('de-DE', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 })
const billions = new Intl.NumberFormat('de-DE', { maximumFractionDigits: 1 })
const signed = new Intl.NumberFormat('de-DE', { signDisplay: 'exceptZero' })
const sourceNames = { sec: 'SEC EDGAR', house: 'Repräsentantenhaus', senate: 'Senat' }
const statuses = { ready: 'Aktuell', waiting: 'Ausstehend', partial: 'Teilweise verfügbar', unavailable: 'Abruf gestört' }
const movements = {
  new: 'Neu gemeldet', increased: 'Aufgestockt', reduced: 'Reduziert',
  absent: 'Nicht mehr gemeldet', unchanged: 'Unverändert', unknown: 'Offen',
}
const actions = { purchase: 'Kauf', sale: 'Verkauf', exchange: 'Tausch', other: 'Sonstiges' }
const portraits = import.meta.glob<string>('../assets/investors/*.webp', { eager: true, import: 'default', query: '?url' })

function quarter(day: string): string {
  return `Q${Math.ceil(Number(day.slice(5, 7)) / 3)} ${day.slice(0, 4)}`
}

function billionsUSD(value: number) {
  return `${billions.format(value / 1e9)} Mrd. USD`
}

function useRequest<T>(get: (signal: AbortSignal) => Promise<T>, key: string) {
  const [result, setResult] = useState<{ key: string; data?: T; error?: string }>()
  useEffect(() => {
    const controller = new AbortController()
    get(controller.signal).then(
      (data) => { if (!controller.signal.aborted) setResult({ key, data }) },
      (error: unknown) => {
        if (!controller.signal.aborted) {
          setResult({ key, error: error instanceof Error ? error.message : 'Abruf fehlgeschlagen.' })
        }
      },
    )
    return () => controller.abort()
  // The serialized query is the request identity.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  return result?.key === key ? result : undefined
}

function Pagination({ offset, total, onChange }: { offset: number; total: number; onChange: (value: number) => void }) {
  if (total <= pageSize && !offset) return null
  return (
    <div className="filings-pagination" aria-label="Seitennavigation">
      <span className="minor-text">{offset + 1}–{Math.min(offset + pageSize, total)} von {number.format(total)}</span>
      <div className="control-row">
        <button className="control-button" type="button" disabled={!offset} onClick={() => onChange(offset - pageSize)}>Zurück</button>
        <button className="control-button" type="button" disabled={offset + pageSize >= total} onClick={() => onChange(offset + pageSize)}>Weiter</button>
      </div>
    </div>
  )
}

function SourceCoverage({ sources }: { sources: FilingSource[] }) {
  return (
    <details className="filings-coverage">
      <summary>
        Quellenstand
        <span className="minor-text">{sources.map((source) => `${sourceNames[source.name]} · ${statuses[source.status]}`).join(' / ')}</span>
      </summary>
      <dl>
        {sources.map((source) => (
          <div key={source.name}>
            <dt>{sourceNames[source.name]}</dt>
            <dd>{source.detail}{source.successful ? ` · Stand ${formatDateTime(source.successful)}` : ''}</dd>
          </div>
        ))}
      </dl>
    </details>
  )
}

function PortfolioView({ manager }: { manager: FilingManager }) {
  const [period, setPeriod] = useState('')
  const [search, setSearch] = useState('')
  const [movement, setMovement] = useState('all')
  const [instrument, setInstrument] = useState('all')
  const [offset, setOffset] = useState(0)
  const [periods, setPeriods] = useState<string[]>([])
  const deferredSearch = useDeferredValue(search)
  const query = new URLSearchParams({ q: deferredSearch, movement, instrument, offset: String(offset) })
  if (period) query.set('quarter', period)
  const result = useRequest((signal) => getFilingPortfolio(manager.cik, query, signal), `${manager.cik}?${query}`)
  const portfolio = result?.data
  useEffect(() => {
    if (portfolio) setPeriods(portfolio.periods)
  }, [portfolio])

  function reset(update: (value: string) => void, value: string) {
    update(value)
    setOffset(0)
  }

  return (
    <section className="filings-detail" aria-labelledby="manager-heading">
      <div className="filing-detail-heading">
        <div>
          <h2 id="manager-heading">{manager.name}</h2>
          {portfolio ? (
            <p className="minor-text">{manager.investor ? `${manager.investor} · ` : ''}{quarter(portfolio.period)} · Eingereicht {formatReadableDate(portfolio.filed)}</p>
          ) : <p className="minor-text">{manager.investor ? `${manager.investor} · ` : ''}SEC EDGAR · 13F</p>}
        </div>
        {portfolio ? (
          <div className="filings-reported-value">
            <strong className="data-value">{billionsUSD(portfolio.value)}</strong>
            <span className="minor-text">Gemeldeter Bestandswert</span>
          </div>
        ) : null}
      </div>
      <div className="filings-filters">
        <label className="filings-search">Wertpapier
          <input onChange={(event) => reset(setSearch, event.target.value)} placeholder="Name oder CUSIP" type="search" value={search} maxLength={120} />
        </label>
        <label>Quartal
          <select value={period} onChange={(event) => reset(setPeriod, event.target.value)}>
            <option value="">Jüngstes Quartal</option>
            {periods.map((day) => <option key={day} value={day}>{quarter(day)}</option>)}
          </select>
        </label>
        <label>Bestand
          <select value={movement} onChange={(event) => reset(setMovement, event.target.value)}>
            <option value="all">Alle Positionen</option>
            <option value="changes">Alle Änderungen</option>
            <option value="new">Neu gemeldet</option>
            <option value="increased">Aufgestockt</option>
            <option value="reduced">Reduziert</option>
            <option value="absent">Nicht mehr gemeldet</option>
          </select>
        </label>
        <label>Instrument
          <select value={instrument} onChange={(event) => reset(setInstrument, event.target.value)}>
            <option value="all">Alle</option>
            <option value="shares">Aktien & Fondsanteile</option>
            <option value="options">Optionen</option>
            <option value="other">Sonstige</option>
          </select>
        </label>
      </div>
      {result?.error ? <p role="alert" className="filings-state">{result.error}</p> : null}
      {!result ? <p role="status" className="filings-state">Bestände werden geladen …</p> : null}
      {portfolio ? <PortfolioTable portfolio={portfolio} offset={offset} onChange={setOffset} /> : null}
    </section>
  )
}

function PortfolioTable({ portfolio, offset, onChange }: { portfolio: FilingPortfolio; offset: number; onChange: (value: number) => void }) {
  return (
    <>
      {portfolio.positions.length ? (
        <div className="filings-table-wrap" role="region" aria-label="Gemeldete Bestände" tabIndex={0}>
          <table className="filings-table">
            <thead>
              <tr><th scope="col">Wertpapier</th><th scope="col">Bestand</th><th scope="col">Zum Vorquartal</th><th scope="col">Marktwert</th></tr>
            </thead>
            <tbody>
              {portfolio.positions.map((position) => (
                <tr key={`${position.cusip}:${position.security_class}:${position.unit}:${position.option}`}>
                  <th scope="row">{position.issuer}
                    <small>{position.security_class}{position.option && ` · ${position.option}`} · {position.cusip}</small>
                  </th>
                  <td className="filings-number">{number.format(position.quantity)}{position.unit === 'PRN' ? ' Nennwert' : ''}</td>
                  <td className="filings-number" data-movement={position.movement}>
                    {position.change === null ? '–' : signed.format(position.change)}
                    <small>{movements[position.movement]}</small>
                  </td>
                  <td className="filings-number">{usd.format(position.value)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="filings-state">Keine Positionen für diese Filter.</p>}
      <Pagination total={portfolio.total} offset={offset} onChange={onChange} />
      <div className="filings-footnote">
        <p className="minor-text">
          {portfolio.previous_period
            ? `Gemeldete Bestandsänderung gegenüber ${quarter(portfolio.previous_period)}.`
            : 'Für das Vorquartal liegt keine vergleichbare Meldung vor.'}
          {portfolio.combination ? ' Teile des Bestands werden in anderen Filings gemeldet.' : ''}
        </p>
        <div className="control-row">
          {portfolio.links.map((link, index) => (
            <a key={link} href={link} rel="noreferrer" target="_blank">{index ? `13F-Nachmeldung ${index}` : 'Original-13F'}</a>
          ))}
          {portfolio.previous_links.map((link, index) => (
            <a key={link} href={link} rel="noreferrer" target="_blank">{index ? `Vorquartal · Nachmeldung ${index}` : 'Vorquartal'}</a>
          ))}
        </div>
      </div>
    </>
  )
}

function InvestorAvatar({ manager }: { manager: FilingManager }) {
  const [imageFailed, setImageFailed] = useState(false)
  const name = manager.investor ?? manager.name
  const initials = name.trim().split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase()
  const portrait = portraits[`../assets/investors/${manager.cik}.webp`]
  return (
    <span className="filings-avatar" aria-hidden="true">
      {initials}
      {portrait && !imageFailed ? (
        <img alt="" src={portrait} width="64" height="64" loading="lazy" decoding="async" onError={() => setImageFailed(true)} />
      ) : null}
    </span>
  )
}

function FeaturedInvestors({ managers, selected, onSelect }: {
  managers: FilingManager[]
  selected: string
  onSelect: (cik: string) => void
}) {
  const listRef = useRef<HTMLUListElement>(null)
  const activeRef = useRef<HTMLButtonElement>(null)
  const [edges, setEdges] = useState({ atStart: true, atEnd: true })

  useEffect(() => {
    const list = listRef.current
    if (!list) return
    const update = () => {
      const atStart = list.scrollLeft < 1
      const atEnd = list.scrollWidth - list.scrollLeft - list.clientWidth < 1
      setEdges((previous) => previous.atStart === atStart && previous.atEnd === atEnd ? previous : { atStart, atEnd })
    }
    const observer = new ResizeObserver(update)
    observer.observe(list)
    list.addEventListener('scroll', update, { passive: true })
    update()
    return () => {
      observer.disconnect()
      list.removeEventListener('scroll', update)
    }
  }, [managers.length])

  useLayoutEffect(() => {
    const list = listRef.current
    const active = activeRef.current
    if (!list || !active) return
    const viewport = list.getBoundingClientRect()
    const button = active.getBoundingClientRect()
    const left = Math.min(0, button.left - viewport.left - 4)
    const right = Math.max(0, button.right - viewport.right + 4)
    if (left || right) list.scrollLeft += left + right
  }, [selected])

  function move(direction: number) {
    const list = listRef.current
    if (!list) return
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    list.scrollBy({ left: direction * list.clientWidth * .8, behavior: reducedMotion ? 'instant' : 'smooth' })
  }

  return (
    <section className="filings-featured" aria-labelledby="featured-investors-title">
      <div className="filings-featured-heading">
        <h2 id="featured-investors-title">Ausgewählte Investoren</h2>
        <div className="filings-featured-controls">
          {Object.keys(portraits).length ? <a href="/licenses/investor-portraits.txt" target="_blank" rel="noreferrer">Bildnachweise</a> : null}
          <button type="button" aria-label="Vorherige Investoren" aria-controls="featured-investors-list" disabled={edges.atStart} onClick={() => move(-1)}>
            <ChevronLeft size={20} aria-hidden="true" />
          </button>
          <button type="button" aria-label="Weitere Investoren" aria-controls="featured-investors-list" disabled={edges.atEnd} onClick={() => move(1)}>
            <ChevronRight size={20} aria-hidden="true" />
          </button>
        </div>
      </div>
      <ul id="featured-investors-list" className="filings-featured-list" ref={listRef}>
        {managers.map((manager) => {
          const current = manager.cik === selected
          return (
            <li key={manager.cik}>
              <button type="button" ref={current ? activeRef : undefined} aria-pressed={current}
                aria-label={`${manager.investor} – ${manager.name}`} title={manager.name} onClick={() => onSelect(manager.cik)}>
                <InvestorAvatar manager={manager} />
                <span>{manager.investor}</span>
              </button>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

function Managers({ managers, selected, onSelect }: {
  managers: FilingManager[]
  selected: string
  onSelect: (cik: string) => void
}) {
  const [query, setQuery] = useState('')
  const [expanded, setExpanded] = useState(false)
  const listRef = useRef<HTMLOListElement>(null)
  const activeRef = useRef<HTMLButtonElement>(null)
  const toggleRef = useRef<HTMLButtonElement>(null)
  const active = managers.find((manager) => manager.cik === selected) ?? managers[0]
  const activeCik = active?.cik
  const search = query.trim().toLowerCase()
  const ranked = managers.filter((manager) => manager.rank !== null)
  const featured = managers.filter((manager) => manager.investor)
  const shown = search
    ? managers.filter((manager) => `${manager.name} ${manager.investor ?? ''}`.toLowerCase().includes(search))
    : active?.rank === null ? [active, ...ranked] : ranked

  useLayoutEffect(() => {
    const list = listRef.current
    const button = activeRef.current
    if (!list?.clientHeight || !button) return
    const viewport = list.getBoundingClientRect()
    const row = button.getBoundingClientRect()
    if (row.top < viewport.top || row.bottom > viewport.bottom) {
      list.scrollTop += row.top - viewport.top - (list.clientHeight - row.height) / 2
    }
  }, [activeCik, expanded, search])

  function selectManager(cik: string) {
    if (expanded) toggleRef.current?.focus({ preventScroll: true })
    setExpanded(false)
    onSelect(cik)
  }

  function selectFeatured(cik: string) {
    setQuery('')
    setExpanded(false)
    onSelect(cik)
  }

  if (!active) return <p className="filings-state">Die SEC-Rangliste erscheint nach dem ersten Import.</p>
  return (
    <>
      {featured.length ? <FeaturedInvestors managers={featured} selected={active.cik} onSelect={selectFeatured} /> : null}
      <div className="filings-workspace">
        <aside className="filings-manager-panel" aria-label="Investmentmanager" data-expanded={expanded}>
          <button ref={toggleRef} className="filings-manager-toggle" type="button" aria-expanded={expanded} aria-controls="filings-manager-content"
            aria-label={`Manager wechseln – ${active.name}`} onClick={() => setExpanded(!expanded)}>
            <span>{active.name}</span><ChevronDown size={20} aria-hidden="true" />
          </button>
          <div id="filings-manager-content" className="filings-manager-content">
            <h2>Top {ranked.length} Manager</h2>
            <p className="minor-text">Nach 13F-Bestandswert · {quarter((ranked[0] ?? active).period)}</p>
            <label>Investor oder Manager suchen
              <input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Name oder Gesellschaft" />
            </label>
            <ol ref={listRef} className="filings-manager-list" aria-label="Manager nach 13F-Bestandswert">
              {shown.map((manager) => (
                <li key={manager.cik}>
                  <button type="button" ref={active.cik === manager.cik ? activeRef : undefined}
                    aria-pressed={active.cik === manager.cik} onClick={() => selectManager(manager.cik)}>
                    <span className="filings-rank data-value">{manager.rank}</span>
                    <span><strong>{manager.name}</strong><small>{manager.investor ? `${manager.investor} · ` : ''}{billionsUSD(manager.value)}</small></span>
                  </button>
                </li>
              ))}
            </ol>
            {shown.length === 0 ? <p className="minor-text">Keine passenden Manager.</p> : null}
          </div>
        </aside>
        <PortfolioView key={active.cik} manager={active} />
      </div>
    </>
  )
}

function Congress() {
  const [chamber, setChamber] = useState('')
  const [action, setAction] = useState('purchase')
  const [search, setSearch] = useState('')
  const [instrument, setInstrument] = useState('stocks')
  const [offset, setOffset] = useState(0)
  const deferredSearch = useDeferredValue(search)
  const query = new URLSearchParams({ q: deferredSearch, offset: String(offset) })
  if (chamber) query.set('chamber', chamber)
  if (action) query.set('action', action)
  if (instrument === 'stocks') query.set('stocks_only', 'true')
  const result = useRequest<FilingTrades>((signal) => getFilingTrades(query, signal), query.toString())
  const rows = result?.data

  function reset(update: (value: string) => void, value: string) {
    update(value)
    setOffset(0)
  }

  return (
    <section className="filings-congress" aria-labelledby="congress-heading">
      <div className="filing-detail-heading"><h2 id="congress-heading">Gemeldete Geschäfte</h2></div>
      <div className="filings-filters">
        <label className="filings-search">Wertpapier oder Person
          <input placeholder="Kürzel, Aktienname oder Person" type="search" value={search} maxLength={120}
            onChange={(event) => reset(setSearch, event.target.value)} />
        </label>
        <label>Kammer
          <select value={chamber} onChange={(event) => reset(setChamber, event.target.value)}>
            <option value="">Beide</option>
            <option value="house">US House</option>
            <option value="senate">Senat</option>
          </select>
        </label>
        <label>Geschäft
          <select value={action} onChange={(event) => reset(setAction, event.target.value)}>
            <option value="purchase">Käufe</option>
            <option value="sale">Verkäufe</option>
            <option value="exchange">Tauschgeschäfte</option>
            <option value="">Alle Geschäfte</option>
          </select>
        </label>
        <label>Instrument
          <select value={instrument} onChange={(event) => reset(setInstrument, event.target.value)}>
            <option value="stocks">Aktien</option>
            <option value="all">Alle Wertpapiere</option>
          </select>
        </label>
      </div>
      {!result ? <p role="status" className="filings-state">Transaktionen werden geladen …</p> : null}
      {result?.error ? <p role="alert" className="filings-state">{result.error}</p> : null}
      {rows?.trades.length ? (
        <>
          <div className="filings-table-wrap" role="region" aria-label="Kongressgeschäfte" tabIndex={0}>
            <table className="filings-table filings-trades-table">
              <thead><tr><th scope="col">Wertpapier</th><th scope="col">Gemeldet von</th><th scope="col">Geschäft</th><th scope="col">Betragsspanne</th><th scope="col">Einreichung</th></tr></thead>
              <tbody>
                {rows.trades.map((trade) => (
                  <tr key={`${trade.url}:${trade.line}`}>
                    <th scope="row">
                      {trade.ticker ? (
                        <button className="briefing-source-link filings-ticker" type="button" onClick={() => reset(setSearch, trade.ticker ?? '')}>
                          {trade.ticker}
                        </button>
                      ) : null}
                      {trade.ticker ? <small>{trade.asset}</small> : trade.asset}
                    </th>
                    <td data-label="Gemeldet von">
                      {trade.person}
                      <small>{sourceNames[trade.chamber]}{trade.district ? ` · ${trade.district}` : ''}</small>
                      <small>Eigentümer · {trade.owner}</small>
                    </td>
                    <td data-label="Geschäft" data-movement={trade.action === 'purchase' ? 'increased' : trade.action === 'sale' ? 'reduced' : undefined}>
                      {actions[trade.action]}<small>{formatReadableDate(trade.traded)}</small>
                    </td>
                    <td className="filings-number" data-label="Betragsspanne">{trade.amount}</td>
                    <td data-label="Einreichung">
                      {formatReadableDate(trade.filed)}
                      <small><a href={trade.url} rel="noreferrer" target="_blank">Original{trade.page ? ` · S. ${trade.page}` : ''}</a></small>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination total={rows.total} offset={offset} onChange={setOffset} />
        </>
      ) : rows ? <p className="filings-state">Keine erfassten Geschäfte für diese Filter. Der Quellenstand zeigt die verfügbare Abdeckung.</p> : null}
      <PendingReports />
    </section>
  )
}

function PendingReports() {
  const [open, setOpen] = useState(false)
  return (
    <details className="filings-coverage" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Originalberichte zur Sichtprüfung</summary>
      {open ? <PendingReportList /> : null}
    </details>
  )
}

function PendingReportList() {
  const [offset, setOffset] = useState(0)
  const result = useRequest((signal) => getPendingFilings(offset, signal), String(offset))
  if (result?.error) return <p role="alert">{result.error}</p>
  if (!result) return <p role="status">Originalberichte werden geladen …</p>
  const entries = result.data ?? []
  return (
    <>
      {entries.length ? <ul>{entries.map((entry) => (
        <li key={entry.url}><a href={entry.url} rel="noreferrer" target="_blank">Originalbericht vom {formatReadableDate(entry.filed)}</a></li>
      ))}</ul> : <p>Keine weiteren Originalberichte zur Sichtprüfung.</p>}
      <div className="control-row">
        {offset > 0 ? <button type="button" className="control-button" onClick={() => setOffset(offset - pageSize)}>Zurück</button> : null}
        {entries.length === pageSize ? <button type="button" className="control-button" onClick={() => setOffset(offset + pageSize)}>Weiter</button> : null}
      </div>
    </>
  )
}

export function FilingsPage() {
  const [params, setParams] = useSearchParams()
  const [retry, setRetry] = useState(0)
  const congress = params.get('ansicht') === 'kongress'
  const manager = params.get('manager') ?? ''
  const result = useRequest<FilingsOverview>(getFilings, String(retry))

  return (
    <div className="filings-page">
      <header className="filings-header">
        <h1 className="page-heading">Filings-Tracker</h1>
        <p className="page-lead">Quartalsbestände der größten 13F-Manager und gemeldete Wertpapiergeschäfte im US-Kongress.</p>
      </header>
      <nav className="filings-tabs" aria-label="Ansicht">
        <button type="button" aria-current={!congress ? 'page' : undefined} onClick={() => setParams(manager ? { manager } : {})}>Manager-Portfolios</button>
        <button type="button" aria-current={congress ? 'page' : undefined} onClick={() => setParams({ ansicht: 'kongress', ...(manager ? { manager } : {}) })}>Kongressgeschäfte</button>
      </nav>
      {!result ? <p role="status" className="filings-state">Quellenstand wird geladen …</p> : null}
      {result?.error ? <div role="alert" className="filings-state">{result.error}{' '}
        <button type="button" className="control-button" onClick={() => setRetry(retry + 1)}>Erneut laden</button>
      </div> : null}
      {result?.data ? <SourceCoverage sources={result.data.sources} /> : null}
      {congress ? <Congress /> : result?.data ? (
        <Managers managers={result.data.managers} selected={manager} onSelect={(cik) => setParams({ manager: cik })} />
      ) : null}
    </div>
  )
}
