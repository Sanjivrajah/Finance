import { LocalServices } from '../components/LocalServices'
import { useEffect, useMemo, useState } from 'react'
import {
  fetchAppSettings,
  reindexBrainKnowledge,
  testEmailSettings,
  testImapSettings,
  testOpenAiSettings,
  testTelegramSettings,
  updateAppSettings,
  type AppSettingsResponse,
  type ConnectionTestResult,
  type MaskedSecret,
  type SettingOption,
  type SettingsPatchPayload,
  type StaffChatEntry,
} from '../api/client.ts'
import { receiptApiEnabled } from '../api/receiptTransport'
import { TelegramIntake } from './TelegramIntake.tsx'
import { Icon } from '../components/Icon.tsx'
import { TabUnderline } from '../components/MotionPrimitives.tsx'

export type SettingsTab = 'ai' | 'telegram' | 'email' | 'workspace' | 'local-services'

interface Props {
  tab: SettingsTab
  onTabChange: (tab: SettingsTab) => void
  refreshKey: number
  onChanged: () => void
  onToast: (message: string) => void
  onGoPolicy: () => void
  onOpenAudit: (recordCode: string) => void
}

interface FormState {
  // AI
  model_provider: 'fake' | 'openai'
  openai_api_key: string
  openai_model_default: string
  openai_reasoning_effort: string
  openai_transcribe_model: string
  // Voice
  voice_provider: '' | 'fake' | 'openai' | 'live'
  openai_voice_model: string
  openai_voice: string
  openai_voice_reasoning_effort: string
  openai_voice_transcribe_model: string
  openai_live_model: string
  openai_live_backend_model: string
  openai_live_backend_reasoning_effort: string
  openai_live_service_tier: string
  // Brain
  embedding_provider: 'fake' | 'openai'
  openai_embedding_model: string
  memory_min_evidence: number
  learner_enabled: boolean
  // Telegram
  telegram_provider: 'fake' | 'telegram'
  telegram_bot_token: string
  telegram_owner_chat_id: string
  telegram_staff: StaffChatEntry[]
  // Email
  mail_provider: 'fake' | 'smtp' | 'resend'
  mail_from: string
  mail_reply_to: string
  mail_redirect_to: string
  mail_redirect_mode: 'demo_only' | 'all' | 'off'
  smtp_host: string
  smtp_port: number
  smtp_user: string
  smtp_password: string
  smtp_use_ssl: boolean
  resend_api_key: string
  mail_inbound_provider: 'fake' | 'imap'
  imap_host: string
  imap_port: number
  imap_user: string
  imap_password: string
  imap_folder: string
  mail_poll_seconds: number
  mail_intake_enabled: boolean
  mail_intake_text_enabled: boolean
  // Automation & workspace
  chaser_undo_seconds: number
  chaser_loop_enabled: boolean
  chaser_scan_seconds: number
  orchestrator_engine: 'langgraph' | 'python'
  company_name: string
  owner_name: string
  safety_buffer_rm: string
}

const TABS: { key: SettingsTab; label: string }[] = [
  { key: 'ai', label: 'AI & Speed' },
  { key: 'telegram', label: 'Telegram' },
  { key: 'email', label: 'Email' },
  { key: 'workspace', label: 'Workspace & Automation' },
  { key: 'local-services', label: 'Local services' },
]

function formFromServer(data: AppSettingsResponse): FormState {
  const bufferSen = data.workspace.safety_buffer_sen ?? 0
  return {
    model_provider: data.ai.model_provider,
    openai_api_key: '',
    openai_model_default: data.ai.openai_model_default,
    openai_reasoning_effort: data.ai.openai_reasoning_effort,
    openai_transcribe_model: data.ai.openai_transcribe_model,
    voice_provider: data.voice.voice_provider,
    openai_voice_model: data.voice.openai_voice_model,
    openai_voice: data.voice.openai_voice,
    openai_voice_reasoning_effort: data.voice.openai_voice_reasoning_effort,
    openai_voice_transcribe_model: data.voice.openai_voice_transcribe_model,
    openai_live_model: data.voice.openai_live_model,
    openai_live_backend_model: data.voice.openai_live_backend_model,
    openai_live_backend_reasoning_effort: data.voice.openai_live_backend_reasoning_effort,
    openai_live_service_tier: data.voice.openai_live_service_tier,
    embedding_provider: data.brain.embedding_provider,
    openai_embedding_model: data.brain.openai_embedding_model,
    memory_min_evidence: data.brain.memory_min_evidence,
    learner_enabled: data.brain.learner_enabled,
    telegram_provider: data.telegram.telegram_provider,
    telegram_bot_token: '',
    telegram_owner_chat_id: data.telegram.telegram_owner_chat_id,
    telegram_staff: data.telegram.telegram_staff.map((s) => ({ ...s })),
    mail_provider: data.email.mail_provider,
    mail_from: data.email.mail_from,
    mail_reply_to: data.email.mail_reply_to,
    mail_redirect_to: data.email.mail_redirect_to,
    mail_redirect_mode: data.email.mail_redirect_mode,
    smtp_host: data.email.smtp_host,
    smtp_port: data.email.smtp_port,
    smtp_user: data.email.smtp_user,
    smtp_password: '',
    smtp_use_ssl: data.email.smtp_use_ssl,
    resend_api_key: '',
    mail_inbound_provider: data.email.mail_inbound_provider,
    imap_host: data.email.imap_host,
    imap_port: data.email.imap_port,
    imap_user: data.email.imap_user,
    imap_password: '',
    imap_folder: data.email.imap_folder,
    mail_poll_seconds: data.email.mail_poll_seconds,
    mail_intake_enabled: data.email.mail_intake_enabled,
    mail_intake_text_enabled: data.email.mail_intake_text_enabled,
    chaser_undo_seconds: data.automation.chaser_undo_seconds,
    chaser_loop_enabled: data.automation.chaser_loop_enabled,
    chaser_scan_seconds: data.automation.chaser_scan_seconds,
    orchestrator_engine: data.automation.orchestrator_engine,
    company_name: data.workspace.company_name ?? '',
    owner_name: data.workspace.owner_name ?? '',
    safety_buffer_rm: bufferSen ? String(Math.round(bufferSen / 100)) : '0',
  }
}

