export type AuthMode = 'sign-in' | 'sign-up'

export const liveAuthEnabled = import.meta.env.VITE_AUTH_API === 'true'

export async function submitCredentials(mode: AuthMode, email: string, password: string): Promise<'signed-in' | 'confirm-email'> {
  const response = await fetch(`/api/auth/${mode}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    redirect: 'error',
    body: JSON.stringify({ email, password }),
  })

  if (response.status === 204) return 'signed-in'
  if (response.status === 202 && mode === 'sign-up') return 'confirm-email'
  if (response.status === 401 && mode === 'sign-in') {
    throw new Error('Check your email and password, then try again.')
  }
  if (response.status === 409 && mode === 'sign-up') {
    throw new Error('Try signing in with this email, or use a different address.')
  }
  if (response.status === 422) throw new Error('Check the details you entered and try again.')
  if (response.status === 429) throw new Error('Too many attempts. Wait a little before trying again.')
  throw new Error('The account service is unavailable. Please try again.')
}

export async function checkSession(): Promise<'signed-in' | 'signed-out' | 'no-access'> {
  const response = await fetch('/api/auth/session', { credentials: 'same-origin', cache: 'no-store', redirect: 'error' })
  if (response.status === 401) return 'signed-out'
  if (response.status === 403) return 'no-access'
  if (response.status === 200) {
    const body: unknown = await response.json()
    if (body && typeof body === 'object' && 'user' in body &&
        body.user && typeof body.user === 'object' && 'id' in body.user &&
        typeof body.user.id === 'string' && body.user.id.trim()) return 'signed-in'
  }
  throw new Error('Couldn’t check your session.')
}

export async function signOut() {
  const response = await fetch('/api/auth/sign-out', { method: 'POST', credentials: 'same-origin', redirect: 'error' })
  if (response.status !== 204 && response.status !== 401) throw new Error('Couldn’t sign out. Try again.')
  window.location.replace('/auth/sign-in')
}
