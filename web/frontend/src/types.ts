export type ClaimStatus = 'pending' | 'queued' | 'researching' | 'completed' | 'failed'

export type Claim = {
  id: string
  text: string
  speaker: string
  source_video_id: string
  source_url: string
  source_title: string
  timestamp_label?: string | null
  topic_tags: string[]
  tickers: string[]
  status: ClaimStatus
  research_result_path?: string | null
  verdict: 'supporting' | 'mixed' | 'counter' | 'unknown'
}

export type BriefingMetadata = {
  date: string
  title: string
  summary: string
  claim_count: number
  updated_at: string
}

export type BriefingResponse = {
  date: string
  markdown: string
  markdowns: Record<string, string>
  default_language: 'de' | 'en'
  available_languages: Array<'de' | 'en'>
  metadata: BriefingMetadata | null
  claims: Claim[]
  edition: Edition | null
  versions: number[]
  edition_links: EditionLink[]
  has_legacy: boolean
}

export type ResearchJob = {
  claim_id: string
  date: string
  claim_text: string
  source_video: string
  speaker: string
  status: 'queued' | 'researching' | 'completed' | 'failed'
  backend: string
  created_at: string
  started_at?: string | null
  completed_at?: string | null
  error?: string | null
  result_path?: string | null
}

export type ResearchResult = {
  claim_id: string
  date: string
  verdict: 'supporting' | 'mixed' | 'counter' | 'unknown'
  summary: string
  supporting_evidence: string[]
  counter_evidence: string[]
  sources: string[]
  markdown: string
}

export type GoogleSearchResult = {
  title: string
  link: string
  snippet: string
}

export type PipelineJob = {
  id: string
  date: string
  status: 'queued' | 'running' | 'completed' | 'failed'
  created_at: string
  started_at?: string | null
  completed_at?: string | null
  error?: string | null
}

export type StatusResponse = {
  pipeline: {
    last_run_at?: string | null
    last_run_date?: string | null
    last_error?: string | null
    worker_running: boolean
    active_pipeline_job_id?: string | null
  }
  morning_run: {
    date: string
    expected_at: string
    started_at: string
    deadline_at: string
    status: 'waiting' | 'published' | 'late' | 'failed'
    job_id: string | null
    version: number | null
    finished_at: string | null
    error: string | null
  } | null
  manual_runs: {
    queued: number
    running: number
    completed: number
    failed: number
    latest: PipelineJob | null
  }
  jobs: {
    queued: number
    researching: number
    completed: number
    failed: number
  }
}

export type AppSettings = {
  youtube: {
    api_key: string
    channels: Array<{ id: string; name: string; focus: string[]; source_input?: string | null }>
    max_videos_per_channel: number
    lookback_hours: number
  }
  agent: {
    backend: string
    model: string
    capital_iq_model: string
    analysis_model: string
    research_model: string
    editorial_model: string
    daily_report_model: string
    translation_model: string
    max_concurrent_research: number
    research_timeout_seconds: number
  }
  google_search: {
    api_key: string
    engine_id: string
  }
  capital_iq: {
    username: string
    password: string
  }
  watchlist: {
    stocks: Array<{ ticker: string; name: string; notes: string; isin: string; capital_iq_id: string }>
    valuation_refresh_days: number
  }
  transcription: {
    backend: 'captions_only' | 'captions_then_local' | 'local_only'
    model: string
    device: string
    compute_type: string
    language: string
    caption_languages: string[]
    vad_filter: boolean
    beam_size: number
    temperature: number
    condition_on_previous_text: boolean
    keep_audio: boolean
    max_duration_minutes: number
    output_formats: Array<'txt' | 'json' | 'vtt'>
  }
  schedule: {
    fetch_cron: string
    timezone: string
  }
  site: {
    title: string
    subtitle: string
    accent_color: string
  }
}

export type ResolvedChannel = {
  id: string
  name: string
  source_input: string
  url: string
}

export type ClaimListItem = Claim & {
  date: string
}

export type ClaimDetailResponse = {
  date: string
  claim: Claim
  job: ResearchJob | null
  result: ResearchResult | null
}

export type VideoState = 'pending' | 'queued' | 'running' | 'completed' | 'failed' | 'skipped'

export type VideoEntry = {
  video_id: string
  title: string
  channel_id: string
  channel_name: string
  published_at: string
  url: string
  duration_seconds: number | null
  status: VideoState
  transcript_source: 'none' | 'captions' | 'faster_whisper'
  transcript_language: string | null
  has_transcript: boolean
}

