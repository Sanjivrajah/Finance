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
import { checkSession, liveAuthEnabled } from './api/auth.ts'
import './index.css'

const root = createRoot(document.getElementById('root')!)
const destinationKey = 'let-jer.workspace-destination'

async function mountApp() {
  const Workspace = lazy(() => import('./App.tsx'))
  const AuthScreen = lazy(() => import('./screens/AuthScreen.tsx'))
  const url = new URL(window.location.href)
  const entry = url.pathname === '/' && !url.hash && !url.searchParams.has('tool') && !url.searchParams.has('record')
  if (!liveAuthEnabled && entry) {
    url.pathname = '/auth'
    window.history.replaceState(null, '', url)
  }
  const authPage = /^\/auth(?:\/|$)/.test(url.pathname)
  let screen = authPage ? <AuthScreen /> : <Workspace />
  if (liveAuthEnabled && (!authPage || /^\/auth\/?$/.test(url.pathname))) {
    root.render(<p role="status">Checking your session…</p>)
    try {
      const session = await checkSession()
      if (session === 'signed-out' && !authPage) {
        if (!entry && url.pathname === '/') sessionStorage.setItem(destinationKey, url.search + url.hash)
        window.location.replace(entry ? '/auth' : '/auth/sign-in')
        return
      }
      if (session === 'no-access') {
        screen = <AuthScreen workspaceProblem="no-access" />
      } else if (session === 'signed-in') {
        screen = <Workspace />
        // Only restore a query or hash on the workspace root, including after a provider redirect.
        const destination = sessionStorage.getItem(destinationKey)
        sessionStorage.removeItem(destinationKey)
        if (destination?.startsWith('#') || destination?.startsWith('?')) {
          window.history.replaceState(null, '', '/' + destination)
        } else if (authPage || entry) {
          window.history.replaceState(null, '', '/#mission-control')
        }
      }
    } catch {
      if (!authPage) screen = <AuthScreen workspaceProblem="unavailable" />
    }
  }
  root.render(
    <StrictMode>
      <Suspense fallback={<p role="status">Loading…</p>}>
        {screen}
      </Suspense>
    </StrictMode>,
  )
}

if (liveAuthEnabled) {
  window.addEventListener('pageshow', (event) => {
    if (event.persisted) window.location.reload()
  })
}
void mountApp()
