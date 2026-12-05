import { invoiceApiEnabled } from '../api/liveInvoices.ts'
import { InvoiceReceivables } from './InvoiceActivity.tsx'
import { useCallback, useEffect, useRef, useState, type DragEvent } from 'react'
import { AnimatePresence } from 'motion/react'
import { TabUnderline } from '../components/MotionPrimitives.tsx'
import {
  fetchLedger,
  fetchTransaction,
  formatDate,
  clockTime,
  formatRM,
  importBankCsv,
  describeBankImport,
  ledgerExportUrl,
  shortMonth,
  type BankImportResult,
  type LedgerEntry,
  type LedgerResponse,
  type LedgerSource,
  type ProofDetail,
} from '../api/client.ts'
import { Icon, type IconName } from '../components/Icon.tsx'
import { ProofDrawer } from './ProofDrawer.tsx'
import type { FocusRequest } from './ApprovalsScreen.tsx'

interface Props {
  refreshKey: number
  focus: FocusRequest<number> | null
  /** Sidebar search: put this text in the Ledger's search box. */
  search?: FocusRequest<string> | null
  onChanged: () => void
  onToast: (message: string) => void
  onOpenAudit: (recordCode: string) => void
  onOpenApproval: (approvalId: number) => void
}

const SOURCE_ICON: Record<LedgerSource, IconName> = {
  bank: 'bank',
  telegram: 'send',
  email: 'mail',
  web: 'file',
  text: 'type',
  voice: 'mic',
}
const SOURCE_LABEL: Record<LedgerSource, string> = {
  bank: 'Bank statement',
  telegram: 'Telegram',
  email: 'Email',
  web: 'Web upload',
  text: 'Typed message',
  voice: 'Voice note',
}