function buildPatch(form: FormState, initial: FormState, clearSecrets: Set<string>): SettingsPatchPayload {
  const patch: SettingsPatchPayload = {}
  const scalarKeys: (keyof FormState)[] = [
    'model_provider',
    'openai_model_default',
    'openai_reasoning_effort',
    'openai_transcribe_model',
    'voice_provider',
    'openai_voice_model',
    'openai_voice',
    'openai_voice_reasoning_effort',
    'openai_voice_transcribe_model',
    'openai_live_model',
    'openai_live_backend_model',
    'openai_live_backend_reasoning_effort',
    'openai_live_service_tier',
    'embedding_provider',
    'openai_embedding_model',
    'memory_min_evidence',
    'learner_enabled',
    'telegram_provider',
    'telegram_owner_chat_id',
    'mail_provider',
    'mail_from',
    'mail_reply_to',
    'mail_redirect_to',
    'mail_redirect_mode',
    'smtp_host',
    'smtp_port',
    'smtp_user',
    'smtp_use_ssl',
    'mail_inbound_provider',
    'imap_host',
    'imap_port',
    'imap_user',
    'imap_folder',
    'mail_poll_seconds',
    'mail_intake_enabled',
    'mail_intake_text_enabled',
    'chaser_undo_seconds',
    'chaser_loop_enabled',
    'chaser_scan_seconds',
    'orchestrator_engine',
    'company_name',
    'owner_name',
  ]

  for (const key of scalarKeys) {
    if (form[key] !== initial[key]) {
      ;(patch as Record<string, unknown>)[key] = form[key]
    }
  }

  // Secrets: only send if user typed a new value
  const secretKeys = ['openai_api_key', 'telegram_bot_token', 'smtp_password', 'resend_api_key', 'imap_password'] as const
  for (const key of secretKeys) {
    if (form[key].trim()) {
      patch[key] = form[key].trim()
    }
  }
  if (clearSecrets.size > 0) {
    patch.clear_secrets = Array.from(clearSecrets)
  }

  // Staff list
  const cleanStaff = form.telegram_staff
    .map((s) => ({ chat_id: s.chat_id.trim(), name: s.name.trim() || 'Staff' }))
    .filter((s) => s.chat_id)
  if (JSON.stringify(cleanStaff) !== JSON.stringify(initial.telegram_staff)) {
    patch.telegram_staff = cleanStaff
  }

  // Safety buffer RM -> sen
  if (form.safety_buffer_rm !== initial.safety_buffer_rm) {
    const parsed = Number(form.safety_buffer_rm.replace(/[^0-9.]/g, ''))
    if (Number.isFinite(parsed) && parsed >= 0) {
      patch.safety_buffer_sen = Math.round(parsed * 100)
    }
  }

  return patch
}

function SelectOrCustom({
  id,
  value,
  options,
  onChange,
  placeholder,
}: {
  id: string
  value: string
  options: SettingOption[]
  onChange: (value: string) => void
  placeholder?: string
}) {
  const known = options.some((o) => o.value === value)
  return (
    <div className="st-select-wrap">
      <select
        id={id}
        className="st-input"
        value={known ? value : '__custom__'}
        onChange={(e) => {
          if (e.target.value !== '__custom__') onChange(e.target.value)
        }}
      >
        {options.map((opt) => (
          <option key={opt.value || '__empty__'} value={opt.value}>
            {opt.label}
          </option>
        ))}
        {!known && <option value="__custom__">Custom: {value}</option>}
      </select>
      <input
        type="text"
        className="st-input st-input-mono"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder || 'Or type any model ID'}
        aria-label={`${id} custom model id`}
      />
    </div>
  )
}

function SecretInput({
  id,
  secret,
  value,
  cleared,
  placeholder,
  onChange,
  onToggleClear,
}: {
  id: string
  secret: MaskedSecret
  value: string
  cleared: boolean
  placeholder: string
  onChange: (value: string) => void
  onToggleClear: () => void
}) {
  return (
    <div className="st-secret-row">
      <input
        id={id}
        type="password"
        autoComplete="new-password"
        className="st-input st-input-mono"
        value={value}
        disabled={cleared}
        onChange={(e) => onChange(e.target.value)}
        placeholder={
          cleared
            ? 'Will be cleared on save'
            : secret.is_set
              ? `Saved (${secret.masked}) — leave blank to keep`
              : placeholder
        }
      />
      {secret.is_set && (
        <button
          type="button"
          className={`btn-secondary btn-sm ${cleared ? 'st-btn-warn' : ''}`}
          onClick={onToggleClear}
        >
          {cleared ? 'Undo clear' : 'Clear'}
        </button>
      )}
    </div>
  )
}

function TestFeedback({ result }: { result: ConnectionTestResult | null }) {
  if (!result) return null
  return (
    <div className={`st-test-banner ${result.ok ? 'st-test-ok' : 'st-test-err'}`}>
      <Icon name={result.ok ? 'check' : 'alert'} size={14} />
      <span>{result.message}</span>
    </div>
  )
}

