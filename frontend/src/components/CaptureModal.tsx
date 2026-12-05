import { useEffect, useRef, useState, type DragEvent, type KeyboardEvent } from 'react'
import {
  captureFile,
  captureText,
  captureVoice,
  fetchMailStatus,
  formatRM,
  importBankCsv,
  pollMailNow,
  simulateInboundEmail,
  type BankImportResult,
  type CaptureResult,
  type MailStatus,
} from '../api/client.ts'
import { CapturePolicyVisual, type CaptureGatePhase } from './CapturePolicyVisual.tsx'
import { Icon } from './Icon.tsx'
import { VoiceRecorderOrb } from './RiveExtras.tsx'
import { StatusPill } from './Status.tsx'
import { BrandMarkLoader } from './BrandVisuals.tsx'

type Mode = 'file' | 'text' | 'voice' | 'bank'

const ACCEPT_FILES = 'image/jpeg,image/png,image/webp,application/pdf'
const ACCEPT_AUDIO = 'audio/webm,audio/ogg,audio/mpeg,audio/mp4,audio/x-m4a,audio/wav,.m4a,.mp3,.wav,.ogg,.webm'

const TEXT_EXAMPLES = [
  'Isi minyak Shell RM 65.20 untuk van tadi',
  'Ali minta advance gaji RM500',
  'Customer Restoran Selera transfer RM 1,200 DuitNow',
]

interface ResultRow {
  key: string
  label: string
  state: 'working' | 'done' | 'error'
  result?: CaptureResult
  error?: string
}

interface Props {
  onClose: () => void
  onCaptured: () => void
  onOpenApproval: (approvalId: number) => void
  onOpenLedger?: () => void
  onOpenAudit: (recordCode: string) => void
}

