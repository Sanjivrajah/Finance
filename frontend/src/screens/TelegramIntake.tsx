import { useEffect, useState } from 'react'
import { fetchTelegramStatus, simulateTelegramReceipt, type TelegramStatus } from '../api/client'

interface Props {
  refreshKey: number
  onOpenAudit: (recordCode: string) => void
}

export function TelegramIntake({ refreshKey, onOpenAudit }: Props) {
  const [status, setStatus] = useState<TelegramStatus | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [working, setWorking] = useState(false)
  const [recordCode, setRecordCode] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchTelegramStatus()
      .then((data) => { if (!cancelled) setStatus(data) })
      .catch(() => { if (!cancelled) setError('Telegram intake is unavailable. Check the local API configuration.') })
    return () => { cancelled = true }
  }, [refreshKey])

  async function sendSample() {
    setWorking(true)
    setError(null)
    setRecordCode(null)
    try {
      const { result, bot_replies } = await simulateTelegramReceipt()
      if (!result.ok || !result.record_code) {
        setError(bot_replies[0]?.text ?? 'Could not capture the sample receipt.')
        return
      }
      setRecordCode(result.record_code)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not capture the sample receipt.')
    } finally {
      setWorking(false)
    }
  }

  return (
    <section className="st-card st-telegram-intake" aria-labelledby="telegram-intake-heading">
      <div className="st-card-head">
        <div>
          <h2 className="st-card-title" id="telegram-intake-heading">Telegram intake</h2>
          <p className="st-card-sub">Receipts and voice notes from authorized chats go through the same review rules as web uploads.</p>
        </div>
        {status?.simulator && (
          <button className="btn-secondary btn-sm" type="button" onClick={() => void sendSample()} disabled={working}>
            {working ? 'Capturing…' : 'Simulate Telegram receipt'}
          </button>
        )}
      </div>
      {!status && !error && <p role="status">Checking Telegram intake…</p>}
      {status && (
        <div className="st-status-strip">
          <span>{status.simulator ? 'Local simulator' : status.connected ? 'Bot provider configured' : 'Bot provider unavailable'}</span>
          <span>{status.owner_chat_set ? 'Owner chat configured' : 'Owner chat missing'}</span>
          {status.staff.length > 0 && <span>Staff chats · {status.staff.map(({ name }) => name).join(', ')}</span>}
        </div>
      )}
      {status?.problem && <p className="st-card-sub">{status.problem}</p>}
      {error && <p role="alert" className="form-error">{error}</p>}
      {recordCode && (
        <p role="status">
          Captured <span className="mono-id">{recordCode}</span>{' '}
          <button type="button" className="link-btn" onClick={() => onOpenAudit(recordCode)}>Open audit trail</button>
        </p>
      )}
    </section>
  )
}
