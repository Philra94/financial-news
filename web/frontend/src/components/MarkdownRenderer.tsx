import { Children } from 'react'
import ReactMarkdown, { defaultUrlTransform } from 'react-markdown'
import remarkGfm from 'remark-gfm'

import type { Claim } from '../types'
import { ClaimInline } from './ClaimInline'

type MarkdownRendererProps = {
  markdown: string
  claims: Claim[]
  date: string
  restricted?: boolean
}

const CLAIM_PATTERN = /\[\[(?:claim:)?(claim-[^|\]]+)\|([^\]]+)\]\]/g

function normalizeClaims(markdown: string): string {
  return markdown.replace(CLAIM_PATTERN, (_match, claimId: string, text: string) => `[${text}](claim://${claimId})`)
}

export function MarkdownRenderer({ markdown, claims, date, restricted = false }: MarkdownRendererProps) {
  const claimMap = new Map(claims.map((claim) => [claim.id, claim]))

  return (
    <div className="editorial-markdown">
      <ReactMarkdown
        components={{
          a({ href, children }) {
            if (restricted) {
              return href && /^https:\/\//i.test(href)
                ? <a href={href} rel="noreferrer noopener" target="_blank">{children}</a>
                : <span>{children}</span>
            }
            if (href?.startsWith('claim://')) {
              const claimId = href.replace('claim://', '')
              const claim = claimMap.get(claimId)
              const label = Children.toArray(children)
                .map((child) => (typeof child === 'string' ? child : ''))
                .join('')
              if (!claim) {
                return <span>{label}</span>
              }
              return <ClaimInline claim={claim} date={date} label={label} />
            }
            return (
              <a href={href}>
                {children}
              </a>
            )
          },
          img({ alt, src, title }) {
            if (restricted) return alt || null
            return <img alt={alt ?? ''} className="editorial-markdown__image" loading="lazy" src={src} title={title} />
          },
          table({ children }) {
            return (
              <div className="editorial-markdown__table" tabIndex={0} role="region" aria-label="Tabelle">
                <table>{children}</table>
              </div>
            )
          },
        }}
        remarkPlugins={[remarkGfm]}
        skipHtml={restricted}
        urlTransform={(url) => !restricted && url.startsWith('claim://') ? url : defaultUrlTransform(url)}
      >
        {restricted ? markdown : normalizeClaims(markdown)}
      </ReactMarkdown>
    </div>
  )
}