export function SettingsScreen({ tab, onTabChange, refreshKey, onChanged, onToast, onGoPolicy, onOpenAudit }: Props) {
  const [data, setData] = useState<AppSettingsResponse | null>(null)
  const [form, setForm] = useState<FormState | null>(null)
  const [initial, setInitial] = useState<FormState | null>(null)
  const [clearSecrets, setClearSecrets] = useState<Set<string>>(new Set())
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Connection test states
  const [testingKey, setTestingKey] = useState<string | null>(null)
  const [openaiTest, setOpenaiTest] = useState<ConnectionTestResult | null>(null)
  const [telegramTest, setTelegramTest] = useState<ConnectionTestResult | null>(null)
  const [emailTest, setEmailTest] = useState<ConnectionTestResult | null>(null)
  const [imapTest, setImapTest] = useState<ConnectionTestResult | null>(null)
  const [testEmailTo, setTestEmailTo] = useState('')
  const [reindexing, setReindexing] = useState(false)

  useEffect(() => {
    let cancelled = false
    fetchAppSettings()
      .then((res) => {
        if (cancelled) return
        setData(res)
        const nextForm = formFromServer(res)
        setForm(nextForm)
        setInitial(nextForm)
        setClearSecrets(new Set())
        setError(null)
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [refreshKey])

  const patch = useMemo(() => {
    if (!form || !initial) return {}
    return buildPatch(form, initial, clearSecrets)
  }, [form, initial, clearSecrets])

  const dirtyCount = useMemo(() => Object.keys(patch).length, [patch])

  const setField = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((prev) => (prev ? { ...prev, [key]: value } : prev))
  }

  const toggleClearSecret = (secretField: string) => {
    setClearSecrets((prev) => {
      const next = new Set(prev)
      if (next.has(secretField)) next.delete(secretField)
      else next.add(secretField)
      return next
    })
  }

  const handleDiscard = () => {
    if (!initial) return
    setForm({ ...initial, telegram_staff: initial.telegram_staff.map((s) => ({ ...s })) })
    setClearSecrets(new Set())
  }

  const handleSave = async () => {
    if (!form || !initial || dirtyCount === 0) return
    setSaving(true)
    setError(null)
    try {
      const res = await updateAppSettings(patch)
      setData(res)
      const nextForm = formFromServer(res)
      setForm(nextForm)
      setInitial(nextForm)
      setClearSecrets(new Set())
      const n = res.changed_fields?.length ?? dirtyCount
      onToast(`Saved ${n} setting${n === 1 ? '' : 's'} — live workers reloaded.`)
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setSaving(false)
    }
  }

  const runTest = async (
    key: string,
    fn: () => Promise<ConnectionTestResult>,
    setter: (res: ConnectionTestResult) => void,
  ) => {
    setTestingKey(key)
    try {
      const res = await fn()
      setter(res)
    } catch (err) {
      setter({ ok: false, mode: 'error', message: err instanceof Error ? err.message : String(err) })
    } finally {
      setTestingKey(null)
    }
  }

  const handleReindex = async () => {
    setReindexing(true)
    try {
      const res = await reindexBrainKnowledge()
      onToast(res.message)
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setReindexing(false)
    }
  }

  if (loading || !data || !form) {
    return (
      <div className="screen settings-screen">
        <div className="st-topbar">
          <header className="screen-header">
            <div>
              <div className="breadcrumb">Finance · Configuration</div>
              <h1 className="screen-title">Settings</h1>
            </div>
          </header>
        </div>
        <div className="screen-loading muted">{error ? `Error: ${error}` : 'Loading settings…'}</div>
      </div>
    )
  }

  const companyLabel = data.workspace.company_name || 'Kopi & Co'
  const localTelegram = receiptApiEnabled && tab === 'telegram'

  return (
    <div className="screen settings-screen">
      <div className="st-topbar">
        <header className="screen-header">
          <div>
            <div className="breadcrumb">{companyLabel} · Configuration</div>
            <h1 className="screen-title">Settings</h1>
          </div>
          {!localTelegram && <div className="header-actions">
            {dirtyCount > 0 && (
              <>
                <span className="sa-pill sa-pill--ask">
                  {dirtyCount} unsaved {dirtyCount === 1 ? 'change' : 'changes'}
                </span>
                <button type="button" className="btn-secondary" onClick={handleDiscard} disabled={saving}>
                  Discard
                </button>
              </>
            )}
            <button
              type="button"
              className="btn-dark"
              onClick={handleSave}
              disabled={saving || dirtyCount === 0}
            >
              <Icon name="check" size={14} /> {saving ? 'Saving…' : 'Save settings'}
            </button>
          </div>}
        </header>
        <nav className="tabs tabs-flush" aria-label="Settings sections">
          {TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              className={`tab ${tab === t.key ? 'active' : ''}`}
              aria-current={tab === t.key ? 'page' : undefined}
              onClick={() => onTabChange(t.key)}
            >
              {t.label}
              {tab === t.key && <TabUnderline layoutId="st-tabs" />}
            </button>
          ))}
        </nav>
      </div>

      <div className="st-scroll">
        <div className="st-body">
          {error && <div className="banner banner-danger">{error}</div>}

        {/* Status strip */}
        {!localTelegram && <div className="st-status-strip">
          <div className="st-status-chip">
            <span className={`st-dot ${data.ai.model_provider === 'openai' ? 'on' : 'idle'}`} />
            <span>AI: <strong>{data.ai.model_provider === 'openai' ? data.ai.openai_model_default : 'Offline fake'}</strong></span>
          </div>
          <div className="st-status-chip">
            <span className={`st-dot ${data.voice.effective_voice_mode !== 'fake' ? 'on' : 'idle'}`} />
            <span>Voice: <strong>{data.voice.effective_voice_mode}</strong></span>
          </div>
          <div className="st-status-chip">
            <span className={`st-dot ${data.workers.telegram_poll ? 'on' : 'idle'}`} />
            <span>Telegram: <strong>{data.workers.telegram_poll ? 'Polling live' : data.telegram.telegram_provider}</strong></span>
          </div>
          <div className="st-status-chip">
            <span className={`st-dot ${data.email.mail_provider !== 'fake' ? 'on' : 'idle'}`} />
            <span>Email: <strong>{data.email.mail_provider}</strong> / <strong>{data.workers.mail_poll ? 'IMAP live' : data.email.mail_inbound_provider}</strong></span>
          </div>
        </div>}

        {/* ============================================================ TAB 1: AI & SPEED */}
        {tab === 'ai' && (
          <div className="st-stack">
            <section className="st-card">
              <div className="st-card-head">
                <div>
                  <h2 className="st-card-title">Core AI &amp; Model Speed</h2>
                  <p className="st-card-sub">
                    Controls the LLM used by Collector, Auditor, Chaser, Treasury Sentinel, and Mail Drafter. Lower reasoning effort means faster responses and lower token cost.
                  </p>
                </div>
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={testingKey === 'openai'}
                  onClick={() => runTest('openai', testOpenAiSettings, setOpenaiTest)}
                >
                  {testingKey === 'openai' ? 'Testing…' : 'Test OpenAI'}
                </button>
              </div>
              <TestFeedback result={openaiTest} />

              <div className="st-grid">
                <div className="st-field">
                  <label className="st-label">AI Provider</label>
                  <div className="segmented">
                    <button
                      type="button"
                      className={form.model_provider === 'fake' ? 'active' : ''}
                      onClick={() => setField('model_provider', 'fake')}
                    >
                      Fake · Offline
                    </button>
                    <button
                      type="button"
                      className={form.model_provider === 'openai' ? 'active' : ''}
                      onClick={() => setField('model_provider', 'openai')}
                    >
                      OpenAI · Live
                    </button>
                  </div>
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-openai-key">OpenAI API Key</label>
                  <SecretInput
                    id="st-openai-key"
                    secret={data.ai.openai_api_key}
                    value={form.openai_api_key}
                    cleared={clearSecrets.has('openai_api_key')}
                    placeholder="sk-…"
                    onChange={(v) => setField('openai_api_key', v)}
                    onToggleClear={() => toggleClearSecret('openai_api_key')}
                  />
                </div>

                <div className="st-field st-span-2">
                  <label className="st-label" htmlFor="st-default-model">Default Agent Model</label>
                  <SelectOrCustom
                    id="st-default-model"
                    value={form.openai_model_default}
                    options={data.options.agent_models}
                    onChange={(v) => setField('openai_model_default', v)}
                  />
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-reasoning">Reasoning Effort (Speed vs Depth)</label>
                  <select
                    id="st-reasoning"
                    className="st-input"
                    value={form.openai_reasoning_effort}
                    onChange={(e) => setField('openai_reasoning_effort', e.target.value)}
                  >
                    {data.options.reasoning_efforts.map((o) => (
                      <option key={o.value || 'default'} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                  <span className="st-hint">Ignored automatically for non-reasoning models like gpt-4.1-mini.</span>
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-transcribe">Voice Note Transcription Model</label>
                  <input
                    id="st-transcribe"
                    type="text"
                    className="st-input st-input-mono"
                    value={form.openai_transcribe_model}
                    onChange={(e) => setField('openai_transcribe_model', e.target.value)}
                  />
                </div>
              </div>
            </section>

            <section className="st-card">
              <div className="st-card-head">
                <div>
                  <h2 className="st-card-title">Voice CFO &amp; Latency</h2>
                  <p className="st-card-sub">
                    Choose between Realtime (single speech-to-speech model) and GPT-Live (full-duplex voice + dedicated reasoning backend with optional Priority fast tier).
                  </p>
                </div>
              </div>

              <div className="st-grid">
                <div className="st-field">
                  <label className="st-label" htmlFor="st-voice-provider">Voice Provider</label>
                  <select
                    id="st-voice-provider"
                    className="st-input"
                    value={form.voice_provider}
                    onChange={(e) => setField('voice_provider', e.target.value as FormState['voice_provider'])}
                  >
                    <option value="">Follow AI Provider ({form.model_provider})</option>
                    <option value="fake">Fake · Simulated text turns</option>
                    <option value="openai">OpenAI Realtime (speech-to-speech)</option>
                    <option value="live">GPT-Live (full-duplex + backend model)</option>
                  </select>
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-voice-persona">Voice Persona</label>
                  <select
                    id="st-voice-persona"
                    className="st-input"
                    value={form.openai_voice}
                    onChange={(e) => setField('openai_voice', e.target.value)}
                  >
                    {data.options.voices.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-rt-model">Realtime Model</label>
                  <SelectOrCustom
                    id="st-rt-model"
                    value={form.openai_voice_model}
                    options={data.options.voice_models}
                    onChange={(v) => setField('openai_voice_model', v)}
                  />
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-rt-effort">Realtime Reasoning Effort</label>
                  <select
                    id="st-rt-effort"
                    className="st-input"
                    value={form.openai_voice_reasoning_effort}
                    onChange={(e) => setField('openai_voice_reasoning_effort', e.target.value)}
                  >
                    {data.options.reasoning_efforts.map((o) => (
                      <option key={o.value || 'default'} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-live-model">GPT-Live Voice Model</label>
                  <SelectOrCustom
                    id="st-live-model"
                    value={form.openai_live_model}
                    options={data.options.live_models}
                    onChange={(v) => setField('openai_live_model', v)}
                  />
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-live-backend">GPT-Live Backend Model</label>
                  <SelectOrCustom
                    id="st-live-backend"
                    value={form.openai_live_backend_model}
                    options={data.options.agent_models}
                    onChange={(v) => setField('openai_live_backend_model', v)}
                  />
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-live-effort">GPT-Live Backend Reasoning Effort</label>
                  <select
                    id="st-live-effort"
                    className="st-input"
                    value={form.openai_live_backend_reasoning_effort}
                    onChange={(e) => setField('openai_live_backend_reasoning_effort', e.target.value)}
                  >
                    {data.options.reasoning_efforts.map((o) => (
                      <option key={o.value || 'default'} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-live-tier">GPT-Live Speed / Service Tier</label>
                  <select
                    id="st-live-tier"
                    className="st-input"
                    value={form.openai_live_service_tier}
                    onChange={(e) => setField('openai_live_service_tier', e.target.value)}
                  >
                    {data.options.service_tiers.map((o) => (
                      <option key={o.value || 'default'} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            </section>

            <section className="st-card">
              <div className="st-card-head">
                <div>
                  <h2 className="st-card-title">Company Brain &amp; Embeddings</h2>
                  <p className="st-card-sub">
                    Powers semantic search over company policies, supplier notes, and learned owner habits. Re-index after switching embedding providers.
                  </p>
                </div>
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={reindexing}
                  onClick={handleReindex}
                >
                  {reindexing ? 'Re-indexing…' : 'Re-index knowledge'}
                </button>
              </div>

              <div className="st-grid">
                <div className="st-field">
                  <label className="st-label">Embedding Provider</label>
                  <div className="segmented">
                    <button
                      type="button"
                      className={form.embedding_provider === 'fake' ? 'active' : ''}
                      onClick={() => setField('embedding_provider', 'fake')}
                    >
                      Fake · Local hash
                    </button>
                    <button
                      type="button"
                      className={form.embedding_provider === 'openai' ? 'active' : ''}
                      onClick={() => setField('embedding_provider', 'openai')}
                    >
                      OpenAI · Semantic
                    </button>
                  </div>
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-embed-model">Embedding Model</label>
                  <SelectOrCustom
                    id="st-embed-model"
                    value={form.openai_embedding_model}
                    options={data.options.embedding_models}
                    onChange={(v) => setField('openai_embedding_model', v)}
                  />
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-min-evidence">Min Decisions Before Learning Applies</label>
                  <input
                    id="st-min-evidence"
                    type="number"
                    min={1}
                    max={20}
                    className="st-input mono-num"
                    value={form.memory_min_evidence}
                    onChange={(e) => setField('memory_min_evidence', Math.max(1, Number(e.target.value) || 1))}
                  />
                </div>

                <div className="st-field st-toggle-field">
                  <label className="st-toggle-row">
                    <input
                      type="checkbox"
                      checked={form.learner_enabled}
                      onChange={(e) => setField('learner_enabled', e.target.checked)}
                    />
                    <span>
                      <strong>Learner enabled</strong>
                      <small>Automatically extract rules and habits from your approvals</small>
                    </span>
                  </label>
                </div>
              </div>
            </section>
          </div>
        )}

        {/* ============================================================ TAB 2: TELEGRAM */}
        {localTelegram && <TelegramIntake onOpenAudit={onOpenAudit} />}
        {tab === 'telegram' && !localTelegram && (
          <div className="st-stack">
            <section className="st-card">
              <div className="st-card-head">
                <div>
                  <h2 className="st-card-title">Telegram Bot (Long-Polling)</h2>
                  <p className="st-card-sub">
                    Receive receipts from staff and approve Amber items right from Telegram — no public webhook required. Saving restarts the bot poller live.
                  </p>
                </div>
                <div className="st-btn-row">
                  <button
                    type="button"
                    className="btn-secondary btn-sm"
                    disabled={testingKey === 'tg-check'}
                    onClick={() => runTest('tg-check', () => testTelegramSettings(false), setTelegramTest)}
                  >
                    {testingKey === 'tg-check' ? 'Checking…' : 'Test bot'}
                  </button>
                  <button
                    type="button"
                    className="btn-secondary btn-sm"
                    disabled={testingKey === 'tg-send'}
                    onClick={() => runTest('tg-send', () => testTelegramSettings(true), setTelegramTest)}
                  >
                    {testingKey === 'tg-send' ? 'Sending…' : 'Send test message'}
                  </button>
                </div>
              </div>
              <TestFeedback result={telegramTest} />

              <div className="st-grid">
                <div className="st-field">
                  <label className="st-label">Telegram Provider</label>
                  <div className="segmented">
                    <button
                      type="button"
                      className={form.telegram_provider === 'fake' ? 'active' : ''}
                      onClick={() => setField('telegram_provider', 'fake')}
                    >
                      Fake · Simulator
                    </button>
                    <button
                      type="button"
                      className={form.telegram_provider === 'telegram' ? 'active' : ''}
                      onClick={() => setField('telegram_provider', 'telegram')}
                    >
                      Telegram Bot API
                    </button>
                  </div>
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-tg-token">Bot Token (from @BotFather)</label>
                  <SecretInput
                    id="st-tg-token"
                    secret={data.telegram.telegram_bot_token}
                    value={form.telegram_bot_token}
                    cleared={clearSecrets.has('telegram_bot_token')}
                    placeholder="123456789:AA…"
                    onChange={(v) => setField('telegram_bot_token', v)}
                    onToggleClear={() => toggleClearSecret('telegram_bot_token')}
                  />
                </div>

                <div className="st-field st-span-2">
                  <label className="st-label" htmlFor="st-tg-owner">Owner Chat ID</label>
                  <input
                    id="st-tg-owner"
                    type="text"
                    className="st-input st-input-mono"
                    value={form.telegram_owner_chat_id}
                    onChange={(e) => setField('telegram_owner_chat_id', e.target.value)}
                    placeholder="e.g. 123456789 (also synced to workspace owner approvals)"
                  />
                  <span className="st-hint">Only this chat receives inline Approve / Reject buttons.</span>
                </div>
              </div>

              <div className="st-subblock">
                <div className="st-subblock-head">
                  <div>
                    <h3 className="st-subblock-title">Allow-listed Staff Chats</h3>
                    <p className="st-hint">Staff chats can forward receipts/invoices and receive follow-up nudges.</p>
                  </div>
                  <button
                    type="button"
                    className="btn-secondary btn-sm"
                    onClick={() =>
                      setField('telegram_staff', [...form.telegram_staff, { chat_id: '', name: '' }])
                    }
                  >
                    <Icon name="plus" size={13} /> Add staff chat
                  </button>
                </div>

                {form.telegram_staff.length === 0 ? (
                  <div className="st-empty-inline">No staff chats configured yet. Click “Add staff chat” to allow-list one.</div>
                ) : (
                  <div className="st-staff-list">
                    {form.telegram_staff.map((entry, idx) => (
                      <div key={idx} className="st-staff-row">
                        <input
                          type="text"
                          className="st-input st-input-mono"
                          placeholder="Chat ID (e.g. 987654321)"
                          value={entry.chat_id}
                          onChange={(e) => {
                            const next = form.telegram_staff.map((s, i) =>
                              i === idx ? { ...s, chat_id: e.target.value } : s,
                            )
                            setField('telegram_staff', next)
                          }}
                        />
                        <input
                          type="text"
                          className="st-input"
                          placeholder="Name (e.g. Aisyah)"
                          value={entry.name}
                          onChange={(e) => {
                            const next = form.telegram_staff.map((s, i) =>
                              i === idx ? { ...s, name: e.target.value } : s,
                            )
                            setField('telegram_staff', next)
                          }}
                        />
                        <button
                          type="button"
                          className="btn-secondary btn-sm"
                          onClick={() =>
                            setField(
                              'telegram_staff',
                              form.telegram_staff.filter((_, i) => i !== idx),
                            )
                          }
                          aria-label="Remove staff chat"
                        >
                          Remove
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          </div>
        )}

        {/* ============================================================ TAB 3: EMAIL */}
        {tab === 'email' && (
          <div className="st-stack">
            <section className="st-card">
              <div className="st-card-head">
                <div>
                  <h2 className="st-card-title">Outbound Email Delivery</h2>
                  <p className="st-card-sub">
                    Sends follow-up reminders, payment chases, and direct inbox replies via SMTP (e.g. Hostinger, Gmail) or Resend.
                  </p>
                </div>
                <div className="st-btn-row">
                  <button
                    type="button"
                    className="btn-secondary btn-sm"
                    disabled={testingKey === 'mail-check'}
                    onClick={() => runTest('mail-check', () => testEmailSettings(false), setEmailTest)}
                  >
                    {testingKey === 'mail-check' ? 'Testing…' : 'Test connection'}
                  </button>
                  <button
                    type="button"
                    className="btn-secondary btn-sm"
                    disabled={testingKey === 'mail-send'}
                    onClick={() =>
                      runTest('mail-send', () => testEmailSettings(true, testEmailTo.trim() || undefined), setEmailTest)
                    }
                  >
                    {testingKey === 'mail-send' ? 'Sending…' : 'Send test email'}
                  </button>
                </div>
              </div>
              <TestFeedback result={emailTest} />

              <div className="st-grid">
                <div className="st-field">
                  <label className="st-label">Outbound Provider</label>
                  <div className="segmented">
                    {(['fake', 'smtp', 'resend'] as const).map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        className={form.mail_provider === mode ? 'active' : ''}
                        onClick={() => setField('mail_provider', mode)}
                      >
                        {mode === 'fake' ? 'Fake' : mode === 'smtp' ? 'SMTP' : 'Resend'}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-test-to">Test Email Recipient (optional)</label>
                  <input
                    id="st-test-to"
                    type="email"
                    className="st-input"
                    value={testEmailTo}
                    onChange={(e) => setTestEmailTo(e.target.value)}
                    placeholder="Defaults to Redirect To or SMTP User"
                  />
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-mail-from">From Address</label>
                  <input
                    id="st-mail-from"
                    type="text"
                    className="st-input"
                    value={form.mail_from}
                    onChange={(e) => setField('mail_from', e.target.value)}
                    placeholder="Kopi & Co Finance <finance@yourdomain.com>"
                  />
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-mail-reply">Reply-To Address</label>
                  <input
                    id="st-mail-reply"
                    type="text"
                    className="st-input"
                    value={form.mail_reply_to}
                    onChange={(e) => setField('mail_reply_to', e.target.value)}
                    placeholder="Optional — defaults to From address"
                  />
                </div>

                {form.mail_provider === 'smtp' && (
                  <>
                    <div className="st-field">
                      <label className="st-label" htmlFor="st-smtp-host">SMTP Host</label>
                      <input
                        id="st-smtp-host"
                        type="text"
                        className="st-input st-input-mono"
                        value={form.smtp_host}
                        onChange={(e) => setField('smtp_host', e.target.value)}
                        placeholder="smtp.hostinger.com"
                      />
                    </div>
                    <div className="st-field">
                      <label className="st-label" htmlFor="st-smtp-port">SMTP Port</label>
                      <input
                        id="st-smtp-port"
                        type="number"
                        className="st-input mono-num"
                        value={form.smtp_port}
                        onChange={(e) => setField('smtp_port', Number(e.target.value) || 465)}
                      />
                    </div>
                    <div className="st-field">
                      <label className="st-label" htmlFor="st-smtp-user">SMTP Username</label>
                      <input
                        id="st-smtp-user"
                        type="text"
                        className="st-input st-input-mono"
                        value={form.smtp_user}
                        onChange={(e) => setField('smtp_user', e.target.value)}
                        placeholder="finance@yourdomain.com"
                      />
                    </div>
                    <div className="st-field">
                      <label className="st-label" htmlFor="st-smtp-pass">SMTP Password</label>
                      <SecretInput
                        id="st-smtp-pass"
                        secret={data.email.smtp_password}
                        value={form.smtp_password}
                        cleared={clearSecrets.has('smtp_password')}
                        placeholder="SMTP password"
                        onChange={(v) => setField('smtp_password', v)}
                        onToggleClear={() => toggleClearSecret('smtp_password')}
                      />
                    </div>
                    <div className="st-field st-toggle-field st-span-2">
                      <label className="st-toggle-row">
                        <input
                          type="checkbox"
                          checked={form.smtp_use_ssl}
                          onChange={(e) => setField('smtp_use_ssl', e.target.checked)}
                        />
                        <span>
                          <strong>Use implicit SSL/TLS (port 465)</strong>
                          <small>Turn off for STARTTLS on port 587</small>
                        </span>
                      </label>
                    </div>
                  </>
                )}

                {form.mail_provider === 'resend' && (
                  <div className="st-field st-span-2">
                    <label className="st-label" htmlFor="st-resend-key">Resend API Key</label>
                    <SecretInput
                      id="st-resend-key"
                      secret={data.email.resend_api_key}
                      value={form.resend_api_key}
                      cleared={clearSecrets.has('resend_api_key')}
                      placeholder="re_…"
                      onChange={(v) => setField('resend_api_key', v)}
                      onToggleClear={() => toggleClearSecret('resend_api_key')}
                    />
                  </div>
                )}
              </div>
            </section>

            <section className="st-card">
              <div className="st-card-head">
                <div>
                  <h2 className="st-card-title">Demo Safety Net (Email Redirect)</h2>
                  <p className="st-card-sub">
                    Prevents seeded demo addresses (like <code className="mono-id">ali@kedaimaju.my</code>) from bouncing when testing live email.
                  </p>
                </div>
              </div>
              <div className="st-grid">
                <div className="st-field">
                  <label className="st-label" htmlFor="st-redirect-mode">Redirect Mode</label>
                  <select
                    id="st-redirect-mode"
                    className="st-input"
                    value={form.mail_redirect_mode}
                    onChange={(e) =>
                      setField('mail_redirect_mode', e.target.value as FormState['mail_redirect_mode'])
                    }
                  >
                    <option value="demo_only">Demo addresses only (recommended)</option>
                    <option value="all">Redirect all outbound emails</option>
                    <option value="off">Off · Never redirect</option>
                  </select>
                </div>
                <div className="st-field">
                  <label className="st-label" htmlFor="st-redirect-to">Redirect To Email</label>
                  <input
                    id="st-redirect-to"
                    type="email"
                    className="st-input"
                    value={form.mail_redirect_to}
                    onChange={(e) => setField('mail_redirect_to', e.target.value)}
                    placeholder="you@yourdomain.com"
                  />
                </div>
              </div>
            </section>

            <section className="st-card">
              <div className="st-card-head">
                <div>
                  <h2 className="st-card-title">Inbound Email &amp; Auto-Intake (IMAP)</h2>
                  <p className="st-card-sub">
                    Polls your finance inbox for customer/supplier replies and unsolicited invoices or bank CSVs. Saving restarts the IMAP poller live.
                  </p>
                </div>
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={testingKey === 'imap-check'}
                  onClick={() => runTest('imap-check', testImapSettings, setImapTest)}
                >
                  {testingKey === 'imap-check' ? 'Testing…' : 'Test IMAP'}
                </button>
              </div>
              <TestFeedback result={imapTest} />

              <div className="st-grid">
                <div className="st-field">
                  <label className="st-label">Inbound Provider</label>
                  <div className="segmented">
                    <button
                      type="button"
                      className={form.mail_inbound_provider === 'fake' ? 'active' : ''}
                      onClick={() => setField('mail_inbound_provider', 'fake')}
                    >
                      Fake · Simulator
                    </button>
                    <button
                      type="button"
                      className={form.mail_inbound_provider === 'imap' ? 'active' : ''}
                      onClick={() => setField('mail_inbound_provider', 'imap')}
                    >
                      IMAP4 SSL
                    </button>
                  </div>
                </div>

                <div className="st-field">
                  <label className="st-label" htmlFor="st-poll-sec">Poll Interval (seconds)</label>
                  <input
                    id="st-poll-sec"
                    type="number"
                    min={5}
                    max={3600}
                    className="st-input mono-num"
                    value={form.mail_poll_seconds}
                    onChange={(e) => setField('mail_poll_seconds', Math.max(5, Number(e.target.value) || 15))}
                  />
                </div>

                {form.mail_inbound_provider === 'imap' && (
                  <>
                    <div className="st-field">
                      <label className="st-label" htmlFor="st-imap-host">IMAP Host</label>
                      <input
                        id="st-imap-host"
                        type="text"
                        className="st-input st-input-mono"
                        value={form.imap_host}
                        onChange={(e) => setField('imap_host', e.target.value)}
                        placeholder="imap.hostinger.com"
                      />
                    </div>
                    <div className="st-field">
                      <label className="st-label" htmlFor="st-imap-port">IMAP Port</label>
                      <input
                        id="st-imap-port"
                        type="number"
                        className="st-input mono-num"
                        value={form.imap_port}
                        onChange={(e) => setField('imap_port', Number(e.target.value) || 993)}
                      />
                    </div>
                    <div className="st-field">
                      <label className="st-label" htmlFor="st-imap-user">IMAP Username</label>
                      <input
                        id="st-imap-user"
                        type="text"
                        className="st-input st-input-mono"
                        value={form.imap_user}
                        onChange={(e) => setField('imap_user', e.target.value)}
                        placeholder="Leave blank to reuse SMTP user"
                      />
                    </div>
                    <div className="st-field">
                      <label className="st-label" htmlFor="st-imap-pass">IMAP Password</label>
                      <SecretInput
                        id="st-imap-pass"
                        secret={data.email.imap_password}
                        value={form.imap_password}
                        cleared={clearSecrets.has('imap_password')}
                        placeholder="Leave blank to reuse SMTP password"
                        onChange={(v) => setField('imap_password', v)}
                        onToggleClear={() => toggleClearSecret('imap_password')}
                      />
                    </div>
                    <div className="st-field">
                      <label className="st-label" htmlFor="st-imap-folder">IMAP Folder</label>
                      <input
                        id="st-imap-folder"
                        type="text"
                        className="st-input st-input-mono"
                        value={form.imap_folder}
                        onChange={(e) => setField('imap_folder', e.target.value)}
                      />
                    </div>
                  </>
                )}

                <div className="st-field st-toggle-field st-span-2">
                  <label className="st-toggle-row">
                    <input
                      type="checkbox"
                      checked={form.mail_intake_enabled}
                      onChange={(e) => setField('mail_intake_enabled', e.target.checked)}
                    />
                    <span>
                      <strong>Unsolicited email intake</strong>
                      <small>Automatically capture invoices, receipts, quotations, and bank CSV attachments emailed to your inbox</small>
                    </span>
                  </label>
                  <label className="st-toggle-row">
                    <input
                      type="checkbox"
                      checked={form.mail_intake_text_enabled}
                      disabled={!form.mail_intake_enabled}
                      onChange={(e) => setField('mail_intake_text_enabled', e.target.checked)}
                    />
                    <span>
                      <strong>Plain-text bill intake</strong>
                      <small>Also parse invoice/receipt details from email bodies with no attachment</small>
                    </span>
                  </label>
                </div>
              </div>
            </section>
          </div>
        )}

        {/* ============================================================ TAB 4: WORKSPACE & AUTOMATION */}
        {tab === 'local-services' && <LocalServices />}
        {tab === 'workspace' && (
          <div className="st-stack">
            <section className="st-card">
              <div className="st-card-head">
                <div>
                  <h2 className="st-card-title">Workspace Identity</h2>
                  <p className="st-card-sub">
                    Shown across your morning briefing, audit trail, and email signatures.
                  </p>
                </div>
                <button type="button" className="btn-secondary btn-sm" onClick={onGoPolicy}>
                  Open Policy rules
                </button>
              </div>
              <div className="st-grid">
                <div className="st-field">
                  <label className="st-label" htmlFor="st-company">Company Name</label>
                  <input
                    id="st-company"
                    type="text"
                    className="st-input"
                    value={form.company_name}
                    onChange={(e) => setField('company_name', e.target.value)}
                  />
                </div>
                <div className="st-field">
                  <label className="st-label" htmlFor="st-owner">Owner Name</label>
                  <input
                    id="st-owner"
                    type="text"
                    className="st-input"
                    value={form.owner_name}
                    onChange={(e) => setField('owner_name', e.target.value)}
                  />
                </div>
                <div className="st-field">
                  <label className="st-label" htmlFor="st-buffer">Cash Safety Buffer (RM)</label>
                  <input
                    id="st-buffer"
                    type="number"
                    min={0}
                    step={500}
                    className="st-input mono-num"
                    value={form.safety_buffer_rm}
                    onChange={(e) => setField('safety_buffer_rm', e.target.value)}
                  />
                  <span className="st-hint">Treasury Sentinel raises a Heads up whenever projected cash dips below this line.</span>
                </div>
              </div>
            </section>

            <section className="st-card">
              <div className="st-card-head">
                <div>
                  <h2 className="st-card-title">Chaser &amp; Background Loops</h2>
                  <p className="st-card-sub">
                    Controls the Undo grace period before approved messages go out and how often background agents scan for due nudges.
                  </p>
                </div>
                <span className={`st-worker-badge ${data.workers.chaser_dispatcher ? 'on' : ''}`}>
                  {data.workers.chaser_dispatcher ? 'Dispatcher running' : 'Dispatcher idle'}
                </span>
              </div>
              <div className="st-grid">
                <div className="st-field">
                  <label className="st-label" htmlFor="st-undo">Undo Window (seconds)</label>
                  <input
                    id="st-undo"
                    type="number"
                    min={0}
                    max={120}
                    className="st-input mono-num"
                    value={form.chaser_undo_seconds}
                    onChange={(e) => setField('chaser_undo_seconds', Math.max(0, Number(e.target.value) || 0))}
                  />
                </div>
                <div className="st-field">
                  <label className="st-label" htmlFor="st-scan">Chaser Scan Interval (seconds)</label>
                  <input
                    id="st-scan"
                    type="number"
                    min={10}
                    max={3600}
                    className="st-input mono-num"
                    value={form.chaser_scan_seconds}
                    onChange={(e) => setField('chaser_scan_seconds', Math.max(10, Number(e.target.value) || 60))}
                  />
                </div>
                <div className="st-field st-toggle-field st-span-2">
                  <label className="st-toggle-row">
                    <input
                      type="checkbox"
                      checked={form.chaser_loop_enabled}
                      onChange={(e) => setField('chaser_loop_enabled', e.target.checked)}
                    />
                    <span>
                      <strong>Enable in-process Chaser &amp; Treasury loop</strong>
                      <small>Dispatches approved messages after the undo window and runs periodic runway &amp; nudge checks</small>
                    </span>
                  </label>
                </div>
              </div>
            </section>

            <section className="st-card">
              <div className="st-card-head">
                <div>
                  <h2 className="st-card-title">Orchestrator Engine (Advanced)</h2>
                  <p className="st-card-sub">
                    Changes apply to this browser preview. Local diagnostic settings are managed separately.
                  </p>
                </div>
              </div>
              <div className="st-grid">
                <div className="st-field st-span-2">
                  <label className="st-label">Finance Controller Engine</label>
                  <div className="segmented">
                    <button
                      type="button"
                      className={form.orchestrator_engine === 'langgraph' ? 'active' : ''}
                      onClick={() => setField('orchestrator_engine', 'langgraph')}
                    >
                      LangGraph · Checkpointed in Postgres
                    </button>
                    <button
                      type="button"
                      className={form.orchestrator_engine === 'python' ? 'active' : ''}
                      onClick={() => setField('orchestrator_engine', 'python')}
                    >
                      Python · Direct chain
                    </button>
                  </div>
                </div>
              </div>
            </section>
          </div>
        )}
        </div>
      </div>
    </div>
  )
}
