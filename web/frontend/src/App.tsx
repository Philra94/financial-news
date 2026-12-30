import { BrowserRouter, Route, Routes } from 'react-router-dom'

import { Layout } from './components/Layout'
import { Archive } from './pages/Archive'
import { BriefingPage } from './pages/Briefing'
import { ClaimResearchPage } from './pages/ClaimResearch'
import { FilingsPage } from './pages/Filings'
import { Home } from './pages/Home'
import { SettingsPage } from './pages/Settings'
import { SourcesPage } from './pages/Sources'
import { SpecialReportPage } from './pages/SpecialReport'
import { VideosPage } from './pages/Videos'

function App() {
  return (
    <BrowserRouter>
      <Layout>
        <Routes>
          <Route element={<Home />} path="/" />
          <Route element={<Archive />} path="/archive" />
          <Route element={<VideosPage />} path="/videos/:videoId?" />
          <Route element={<FilingsPage />} path="/filings" />
          <Route element={<SourcesPage />} path="/sources" />
          <Route element={<SpecialReportPage />} path="/reports/:id" />
          <Route element={<BriefingPage />} path="/briefing/:date" />
          <Route element={<ClaimResearchPage />} path="/claim/:date/:claimId" />
          <Route element={<SettingsPage />} path="/settings" />
        </Routes>
      </Layout>
    </BrowserRouter>
  )
}

export default App
