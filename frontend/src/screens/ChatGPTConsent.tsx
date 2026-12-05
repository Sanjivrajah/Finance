import { useEffect, useState } from 'react'
import { consentRequest, goToSignIn, liveAuthEnabled } from '../api/auth.ts'

type Status = 'loading' | 'ready' | 'allow' | 'deny' | 'expired' | 'unavailable'

export function ChatGPTConsent() {
  const request = consentRequest()
  const [status, setStatus] = useState<Status>('loading')
  const [scopes, setScopes] = useState<string[]>([])
  const canConnect = liveAuthEnabled && window.self === window.top && request !== null

  useEffect(() => {
    if (!canConnect) return
    const controller = new AbortController()
    async function load() {
      try {
        const response = await fetch('/api/oauth/consent?request=' + request, {
          cache: 'no-store', redirect: 'error', signal: controller.signal,
        })
        if (response.status === 401) return goToSignIn()
        if (response.status === 400) return setStatus('expired')
        if (!response.ok) throw new Error()
        const info: unknown = await response.json()
        if (typeof info !== 'object' || !info || !('client_name' in info) || info.client_name !== 'ChatGPT'
          || !('scope' in info)) throw new Error()
        const allowed = ['finance:invoices:read', 'finance:approvals:read', 'finance:workspace:read', 'finance:workspace:write']
        const requested = typeof info.scope === 'string' ? info.scope.split(' ') : []
        if (!requested.includes(allowed[0]) || requested.some(scope => !allowed.includes(scope))) throw new Error()
        setScopes(requested)
        setStatus('ready')
      } catch {
        if (!controller.signal.aborted) setStatus('unavailable')
      }
    }
    void load()
    return () => controller.abort()
  }, [canConnect, request])

  async function decide(decision: 'allow' | 'deny') {
    if (status !== 'ready' || !canConnect) return
    setStatus(decision)
    try {
      const response = await fetch('/api/oauth/consent', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, redirect: 'error',
        body: JSON.stringify({ request, decision }),
      })
      if (response.status === 401) return goToSignIn()
      if (response.status === 400) return setStatus('expired')
      if (!response.ok) throw new Error()
      // The authorization server binds this callback to the registered ChatGPT client.
      const result: unknown = await response.json()
      if (typeof result !== 'object' || !result || !('redirect_uri' in result) || typeof result.redirect_uri !== 'string') throw new Error()
      const callback = new URL(result.redirect_uri)
      if (callback.protocol !== 'https:' || callback.username || callback.password) throw new Error()
      window.location.replace(callback.href)
    } catch {
      setStatus('unavailable')
    }
  }

  const pending = status === 'allow' || status === 'deny'
  return <>
    <h1 id="auth-title">Connect ChatGPT</h1>
    {!canConnect || status === 'expired' ? <p className="auth-description" role="alert">
      Start a new Ask Jer connection from ChatGPT to review access.
    </p> : status === 'unavailable' ? <div className="auth-result">
      <p role="alert">Couldn’t check this connection. Try again, or restart the connection in ChatGPT.</p>
      <button type="button" className="auth-button" onClick={() => window.location.reload()}>Try again</button>
    </div> : status === 'loading' ? <p role="status" className="auth-description">Checking the connection request…</p> : <>
      <p className="auth-description">Allow ChatGPT the following access to your let jer workspace?</p>
      <div className="auth-permission">
        <strong>View customer invoices</strong>
        <p>ChatGPT can look up customers, balances due, due dates and payment status when you ask about an invoice.</p>
      </div>
      {scopes.includes('finance:approvals:read') && <div className="auth-permission">
        <strong>View pending approvals</strong>
        <p>ChatGPT can list items waiting for your decision and show their amounts and reasons for review.</p>
      </div>}
      {scopes.includes('finance:workspace:read') && <div className="auth-permission">
        <strong>Read workspace records and evidence</strong>
        <p>ChatGPT can read your ledger, approvals, cash flow, inbox, invoices, knowledge, policies and task history.</p>
      </div>}
      {scopes.includes('finance:workspace:write') && <div className="auth-permission">
        <strong>Make changes you confirm</strong>
        <p>Review each action before ChatGPT changes a record, decides an approval, schedules work or queues a message.</p>
      </div>}
      <div className="auth-actions">
        <button type="button" className="auth-button" disabled={pending} onClick={() => void decide('allow')}>
          {status === 'allow' ? 'Connecting…' : 'Allow access'}
        </button>
        <button type="button" className="auth-button auth-secondary" disabled={pending} onClick={() => void decide('deny')}>
          {status === 'deny' ? 'Returning to ChatGPT…' : 'Deny access'}
        </button>
      </div>
    </>}
  </>
}
