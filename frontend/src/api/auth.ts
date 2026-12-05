export type AuthMode = 'sign-in' | 'sign-up'

export const liveAuthEnabled = import.meta.env.VITE_AUTH_API === 'true'

export async function submitCredentials(mode: AuthMode, email: string, password: string) {
  const response = await fetch(`/api/auth/${mode}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    redirect: 'error',
    body: JSON.stringify({ email, password }),
  })

  // Only the session endpoint's explicit success may open the workspace.
  if (response.status === 204) return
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
