import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'

import { getVideo, getVideoChannels, getVideos, queueTranscription } from '../lib/api'
import { formatReadableDate, formatTimestamp } from '../lib/date'
import type { VideoDetail, VideoEntry, VideoState } from '../types'

const pageSize = 50
const labels: Record<VideoState, string> = {
  pending: 'Erfasst',
  queued: 'In Warteschlange',
  running: 'In Bearbeitung',
  completed: 'Fertig',
  failed: 'Fehlgeschlagen',
  skipped: 'Übersprungen',
}
const originLabels: Record<string, string> = {
  captions: 'YouTube-Untertitel', faster_whisper: 'Whisper', none: 'Herkunft unbekannt',
}

function VideoTranscript({ detail, citeAt, historic, onQueued }: {
  detail: VideoDetail
  citeAt: number | null
  historic: boolean
  onQueued: () => void
}) {
  const { video, transcript, error } = detail
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState('')
  const marked = citeAt === null ? -1 : transcript?.segments.findIndex(
    (segment) => segment.start_seconds <= citeAt && citeAt < segment.end_seconds,
  ) ?? -1

  useEffect(() => {
    if (marked >= 0) document.getElementById('video-cited-segment')?.scrollIntoView({ block: 'nearest' })
  }, [video.video_id, transcript?.id, marked])

  async function retry() {
    setBusy(true)
    setFeedback('')
    try {
      await queueTranscription(video.video_id)
      setFeedback('Transkription wurde eingereiht.')
      onQueued()
    } catch (reason) {
      setFeedback(reason instanceof Error ? reason.message : 'Der Auftrag konnte nicht eingereiht werden.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <article className="editorial-panel video-detail" aria-label="Transkript">
      <h2>{video.title}</h2>
      <p className="minor-text">
        {video.channel_name} · <time dateTime={video.published_at}>{formatReadableDate(video.published_at)}</time>
      </p>
      <div className="control-row">
        <a href={video.url} rel="noreferrer" target="_blank">Originalvideo öffnen</a>
        {!historic ? (
          <button className="control-button" disabled={busy || video.status === 'queued' || video.status === 'running'} onClick={retry} type="button">
            {transcript ? 'Neu transkribieren' : 'Transkription einreihen'}
          </button>
        ) : <Link to={`/videos/${encodeURIComponent(video.video_id)}`}>Aktuellen Stand öffnen</Link>}
      </div>
      {feedback ? <p role="status">{feedback}</p> : null}
      {error && !historic ? <p role="status">{error}</p> : null}
      {transcript ? (
        <>
          <p className="minor-text">
            {originLabels[transcript.source]}{transcript.language ? ` · ${transcript.language.toUpperCase()}` : ''} · Version {transcript.id}
          </p>
          {transcript.segments.length ? (
            <ol className="transcript-lines">
              {transcript.segments.map((segment, index) => {
                const original = new URL('https://www.youtube.com/watch')
                original.searchParams.set('v', video.video_id)
                original.searchParams.set('t', String(Math.floor(segment.start_seconds)))
                return (
                  <li className={index === marked ? 'cited-segment' : undefined} id={index === marked ? 'video-cited-segment' : undefined} key={index}>
                    <a aria-label={`Originalvideo bei ${formatTimestamp(segment.start_seconds)} öffnen`} className="data-value" href={original.toString()} rel="noreferrer" target="_blank">
                      {formatTimestamp(segment.start_seconds)}
                    </a>
                    <span>{segment.text}</span>
                  </li>
                )
              })}
            </ol>
          ) : <div className="transcript-text">{transcript.text}</div>}
        </>
      ) : <p>{labels[video.status]} · Noch kein Transkript verfügbar.</p>}
    </article>
  )
}

export function VideosPage() {
  const { videoId } = useParams()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const revision = params.get('revision')
  const time = params.get('t')
  const citeAt = time === null || !Number.isFinite(Number(time)) ? null : Number(time)
  const [channels, setChannels] = useState<Array<{ channel_id: string; name: string }>>([])
  const [channel, setChannel] = useState('')
  const [status, setStatus] = useState('')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [page, setPage] = useState(0)
  const [items, setItems] = useState<VideoEntry[]>([])
  const [listError, setListError] = useState('')
  const [detailError, setDetailError] = useState('')
  const [detail, setDetail] = useState<VideoDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    getVideoChannels().then(setChannels).catch(() => {})
  }, [])

  useEffect(() => {
    const timer = window.setInterval(() => setRefresh((value) => value + 1), 5000)
    return () => window.clearInterval(timer)
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const filters = new URLSearchParams({ limit: String(pageSize + 1), offset: String(page * pageSize) })
    for (const [key, value] of Object.entries({ channel, status, start, end })) {
      if (value) filters.set(key, value)
    }
    getVideos(filters, controller.signal).then((result) => {
      setItems(result)
      setListError('')
    }).catch((reason: Error) => {
      if (!controller.signal.aborted) {
        setListError(reason.message)
        setItems([])
      }
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false)
    })
    return () => controller.abort()
  }, [channel, status, start, end, page, refresh])

  const activeId = videoId ?? items[0]?.video_id

  useEffect(() => {
    if (!activeId) return
    const controller = new AbortController()
    getVideo(activeId, revision, controller.signal).then((video) => {
      setDetail(video)
      setDetailError('')
    }).catch((reason: Error) => {
      if (!controller.signal.aborted) {
        setDetail(null)
        setDetailError(reason.message)
      }
    })
    return () => controller.abort()
  }, [activeId, revision, refresh])

  const visibleDetail = detail?.video.video_id === activeId &&
    (revision === null || String(detail?.transcript?.id) === revision) ? detail : null

  return (
    <section aria-labelledby="video-archive-title">
      <h1 className="page-heading" id="video-archive-title">Videoarchiv</h1>
      <div className="video-filters">
        <label>Kanal
          <select value={channel} onChange={(event) => { setChannel(event.target.value); setPage(0) }}>
            <option value="">Alle Kanäle</option>
            {channels.map((entry) => <option key={entry.channel_id} value={entry.channel_id}>{entry.name}</option>)}
          </select>
        </label>
        <label>Transkriptstatus
          <select value={status} onChange={(event) => { setStatus(event.target.value); setPage(0) }}>
            <option value="">Alle Status</option>
            {Object.entries(labels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label>Von<input type="date" value={start} onChange={(event) => { setStart(event.target.value); setPage(0) }} /></label>
        <label>Bis<input type="date" value={end} onChange={(event) => { setEnd(event.target.value); setPage(0) }} /></label>
      </div>
      {listError ? <p role="alert">{listError}</p> : null}
      <div className="video-archive">
        <div>
          {loading ? <p role="status">Videos werden geladen …</p> : null}
          {!loading && !listError && items.length === 0 ? <p>Keine Videos für diesen Filter.</p> : null}
          <ul aria-label="Gefundene Videos" className="video-rows">
            {items.slice(0, pageSize).map((video) => (
              <li key={video.video_id}>
                <Link aria-current={activeId === video.video_id ? 'true' : undefined} to={`/videos/${encodeURIComponent(video.video_id)}`}>
                  <strong>{video.title}</strong>
                  <span className="minor-text">
                    {video.channel_name} · {formatReadableDate(video.published_at)}
                    {video.duration_seconds === null ? '' : ` · ${formatTimestamp(video.duration_seconds)}`}
                  </span>
                  <span className="minor-text">
                    {labels[video.status]}{video.status === 'completed' ? ` · ${originLabels[video.transcript_source]}` : ''}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
          {page > 0 || items.length > pageSize ? (
            <div className="control-row">
              <button className="control-button" disabled={page === 0} onClick={() => setPage(page - 1)} type="button">Zurück</button>
              <button className="control-button" disabled={items.length <= pageSize} onClick={() => setPage(page + 1)} type="button">Weiter</button>
            </div>
          ) : null}
        </div>
        {detailError ? <p role="alert">{detailError}</p> : null}
        {activeId && !visibleDetail && !detailError ? <p role="status">Transkript wird geladen …</p> : null}
        {visibleDetail ? (
          <VideoTranscript citeAt={citeAt} detail={visibleDetail} historic={revision !== null} key={`${activeId}:${revision}`} onQueued={() => {
            if (!videoId && activeId) navigate(`/videos/${encodeURIComponent(activeId)}`, { replace: true })
            setRefresh((value) => value + 1)
          }} />
        ) : null}
      </div>
    </section>
  )
}
