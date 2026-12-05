import { useState } from 'react'
import { signOut } from '../api/auth.ts'
import { Icon } from './Icon.tsx'

export function SignOutButton({ inSidebar = false }: { inSidebar?: boolean }) {
  const [state, setState] = useState<'idle' | 'pending' | 'failed'>('idle')
  async function handleSignOut() {
    setState('pending')
    try {
      await signOut()
    } catch {
      setState('failed')
    }
  }
  return <>
    <button type="button" className={inSidebar ? 'nav-item' : 'auth-button'} onClick={handleSignOut}
      title="Sign out" aria-label="Sign out" disabled={state === 'pending'}>
      {inSidebar && <Icon name="signOut" />}
      <span className={inSidebar ? 'nav-label' : undefined}>{state === 'pending' ? 'Signing out…' : 'Sign out'}</span>
    </button>
    {state === 'failed' && <p role="alert">Couldn’t sign out. Try again.</p>}
  </>
}
