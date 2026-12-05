import '@fontsource/inter/400.css'
import '@fontsource/inter/500.css'
import '@fontsource/inter/600.css'
import '@fontsource/inter/700.css'
import '@fontsource/jetbrains-mono/400.css'
import '@fontsource/jetbrains-mono/500.css'
import '@fontsource/jetbrains-mono/600.css'
import '@fontsource/manrope/700.css'
import '@fontsource/plus-jakarta-sans/500.css'
import '@fontsource/plus-jakarta-sans/600.css'
import '@fontsource/plus-jakarta-sans/700.css'
import '@fontsource/plus-jakarta-sans/800.css'
import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'

function mountApp() {
  const url = new URL(window.location.href)
  if (url.pathname === '/' && !url.hash && !url.searchParams.has('tool') && !url.searchParams.has('record')) {
    url.pathname = '/auth'
    window.history.replaceState(null, '', url)
  }
  const authPage = /^\/auth(?:\/|$)/.test(url.pathname)
  const App = lazy(authPage ? () => import('./screens/AuthScreen.tsx') : () => import('./App.tsx'))
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <Suspense fallback={<p role="status">Loading…</p>}>
        <App />
      </Suspense>
    </StrictMode>,
  )
}

mountApp()
