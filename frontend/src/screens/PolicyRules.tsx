import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import {
  fetchPolicyRules,
  formatRM,
  parseRMToSen,
  updatePolicyRule,
  updateWorkspaceSettings,
  type PolicyRule,
  type PolicyRulesResponse,
  type Tier,
} from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'
import { PolicyShieldVisual } from '../components/RiveExtras.tsx'
import { AnimatedValue } from '../components/MotionPrimitives.tsx'
import { SPRING_SMOOTH, SPRING_SNAPPY } from '../components/motionCurves.ts'
import { OutcomePill, TierDot } from '../components/Status.tsx'

interface Props {
  refreshKey: number
  onToast: (message: string) => void
}

const GROUPS: { tier: Tier; label: string; outcome: string }[] = [
  { tier: 'red', label: 'Held back', outcome: 'Hold & explain' },
  { tier: 'amber', label: 'Waits for you', outcome: 'Wait for owner' },
  { tier: 'green', label: 'Automatic', outcome: 'Post & archive' },
]

type ParamKind = 'sen' | 'pct' | 'confidence' | 'days'

export function PolicyRules({ refreshKey, onToast }: Props) {
  const [data, setData] = useState<PolicyRulesResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [savingId, setSavingId] = useState<number | null>(null)
  const [simDelta, setSimDelta] = useState<{ automatic: number; waits_for_you: number; held_back: number } | null>(null)
  const [simPulse, setSimPulse] = useState(false)
  const deltaTimer = useRef<number | undefined>(undefined)
  const pulseTimer = useRef<number | undefined>(undefined)
  const reduced = Boolean(useReducedMotion())
  const fmtInt = useCallback((n: number) => String(n), [])
  const fmtPct = useCallback((n: number) => `${n}%`, [])

  useEffect(() => {
    return () => {
      window.clearTimeout(deltaTimer.current)
      window.clearTimeout(pulseTimer.current)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    fetchPolicyRules()
      .then((d) => !cancelled && (setData(d), setError(null)))
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : 'Could not load rules'))
    return () => {
      cancelled = true
    }
  }, [refreshKey])

  async function save(rule: PolicyRule, body: { enabled?: boolean; params?: Record<string, number> }, message: string) {
    setSavingId(rule.id)
    const prevSim = data?.simulation ?? null
    try {
      const res = await updatePolicyRule(rule.id, body)
      if (prevSim) {
        const dAuto = res.simulation.automatic_pct - prevSim.automatic_pct
        const dAsk = res.simulation.waits_for_you_pct - prevSim.waits_for_you_pct
        const dBlock = res.simulation.held_back_pct - prevSim.held_back_pct
        if (dAuto !== 0 || dAsk !== 0 || dBlock !== 0) {
          setSimDelta({ automatic: dAuto, waits_for_you: dAsk, held_back: dBlock })
          window.clearTimeout(deltaTimer.current)
          deltaTimer.current = window.setTimeout(() => setSimDelta(null), 2800)
        }
      }
      setSimPulse(true)
      window.clearTimeout(pulseTimer.current)
      pulseTimer.current = window.setTimeout(() => setSimPulse(false), 750)
      setData((d) =>
        d ? { ...d, simulation: res.simulation, rules: d.rules.map((r) => (r.id === rule.id ? res.rule : r)) } : d,
      )
      onToast(message)
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Could not save rule')
    } finally {
      setSavingId(null)
    }
  }

  async function saveBuffer(sen: number): Promise<boolean> {
    try {
      const s = await updateWorkspaceSettings({ safety_buffer_sen: sen })
      setData((d) => (d ? { ...d, settings: s } : d))
      onToast(`Cash safety buffer set to ${formatRM(sen, { whole: true })}`)
      return true
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Could not save buffer')
      return false
    }
  }

  if (error) return <div className="banner banner-danger">{error}</div>
  if (!data) return <div className="screen-loading muted">Loading rules…</div>

  const sim = data.simulation
  const param = (rule: PolicyRule, name: string, kind: ParamKind) => (
    <ParamChip
      key={name}
      kind={kind}
      value={rule.params[name]}
      disabled={!rule.enabled || savingId === rule.id}
      onSave={(v) => void save(rule, { params: { [name]: v } }, `Rule #${rule.order_index} updated`)}
    />
  )

  function sentence(rule: PolicyRule): ReactNode {
    const chip = (t: string) => <span className="rule-chip">{t}</span>
    switch (rule.rule_key) {
      case 'possible_duplicate':
        return (
          <>
            When {chip('same supplier')} and {chip('same amount')} within {param(rule, 'window_days', 'days')}
          </>
        )
      case 'three_way_mismatch':
        return (
          <>
            When {chip('invoice total')} differs from {chip('bank or quotation')} by more than {param(rule, 'max_diff_sen', 'sen')}
          </>
        )
      case 'big_amounts':
        return (
          <>
            When {chip('amount')} is over {param(rule, 'over_sen', 'sen')}
          </>
        )
      case 'talking_to_outsiders':
        return <>When let jer wants to {chip('message a customer or supplier')}</>
      case 'price_creep':
        return (
          <>
            When {chip('unit price')} is above quotation by {param(rule, 'pct', 'pct')}
          </>
        )
      case 'confident_and_small':
        return (
          <>
            When {chip('confidence')} is at least {param(rule, 'min_confidence', 'confidence')} and {chip('amount')} is under{' '}
            {param(rule, 'max_amount_sen', 'sen')}
          </>
        )
    }
  }

  return (
    <div className="policy-layout">
      <div className="policy-main">
        <div className="policy-head">
          <div>
            <h2 className="section-title">How much let jer can do on its own</h2>
            <p className="muted">Rules run top to bottom. The first one that matches decides the tier.</p>
          </div>
          <div className="header-actions">
            <div className="sa-segmented" role="group" aria-label="Plan">
              <button type="button" className="sa-segmented-btn sa-segmented-btn-active" aria-pressed="true">
                SME
              </button>
              <button
                type="button"
                className="sa-segmented-btn"
                aria-pressed="false"
                disabled
                title="Enterprise approval chains arrive in a later release"
              >
                Enterprise <Icon name="lock" size={11} />
              </button>
            </div>
            <button
              type="button"
              className="btn-dark"
              aria-disabled="true"
              title="Custom rules arrive in a later release"
              onClick={() => onToast('Custom rules arrive in a later release. Edit the thresholds on the rules below for now.')}
            >
              <Icon name="plus" size={14} /> New rule
            </button>
          </div>
        </div>

        {GROUPS.map((g) => (
          <section key={g.tier} className="rule-group" aria-label={g.label}>
            <div className={`rule-group-label tone-${g.tier}`}>
              <TierDot tier={g.tier} />
              <strong>{g.label}</strong>
              <span className="rule-group-outcome">
                <Icon name="arrowRight" size={12} /> {g.outcome}
              </span>
            </div>
            {data.rules
              .filter((r) => r.tier === g.tier)
              .map((rule) => (
                <article key={rule.id} className={`rule-card ${rule.enabled ? '' : 'disabled'}`}>
                  <Icon name="grip" size={14} className="grip" />
                  <div className="rule-body">
                    <div className="rule-name">
                      <span className="rule-priority mono-num">#{rule.order_index}</span> {rule.name}
                    </div>
                    <div className="rule-sentence">
                      {sentence(rule)}
                      <Icon name="arrowRight" size={12} className="rule-arrow" />
                      <OutcomePill tier={g.tier} label={g.outcome} />
                    </div>
                  </div>
                  <span className="rule-count mono-num">{rule.this_month} this month</span>
                  <Toggle
                    checked={rule.enabled}
                    disabled={savingId === rule.id}
                    label={`${rule.enabled ? 'Turn off' : 'Turn on'} rule ${rule.name}`}
                    onChange={(on) =>
                      void save(rule, { enabled: on }, `Rule #${rule.order_index} ${rule.name} turned ${on ? 'on' : 'off'}`)
                    }
                  />
                </article>
              ))}
          </section>
        ))}

        <div className="fallback-row">
          <Icon name="cornerDownRight" size={14} />
          <span>{data.fallback.label}</span>
          <OutcomePill tier="amber" label={data.fallback.outcome} />
        </div>
      </div>

      <aside className="policy-side" aria-label="Policy simulation and buffer">
        <section className={`policy-side-section policy-sim-section ${simPulse ? 'is-pulsing' : ''}`}>
          <div className="rv-policy-sim-head">
            <PolicyShieldVisual
              autoPct={sim.automatic_pct}
              askPct={sim.waits_for_you_pct}
              blockPct={sim.held_back_pct}
            />
            <div className="side-label-row" style={{ flex: 1, marginBottom: 0 }}>
              <div className="side-label">If these rules ran on recorded captures</div>
              <AnimatePresence>
                {simPulse && (
                  <motion.span
                    key="sim-updated"
                    className="sim-live-tag"
                    initial={reduced ? { opacity: 1 } : { opacity: 0, scale: 0.9 }}
                    animate={{ opacity: 1, scale: 1 }}
                    exit={{ opacity: 0 }}
                    transition={reduced ? { duration: 0 } : { duration: 0.18 }}
                  >
                    Updated
                  </motion.span>
                )}
              </AnimatePresence>
            </div>
          </div>
          {(() => {
            const total = Math.max(1, sim.automatic + sim.waits_for_you + sim.held_back)
            const segTransition = reduced ? { duration: 0 } : SPRING_SMOOTH
            const segments = [
              { key: 'green', count: sim.automatic, pct: (sim.automatic / total) * 100 },
              { key: 'amber', count: sim.waits_for_you, pct: (sim.waits_for_you / total) * 100 },
              { key: 'red', count: sim.held_back, pct: (sim.held_back / total) * 100 },
            ]
            return (
              <div
                className="sim-bar"
                role="img"
                aria-label={`${sim.automatic_pct}% automatic, ${sim.waits_for_you_pct}% wait for you, ${sim.held_back_pct}% held back`}
              >
                {segments.map((seg) => (
                  <motion.span
                    key={seg.key}
                    className={`sim-${seg.key}`}
                    initial={false}
                    animate={{ width: `${seg.pct}%`, opacity: seg.count > 0 ? 1 : 0 }}
                    transition={segTransition}
                  />
                ))}
              </div>
            )
          })()}
          <ul className="sim-legend">
            <li>
              <TierDot tier="green" /> Automatic
              <span className="sim-legend-right">
                <SimDeltaChip delta={simDelta?.automatic ?? 0} tone="green" reduced={reduced} />
                <span className="mono-num">
                  <AnimatedValue value={sim.automatic} format={fmtInt} /> · <AnimatedValue value={sim.automatic_pct} format={fmtPct} />
                </span>
              </span>
            </li>
            <li>
              <TierDot tier="amber" /> Waits for you
              <span className="sim-legend-right">
                <SimDeltaChip delta={simDelta?.waits_for_you ?? 0} tone="amber" reduced={reduced} />
                <span className="mono-num">
                  <AnimatedValue value={sim.waits_for_you} format={fmtInt} /> · <AnimatedValue value={sim.waits_for_you_pct} format={fmtPct} />
                </span>
              </span>
            </li>
            <li>
              <TierDot tier="red" /> Held back
              <span className="sim-legend-right">
                <SimDeltaChip delta={simDelta?.held_back ?? 0} tone="red" reduced={reduced} />
                <span className="mono-num">
                  <AnimatedValue value={sim.held_back} format={fmtInt} /> · <AnimatedValue value={sim.held_back_pct} format={fmtPct} />
                </span>
              </span>
            </li>
          </ul>
          <p className="side-note">{sim.summary}</p>
        </section>

        <section className="policy-side-section">
          <div className="side-label">Cash safety buffer</div>
          <BufferInput
            key={data.settings.safety_buffer_sen}
            valueSen={data.settings.safety_buffer_sen}
            onSave={saveBuffer}
          />
          <p className="side-note">Treasury warns below this.</p>
        </section>

        <section className="policy-side-section">
          <div className="side-label-row">
            <div className="side-label">
              <Icon name="lock" size={11} /> Approval chain · Enterprise
            </div>
            <span className="sa-pill sa-pill--neutral">Preview</span>
          </div>
          <div className="chain-teaser">
            <strong className="mono-num">Over RM 5,000</strong>
            <div className="chain">
              <span className="rule-chip">Staff</span>
              <Icon name="arrowRight" size={12} className="rule-arrow" />
              <span className="rule-chip">Finance manager</span>
              <Icon name="arrowRight" size={12} className="rule-arrow" />
              <span className="rule-chip">CFO</span>
            </div>
            <p className="side-note">Turns on when you add a second approver.</p>
          </div>
        </section>
      </aside>
    </div>
  )
}

