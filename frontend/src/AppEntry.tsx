import { lazy, Suspense } from 'react'

const url = new URL(window.location.href)
if (url.pathname === '/' && !url.hash && !url.searchParams.has('tool') && !url.searchParams.has('record')) {
  url.pathname = '/auth'
  window.history.replaceState(null, '', url)
}
const authPage = /^\/auth(?:\/|$)/.test(url.pathname)
const Page = lazy(authPage ? () => import('./screens/AuthScreen.tsx') : () => import('./App.tsx'))

export function AppEntry() {
  return (
    <Suspense fallback={<p role="status">Loading…</p>}>
      <Page />
    </Suspense>
  )
}
