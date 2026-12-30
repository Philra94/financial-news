import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { getSources } from '../lib/api'
import type { SourceStatus } from '../types'

export function SourcesPage() {
  const [data, setData] = useState<SourceStatus | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    getSources().then(setData).catch((reason: Error) => setError(reason.message))
  }, [])

  const sources = data ? [
    { name: 'YouTube', configured: data.youtube_configured, description: 'Videos der konfigurierten Kanäle. Standardmäßig erzeugt der Worker die Transkripte lokal mit Whisper.' },
    { name: 'Trade Republic', configured: data.trade_republic_configured, description: 'Öffentliche LSX-Kurse für die Aktien im Fokus. Der Kurskatalog löst die Börsenkürzel ohne Anmeldung auf. Hinterlegte ISINs können bei der Zuordnung helfen.' },
    { name: 'Capital IQ', configured: data.capital_iq_configured, description: 'Fundamentaldaten über den lizenzierten S&P-API-Zugang.' },
    { name: 'Redaktion', title: data.model, configured: data.summarizer_configured, description: 'Codex erstellt die belegten Einordnungen des Daily Reports mit hoher Denkstufe.' },
  ] : []

  return (
    <section aria-labelledby="sources-title">
      <h1 className="page-heading" id="sources-title">Zugänge</h1>
      {error ? <p role="alert">{error}</p> : null}
      {!data && !error ? <p>Zugänge werden geladen …</p> : null}
      {data?.last_edition_date ? <p className="minor-text">Letzte Ausgabe vom {data.last_edition_date}</p> : null}
      <ul className="source-list">
        {sources.map(({ name, title, configured, description }) => (
          <li key={name}>
            <h2>{title ?? name}</h2>
            <p>{description}</p>
            <p className="minor-text">{configured ? 'Konfiguriert' : name === 'Redaktion' && data?.summarizer_cli_available
              ? 'Codex vorhanden · ChatGPT-Anmeldung fehlt oder ist ungeprüft' : 'Einrichtung fehlt'}</p>
            {data?.last_events[name] ? <p>{data.last_events[name]}</p> : null}
            {name === 'Trade Republic' ? (
              <a href="https://app.traderepublic.com/browse/stock?jurisdiction=DE" rel="noreferrer" target="_blank">Öffentlichen Kurskatalog öffnen</a>
            ) : null}
          </li>
        ))}
      </ul>
      <Link className="control-link" to="/settings">Einstellungen öffnen</Link>
    </section>
  )
}
