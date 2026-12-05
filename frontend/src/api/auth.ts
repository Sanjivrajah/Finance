export type AuthMode = 'sign-in' | 'sign-up'

export const liveAuthEnabled = !(import.meta.env.DEV && import.meta.env.VITE_AUTH_API === 'false')

export async function submitCredentials(mode: AuthMode, email: string, password: string) {
  const response = await fetch(`/api/auth/${mode}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    redirect: 'error',
    body: JSON.stringify({ email, password }),
  })

  // Only the session endpoint's explicit success may open the workspace.
  if (response.status === 204) {
    notifySessionChange()
    return 'signed-in'
  }
  if (mode === 'sign-up' && response.status === 202) return 'confirm-email'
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


export async function hasSession() {
  const response = await fetch('/api/auth/session', { cache: 'no-store', redirect: 'error' })
  if (response.status === 401) return false
  if (response.status !== 204) throw new Error('Could not check your session.')
  return true
}

export const consentPath = '/auth/connect'

export function consentRequest() {
  const ids = new URLSearchParams(window.location.search).getAll('request')
  return ids.length === 1 && /^[A-Za-z0-9_-]{43}$/.test(ids[0]) ? ids[0] : null
}

export function authPath(path: '/auth' | '/auth/sign-in' | '/auth/sign-up' | typeof consentPath) {
  const id = consentRequest()
  return id ? path + '?request=' + id : path
}

export function goToSignIn() {
  if (window.location.pathname.replace(/\/$/, '') === consentPath) {
    window.location.replace(authPath('/auth/sign-in'))
    return
  }
  const next = encodeURIComponent(window.location.search + window.location.hash)
  window.location.replace('/auth/sign-in' + (next ? '?next=' + next : ''))
}

export function enterWorkspace() {
  if (consentRequest()) {
    window.location.replace(authPath(consentPath))
    return
  }
  const next = new URLSearchParams(window.location.search).get('next') || ''
  window.location.replace('/' + (/^[?#]/.test(next) ? next : '#mission-control'))
}

export async function signOut() {
  const response = await fetch('/api/auth/sign-out', { method: 'POST', redirect: 'error' })
  if (response.status !== 204) throw new Error('Could not sign out. Please try again.')
  notifySessionChange()
  window.location.replace('/auth/sign-in')
}


function notifySessionChange() {
  if (typeof BroadcastChannel === 'undefined') return
  const channel = new BroadcastChannel('let-jer-session')
  channel.postMessage('changed')
  channel.close()
}
