import type { ReactNode } from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'

const sections = [
  { to: '/', label: 'Daily Report', end: true },
  { to: '/filings', label: 'Filings' },
  { to: '/videos', label: 'Videos' },
  { to: '/archive', label: 'Archiv' },
  { to: '/sources', label: 'Zugänge' },
  { to: '/settings', label: 'Einstellungen' },
]

export function Layout({ children }: { children: ReactNode }) {
  const { pathname } = useLocation()
  const briefing = pathname === '/' || pathname.startsWith('/briefing/') || pathname.startsWith('/reports/')
  return (
    <div className="site-shell">
      <header className={briefing ? 'masthead masthead--briefing' : 'masthead'}>
        <Link className="brand-signature" to="/" aria-label="Rau Consulting · Financial News">
          <span className="brand-mark" aria-hidden="true">R</span>
          <span className="brand-wordmark" aria-hidden="true"><strong>Rau</strong><span>Consulting</span></span>
        </Link>
        <div className="masthead-title">Financial News</div>
        <nav className="top-nav" aria-label="Hauptnavigation">
          {sections.map(({ to, label, end }) => (
            <NavLink className={({ isActive }) => isActive ? 'active' : ''} end={end} key={to} to={to}>
              {label}
            </NavLink>
          ))}
        </nav>
      </header>
      <main className="page-container">{children}</main>
    </div>
  )
}
