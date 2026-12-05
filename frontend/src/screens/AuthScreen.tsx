import { useEffect, useState, type FormEvent } from 'react'
import { authPath, consentPath, consentRequest, enterWorkspace, liveAuthEnabled, submitCredentials, type AuthMode } from '../api/auth.ts'
import logo from '../assets/logo/let-jer-lockup.svg'
import receiptTray from '../assets/receipt-tray.jpg'
import { Icon } from '../components/Icon.tsx'
import { ChatGPTConsent } from './ChatGPTConsent.tsx'
import './auth.css'

const headings = {
  landing: 'Your finance workspace',
  'sign-in': 'Welcome back',
  'sign-up': 'Create your account',
}

function AuthForm({ mode }: { mode: AuthMode }) {
  const signingUp = mode === 'sign-up'
  const [visible, setVisible] = useState(false)
  const [pending, setPending] = useState(false)
  const [previewComplete, setPreviewComplete] = useState(false)
  const [confirmEmail, setConfirmEmail] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    const form = event.currentTarget
    const data = new FormData(form)
    const email = String(data.get('email')).trim()
    const password = String(data.get('password'))
    if (signingUp && password !== data.get('confirmation')) {
      const confirmation = form.elements.namedItem('confirmation') as HTMLInputElement
      confirmation.setCustomValidity('Enter the same password in both fields.')
      confirmation.reportValidity()
      return
    }
    setError('')
    if (!liveAuthEnabled) {
      form.reset()
      setPreviewComplete(true)
      return
    }
    setPending(true)
    try {
      const result = await submitCredentials(mode, email, password)
      form.reset()
      if (result === 'confirm-email') setConfirmEmail(true)
      else enterWorkspace()
    } catch (cause) {
      setError(cause instanceof TypeError ? 'Couldn’t reach the account service. Check your connection and try again.' :
        cause instanceof Error ? cause.message : 'Please try again.')
      setPending(false)
    }
  }

  if (confirmEmail) return <div className="auth-result" role="status">
    <p>Check your inbox for a confirmation link, then sign in. If you already have an account, you can sign in now.</p>
    <a className="auth-button" href={authPath('/auth/sign-in')}>Sign in</a>
  </div>

  if (previewComplete) {
    return (
      <div className="auth-result">
        <p role="status"><strong>Preview complete.</strong> Your sample details stayed in this page. Connect the account service to {signingUp ? 'create an account' : 'start a session'}.</p>
        <button type="button" className="auth-button" autoFocus onClick={() => { setPreviewComplete(false); setVisible(false) }}>Try again</button>
      </div>
    )
  }

  return (
    <form className="auth-form" method="post" onSubmit={submit} onInput={(event) => {
      const confirm = event.currentTarget.elements.namedItem('confirmation') as HTMLInputElement | null
      confirm?.setCustomValidity('')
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

function AccountPage({ page }: { page: keyof typeof headings }) {
  const landing = page === 'landing'
  const signingUp = page === 'sign-up'
  return <>
    {!landing && <a className="auth-back" href={authPath('/auth')}><Icon name="chevronRight" size={15} /> Back</a>}
    <h1 id="auth-title">{headings[page]}</h1>
    <p className="auth-description">{landing
      ? 'Sign in to manage receipts, invoices, and cashflow for your business.'
      : signingUp ? 'Use the email you’ll sign in with.' : consentRequest() ? 'Sign in to review the access ChatGPT is requesting.' : 'Sign in to your let jer workspace.'}</p>
    {landing ? <div className="auth-actions">
      <a className="auth-button" href={authPath('/auth/sign-in')}>Sign in</a>
      <a className="auth-button auth-secondary" href={authPath('/auth/sign-up')}>Create an account</a>
    </div> : <>
      {!liveAuthEnabled && <p className="auth-preview"><Icon name="eye" />Frontend preview. Use sample details.</p>}
      <AuthForm mode={page} />
      <p className="auth-switch">{signingUp ? 'Already have an account?' : 'New to let jer?'}{' '}
        <a href={authPath(signingUp ? '/auth/sign-in' : '/auth/sign-up')}>{signingUp ? 'Sign in' : 'Create an account'}</a>
      </p>
    </>}
  </>
}

export default function AuthScreen() {
  const path = window.location.pathname.replace(/\/$/, '')
  const connecting = path === consentPath
  const page = path === '/auth/sign-in' ? 'sign-in' : path === '/auth/sign-up' ? 'sign-up' : 'landing'
  const landing = page === 'landing' && !connecting

  useEffect(() => {
    document.title = `${connecting ? 'Connect ChatGPT' : landing ? 'Your finance workspace' : page === 'sign-up' ? 'Create account' : 'Sign in'} | let jer`
  }, [connecting, landing, page])

  return (
    <main className={`auth-page${landing ? ' auth-landing' : ''}`}>
      <div className="auth-layout">
        <div className="auth-column">
          <header className="auth-header">
            <a href={authPath('/auth')} aria-label="let jer home"><img src={logo} alt="let jer" width="152" height="48" /></a>
          </header>
          <section className="auth-content" aria-labelledby="auth-title">
            {connecting ? <ChatGPTConsent /> : <AccountPage page={page} />}
          </section>
        </div>
        <div className="auth-art" aria-hidden="true"><img src={receiptTray} alt="" /></div>
      </div>
    </main>
  )
}
