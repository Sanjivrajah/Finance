import { liveAuthEnabled, signOut } from './api/auth.ts'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AnimatePresence, MotionConfig, motion } from 'motion/react'
import { AgentWorkforceDock, type AgentPulse, type SpecialistKey } from './components/AgentWorkforceDock.tsx'
import { CommandPalette, type CommandAction } from './components/CommandPalette.tsx'
import { EASE_EXPO, SPRING_SNAPPY } from './components/motionCurves.ts'
import {
  fetchCaptureStatus,
  type InjectResult,
  invalidateDashboardCache,
  resetDemo,
  fetchWorkspace,
  GRAPH_PULSE_EVENT,
  type GraphPulse,
  undoMailSend,
  undoSend,
  type NeedsYouItem,
  type WorkspaceSummary,
} from './api/client.ts'
import markSvg from './assets/logo/let-jer-mark.svg'
import { DemoInjector } from './components/DemoInjector.tsx'
import { CaptureModal } from './components/CaptureModal.tsx'
import { Icon, type IconName } from './components/Icon.tsx'
import { NavIconVisual, type NavIconKind } from './components/NavIconVisual.tsx'
import { ToastOutcomeEffect, type ToastOutcomeEvent, type ToastOutcomeKind } from './components/ToastOutcomeEffect.tsx'
import { UndoToast, type PendingSend } from './components/UndoToast.tsx'
import { VoiceCFO, type VoiceHandle, type VoiceStatus } from './components/VoiceCFO.tsx'
import { ApprovalsScreen, type FocusRequest } from './screens/ApprovalsScreen.tsx'
import { AuditPolicyScreen, type AuditPolicyTab } from './screens/AuditPolicyScreen.tsx'
import { FollowUpsScreen } from './screens/FollowUpsScreen.tsx'
import { InvoiceDesignScreen } from './screens/InvoiceDesignScreen.tsx'
import { InvoiceDesignScreen as LiveInvoiceDesignScreen } from './screens/LiveInvoiceDesignScreen.tsx'
import { invoiceApiEnabled, undoInvoiceSend } from './api/liveInvoices.ts'
import { InboxScreen } from './screens/InboxScreen.tsx'
import { KnowledgeScreen } from './screens/KnowledgeScreen.tsx'
import { LedgerScreen } from './screens/LedgerScreen.tsx'
import { MissionControl, type MissionTab } from './screens/MissionControl.tsx'
import { ScheduledTasksStudio, type StudioLocation } from './screens/ScheduledTasksStudio.tsx'
import { SettingsScreen, type SettingsTab } from './screens/SettingsScreen.tsx'
import { TreasuryProjection } from './screens/TreasuryProjection.tsx'
import { TreasuryScreen } from './screens/TreasuryScreen.tsx'
import './styles/app-shell.css'
import './App.css'
import './components/rive-visuals.css'
import './screens/screens.css'
// Screen stylesheets (each owns its layout & components cleanly, zero legacy overrides).
import './screens/mission.css'
import './screens/approvals.css'
import './screens/follow-ups.css'
import './screens/inbox.css'
import './screens/invoice-design.css'
import './components/invoice-composer.css'
import './screens/ledger.css'
import './screens/treasury.css'
import './screens/audit-policy.css'
import './screens/knowledge.css'
import './screens/settings.css'
import './components/voice.css'
import './components/agentic.css'

type NavKey = 'scheduled-tasks' | 'mission-control' | 'approvals' | 'follow-ups' | 'inbox' | 'invoice-design' | 'ledger' | 'treasury' | 'knowledge' | 'audit-policy' | 'settings'

interface NavItem {
  key: NavKey
  label: string
  icon: IconName
  slice: string
  summary: string
}

const NAV_ITEMS: NavItem[] = [
  {
    key: 'mission-control',
    label: 'Overview',
    icon: 'navMission',
    slice: 'Slice 3',
    summary: 'Morning briefing, the cash Heads up, Needs you queue, and the live Agent activity feed.',
  },
  { key: 'approvals', label: 'Approvals', icon: 'navApprovals', slice: 'Slice 1', summary: '' },
  {
    key: 'follow-ups',
    label: 'Follow-ups',
    icon: 'navFollowUps',
    slice: 'Slice 3',
    summary: '',
  },
  {
    key: 'inbox',
    label: 'Inbox',
    icon: 'mail',
    slice: 'Slice 3',
    summary: 'Read all business emails, ask Jer to draft or reply, or write and send directly.',
  },
  {
    key: 'invoice-design',
    label: 'Invoice Design',
    icon: 'file',
    slice: 'Slice 8',
    summary: 'Design and preview invoice templates and drafts.',
  },
  {
    key: 'ledger',
    label: 'Records',
    icon: 'navLedger',
    slice: 'Slice 2',
    summary: 'Bank CSV upload, 3-way Proof check (Quotation ↔ Invoice ↔ Bank slip), and accountant export.',
  },
  {
    key: 'treasury',
    label: 'Cashflow',
    icon: 'navTreasury',
    slice: 'Slice 4',
    summary: '14/30/60-day cash runway, safety buffer line, commitment markers, and the With-fixes simulator.',
  },
  {
    key: 'knowledge',
    label: 'Knowledge',
    icon: 'navKnowledge',
    slice: 'Slice 6',
    summary: 'What let jer has learned from your decisions — confirm, edit or forget it.',
  },
  { key: 'scheduled-tasks', label: 'Scheduled Tasks Studio', icon: 'calendar', slice: 'OH-22', summary: 'Schedule finance operations and inspect their runs.' },
  { key: 'audit-policy', label: 'Audit & History', icon: 'navAudit', slice: 'Slice 1', summary: '' },
]