export function CaptureModal({ onClose, onCaptured, onOpenApproval, onOpenLedger, onOpenAudit }: Props) {
  const [mode, setMode] = useState<Mode>('file')
  const [rows, setRows] = useState<ResultRow[]>([])
  const [dragging, setDragging] = useState(false)
  const [note, setNote] = useState('')
  const [text, setText] = useState('')
  const fileInput = useRef<HTMLInputElement>(null)
  const audioInput = useRef<HTMLInputElement>(null)

  // bank statement CSV
  const [bankBusy, setBankBusy] = useState(false)
  const [bankResult, setBankResult] = useState<BankImportResult | null>(null)
  const bankRunId = bankResult?.audit.run_id
  const [bankError, setBankError] = useState<string | null>(null)
  const bankInput = useRef<HTMLInputElement>(null)

  // email inbox intake
  const [mailStatus, setMailStatus] = useState<MailStatus | null>(null)
  const [mailBusy, setMailBusy] = useState(false)
  const [mailNotice, setMailNotice] = useState<string | null>(null)
  const [mailRecord, setMailRecord] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchMailStatus()
      .then((st) => !cancelled && setMailStatus(st))
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [])

  async function importBank(file: File) {
    setBankBusy(true)
    setBankError(null)
    setBankResult(null)
    try {
      const res = await importBankCsv(file)
      setBankResult(res)
      onCaptured()
    } catch (err) {
      setBankError(err instanceof Error ? err.message : 'Import failed')
    } finally {
      setBankBusy(false)
    }
  }

  // voice recording
  const [recording, setRecording] = useState(false)
  const [seconds, setSeconds] = useState(0)
  const [voiceBlob, setVoiceBlob] = useState<{ blob: Blob; name: string; url: string } | null>(null)
  const [micError, setMicError] = useState<string | null>(null)
  const recordingSession = useRef<{ recorder?: MediaRecorder } | null>(null)

  useEffect(() => {
    if (mode !== 'voice') return
    return () => {
      const rec = recordingSession.current?.recorder
      recordingSession.current = null
      if (rec) {
        rec.onstop = null
        if (rec.state !== 'inactive') rec.stop()
        rec.stream.getTracks().forEach((track) => track.stop())
      }
      setRecording(false)
    }
  }, [mode])

  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => e.key === 'Escape' && !recording && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose, recording])

  useEffect(() => {
    if (!recording) return
    const t = window.setInterval(() => setSeconds((s) => s + 1), 1000)
    return () => window.clearInterval(t)
  }, [recording])

  useEffect(() => () => {
    if (voiceBlob) URL.revokeObjectURL(voiceBlob.url)
  }, [voiceBlob])

  const busy = rows.some((r) => r.state === 'working')
  const latestTier = rows[0]?.state === 'done' ? rows[0].result?.tier : undefined
  const capturePhase: CaptureGatePhase = dragging
    ? 'hover'
    : busy
      ? 'scanning'
      : latestTier === 'green' || latestTier === 'amber' || latestTier === 'red'
        ? latestTier
        : 'idle'

  async function run(label: string, job: () => Promise<CaptureResult>) {
    const key = `${Date.now()}-${Math.random()}`
    setRows((prev) => [{ key, label, state: 'working' }, ...prev])
    try {
      const result = await job()
      setRows((prev) => prev.map((r) => (r.key === key ? { ...r, state: 'done', result } : r)))
      onCaptured()
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Something went wrong'
      setRows((prev) => prev.map((r) => (r.key === key ? { ...r, state: 'error', error: msg } : r)))
    }
  }

  async function uploadFiles(files: FileList | File[]) {
    // Sequential so duplicate checks see earlier uploads in the same batch.
    for (const file of Array.from(files)) {
      await run(file.name, () => captureFile(file, note.trim() || undefined))
    }
  }

  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragging(false)
    if (e.dataTransfer.files.length) void uploadFiles(e.dataTransfer.files)
  }

  async function startRecording() {
    if (recordingSession.current) return
    const session: { recorder?: MediaRecorder } = {}
    recordingSession.current = session
    setMicError(null)
    let stream: MediaStream | undefined
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      if (recordingSession.current !== session) {
        stream.getTracks().forEach((track) => track.stop())
        return
      }
      const mime = ['audio/webm', 'audio/ogg', 'audio/mp4'].find((m) => MediaRecorder.isTypeSupported(m)) ?? ''
      const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined)
      const chunks: Blob[] = []
      rec.ondataavailable = (ev) => ev.data.size && chunks.push(ev.data)
      rec.onstop = () => {
        rec.stream.getTracks().forEach((track) => track.stop())
        recordingSession.current = null
        setRecording(false)
        const type = (rec.mimeType || 'audio/webm').split(';')[0]
        const blob = new Blob(chunks, { type })
        const ext = type.includes('ogg') ? 'ogg' : type.includes('mp4') ? 'm4a' : 'webm'
        setVoiceBlob({ blob, name: `voice-note.${ext}`, url: URL.createObjectURL(blob) })
      }
      session.recorder = rec
      rec.start()
      setSeconds(0)
      setVoiceBlob(null)
      setRecording(true)
    } catch {
      stream?.getTracks().forEach((track) => track.stop())
      if (recordingSession.current !== session) return
      recordingSession.current = null
      setMicError('Microphone not available. You can upload an audio file instead.')
    }
  }

  function stopRecording() {
    const rec = recordingSession.current?.recorder
    if (rec?.state === 'recording') rec.stop()
  }

  function onTextKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submitText()
  }

  function submitText() {
    const value = text.trim()
    if (value.length < 2 || busy) return
    void run(value.length > 40 ? `${value.slice(0, 40)}…` : value, () => captureText(text))
    setText('')
  }

  return (
    <div className="sa-modal-backdrop" onClick={() => !recording && onClose()}>
      <div
        className="sa-modal-card capture-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="capture-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="cap-head">
          <div>
            <h2 id="capture-title" className="sa-inspector-title">Add something</h2>
            <p>Collector reads it, checks your rules, and files it — or asks you.</p>
          </div>
          <button type="button" className="sa-ramp-inspector-close" onClick={onClose} aria-label="Close">
            <Icon name="x" size={16} />
          </button>
        </div>

        <div className="tabs cap-tabs" role="tablist" aria-label="What are you adding?">
          {(
            [
              ['file', 'upload', 'Receipt, invoice or slip'],
              ['text', 'type', 'Type it'],
              ['voice', 'mic', 'Voice note'],
              ['bank', 'bank', 'Bank statement (CSV)'],
            ] as const
          ).map(([key, icon, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={mode === key}
              className={`tab ${mode === key ? 'active' : ''}`}
              onClick={() => setMode(key)}
            >
              <Icon name={icon} size={14} />
              {label}
            </button>
          ))}
        </div>

        {mode === 'file' && (
          <div className="capture-pane" role="tabpanel">
            <div
              className={`cap-drop ${dragging ? 'dragging' : ''}`}
              role="button"
              tabIndex={0}
              aria-label="Upload receipts, invoices or DuitNow slips"
              onClick={() => fileInput.current?.click()}
              onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && fileInput.current?.click()}
              onDragOver={(e) => {
                e.preventDefault()
                setDragging(true)
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
            >
              <CapturePolicyVisual phase={capturePhase} />
              <strong>Drop receipts, invoices or DuitNow slips</strong>
              <span className="cap-drop-cta">↑ Browse files</span>
              <span className="cap-drop-sub">JPEG, PNG, WebP or PDF · up to 15 MB · several at once is fine</span>
            </div>
            <input
              ref={fileInput}
              type="file"
              accept={ACCEPT_FILES}
              multiple
              hidden
              onChange={(e) => {
                if (e.target.files?.length) void uploadFiles(e.target.files)
                e.target.value = ''
              }}
            />
            <label className="sa-modal-field" htmlFor="capture-note">
              <span>
                Note for let jer <span className="muted">(optional)</span>
              </span>
              <input
                id="capture-note"
                className="sa-input"
                placeholder="e.g. paid cash, for the Saturday catering"
                value={note}
                maxLength={500}
                onChange={(e) => setNote(e.target.value)}
              />
            </label>
            {mailStatus?.intake_enabled && (mailStatus.inbound_polling || mailStatus.simulator) && (
              <div className="cap-mail-box">
                <div>
                  {mailStatus.inbound_polling ? (
                    <>
                      <strong>Or email documents directly</strong>
                      <div className="muted">
                        Forward invoices, receipts or bank CSVs to <span className="mono-id">{mailStatus.inbox_address ?? mailStatus.mail_from}</span>
                      </div>
                    </>
                  ) : (
                    <>
                      <strong>Email intake (fake mode)</strong>
                      <div className="muted">Test a supplier emailing an invoice PDF straight into let jer.</div>
                    </>
                  )}
                  {mailNotice && <div className="cap-mail-notice" role="status">{mailNotice}</div>}
                  {mailRecord && (
                    <button type="button" className="link-btn" onClick={() => onOpenAudit(mailRecord)}>
                      Open audit trail
                    </button>
                  )}
                </div>
                {mailStatus.inbound_polling ? (
                  <button
                    type="button"
                    className="sa-btn sa-btn--sm"
                    disabled={mailBusy}
                    onClick={() => {
                      setMailBusy(true)
                      setMailNotice(null)
                      setMailRecord(null)
                      pollMailNow()
                        .then((r) => {
                          const filed = r.results.filter((x) => x.kind === 'intake' || x.kind === 'reply')
                          setMailRecord(filed.flatMap((x) => x.captured_records ?? [])[0] ?? null)
                          setMailNotice(
                            filed.length
                              ? `Processed ${filed.length} new email${filed.length === 1 ? '' : 's'} — screens updated.`
                              : 'Inbox checked · no new financial emails yet.',
                          )
                          if (filed.length) onCaptured()
                        })
                        .catch((err: unknown) => setMailNotice(err instanceof Error ? err.message : 'Inbox check failed'))
                        .finally(() => setMailBusy(false))
                    }}
                  >
                    {mailBusy ? 'Checking…' : 'Check inbox'}
                  </button>
                ) : (
                  <button
                    type="button"
                    className="sa-btn sa-btn--sm"
                    disabled={mailBusy}
                    onClick={() => {
                      setMailBusy(true)
                      setMailNotice(null)
                      setMailRecord(null)
                      simulateInboundEmail('supplier_invoice')
                        .then((r) => {
                          if (!r.ok) {
                            setMailNotice(r.reason ?? 'Could not process the simulated email.')
                            return
                          }
                          const rec = r.captured_records?.[0]
                          setMailRecord(rec ?? null)
                          setMailNotice(rec ? `Filed emailed invoice as ${rec}.` : 'Simulated email processed.')
                          onCaptured()
                        })
                        .catch((err: unknown) => setMailNotice(err instanceof Error ? err.message : 'Simulation failed'))
                        .finally(() => setMailBusy(false))
                    }}
                  >
                    {mailBusy ? 'Reading…' : 'Simulate invoice email'}
                  </button>
                )}
              </div>
            )}
          </div>
        )}

        {mode === 'text' && (
          <div className="capture-pane" role="tabpanel">
            <label className="sa-modal-field" htmlFor="capture-text">
              <span>Tell let jer what happened — English, BM or Manglish</span>
              <textarea
                id="capture-text"
                className="sa-textarea"
                rows={4}
                maxLength={2000}
                placeholder="Tadi beli ais batu kat Kedai Ah Seng RM 24.50, bayar cash"
                value={text}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={onTextKey}
              />
            </label>
            <div className="sa-prompt-chips" aria-label="Examples">
              {TEXT_EXAMPLES.map((ex) => (
                <button key={ex} type="button" className="sa-prompt-chip" onClick={() => setText(ex)}>
                  {ex}
                </button>
              ))}
            </div>
            <div className="sa-modal-actions cap-actions">
              <span className="cap-hint">
                <kbd>⌘</kbd> + <kbd>Enter</kbd> to send
              </span>
              <button
                type="button"
                className="sa-btn sa-btn--primary"
                disabled={text.trim().length < 2 || busy}
                onClick={submitText}
              >
                Send to Collector
              </button>
            </div>
          </div>
        )}

        {mode === 'voice' && (
          <div className="capture-pane" role="tabpanel">
            <div className="cap-recorder">
              <VoiceRecorderOrb recording={recording} busy={busy} />
              {recording ? (
                <button type="button" className="cap-record recording" onClick={stopRecording}>
                  <span className="cap-record-dot" aria-hidden="true">
                    <Icon name="stop" size={13} />
                  </span>
                  <span>
                    Stop · <span className="mono-num">{formatSeconds(seconds)}</span>
                  </span>
                </button>
              ) : (
                <button type="button" className="cap-record" onClick={() => void startRecording()} disabled={busy}>
                  <span className="cap-record-dot" aria-hidden="true">
                    <Icon name="mic" size={13} />
                  </span>
                  <span>{voiceBlob ? 'Record again' : 'Start recording'}</span>
                </button>
              )}
              <span className="cap-or">or</span>
              <button
                type="button"
                className="sa-btn sa-btn--sm"
                onClick={() => audioInput.current?.click()}
                disabled={recording}
              >
                <Icon name="upload" size={13} /> Upload audio
              </button>
              <input
                ref={audioInput}
                type="file"
                accept={ACCEPT_AUDIO}
                hidden
                onChange={(e) => {
                  const f = e.target.files?.[0]
                  if (f) void run(f.name, () => captureVoice(f, f.name))
                  e.target.value = ''
                }}
              />
            </div>
            {micError && <p className="cap-error">{micError}</p>}
            {voiceBlob && !recording && (
              <div className="cap-preview">
                <audio controls src={voiceBlob.url} />
                <button
                  type="button"
                  className="sa-btn sa-btn--primary"
                  disabled={busy}
                  onClick={() => {
                    const v = voiceBlob
                    void run('Voice note', () => captureVoice(v.blob, v.name))
                    setVoiceBlob(null)
                  }}
                >
                  Send to Collector
                </button>
              </div>
            )}
            <p className="cap-say">Say something like “Bayar pomen lori RM 350 semalam, nanti I hantar resit.”</p>
          </div>
        )}

        {mode === 'bank' && (
          <div className="capture-pane" role="tabpanel">
            <div
              className="cap-drop"
              role="button"
              tabIndex={0}
              aria-label="Upload a bank statement CSV"
              aria-busy={bankBusy}
              onClick={() => bankInput.current?.click()}
              onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && bankInput.current?.click()}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault()
                const f = e.dataTransfer.files[0]
                if (f) void importBank(f)
              }}
            >
              <span className="cap-drop-icon" aria-hidden="true">
                {bankBusy ? <span className="spinner" /> : <Icon name="bank" size={18} />}
              </span>
              <strong>{bankBusy ? 'Importing and matching…' : 'Upload a bank statement (CSV)'}</strong>
              {!bankBusy && <span className="cap-drop-cta">↑ Browse for a CSV</span>}
              <span className="cap-drop-sub">Maybank, CIMB, Public Bank, RHB, Hong Leong · day-first dates · up to 15 MB</span>
            </div>
            <input
              ref={bankInput}
              type="file"
              accept=".csv,text/csv,text/plain"
              hidden
              aria-label="Bank statement CSV"
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) void importBank(f)
                e.target.value = ''
              }}
            />
            {bankError && (
              <p className="cap-error" role="alert">
                {bankError}
              </p>
            )}
            {bankResult && (
              <div className="cap-bank-result" role="status">
                <Icon name="check" size={16} />
                <span className="cap-bank-main">
                  <strong>{bankResult.import.filename}</strong>
                  <span>
                    {bankResult.import.new_lines} new · {bankResult.import.duplicate_lines} already imported ·{' '}
                    {bankResult.audit.matched} matched · {bankResult.audit.missing_receipts} need a receipt ·{' '}
                    {bankResult.audit.mismatches} don’t match
                  </span>
                </span>
                {bankRunId && (
                  <button type="button" className="link-btn" onClick={() => onOpenAudit(bankRunId)}>
                    View audit run
                  </button>
                )}
                {onOpenLedger && (
                  <button type="button" className="sa-btn sa-btn--sm" onClick={onOpenLedger}>
                    Open Records
                  </button>
                )}
              </div>
            )}
          </div>
        )}

        {rows.length > 0 && (
          <>
            <div className="cap-results-label" id="capture-results-label">
              This session
            </div>
            <ul className="cap-results" aria-live="polite" aria-labelledby="capture-results-label">
              {rows.map((row) => (
                <li key={row.key} className="cap-result">
                  {row.state === 'working' && (
                    <>
                      <span className="cap-result-icon" aria-hidden="true">
                        <BrandMarkLoader size={20} />
                      </span>
                      <span className="cap-result-main">
                        <strong>{row.label}</strong>
                        <span>Collector is reading it…</span>
                      </span>
                    </>
                  )}
                  {row.state === 'error' && (
                    <>
                      <span className="cap-result-icon bad" aria-hidden="true">
                        <Icon name="alert" size={14} />
                      </span>
                      <span className="cap-result-main">
                        <strong>{row.label}</strong>
                        <span className="cap-result-error">{row.error}</span>
                      </span>
                    </>
                  )}
                  {row.state === 'done' && row.result && (
                    <>
                      <span className="mono-id cap-code">{row.result.record_code}</span>
                      <span className="cap-result-main">
                        <strong>{row.result.approval.title}</strong>
                        <span>{row.result.approval.subtitle}</span>
                      </span>
                      <span className="mono-num cap-amount">{formatRM(row.result.approval.amount_sen)}</span>
                      <StatusPill status={row.result.status} />
                      <button
                        type="button"
                        className="link-btn"
                        onClick={() => onOpenApproval(row.result!.approval.id)}
                      >
                        Open
                      </button>
                    </>
                  )}
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  )
}

function formatSeconds(s: number): string {
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}
