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
import { consentPath, enterWorkspace, goToSignIn, hasSession, liveAuthEnabled } from './api/auth.ts'

const root = createRoot(document.getElementById('root')!)

async function mountApp() {
  const url = new URL(window.location.href)
  // Confirmation completes at Supabase. Discard provider credentials before routing.
  if (url.searchParams.has('code') || /(?:^#|&)(?:access_token|error_code|refresh_token)=/.test(url.hash)) {
    window.location.replace('/auth/sign-in')
    return
  }
  const connectPage = url.pathname.replace(/\/$/, '') === consentPath
  const authPage = /^\/auth(?:\/|$)/.test(url.pathname)
  if (liveAuthEnabled) {
    root.render(<p role="status">Checking your session…</p>)
    let signedIn
    try {
      signedIn = await hasSession()
    } catch {
      root.render(<main role="alert"><p>Couldn’t check your session.</p><button onClick={() => location.reload()}>Try again</button></main>)
      return
    }
    if (connectPage && !signedIn) return goToSignIn()
    if (authPage && !connectPage && signedIn) return enterWorkspace()
    if (!authPage && !signedIn) {
      if (url.hash || url.search) return goToSignIn()
      return window.location.replace('/auth')
    }
  }
  const App = lazy(authPage ? () => import('./screens/AuthScreen.tsx') : () => import('./App.tsx'))
  root.render(<StrictMode><Suspense fallback={<p role="status">Loading…</p>}><App /></Suspense></StrictMode>)
}

if (liveAuthEnabled && typeof BroadcastChannel !== 'undefined') {
  const channel = new BroadcastChannel('let-jer-session')
  channel.onmessage = () => location.reload()
}
window.addEventListener('pageshow', event => { if (event.persisted && liveAuthEnabled) location.reload() })
void mountApp()