export function LedgerScreen({ refreshKey, focus, search = null, onChanged, onToast, onOpenAudit, onOpenApproval }: Props) {
  const [month, setMonth] = useState<string | null>(null)
  const [filter, setFilter] = useState<'all' | 'proof_found'>('all')
  const [query, setQuery] = useState('')
  const [debounced, setDebounced] = useState('')
  const [data, setData] = useState<LedgerResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [openId, setOpenId] = useState<number | null>(null)
  const [detail, setDetail] = useState<ProofDetail | null>(null)
  const [importing, setImporting] = useState(false)
  const [importError, setImportError] = useState<string | null>(null)
  const [lastImport, setLastImport] = useState<BankImportResult | null>(null)
  const [dragging, setDragging] = useState(false)
  const [exportOpen, setExportOpen] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(query.trim()), 250)
    return () => window.clearTimeout(t)
  }, [query])

  useEffect(() => {
    let cancelled = false
    fetchLedger({ month, filter, q: debounced || undefined })
      .then((res) => {
        if (cancelled) return
        setData(res)
        setError(null)
        if (month === null) setMonth(res.month)
      })
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : 'Could not load the ledger'))
    return () => {
      cancelled = true
    }
  }, [month, filter, debounced, refreshKey])

  // Jump from Approvals / a deep link: open that entry (adjust state while rendering, like Approvals does).
  const [handledNonce, setHandledNonce] = useState<number | null>(null)
  const [jumpTarget, setJumpTarget] = useState<number | null>(null)
  if (focus && focus.nonce !== handledNonce) {
    setHandledNonce(focus.nonce)
    setFilter('all')
    setQuery('')
    setDebounced('')
    setOpenId(focus.target)
    setJumpTarget(focus.target)
  }
  const [handledSearch, setHandledSearch] = useState<number | null>(null)
  if (search && search.nonce !== handledSearch) {
    setHandledSearch(search.nonce)
    setFilter('all')
    setQuery(search.target)
  }

  // Keep the open Proof check live (SSE refresh, credit note queued, price accepted…).
  useEffect(() => {
    if (openId === null) return
    let cancelled = false
    fetchTransaction(openId)
      .then((d) => {
        if (cancelled) return
        setDetail(d)
        if (jumpTarget === openId) {
          if (d.date) setMonth(d.date.slice(0, 7))
          setJumpTarget(null)
        }
      })
      .catch(() => {
        if (cancelled) return
        setDetail(null)
        setOpenId(null)
        onToast('That ledger entry is no longer available')
      })
    return () => {
      cancelled = true
    }
  }, [openId, refreshKey, jumpTarget, onToast])

  const upload = useCallback(
    async (file: File) => {
      setImporting(true)
      setImportError(null)
      try {
        const res = await importBankCsv(file)
        setLastImport(res)
        onToast(`Imported ${file.name} · ${describeBankImport(res)}`)
        onChanged()
      } catch (err) {
        setImportError(err instanceof Error ? err.message : 'Import failed')
      } finally {
        setImporting(false)
      }
    },
    [onChanged, onToast],
  )

  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragging(false)
    const file = e.dataTransfer.files[0]
    if (file) void upload(file)
  }

  const entries = data?.entries ?? []
  const monthLabel = data?.month_label ?? ''
  const selected = month ?? data?.month ?? null
  const dragProps = {
    onDragOver: (e: DragEvent) => {
      e.preventDefault()
      setDragging(true)
    },
    onDragLeave: () => setDragging(false),
    onDrop,
  }

  return (
    <div
      className={`screen split-screen ledger-screen ${openId !== null && detail ? 'with-drawer' : ''} ${dragging ? 'dragging' : ''}`}
      {...dragProps}
    >
      <div className="split-main">
        {invoiceApiEnabled && <InvoiceReceivables />}
        <div className="split-topbar">
          <header className="screen-header ledger-header">
            <div className="ledger-heading">
              <div className="breadcrumb">Books</div>
              <div className="ledger-title-line">
                <h1 className="screen-title">Records</h1>
                {data && (
                  <span className="screen-title-sub">
                    {monthLabel} · <span className="mono-num">{data.counts.all}</span> entr{data.counts.all === 1 ? 'y' : 'ies'}
                  </span>
                )}
              </div>
            </div>
            <div className="header-actions">
              <button type="button" className="btn-secondary" onClick={() => fileInput.current?.click()} disabled={importing}>
                <Icon name="upload" size={13} /> {importing ? 'Importing…' : 'Upload bank statement (CSV)'}
              </button>
              <input
                ref={fileInput}
                type="file"
                accept=".csv,text/csv,text/plain"
                hidden
                aria-label="Bank statement CSV"
                onChange={(e) => {
                  const f = e.target.files?.[0]
                  if (f) void upload(f)
                  e.target.value = ''
                }}
              />
              <div className="menu-wrap">
                <button
                  type="button"
                  className="btn-secondary"
                  aria-haspopup="menu"
                  aria-expanded={exportOpen}
                  onClick={() => setExportOpen((v) => !v)}
                >
                  Export
                  <Icon name="chevronDown" size={13} className="menu-caret" />
                </button>
                {exportOpen && (
                  <div className="menu" role="menu">
                    <a role="menuitem" href={ledgerExportUrl(selected, 'csv')} download onClick={() => setExportOpen(false)}>
                      Ledger CSV <span className="muted small">for your accountant</span>
                    </a>
                    <a role="menuitem" href={ledgerExportUrl(selected, 'zip')} download onClick={() => setExportOpen(false)}>
                      CSV + proof files <span className="muted small">ZIP</span>
                    </a>
                  </div>
                )}
              </div>
            </div>
          </header>

          {importError && (
            <div className="banner banner-danger" role="alert">
              <strong>Couldn’t import that file.</strong> {importError}
            </div>
          )}
          {lastImport && !importError && (
            <div className="banner banner-success import-result" role="status">
              <span>
                <strong>{lastImport.import.filename}</strong> · {describeBankImport(lastImport)}
                {lastImport.import.same_file_before && ' · this exact file was imported before'}
                {lastImport.import.warnings.map((w) => (
                  <span key={w} className="text-warning">
                    {' '}
                    · {w}
                  </span>
                ))}
              </span>
              <button type="button" className="icon-btn" onClick={() => setLastImport(null)} aria-label="Dismiss">
                <Icon name="x" size={14} />
              </button>
            </div>
          )}
          {error && <div className="banner banner-danger">{error}</div>}

          <div className="ledger-toolbar">
            <div className="tabs tabs-flush ledger-tabs" role="tablist" aria-label="Records filter">
              <button type="button" role="tab" aria-selected={filter === 'all'} className={`tab ${filter === 'all' ? 'active' : ''}`} onClick={() => setFilter('all')}>
                All <span className="tab-count mono-num">{data?.counts.all ?? 0}</span>
                {filter === 'all' && <TabUnderline layoutId="ledger-tabs" />}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={filter === 'proof_found'}
                className={`tab ${filter === 'proof_found' ? 'active' : ''}`}
                onClick={() => setFilter('proof_found')}
              >
                All proof found <span className="tab-count mono-num">{data?.counts.proof_found ?? 0}</span>
                {filter === 'proof_found' && <TabUnderline layoutId="ledger-tabs" />}
              </button>
            </div>
            <div className="ledger-toolbar-right">
              <label className="search-input soft ledger-search">
                <Icon name="search" size={14} />
                <input placeholder="Search supplier, amount or SA-code" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search the ledger" />
              </label>
              <label className="month-picker">
                <select value={selected ?? ''} onChange={(e) => setMonth(e.target.value)} aria-label="Month" disabled={!data?.months.length}>
                  {!data?.months.length && <option value="">{selected ? shortMonth(selected) : 'Month'}</option>}
                  {(data?.months ?? []).map((m) => (
                    <option key={m.month} value={m.month}>
                      {shortMonth(m.month)}
                    </option>
                  ))}
                </select>
                <Icon name="chevronDown" size={13} className="month-caret" />
              </label>
            </div>
          </div>
        </div>

        <div className="split-scroll">
          <div className="table ledger-table" role="table" aria-label="Records">
        <div className="table-head ledger-row ledger-head" role="row">
          <span role="columnheader">Date &amp; time</span>
          <span role="columnheader">Description</span>
          <span role="columnheader">Proof</span>
          <span role="columnheader" className="right">
            Amount (RM)
          </span>
        </div>

        {data && entries.length === 0 && (
          <div className="empty-state">
            {data.counts.all === 0 && !debounced ? (
              <>
                <strong>No entries in {monthLabel || 'this month'} yet.</strong> Upload a bank statement CSV or drop receipts
                with <strong>+ Add something</strong>.
              </>
            ) : (
              <>Nothing matches{debounced ? ` “${debounced}”` : ' this filter'}.</>
            )}
          </div>
        )}

        {entries.map((e) => (
          <LedgerRow key={e.id} entry={e} active={openId === e.id} onOpen={() => setOpenId(e.id)} />
        ))}
      </div>

          {data && data.bank_lines.total === 0 && (
            <div className="ledger-empty-import">
              <h3>Start with your bank statement</h3>
              <p>
                Drop a CSV from Maybank, CIMB, Public Bank, RHB or Hong Leong. let jer matches every line to a quotation, bill or
                receipt and shows what’s missing.
              </p>
              <button type="button" className="btn-primary" onClick={() => fileInput.current?.click()}>
                <Icon name="upload" size={14} /> Upload bank statement (CSV)
              </button>
            </div>
          )}
        </div>
      </div>

      <AnimatePresence mode="popLayout">
        {openId !== null && detail && (
          <ProofDrawer
            key={detail.id}
            detail={detail}
            onClose={() => {
              setOpenId(null)
              setDetail(null)
            }}
            onChanged={onChanged}
            onToast={onToast}
            onOpenAudit={onOpenAudit}
            onOpenApproval={onOpenApproval}
            onUpdated={(updated) => setDetail((current) => current?.id === updated.id ? updated : current)}
          />
        )}
      </AnimatePresence>
    </div>
  )
}

