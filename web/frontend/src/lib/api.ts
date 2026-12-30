import type {
  AppSettings,
  BriefingMetadata,
  BriefingResponse,
  ClaimDetailResponse,
  ClaimListItem,
  FilingPortfolio,
  FilingPendingReport,
  FilingTrades,
  FilingsOverview,
  GoogleSearchResult,
  PipelineJob,
  ResolvedChannel,
  ResearchJob,
  ResearchResult,
  StatusResponse,
  SourceStatus,
  SpecialReport,
  SpecialReportLink,
  VideoDetail,
  VideoEntry,
} from '../types'

const API_BASE = '/api'

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
    ...init,
  })

  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: unknown } | null
    throw new ApiError(response.status, typeof body?.detail === 'string'
      ? body.detail : `Anfrage fehlgeschlagen (HTTP ${response.status}).`)
  }

  return (await response.json()) as T
}

export function getBriefings(): Promise<BriefingMetadata[]> {
  return request<BriefingMetadata[]>('/briefings')
}

export function getLatestBriefing(): Promise<BriefingResponse> {
  return request<BriefingResponse>('/briefings/latest')
}

export function getBriefing(date: string, version?: number): Promise<BriefingResponse> {
  const query = version !== undefined ? `?version=${version}` : ''
  return request<BriefingResponse>(`/briefings/${encodeURIComponent(date)}${query}`)
}

export function getSettings(): Promise<AppSettings> {
  return request<AppSettings>('/settings')
}

export function putSettings(payload: AppSettings): Promise<AppSettings> {
  return request<AppSettings>('/settings', {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function resolveChannel(apiKey: string, channelInput: string): Promise<ResolvedChannel> {
  return request<ResolvedChannel>('/settings/resolve-channel', {
    method: 'POST',
    body: JSON.stringify({
      api_key: apiKey,
      channel_input: channelInput,
    }),
  })
}

export function testGoogleSearch(
  apiKey: string,
  fallbackApiKey: string,
  engineId: string,
): Promise<{ ok: boolean; results: GoogleSearchResult[] }> {
  return request('/settings/test-google-search', {
    method: 'POST',
    body: JSON.stringify({
      api_key: apiKey,
      fallback_api_key: fallbackApiKey,
      engine_id: engineId,
    }),
  })
}

export function getClaimsIndex(): Promise<ClaimListItem[]> {
  return request<ClaimListItem[]>('/claims')
}

export function getClaimDetail(date: string, claimId: string): Promise<ClaimDetailResponse> {
  return request<ClaimDetailResponse>(`/claims/${date}/${claimId}`)
}

export function queueResearch(claimId: string, date: string): Promise<{ queued: boolean; job: ResearchJob }> {
  return request(`/research/${claimId}`, {
    method: 'POST',
    body: JSON.stringify({ date }),
  })
}

export function getResearch(claimId: string): Promise<{ job: ResearchJob; result: ResearchResult | null }> {
  return request(`/research/${claimId}`)
}

export function getStatus(): Promise<StatusResponse> {
  return request<StatusResponse>('/status')
}

export function queuePipelineRun(date: string): Promise<{ queued: boolean; job: PipelineJob }> {
  return request('/run', {
    method: 'POST',
    body: JSON.stringify({ date }),
  })
}

export function getPipelineRun(jobId: string): Promise<{ job: PipelineJob }> {
  return request(`/run/${jobId}`)
}


export function getVideos(filters: URLSearchParams, signal?: AbortSignal): Promise<VideoEntry[]> {
  return request(`/videos?${filters.toString()}`, { signal })
}

export function getVideoChannels(): Promise<Array<{ channel_id: string; name: string }>> {
  return request('/videos/channels')
}

export function getVideo(id: string, revision?: string | null, signal?: AbortSignal): Promise<VideoDetail> {
  const query = revision ? `?revision=${encodeURIComponent(revision)}` : ''
  return request(`/videos/${encodeURIComponent(id)}${query}`, { signal })
}

export function queueTranscription(id: string): Promise<PipelineJob> {
  return request(`/videos/${encodeURIComponent(id)}/transcription`, { method: 'POST' })
}

export function getSources(): Promise<SourceStatus> {
  return request('/sources')
}

export function getFilings(signal: AbortSignal): Promise<FilingsOverview> {
  return request('/filings', { signal })
}

export function getFilingPortfolio(cik: string, query: URLSearchParams, signal: AbortSignal): Promise<FilingPortfolio> {
  return request(`/filings/managers/${encodeURIComponent(cik)}?${query}`, { signal })
}

export function getFilingTrades(query: URLSearchParams, signal: AbortSignal): Promise<FilingTrades> {
  return request(`/filings/trades?${query}`, { signal })
}

export function getPendingFilings(offset: number, signal: AbortSignal): Promise<FilingPendingReport[]> {
  return request(`/filings/pending?offset=${offset}`, { signal })
}

export function getSpecialReports(limit?: number): Promise<SpecialReportLink[]> {
  return request<SpecialReportLink[]>(limit ? `/reports?limit=${limit}` : '/reports')
}

export function getSpecialReport(id: string): Promise<SpecialReport> {
  return request<SpecialReport>(`/reports/${encodeURIComponent(id)}`)
}