// Live SSE events that change what the screens show.
const LIVE_REFRESH_EVENTS = new Set([
  'settings.updated',
  'brain.learned',
  'brain.memory_updated',
  'brain.knowledge_indexed',
  'capture.processed',
  'demo.injected',
  'demo.reset',
  'invoice.created',
  'invoice.template_updated',
  'invoice.sent',
  'invoice.scheduled',
  'invoice.undone',
  'approval.created',
  'approval.decided',
  'audit.step',
  'chaser.follow_up',
  'chaser.drafted',
  'chaser.scheduled',
  'chaser.undone',
  'chaser.sent',
  'chaser.failed',
  'chaser.paid',
  'chaser.resolved',
  'chaser.completed',
  'mail.received',
  'mail.intake',
  'mail.scheduled',
  'mail.undone',
  'mail.sent',
  'mail.failed',
  'auditor.completed',
  'proof.updated',
  'treasury.heads_up',
  'treasury.all_clear',
  'treasury.commitments',
  'treasury.chasing',
  'treasury.explained',
])

const LIVE_EVENTS = [
  'capture.processed',
  'demo.injected',
  'demo.reset',
  'invoice.created',
  'invoice.template_updated',
  'invoice.sent',
  'invoice.scheduled',
  'invoice.undone',
  'approval.decided',
  'approval.created',
  'audit.step',
  'auditor.completed',
  'proof.updated',
  // Slice 3 · Chaser, Telegram & Email
  'chaser.follow_up',
  'chaser.drafted',
  'chaser.scheduled',
  'chaser.undone',
  'chaser.sent',
  'chaser.failed',
  'chaser.paid',
  'chaser.resolved',
  'chaser.completed',
  'telegram.received',
  'telegram.rejected',
  'mail.sent',
  'mail.received',
  'mail.intake',
  'mail.scheduled',
  'mail.undone',
  'mail.failed',
  // Slice 4 · Treasury Sentinel
  'treasury.heads_up',
  'treasury.all_clear',
  'treasury.commitments',
  'treasury.chasing',
  'treasury.explained',
  // Slice 5 · Voice CFO (transcript / tool steps stay quiet: the changes they make emit their own events)
  'voice.decision',
  'voice.session',
  // Slice 6a · Company Brain (the Learner)
  'brain.learned',
  'brain.memory_updated',
  // Slice 6b · Company knowledge
  'brain.knowledge_indexed',
  // Runtime app settings
  'settings.updated',
]