function LedgerRow({ entry: e, active, onOpen }: { entry: LedgerEntry; active: boolean; onOpen: () => void }) {
  const money = formatRM(e.amount_sen).replace(/^RM\s/, '')
  return (
    <div
      role="row"
      tabIndex={0}
      className={`table-row ledger-row ${active ? 'open' : ''}`}
      aria-selected={active}
      onClick={onOpen}
      onKeyDown={(ev) => ev.key === 'Enter' && onOpen()}
    >
      <span role="cell" className="ledger-when">
        <span className="ledger-day">{formatDate(e.date)}</span>
        <span className="ledger-time">{clockTime(e.at)}</span>
      </span>
      <span role="cell" className="ledger-desc">
        <span className="ledger-source-tile" title={SOURCE_LABEL[e.source]}>
          <Icon name={SOURCE_ICON[e.source]} size={13} className="source-icon" />
        </span>
        <span className="item-title" title={`${SOURCE_LABEL[e.source]} · ${e.record_code}`}>
          {e.description}
        </span>
        {e.adjusts_record_code && (
          <span className="ledger-tag ledger-tag-adj mono-id" title={`Adjusts ${e.adjusts_record_code}`}>
            Adj · {e.adjusts_record_code}
          </span>
        )}
        {e.adjustment_count > 0 && (
          <span className="ledger-tag ledger-tag-count mono-num" title="Has linked adjustments">
            +{e.adjustment_count} adj
          </span>
        )}
      </span>
      <span role="cell" className={`proof-dot-label tone-${e.proof_tone}`}>
        <span className={`tier-dot tier-${e.proof_tone}`} aria-hidden="true" />
        <span className="proof-dot-text">{e.proof_label}</span>
      </span>
      <span role="cell" className={`right mono-num amount ${e.direction === 'in' ? 'amount-in' : ''}`}>
        {e.direction === 'in' ? '+' : '−'}
        {money}
      </span>
    </div>
  )
}
