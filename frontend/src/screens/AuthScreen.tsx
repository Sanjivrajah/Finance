import { useEffect, useState, type FormEvent } from 'react'
import { liveAuthEnabled, submitCredentials, type AuthMode } from '../api/auth.ts'
import logo from '../assets/logo/let-jer-lockup.svg'
import receiptTray from '../assets/receipt-tray.jpg'
import { Icon } from '../components/Icon.tsx'
import { SignOutButton } from '../components/SignOutButton.tsx'
import './auth.css'

const headings = {
  landing: 'Your finance workspace',
  'no-access': 'Workspace access needed',
  unavailable: 'We couldn’t check your session',
  'sign-in': 'Welcome back',
  'sign-up': 'Create your account',
}

function AuthForm({ mode }: { mode: AuthMode }) {
  const signingUp = mode === 'sign-up'
  const [visible, setVisible] = useState(false)
  const [pending, setPending] = useState(false)
  const [result, setResult] = useState<'form' | 'preview' | 'confirm-email'>('form')
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    const form = event.currentTarget
    const data = new FormData(form)
    const email = String(data.get('email')).trim()
    const password = String(data.get('password'))
    if (signingUp && password !== data.get('confirmation')) {
      const confirmation = form.elements.namedItem('confirmation')
      if (confirmation instanceof HTMLInputElement) {
        confirmation.setCustomValidity('Enter the same password in both fields.')
        confirmation.reportValidity()
      }
      return
    }
    setError('')
    if (!liveAuthEnabled) {
      form.reset()
      setResult('preview')
      return
    }
    setPending(true)
    try {
      const outcome = await submitCredentials(mode, email, password)
      form.reset()
      if (outcome === 'confirm-email') {
        setResult('confirm-email')
        setPending(false)
      } else {
        window.location.replace('/#mission-control')
      }
    } catch (cause) {
      setError(cause instanceof TypeError ? 'Couldn’t reach the account service. Check your connection and try again.' :
        cause instanceof Error ? cause.message : 'Please try again.')
      setPending(false)
    }
  }

  if (result === 'confirm-email') {
    return <div className="auth-result">
      <p role="status"><strong>Check your email.</strong> Open the confirmation link in your inbox to finish signing up.</p>
      <a href="/auth/sign-in" className="auth-button">Go to sign in</a>
    </div>
  }

  if (result === 'preview') {
    return (
      <div className="auth-result">
        <p role="status"><strong>Preview complete.</strong> Your sample details stayed in this page. Connect the account service to {signingUp ? 'create an account' : 'start a session'}.</p>
        <button type="button" className="auth-button" autoFocus onClick={() => { setResult('form'); setVisible(false) }}>Try again</button>
      </div>
    )
  }

  return (
    <form className="auth-form" method="post" onSubmit={submit} onInput={(event) => {
      const confirm = event.currentTarget.elements.namedItem('confirmation')
      if (confirm instanceof HTMLInputElement) confirm.setCustomValidity('')
      if (error) setError('')
    }}>
      <div className="auth-field">
        <label htmlFor="auth-email">Email address</label>
        <input id="auth-email" name="email" type="email" required autoComplete="username" autoCapitalize="none" spellCheck={false} placeholder="you@business.com" />
      </div>
      <div className="auth-field">
        <label htmlFor="auth-password">Password</label>
        <div className="auth-password">
          <input id="auth-password" name="password" type={visible ? 'text' : 'password'} required
            minLength={signingUp ? 8 : undefined} autoComplete={signingUp ? 'new-password' : 'current-password'}
            aria-describedby={signingUp ? 'auth-password-hint' : undefined} />
          <button type="button" aria-label={visible ? 'Hide password' : 'Show password'}
            aria-controls={signingUp ? 'auth-password auth-confirm' : 'auth-password'} onClick={() => setVisible(!visible)}>
            {visible ? 'Hide' : 'Show'}
          </button>
        </div>
        {signingUp && <small id="auth-password-hint">Use at least 8 characters.</small>}
      </div>
      {signingUp && <div className="auth-field">
        <label htmlFor="auth-confirm">Confirm password</label>
        <input id="auth-confirm" name="confirmation" type={visible ? 'text' : 'password'} required autoComplete="new-password" />
      </div>}
      {error && <p className="auth-error" role="alert">{error}</p>}
      <button className="auth-button" type="submit" disabled={pending}>
        {pending ? (signingUp ? 'Creating account…' : 'Signing in…') : (signingUp ? 'Create account' : 'Sign in')}
      </button>
    </form>
  )
}

export default function AuthScreen({ workspaceProblem }: { workspaceProblem?: 'no-access' | 'unavailable' }) {
  const path = window.location.pathname.replace(/\/$/, '')
  const page = workspaceProblem ?? (path === '/auth/sign-in' ? 'sign-in' : path === '/auth/sign-up' ? 'sign-up' : 'landing')
  const landing = page === 'landing'
  const signingUp = page === 'sign-up'
  const confirmationFailed = page === 'sign-in' && new URLSearchParams(window.location.search).get('error') === 'confirmation'

  useEffect(() => {
    document.title = `${headings[page]} | let jer`
  }, [page])

  return (
    <main className={`auth-page${landing ? ' auth-landing' : ''}`}>
      <div className="auth-layout">
        <div className="auth-column">
          <header className="auth-header">
            <a href="/auth" aria-label="let jer home"><img src={logo} alt="let jer" width="152" height="48" /></a>
          </header>
          <section className="auth-content" aria-labelledby="auth-title">
            {!landing && !workspaceProblem && <a className="auth-back" href="/auth"><Icon name="chevronRight" size={15} /> Back</a>}
            <h1 id="auth-title">{headings[page]}</h1>
            {page === 'no-access' ? <>
              <p className="auth-description">Your account doesn’t have access to this workspace. Ask the owner for access or sign in with another account.</p>
              <div className="auth-actions"><SignOutButton /></div>
            </> : page === 'unavailable' ? <>
              <p className="auth-description">Check your connection and try again.</p>
              <div className="auth-actions"><button className="auth-button" onClick={() => window.location.reload()}>Try again</button></div>
            </> : landing ? <>
              <p className="auth-description">Sign in to manage receipts, invoices, and cashflow for your business.</p>
              <div className="auth-actions">
                <a className="auth-button" href="/auth/sign-in">Sign in</a>
                <a className="auth-button auth-secondary" href="/auth/sign-up">Create an account</a>
              </div>
            </> : <>
              <p className="auth-description">{signingUp ? 'Use the email you’ll sign in with.' : 'Sign in to your let jer workspace.'}</p>
              {confirmationFailed && <p className="auth-error" role="alert">Email confirmation didn’t finish. Open the link in the browser you used to sign up, or sign in if you already confirmed your email.</p>}
              {!liveAuthEnabled && <p className="auth-preview"><Icon name="eye" />Frontend preview. Use sample details.</p>}
              <AuthForm mode={page} />
              <p className="auth-switch">{signingUp ? 'Already have an account?' : 'New to let jer?'}{' '}
                <a href={signingUp ? '/auth/sign-in' : '/auth/sign-up'}>{signingUp ? 'Sign in' : 'Create an account'}</a>
              </p>
            </>}
          </section>
        </div>
        <div className="auth-art" aria-hidden="true"><img src={receiptTray} alt="" /></div>
      </div>
    </main>
  )
}