function display(kind: ParamKind, value: number): string {
  if (kind === 'sen') return formatRM(value, { whole: true })
  if (kind === 'pct') return `${value}%`
  if (kind === 'confidence') return `${Math.round(value * 100)}%`
  return `${value} days`
}

function toEditable(kind: ParamKind, value: number): string {
  if (kind === 'sen') return String(value % 100 === 0 ? value / 100 : (value / 100).toFixed(2))
  if (kind === 'confidence') return String(Math.round(value * 100))
  return String(value)
}

function parseEditable(kind: ParamKind, raw: string): number | null {
  if (kind === 'sen') return parseRMToSen(raw)
  const n = Number(raw.replace(/[%\s]|days?/gi, ''))
  if (!Number.isFinite(n) || n <= 0) return null
  if (kind === 'confidence') return n > 100 ? null : Math.round(n) / 100
  if (kind === 'days') return Math.round(n)
  return n
}

function ParamChip(props: { kind: ParamKind; value: number; disabled: boolean; onSave: (v: number) => void }) {
  const [editing, setEditing] = useState(false)
  const [raw, setRaw] = useState('')
  const [invalid, setInvalid] = useState(false)

  function commit() {
    const v = parseEditable(props.kind, raw)
    if (v === null) {
      setInvalid(true)
      return
    }
    setEditing(false)
    setInvalid(false)
    if (v !== props.value) props.onSave(v)
  }

  if (editing) {
    return (
      <input
        className={`param-input mono-num ${invalid ? 'invalid' : ''}`}
        autoFocus
        value={raw}
        aria-label="Edit threshold"
        aria-invalid={invalid || undefined}
        onChange={(e) => setRaw(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') commit()
          if (e.key === 'Escape') setEditing(false)
        }}
        size={Math.max(raw.length + 1, 4)}
      />
    )
  }
  return (
    <button
      type="button"
      className="param-chip mono-num"
      disabled={props.disabled}
      title="Click to edit"
      onClick={() => {
        setRaw(toEditable(props.kind, props.value))
        setEditing(true)
      }}
    >
      {display(props.kind, props.value)}
    </button>
  )
}

