const timezone = 'Europe/Berlin'
const dayFormat = new Intl.DateTimeFormat('de-DE', { timeZone: timezone, dateStyle: 'long' })
const timeFormat = new Intl.DateTimeFormat('de-DE', { timeZone: timezone, dateStyle: 'short', timeStyle: 'short' })

export function formatReadableDate(iso: string): string {
  return dayFormat.format(new Date(iso.length === 10 ? iso + 'T12:00:00Z' : iso))
}

export function formatDateTime(iso: string): string {
  return timeFormat.format(new Date(iso))
}

export function todayInBerlin(): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date())
  return ['year', 'month', 'day'].map((type) => parts.find((part) => part.type === type)?.value).join('-')
}

export function formatTimestamp(seconds: number): string {
  const total = Math.floor(Math.max(seconds, 0))
  return [Math.floor(total / 60), total % 60].map((value) => String(value).padStart(2, '0')).join(':')
}
