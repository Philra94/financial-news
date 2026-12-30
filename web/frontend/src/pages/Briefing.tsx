import { useEffect, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'

import { ReportView } from '../components/ReportView'
import { getBriefing } from '../lib/api'
import type { BriefingResponse } from '../types'

export function BriefingPage() {
  const { date = '' } = useParams()
  const [params] = useSearchParams()
  const version = params.get('version')

  return <EditionPage date={date} key={`${date}:${version}`} version={version === null ? undefined : Number(version)} />
}

function EditionPage({ date, version }: { date: string; version?: number }) {
  const [briefing, setBriefing] = useState<BriefingResponse | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    getBriefing(date, version).then((payload) => {
      if (active) setBriefing(payload)
    }).catch((reason: Error) => {
      if (active) setError(reason.message)
    })
    return () => { active = false }
  }, [date, version])

  if (error) return <p role="alert">{error}</p>
  if (!briefing) return <p role="status">Ausgabe wird geladen …</p>
  return <ReportView briefing={briefing} />
}