function SimDeltaChip({ delta, tone, reduced }: { delta: number; tone: 'green' | 'amber' | 'red'; reduced: boolean }) {
  return (
    <AnimatePresence>
      {delta !== 0 && (
        <motion.span
          key={delta}
          className={`sim-delta-chip tone-${tone} mono-num`}
          initial={reduced ? { opacity: 1 } : { opacity: 0, x: 6, scale: 0.9 }}
          animate={{ opacity: 1, x: 0, scale: 1 }}
          exit={reduced ? { opacity: 0 } : { opacity: 0, scale: 0.9 }}
          transition={reduced ? { duration: 0 } : SPRING_SNAPPY}
        >
          {delta > 0 ? `+${delta}%` : `−${Math.abs(delta)}%`}
        </motion.span>
      )}
    </AnimatePresence>
  )
}

function Toggle(props: { checked: boolean; disabled?: boolean; label: string; onChange: (v: boolean) => void }) {
  const reduced = useReducedMotion()
  return (
    <button
      type="button"
      role="switch"
      aria-checked={props.checked}
      aria-label={props.label}
      disabled={props.disabled}
      className={`toggle ${props.checked ? 'on' : ''}`}
      onClick={() => props.onChange(!props.checked)}
    >
      <motion.span
        className="toggle-knob"
        initial={false}
        animate={{ x: props.checked ? 18 : 0 }}
        transition={reduced ? { duration: 0 } : SPRING_SNAPPY}
      />
    </button>
  )
}

