import { useEffect, useState } from 'react'
import {
  fetchInvoiceReceivables, fetchSentInvoices, formatRM, type InvoiceReceivable, type SentInvoiceEmail,
} from '../api/liveInvoices.ts'
import { useInvoiceEvents } from '../api/useInvoiceEvents.ts'

export function InvoiceReceivables() {
  const [entries, setEntries] = useState<InvoiceReceivable[]>([])
  useEffect(() => {
    let active = true
    void fetchInvoiceReceivables().then((data) => {
      if (active) setEntries(data.entries)
    }).catch(() => undefined)
    return () => { active = false }
  }, [])
  useInvoiceEvents(() => void fetchInvoiceReceivables().then((data) => setEntries(data.entries)).catch(() => undefined))

  if (!entries.length) return null
  return (
    <section className="inv-live-panel inv-card" aria-label="Invoice receivables">
      <h2 className="inv-card-title">Invoice receivables</h2>
      <ul className="inv-recent-list">
        {entries.map((entry) => (
          <li key={entry.id} className="inv-recent-row">
            <div>
              <span className="mono-id">{entry.record_code}</span> · <strong>{entry.counterparty_name}</strong>
              <div className="muted small">{entry.reference_no} · Due {entry.due_date}</div>
            </div>
            <div className="inv-recent-actions">
              <span className="mono-num">{formatRM(entry.amount_sen)}</span>
              <a href={entry.pdf_url} target="_blank" rel="noreferrer">Invoice PDF</a>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function SentInvoiceEmails() {
  const [messages, setMessages] = useState<SentInvoiceEmail[]>([])
  useEffect(() => {
    let active = true
    void fetchSentInvoices().then((data) => {
      if (active) setMessages(data.messages)
    }).catch(() => undefined)
    return () => { active = false }
  }, [])
  useInvoiceEvents(() => void fetchSentInvoices().then((data) => setMessages(data.messages)).catch(() => undefined))

  if (!messages.length) return null
  return (
    <section className="inv-live-panel inv-card" aria-label="Sent invoice emails">
      <h2 className="inv-card-title">Sent invoice emails</h2>
      <ul className="inv-recent-list">
        {messages.map((message) => (
          <li key={message.id} className="inv-recent-row">
            <details>
              <summary>{message.subject} · To {message.to}</summary>
              <p className="inv-email-body">{message.body}</p>
              <a href={message.pdf_url} target="_blank" rel="noreferrer">{message.invoice_number}.pdf</a>
              {message.provider === 'fake' && <p className="muted small">Recorded in the local demo outbox.</p>}
            </details>
          </li>
        ))}
      </ul>
    </section>
  )
}