// Deep links: #mission-control, #activity, #approvals/12, #follow-ups/3, #ledger/14, #knowledge/5, #audit/SA-0412, #policy
function initialRoute(): {
  nav: NavKey
  studio: StudioLocation
  tab: AuditPolicyTab
  mission: MissionTab
  projection: boolean
  settingsTab: SettingsTab
  approval: number | null
  record: string | null
  txn: number | null
  followUp: number | null
  memory: number | null
  tool: 'capture' | 'voice-cfo' | null
} {
  const url = new URL(window.location.href)
  const [head, segment, runSegment] = (url.hash.replace(/^#\/?/, '') || url.pathname.slice(1)).split('/')
  const arg = segment ?? url.searchParams.get('record') ?? undefined
  const rawTool = url.searchParams.get('tool')?.replace(/^\//, '') ?? head
  const base = {
    studio: { taskId: null, runId: null },
    tab: 'audit' as AuditPolicyTab,
    mission: 'overview' as MissionTab,
    projection: false,
    settingsTab: 'ai' as SettingsTab,
    approval: null,
    record: null,
    txn: null,
    followUp: null,
    memory: null,
    tool: rawTool === 'capture' || rawTool === 'voice-cfo' ? rawTool : null,
  } as const
  if (head === 'audit-policy' && arg === 'policy') return { ...base, nav: 'audit-policy', tab: 'policy' }
  if (head === 'audit-policy') return { ...base, nav: 'audit-policy', record: arg ? decodeURIComponent(arg) : null }
  if (head === 'audit') return { ...base, nav: 'audit-policy', record: arg ? decodeURIComponent(arg) : null }
  if (head === 'policy') return { ...base, nav: 'audit-policy', tab: 'policy' }
  if (head === 'activity' || (head === 'mission-control' && arg === 'activity')) return { ...base, nav: 'mission-control', mission: 'activity' }
  if (head === 'settings') {
    const valid: SettingsTab[] = ['ai', 'telegram', 'email', 'workspace', 'local-services']
    const sTab = valid.includes(arg as SettingsTab) ? (arg as SettingsTab) : 'ai'
    return { ...base, nav: 'settings', settingsTab: sTab }
  }
  const nav = NAV_ITEMS.find((n) => n.key === head)?.key ?? 'ledger'
  const id = arg ? Number(arg) : NaN
  const ok = Number.isFinite(id)
  return {
    ...base,
    nav,
    studio: nav === 'scheduled-tasks' && ok ? { taskId: id, runId: runSegment && /^\d+$/.test(runSegment) ? Number(runSegment) : null } : base.studio,
    projection: nav === 'treasury' && arg === 'projection',
    approval: nav === 'approvals' && ok ? id : null,
    txn: nav === 'ledger' && ok ? id : null,
    followUp: nav === 'follow-ups' && ok ? id : null,
    memory: nav === 'knowledge' && ok ? id : null,
  }
}

const ROUTE = initialRoute()
const narrowViewport = window.matchMedia('(max-width: 780px)')

const EVENT_PULSE: Record<string, { agent: SpecialistKey; label: string; detail: string }> = {
  'capture.processed': { agent: 'collector', label: 'Collector', detail: 'Extracted new document' },
  'approval.created': { agent: 'collector', label: 'Collector', detail: 'Queued item for review' },
  'approval.decided': { agent: 'collector', label: 'Policy Gate', detail: 'Recorded decision' },
  'auditor.completed': { agent: 'auditor', label: 'Auditor', detail: 'Finished 3-way proof match' },
  'proof.updated': { agent: 'auditor', label: 'Auditor', detail: 'Updated proof links' },
  'chaser.follow_up': { agent: 'chaser', label: 'Chaser', detail: 'Updated follow-up thread' },
  'chaser.drafted': { agent: 'chaser', label: 'Chaser', detail: 'Drafted reminder for OK' },
  'chaser.scheduled': { agent: 'chaser', label: 'Chaser', detail: 'Queued message (8s Undo)' },
  'chaser.sent': { agent: 'chaser', label: 'Chaser', detail: 'Dispatched follow-up' },
  'chaser.paid': { agent: 'chaser', label: 'Chaser', detail: 'Marked invoice settled' },
  'telegram.received': { agent: 'collector', label: 'Collector', detail: 'Received Telegram message' },
  'mail.received': { agent: 'chaser', label: 'Chaser', detail: 'Read incoming email' },
  'mail.intake': { agent: 'collector', label: 'Collector', detail: 'Filed email attachment' },
  'mail.sent': { agent: 'chaser', label: 'Chaser', detail: 'Sent email' },
  'treasury.heads_up': { agent: 'treasury', label: 'Treasury', detail: 'Flagged runway dip' },
  'treasury.all_clear': { agent: 'treasury', label: 'Treasury', detail: 'Buffer healthy' },
  'treasury.explained': { agent: 'treasury', label: 'Treasury', detail: 'Updated cash narrative' },
  'voice.decision': { agent: 'voice', label: 'Ask Jer', detail: 'Confirmed voice action' },
  'voice.session': { agent: 'voice', label: 'Ask Jer', detail: 'Session active' },
}

// Mission Control and Treasury sit on the porcelain canvas with crisp paper cards; list screens are flush white.
const CANVAS_SCREENS = new Set<NavKey>(['mission-control', 'treasury', 'scheduled-tasks'])

export default function App() {
  const [activeNav, setActiveNav] = useState<NavKey>(ROUTE.nav)
  const [studio, setStudio] = useState<StudioLocation>(ROUTE.studio)
  const [auditTab, setAuditTab] = useState<AuditPolicyTab>(ROUTE.tab)
  const [settingsTab, setSettingsTab] = useState<SettingsTab>(ROUTE.settingsTab)
  const [health, setHealth] = useState<Awaited<ReturnType<typeof fetchCaptureStatus>> | null>(null)
  const [workspace, setWorkspace] = useState<WorkspaceSummary | null>(null)
  const [apiError, setApiError] = useState<string | null>(null)
  const [showCapture, setShowCapture] = useState(ROUTE.tool === 'capture')
  const voiceRef = useRef<VoiceHandle | null>(null)
  const [voice, setVoice] = useState<VoiceStatus>({ open: false, phase: 'idle', activity: 'idle' })
  const [refreshKey, setRefreshKey] = useState(0)
  const [focusApproval, setFocusApproval] = useState<FocusRequest<number> | null>(
    ROUTE.approval ? { target: ROUTE.approval, nonce: 0 } : null,
  )
  const [focusRecord, setFocusRecord] = useState<FocusRequest<string> | null>(
    ROUTE.record ? { target: ROUTE.record, nonce: 0 } : null,
  )
  const [focusTxn, setFocusTxn] = useState<FocusRequest<number> | null>(
    ROUTE.txn ? { target: ROUTE.txn, nonce: 0 } : null,
  )
  const [focusFollowUp, setFocusFollowUp] = useState<FocusRequest<number> | null>(
    ROUTE.followUp ? { target: ROUTE.followUp, nonce: 0 } : null,
  )
  const [focusMemory, setFocusMemory] = useState<FocusRequest<number> | null>(
    ROUTE.memory ? { target: ROUTE.memory, nonce: 0 } : null,
  )
  const [missionTab, setMissionTab] = useState<MissionTab>(ROUTE.mission)
  const [pendingSend, setPendingSend] = useState<PendingSend | null>(null)
  const [toast, setToast] = useState<string | null>(null)
  const [toastOutcome, setToastOutcome] = useState<ToastOutcomeEvent | null>(null)
  const [projection, setProjection] = useState(ROUTE.projection)
  const [eventsConnected, setEventsConnected] = useState(false)
  const [collapsed, setCollapsed] = useState(narrowViewport.matches)
  useEffect(() => {
    const collapseOnNarrow = (event: MediaQueryListEvent) => {
      if (event.matches) setCollapsed(true)
    }
    narrowViewport.addEventListener('change', collapseOnNarrow)
    return () => narrowViewport.removeEventListener('change', collapseOnNarrow)
  }, [])
  const [navPulses, setNavPulses] = useState<Partial<Record<NavIconKind, number>>>({})
  const bumpNavPulse = useCallback((kind: NavIconKind) => {
    setNavPulses((prev) => ({ ...prev, [kind]: (prev[kind] ?? 0) + 1 }))
  }, [])
  const [cmdOpen, setCmdOpen] = useState(false)
  const [agentPulse, setAgentPulse] = useState<AgentPulse | null>(null)
  const [ledgerSearch, setLedgerSearch] = useState<FocusRequest<string> | null>(null)
  const pulseTimer = useRef<number | undefined>(undefined)
  const toastTimer = useRef<number | undefined>(undefined)
  const outcomeTimer = useRef<number | undefined>(undefined)
  const refreshTimer = useRef<number | undefined>(undefined)

  const bump = useCallback(() => {
    invalidateDashboardCache()
    window.clearTimeout(refreshTimer.current)
    refreshTimer.current = window.setTimeout(() => setRefreshKey((k) => k + 1), 400)
  }, [])

  const fireOutcome = useCallback((kind: ToastOutcomeKind) => {
    setToastOutcome({ kind, id: Date.now() })
    window.clearTimeout(outcomeTimer.current)
    outcomeTimer.current = window.setTimeout(() => setToastOutcome(null), 1800)
  }, [])

  const showToast = useCallback(
    (message: string, outcome?: ToastOutcomeKind | 'none') => {
      setToast(message)
      window.clearTimeout(toastTimer.current)
      toastTimer.current = window.setTimeout(() => setToast(null), 4000)
      if (outcome === 'none') return
      const inferred: ToastOutcomeKind | null =
        outcome ??
        (/\b(undone|not sent|too late|failed|error|could not|rejected|cancelled)\b/i.test(message)
          ? 'rain'
          : /\b(sent|dispatched|approved|posted|paid|settled)\b/i.test(message)
            ? 'confetti'
            : null)
      if (inferred) fireOutcome(inferred)
    },
    [fireOutcome],
  )

  useEffect(() => {
    let cancelled = false
    fetchCaptureStatus()
      .then((h) => {
        if (cancelled) return
        setHealth(h)
        setApiError(h.setup_error)
      })
      .catch((err: unknown) => !cancelled && setApiError(err instanceof Error ? err.message : 'Could not load status'))
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    fetchWorkspace()
      .then((w) => {
        if (cancelled) return
        setWorkspace(w)
      })
      .catch((err: unknown) => !cancelled && setApiError(err instanceof Error ? err.message : 'Could not load workspace'))
    return () => {
      cancelled = true
    }
  }, [refreshKey])

  // Refresh affected screens and the agent dock on live events.
  useEffect(() => {
    const stream = new EventSource('/api/events/stream')
    if (stream) {
      let reconnecting = false
      stream.onopen = () => {
        setEventsConnected(true)
        if (reconnecting) bump()
        reconnecting = true
      }
      stream.onerror = () => setEventsConnected(false)
    }
    const connectedAt = Date.now()
    const listeners = LIVE_EVENTS.map((name) => {
      const onEvent = (event: Event) => {
        if (name === 'brain.learned' && event instanceof MessageEvent) {
          const data = JSON.parse(event.data as string) as { summary?: string; created_at?: string }
          if (data.summary && (!data.created_at || Date.parse(data.created_at) >= connectedAt - 1000)) {
            showToast(data.summary.replace(/^Learned something new: /, 'let jer learned: '))
          }
        }
        if (stream && LIVE_REFRESH_EVENTS.has(name)) bump()
        const meta = EVENT_PULSE[name]
        if (!meta) return
        setAgentPulse({ ...meta, at: Date.now() })
        window.clearTimeout(pulseTimer.current)
        pulseTimer.current = window.setTimeout(() => setAgentPulse(null), 5500)
      }
      window.addEventListener(name, onEvent)
      stream?.addEventListener(name, onEvent)
      return [name, onEvent] as const
    })
    // Slice 6c: which Finance Controller graph node is running (Mission Control highlights it). Live-only — no refresh.
    const onGraphStep = (ev: Event) => {
      if (!(ev instanceof MessageEvent)) return
      try {
        const e = JSON.parse(ev.data as string) as { summary?: string; data?: { graph?: string; node?: string } }
        if (!e.data?.graph || !e.data.node) return
        const pulse: GraphPulse = { graph: e.data.graph as GraphPulse['graph'], node: e.data.node, summary: e.summary ?? '', at: Date.now() }
        window.dispatchEvent(new CustomEvent<GraphPulse>(GRAPH_PULSE_EVENT, { detail: pulse }))
      } catch {
        // not JSON — ignore
      }
    }
    stream?.addEventListener('agent.step', onGraphStep)
    return () => {
      stream?.removeEventListener('agent.step', onGraphStep)
      listeners.forEach(([name, listener]) => window.removeEventListener(name, listener))
      stream?.close()
      window.clearTimeout(pulseTimer.current)
    }
  }, [bump, showToast])

  useEffect(() => {
    const initialVoice = ROUTE.tool === 'voice-cfo' ? window.setTimeout(() => voiceRef.current?.open(), 0) : undefined
    function restoreLocation() {
      const route = initialRoute()
      setStudio(route.studio)
      setActiveNav(route.nav)
      setAuditTab(route.tab)
      setSettingsTab(route.settingsTab)
      setMissionTab(route.mission)
      setProjection(route.projection)
      setShowCapture(route.tool === 'capture')
      setFocusApproval(route.approval ? { target: route.approval, nonce: Date.now() } : null)
      setFocusTxn(route.txn ? { target: route.txn, nonce: Date.now() } : null)
      setFocusFollowUp(route.followUp ? { target: route.followUp, nonce: Date.now() } : null)
      setFocusRecord(route.record ? { target: route.record, nonce: Date.now() } : null)
      setFocusMemory(route.memory ? { target: route.memory, nonce: Date.now() } : null)
      if (route.tool === 'voice-cfo') voiceRef.current?.open()
      else voiceRef.current?.close()
    }
    window.addEventListener('popstate', restoreLocation)
    return () => {
      window.clearTimeout(initialVoice)
      window.removeEventListener('popstate', restoreLocation)
    }
  }, [])

  useEffect(() => {
    let path: string = activeNav
    if (activeNav === 'audit-policy') path = auditTab === 'policy' ? 'policy' : 'audit'
    if (activeNav === 'mission-control' && missionTab === 'activity') path = 'activity'
    if (activeNav === 'treasury' && projection) path += '/projection'
    if (activeNav === 'settings' && settingsTab !== 'ai') path += `/${settingsTab}`
    const current = initialRoute()
    if (current.nav === activeNav
      && (activeNav !== 'audit-policy' || current.tab === auditTab)
      && (activeNav !== 'mission-control' || current.mission === missionTab)
      && (activeNav !== 'treasury' || current.projection === projection)
      && (activeNav !== 'settings' || current.settingsTab === settingsTab)) return
    window.history.pushState(null, '', `/#${path}`)
  }, [activeNav, auditTab, missionTab, projection, settingsTab])

  // ⌘J / Ctrl+J opens Voice CFO; ⌘K / Ctrl+K opens the Spotlight Command Palette.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'j') {
        e.preventDefault()
        setCmdOpen(false)
        voiceRef.current?.toggle()
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setCmdOpen((v) => !v)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const openAudit = useCallback((recordCode: string) => {
    window.history.pushState(null, '', `/#audit/${encodeURIComponent(recordCode)}`)
    setFocusRecord({ target: recordCode, nonce: Date.now() })
    setAuditTab('audit')
    setActiveNav('audit-policy')
  }, [])

  const openStudio = useCallback((taskId: number | null, runId: number | null = null) => {
    const path = '/#scheduled-tasks' + (taskId ? '/' + taskId : '') + (runId ? '/' + runId : '')
    if (window.location.pathname + window.location.hash !== path) window.history.pushState(null, '', path)
    setStudio({ taskId, runId })
    setActiveNav('scheduled-tasks')
  }, [])

  const openApproval = useCallback((approvalId: number) => {
    window.history.pushState(null, '', `/#approvals/${approvalId}`)
    setFocusApproval({ target: approvalId, nonce: Date.now() })
    setActiveNav('approvals')
  }, [])

  const openLedger = useCallback((transactionId: number) => {
    window.history.pushState(null, '', `/#ledger/${transactionId}`)
    setFocusTxn({ target: transactionId, nonce: Date.now() })
    setActiveNav('ledger')
  }, [])

  const openFollowUp = useCallback((followUpId: number) => {
    window.history.pushState(null, '', `/#follow-ups/${followUpId}`)
    setFocusFollowUp({ target: followUpId, nonce: Date.now() })
    setActiveNav('follow-ups')
  }, [])

  const navigate = useCallback(
    (target: NeedsYouItem['target']) => {
      if (target.screen === 'follow-ups') openFollowUp(target.id)
      else if (target.screen === 'ledger') openLedger(target.id)
      else openApproval(target.id)
    },
    [openFollowUp, openLedger, openApproval],
  )

  const openKnowledge = useCallback((memoryId: number) => {
    setFocusMemory({ target: memoryId, nonce: Date.now() })
    setActiveNav('knowledge')
  }, [])

  const searchLedger = useCallback((text: string) => {
    setLedgerSearch({ target: text, nonce: Date.now() })
    setActiveNav('ledger')
  }, [])

  const goPolicy = useCallback(() => {
    setAuditTab('policy')
    setActiveNav('audit-policy')
  }, [])

  const goSettings = useCallback((nextTab?: SettingsTab) => {
    if (nextTab) setSettingsTab(nextTab)
    setActiveNav('settings')
  }, [])

  const openActivity = useCallback(() => {
    setMissionTab('activity')
    setActiveNav('mission-control')
  }, [])

  const commandActions = useMemo<CommandAction[]>(
    () => [
      {
        id: 'act-add',
        group: 'Actions',
        label: 'Add receipt, invoice, voice note or bank CSV',
        hint: 'Drop files or speak to Collector agent',
        icon: 'plus',
        run: () => setShowCapture(true),
      },
      {
        id: 'act-voice',
        group: 'Actions',
        label: 'Ask Jer',
        hint: 'Open the finance assistant',
        icon: 'mic',
        shortcut: '⌘J',
        run: () => voiceRef.current?.open(),
      },
      {
        id: 'act-activity',
        group: 'Actions',
        label: 'Open Live Agent Activity',
        hint: 'Watch Collector, Auditor, Chaser & Treasury steps',
        icon: 'bot',
        run: openActivity,
      },
      ...NAV_ITEMS.map((item) => ({
        id: `nav-${item.key}`,
        group: 'Navigate' as const,
        label: item.label,
        hint: item.summary || `Open ${item.label}`,
        icon: item.icon,
        run: () => item.key === 'scheduled-tasks' ? openStudio(null) : setActiveNav(item.key),
      })),
      {
        id: 'nav-settings',
        group: 'Navigate',
        label: 'Settings (AI models, speed, Telegram & Email)',
        hint: 'Configure providers, models, API keys, SMTP/IMAP & bot',
        icon: 'settings',
        run: () => goSettings(),
      },
      {
        id: 'nav-policy',
        group: 'Navigate',
        label: 'Policy rules & cash safety buffer',
        hint: 'Edit Green / Amber / Red thresholds',
        icon: 'settings',
        run: goPolicy,
      },
    ],
    [openActivity, goPolicy, goSettings, openStudio],
  )

  // The 8s Undo window: one dark toast for whatever was just approved.
  const scheduled = useCallback(
    (pending: PendingSend) => {
      setPendingSend(pending)
      bump()
    },
    [bump],
  )
  const undoPending = useCallback(() => {
    const current = pendingSend
    if (!current) return
    const undoFn = current.kind === 'invoice' ? undoInvoiceSend : current.kind === 'mail' ? undoMailSend : undoSend
    Promise.allSettled(current.ids.map((id) => undoFn(id))).then((results) => {
      setPendingSend(null)
      const ok = results.filter((r) => r.status === 'fulfilled').length
      const failed = results.find((r): r is PromiseRejectedResult => r.status === 'rejected')
      showToast(
        ok
          ? current.kind === 'invoice'
            ? 'Undone. The invoice is back in drafts.'
            : current.kind === 'mail'
            ? 'Undone. The email was not sent.'
            : `Undone. ${ok === 1 ? 'The draft is' : `${ok} drafts are`} back in Needs your OK.`
          : failed?.reason instanceof Error
            ? failed.reason.message
            : 'Too late to undo',
      )
      bump()
    })
  }, [pendingSend, showToast, bump])
  const pendingExpired = useCallback(() => {
    setPendingSend(null)
    window.setTimeout(bump, 1500) // the dispatcher sends within ~1s after the window closes
  }, [bump])

  // "Undo" said out loud to the Voice CFO: the server already stopped the send, so just clear the toast.
  const voiceUndone = useCallback(
    (_ids: number[]) => {
      setPendingSend(null)
      showToast('Undone by voice. The draft is back in Needs your OK.')
      bump()
    },
    [showToast, bump],
  )

  // Demo Injector: say what happened and take the owner to where it shows up.
  const injected = useCallback(
    (res: InjectResult) => {
      showToast(res.summary)
      if (res.status === 'injected' && res.open) {
        if (res.open.screen === 'ledger') setActiveNav('ledger')
        else if (res.open.id != null) navigate(res.open as NeedsYouItem['target'])
      }
      bump()
    },
    [showToast, bump, navigate],
  )

  const doReset = useCallback(() => {
    if (!window.confirm('Reset all demo data? Captured items will be removed.')) return
    resetDemo()
      .then(() => {
        showToast('Demo workspace reset')
        bump()
      })
      .catch((err: unknown) => showToast(err instanceof Error ? err.message : 'Reset failed'))
  }, [showToast, bump])

  const openCount = workspace?.open_approvals ?? 0
  const followUpCount = workspace?.follow_ups_needing_you ?? 0

  return (
    <MotionConfig reducedMotion="user">
    <div className={`app-shell ${collapsed ? 'is-collapsed' : ''}`}>
      <aside className="sidebar" aria-label="Workspace navigation">
        <div className="sidebar-brand">
          <div className="finance-brand">
            <img src={markSvg} alt={collapsed ? 'let jer' : ''} className="brand-logo" />
            {!collapsed && <span>let jer</span>}
          </div>
          <button
            type="button"
            className="sidebar-collapse"
            onClick={() => setCollapsed((c) => !c)}
            aria-label={collapsed ? 'Expand the sidebar' : 'Collapse the sidebar'}
            aria-expanded={!collapsed}
            title={collapsed ? 'Expand' : 'Collapse'}
          >
            <Icon name="sidebar" size={14} />
          </button>
        </div>

        <div className="workspace-pill" title={workspace?.workspace_name ?? 'let jer'}>
          <span className="workspace-avatar">{workspace?.workspace_initials ?? 'LJ'}</span>
          <span className="workspace-name">{workspace?.workspace_name ?? 'let jer'}</span>
          <Icon name="switcher" size={13} className="muted push-right workspace-chevron" />
        </div>

        <div className="sidebar-search-row">
          <button
            type="button"
            className="sidebar-cmd-btn"
            onClick={() => setCmdOpen(true)}
            aria-label="Open command palette (Command K)"
          >
            <Icon name="search" size={14} />
            <span>Jump or search…</span>
            <kbd className="sidebar-kbd">⌘K</kbd>
          </button>
          <motion.button
            type="button"
            className="sidebar-bell"
            whileTap={{ scale: 0.92 }}
            aria-label={openCount > 0 ? `${openCount} approvals waiting for you` : 'Approvals'}
            title="Approvals"
            onClick={() => {
              bumpNavPulse('bell')
              bumpNavPulse('approvals')
              setActiveNav('approvals')
            }}
          >
            <NavIconVisual kind="bell" pulse={navPulses.bell ?? 0} size={15} />
            {openCount > 0 && <span className="notif-dot" aria-hidden="true" />}
          </motion.button>
        </div>

        <nav className="nav-list" aria-label="Main navigation">
          {NAV_ITEMS.map((item) => {
            const count = item.key === 'approvals' ? openCount : item.key === 'follow-ups' ? followUpCount : 0
            const isActive = activeNav === item.key
            return (
              <motion.button
                key={item.key}
                type="button"
                className={`nav-item ${isActive ? 'active' : ''}`}
                aria-current={isActive ? 'page' : undefined}
                title={collapsed ? item.label : undefined}
                aria-label={item.label}
                whileTap={{ scale: 0.975 }}
                onClick={() => {
                  bumpNavPulse(item.key)
                  if (item.key === 'scheduled-tasks') openStudio(null)
                  else setActiveNav(item.key)
                  if (narrowViewport.matches) setCollapsed(true)
                }}
              >
                {isActive && (
                  <>
                    <motion.span
                      layoutId="sidebar-active-pill"
                      className="nav-item-pill"
                      transition={SPRING_SNAPPY}
                      aria-hidden="true"
                    />
                    <motion.span
                      layoutId="sidebar-active-bar"
                      className="nav-active-bar"
                      transition={SPRING_SNAPPY}
                      aria-hidden="true"
                    />
                  </>
                )}
                <NavIconVisual kind={item.key} active={isActive} pulse={navPulses[item.key] ?? 0} size={16} />
                <span className="nav-label">{item.label}</span>
                {count > 0 && (
                  <motion.span
                    key={`${item.key}-badge-${navPulses[item.key] ?? 0}`}
                    className="nav-badge mono-num"
                    aria-label={item.key === 'approvals' ? `${count} open` : `${count} need you`}
                    initial={navPulses[item.key] ? { scale: 0.8 } : false}
                    animate={{ scale: 1 }}
                    transition={SPRING_SNAPPY}
                  >
                    {count}
                  </motion.span>
                )}
              </motion.button>
            )
          })}
        </nav>

        <div className="sidebar-bottom">
          <AgentWorkforceDock
            live={eventsConnected}
            provider={health?.model_provider}
            pulse={agentPulse}
            voiceLive={voice.phase === 'live'}
            collapsed={collapsed}
            onOpenActivity={openActivity}
          />
          <motion.button
            type="button"
            className={`nav-item nav-item-settings ${activeNav === 'settings' ? 'active' : ''}`}
            aria-current={activeNav === 'settings' ? 'page' : undefined}
            title={collapsed ? 'Settings' : undefined}
            aria-label="Settings"
            whileTap={{ scale: 0.975 }}
            onClick={() => {
              bumpNavPulse('settings')
              goSettings()
              if (narrowViewport.matches) setCollapsed(true)
            }}
          >
            <NavIconVisual kind="settings" pulse={navPulses.settings ?? 0} size={15} />
            <span className="nav-label">Settings</span>
          </motion.button>
          {health?.local_admin && <DemoInjector refreshKey={refreshKey} onInjected={injected} onToast={showToast} onReset={doReset} />}
          {liveAuthEnabled && <button type="button" className="nav-item" aria-label="Sign out" title="Sign out"
            onClick={() => { void signOut().catch(() => setApiError('Could not sign out. Please try again.')) }}>
            <Icon name="chevronRight" size={15} /><span className="nav-label">Sign out</span>
          </button>}
          <div className="sidebar-footer">
            <span className="owner-avatar">{workspace?.owner_initials ?? '—'}</span>
            <div className="nav-label">
              <div className="owner-name">{workspace?.owner_name ?? 'Owner'}</div>
              <div className="owner-role">Owner</div>
            </div>
          </div>
        </div>
      </aside>

      <main className={`main-pane ${CANVAS_SCREENS.has(activeNav) ? 'main-canvas' : 'main-flush'}`}>
        {apiError && (activeNav !== 'scheduled-tasks' || apiError !== health?.setup_error) && <div className="banner banner-danger">{apiError}</div>}

        {activeNav === 'scheduled-tasks' && (
          <ScheduledTasksStudio refreshKey={refreshKey} location={studio} navigate={openStudio} onApproval={openApproval}/>
        )}
        {activeNav === 'approvals' && (
          <ApprovalsScreen
            refreshKey={refreshKey}
            focus={focusApproval}
            onChanged={bump}
            onToast={showToast}
            onAddSomething={() => setShowCapture(true)}
            onGoPolicy={goPolicy}
            onOpenAudit={openAudit}
            onOpenLedger={openLedger}
            onScheduled={scheduled}
            onOpenFollowUp={openFollowUp}
            onOpenKnowledge={openKnowledge}
          />
        )}

        {activeNav === 'ledger' && (
          <LedgerScreen
            refreshKey={refreshKey}
            focus={focusTxn}
            search={ledgerSearch}
            onChanged={bump}
            onToast={showToast}
            onOpenAudit={openAudit}
            onOpenApproval={openApproval}
          />
        )}

        {activeNav === 'settings' && (
          <SettingsScreen
            tab={settingsTab}
            onTabChange={setSettingsTab}
            refreshKey={refreshKey}
            onChanged={bump}
            onToast={showToast}
            onGoPolicy={goPolicy}
            onOpenAudit={openAudit}
          />
        )}
        {activeNav === 'audit-policy' && (
          <AuditPolicyScreen
            tab={auditTab}
            onTabChange={setAuditTab}
            refreshKey={refreshKey}
            focus={focusRecord}
            onToast={showToast}
            onAddSomething={() => setShowCapture(true)}
            onOpenLedger={openLedger}
          />
        )}

        {activeNav === 'mission-control' && (
          <MissionControl
            refreshKey={refreshKey}
            tab={missionTab}
            onTabChange={setMissionTab}
            live={eventsConnected}
            onAddSomething={() => setShowCapture(true)}
            onNavigate={navigate}
            onOpenAudit={openAudit}
            onSeeApprovals={() => setActiveNav('approvals')}
            onSeeFollowUps={() => setActiveNav('follow-ups')}
            onSeeForecast={() => {
              setProjection(true)
              setActiveNav('treasury')
            }}
            onSeeLedger={() => setActiveNav('ledger')}
            onOpenStudio={openStudio}
            onReset={health?.local_admin ? doReset : undefined}
          />
        )}

        {activeNav === 'follow-ups' && (
          <FollowUpsScreen
            refreshKey={refreshKey}
            focus={focusFollowUp}
            onChanged={bump}
            onToast={showToast}
            onScheduled={scheduled}
            onOpenAudit={openAudit}
            onOpenLedger={openLedger}
            onGoPolicy={goPolicy}
            onOpenKnowledge={openKnowledge}
          />
        )}
        {activeNav === 'knowledge' && (
          <KnowledgeScreen
            refreshKey={refreshKey}
            focus={focusMemory}
            onChanged={bump}
            onToast={showToast}
            onOpenAudit={openAudit}
          />
        )}
        {activeNav === 'inbox' && (
          <InboxScreen
            refreshKey={refreshKey}
            onChanged={bump}
            onToast={showToast}
            onScheduled={scheduled}
            onOpenAudit={openAudit}
            onOpenFollowUp={openFollowUp}
          />
        )}
        {activeNav === 'invoice-design' && (invoiceApiEnabled
          ? <LiveInvoiceDesignScreen refreshKey={refreshKey} onChanged={bump} onToast={showToast} onScheduled={scheduled} />
          : <InvoiceDesignScreen refreshKey={refreshKey} onToast={showToast} />)}
        {activeNav === 'treasury' && (projection ? (
          <TreasuryProjection
            refreshKey={refreshKey}
            onChanged={bump}
            onToast={showToast}
            onScheduled={scheduled}
            onOpenFollowUp={openFollowUp}
            onGoPolicy={goPolicy}
            onAddSomething={() => setShowCapture(true)}
            onSeeActuals={() => setProjection(false)}
          />
        ) : (
          <TreasuryScreen
            refreshKey={refreshKey}
            onChanged={bump}
            onToast={showToast}
            onScheduled={scheduled}
            onOpenFollowUp={openFollowUp}
            onGoPolicy={goPolicy}
            onAddSomething={() => setShowCapture(true)}
            onSeeProjection={() => setProjection(true)}
          />
        ))}
      </main>

      <VoiceCFO
        ref={voiceRef}
        agentPulse={agentPulse}
        onStatus={setVoice}
        onScheduled={scheduled}
        onUndone={voiceUndone}
        onChanged={bump}
        onToast={showToast}
        onNavigate={({ screen: target, id }) => {
          if (target === 'approvals' && id) openApproval(id)
          else if (target === 'follow-ups' && id) openFollowUp(id)
          else if (target === 'ledger' && id) openLedger(id)
          else setActiveNav(target)
        }}
      />

      <CommandPalette
        open={cmdOpen}
        actions={commandActions}
        onClose={() => setCmdOpen(false)}
        onOpenAudit={openAudit}
        onSearchLedger={searchLedger}
      />

      {showCapture && (
        <CaptureModal
          onClose={() => setShowCapture(false)}
          onCaptured={bump}
          onOpenApproval={(id) => {
            setShowCapture(false)
            openApproval(id)
          }}
          onOpenAudit={(recordCode) => {
            setShowCapture(false)
            openAudit(recordCode)
          }}
          onOpenLedger={() => {
            setShowCapture(false)
            setActiveNav('ledger')
          }}
        />
      )}

      <ToastOutcomeEffect event={toastOutcome} />

      <AnimatePresence mode="wait">
        {pendingSend ? (
          <UndoToast key={pendingSend.deadline} pending={pendingSend} onUndo={undoPending} onExpired={pendingExpired} />
        ) : (
          toast && (
            <motion.div
              key={toast}
              className="toast"
              role="status"
              initial={{ opacity: 0, y: 14, x: '-50%', scale: 0.97 }}
              animate={{ opacity: 1, y: 0, x: '-50%', scale: 1 }}
              exit={{ opacity: 0, y: 10, x: '-50%', scale: 0.98 }}
              transition={{ duration: 0.2, ease: EASE_EXPO }}
            >
              {toast}
            </motion.div>
          )
        )}
      </AnimatePresence>
    </div>
    </MotionConfig>
  )
}

if (invoiceApiEnabled) {
  void import('./components/live-invoice-composer.css')
}
