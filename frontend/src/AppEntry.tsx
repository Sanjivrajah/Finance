import { lazy } from 'react'

const Workspace = lazy(() => import('./App.tsx'))
const Auth = lazy(() => import('./screens/AuthScreen.tsx'))

export function AppEntry({ authPage }: { authPage: boolean }) {
  return authPage ? <Auth /> : <Workspace />
}
