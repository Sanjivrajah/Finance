import { useEffect, useRef, useState, type FormEvent } from 'react'
import type { ProofCard } from '../api/client.ts'

interface Props {
  card: ProofCard
  saving: boolean
  onSave: (form: FormData) => Promise<void>
  onCancel: () => void
}

export function ProofEvidenceForm({ card, saving, onSave, onCancel }: Props) {
  const firstField = useRef<HTMLInputElement>(null)
  const [error, setError] = useState<string | null>(null)
  const title = `${card.present ? 'Edit' : 'Add'} ${card.title.toLowerCase()}`
  const total = card.total_sen == null
    ? ''
    : `${Math.trunc(card.total_sen / 100)}.${String(card.total_sen % 100).padStart(2, '0')}`

  useEffect(() => {
    firstField.current?.focus()
  }, [])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const enteredTotal = String(fields.get('total_rm')).trim()
    const [ringgit, cents = ''] = enteredTotal.split('.')
    const sen = Number(ringgit) * 100 + Number(cents.padEnd(2, '0'))
    if (!/^\d+(\.\d{1,2})?$/.test(enteredTotal) || !Number.isSafeInteger(sen) || sen <= 0) {
      setError('Enter a total greater than RM 0.00 with up to two decimal places.')
      return
    }
    fields.delete('total_rm')
    fields.set('total_sen', String(sen))
    if (!fields.get('date')) fields.delete('date')
    const file = fields.get('file')
    if (file instanceof File && !file.name) fields.delete('file')
    setError(null)
    try {
      await onSave(fields)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save the document. Try again.')
    }
  }

  return (
    <form className="proof-edit-card proof-evidence-form" aria-label={title} onSubmit={(event) => void submit(event)}>
      <div className="proof-edit-head"><strong>{title}</strong></div>
      <fieldset className="proof-edit-grid" disabled={saving}>
        <label className="field-label">
          <span>{card.title} number (optional)</span>
          <input className="text-input" name="reference_no" ref={firstField} defaultValue={card.ref ?? ''} maxLength={80} />
        </label>
        <label className="field-label">
          <span>Document date (optional)</span>
          <input className="text-input" type="date" name="date" defaultValue={card.date ?? ''} />
        </label>
        <label className="field-label">
          <span>Total (RM)</span>
          <input
            className="text-input mono-num"
            inputMode="decimal"
            name="total_rm"
            defaultValue={total}
            required
          />
        </label>
        <label className="field-label proof-edit-span2">
          <span>{card.document?.url ? 'Replace file (optional)' : 'Attach file (optional)'}</span>
          <input className="text-input" type="file" name="file" accept="application/pdf,image/jpeg,image/png,image/webp" />
          {card.document?.url && <span>Attached file · {card.document.filename}</span>}
        </label>
      </fieldset>
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="confirm-actions">
        <button type="button" className="btn-secondary" onClick={onCancel} disabled={saving}>Cancel</button>
        <button type="submit" className="btn-primary" disabled={saving}>
          {saving ? 'Saving…' : `Save ${card.title.toLowerCase()}`}
        </button>
      </div>
    </form>
  )
}