export type TranscriptRevision = {
  id: number
  source: string
  language: string | null
  text: string
  segments: Array<{ start_seconds: number; end_seconds: number; text: string }>
}

export type VideoDetail = {
  video: VideoEntry
  transcript: TranscriptRevision | null
  error: string | null
}

export type SourceEvidence = {
  id: string
  kind: 'video' | 'primary' | 'analysis' | 'index' | 'quote' | 'fundamental' | 'filing'
  provider: string
  title: string
  url: string
  excerpt: string
  observed_at: string | null
  data_as_of: string | null
  video_id: string | null
  revision_id: number | null
  start_seconds: number | null
  end_seconds: number | null
  instrument: string | null
  currency: string | null
  venue: string | null
  source_endpoint: string | null
  bid_at: string | null
  ask_at: string | null
  bid: number | null
  ask: number | null
  mid: number | null
  price_history: Array<{ date: string; close: number }>
  session_change_percent?: number | null
}

export type EditionLink = { version: number; time: string; kind: 'morning' | 'edition' | 'supplement'; title?: string | null }

type SentimentNote = { text: string; evidence_ids: string[] }

export type EditionChart = {
  url: string | null
  description: string
  evidence_ids: string[]
  title: string | null
  caption: string | null
  points: Array<{ label: string; change: number; evidence_id: string }>
}

export type StockFocus = {
  ticker: string
  name: string
  reason: string
  evidence_ids: string[]
  quote_id: string | null
}

export type Edition = {
  date: string
  version: number
  job_id: string
  cutoff: string
  model: string | null
  quality: 'complete' | 'partial'
  headline: string | null
  article_markdown?: string | null
  chart: EditionChart | null
  stock_focus: StockFocus[]
  sentiment: {
    market: SentimentNote | null
    channels: Array<SentimentNote & {
      channel_id: string
      channel_name: string
      video_title: string | null
      video_url: string | null
      video_published_at: string | null
    }>
  } | null
  coverage: {
    transcripts: number
    videos: number
    quotes: number
    requested_quotes: number
    primary: number
    capital_iq: 'optional' | 'unavailable' | 'available' | 'historical'
  } | null
  items: Array<{
    kind: 'assessment' | 'quote' | 'fundamental'
    text: string
    heading: string | null
    evidence_ids: string[]
  }>
  filing_items?: Array<{ text: string; evidence_ids: string[] }>
  evidence: SourceEvidence[]
  events: Array<{ at: string; stage: string; message: string }>
}

export type SourceStatus = {
  model: string
  summarizer_configured: boolean
  summarizer_cli_available: boolean
  youtube_configured: boolean
  trade_republic_configured: boolean
  capital_iq_configured: boolean
  last_edition_date: string | null
  last_events: Record<string, string>
}

export type FilingSource = {
  name: 'sec' | 'house' | 'senate'
  status: 'waiting' | 'ready' | 'partial' | 'unavailable'
  detail: string
  checked: string | null
  successful: string | null
}

export type FilingManager = {
  cik: string
  name: string
  rank: number | null
  investor: string | null
  period: string
  value: number
}

export type FilingPortfolio = {
  manager: FilingManager
  period: string
  periods: string[]
  filed: string
  previous_period: string | null
  links: string[]
  previous_links: string[]
  value: number
  combination: boolean
  total: number
  positions: Array<{
    issuer: string
    cusip: string
    security_class: string
    unit: string
    option: string
    quantity: number
    value: number
    change: number | null
    movement: 'new' | 'increased' | 'reduced' | 'absent' | 'unchanged' | 'unknown'
  }>
}

export type FilingTrade = {
  line: number
  chamber: 'house' | 'senate'
  person: string
  district: string
  owner: string
  asset: string
  ticker: string | null
  asset_type: string
  action: 'purchase' | 'sale' | 'exchange' | 'other'
  traded: string
  filed: string
  amount: string
  page: number | null
  url: string
}

export type FilingsOverview = { managers: FilingManager[]; sources: FilingSource[] }
export type FilingTrades = { total: number; trades: FilingTrade[] }
export type FilingPendingReport = { filed: string; url: string }

export type SpecialReportLink = {
  id: string
  title: string
  summary: string
  published_at: string
}

export type SpecialReport = SpecialReportLink & { markdown: string }