function BufferInput({ valueSen, onSave }: { valueSen: number; onSave: (sen: number) => Promise<boolean> }) {
  const fmt = (sen: number) => (sen / 100).toLocaleString('en-MY', { maximumFractionDigits: 2 })
  const [raw, setRaw] = useState(fmt(valueSen))
  const [invalid, setInvalid] = useState(false)
  const [saving, setSaving] = useState(false)
  // Blur and the Save button can both commit the same value; only send each new value once.
  const sentRef = useRef<number | null>(null)

  function commit() {
    const sen = parseRMToSen(raw)
    if (sen === null) {
      setInvalid(true)
      return
    }
    setInvalid(false)
    if (sen === valueSen || sen === sentRef.current) return
    sentRef.current = sen
    setSaving(true)
    void onSave(sen).then((ok) => {
      if (!ok) sentRef.current = null
      setSaving(false)
    })
  }

  return (
    <form
      className="buffer-form"
      onSubmit={(e) => {
        e.preventDefault()
        commit()
      }}
    >
      <label className={`buffer-input ${invalid ? 'invalid' : ''}`}>
        <span className="buffer-prefix">RM</span>
        <input
          className="mono-num"
          inputMode="decimal"
          value={raw}
          aria-label="Cash safety buffer in RM"
          aria-invalid={invalid || undefined}
          onChange={(e) => {
            setRaw(e.target.value)
            sentRef.current = null
          }}
          onBlur={commit}
        />
      </label>
      <button type="submit" className="btn-secondary" disabled={saving}>
        {saving ? 'Saving…' : 'Save'}
      </button>
    </form>
  )
}
