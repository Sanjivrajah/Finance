import { ApiError, jsonInit, request } from './client.ts'

export type StudioTool = 'list_overdue_invoices' | 'inspect_invoice' | 'draft_reminder'
export const readTools: StudioTool[] = ['list_overdue_invoices', 'inspect_invoice']

export interface TaskDefinition {
  name: string
  cron: string
  timezone: string
  catch_up: 'latest' | 'each'
  skill_file: string
  allowed_tools: StudioTool[]
  overdue_days: number
}

export interface StudioFinding {
  transaction_id: number
  record_code: string
  invoice_ref: string | null
  customer: string
  days_overdue: number
  balance_sen: number | null
  status: 'overdue' | 'preview' | 'draft' | 'pending' | 'approved' | 'held' | 'deferred' | 'review'
  reason: string
  approval_id: number | null
}

interface StudioToolCall {
  op: StudioTool | 'draft_reminders'
  status: string
  reason: string
  decision_reason?: string
  transaction_id?: number
}

export interface StudioTrace {
  error?: string
  reason?: string
  planner?: 'fake' | 'openai' | 'injected'
  outcome?: 'completed' | 'incomplete' | 'failed' | 'retrying' | 'activation_blocked' | 'awaiting_approval'
  summary?: string
  steps?: StudioToolCall[]
  findings?: StudioFinding[]
}

export interface StudioResult extends StudioTrace {
  steps: StudioToolCall[]
  findings: StudioFinding[]
  approval_ids: number[]
  previous_attempts?: (StudioTrace & { attempt: number })[]
}
export interface TaskPreview {
  definition: TaskDefinition
  occurrences: string[]
  result: StudioResult
  can_activate: boolean
  preview_token: string
}
export interface StudioRun {
  id: number
  version: number
  trigger: string
  scheduled_at: string
  outcome: string
  result: StudioResult | null
  error?: string | null
  reason?: string | null
  timezone: string
}
export interface StudioTask {
  id: number
  name: string
  status: string
  version: number
  active_definition: TaskDefinition | null
  active_version: number | null
  next_run_at: string | null
  definition: TaskDefinition
}
export type AttentionFinding = StudioFinding & { task_id: number; task_name: string; run_id: number }

export function studioError(error: unknown) {
  if (error instanceof ApiError && error.status < 500) return error.message
  return 'Could not reach Scheduled Tasks Studio. Check that the local API is running and try again.'
}

const base = '/api/studio'
export const fetchTasks = () => request<{ tasks: StudioTask[] }>(base + '/tasks')
export interface StudioProcess {
  id: string
  label: string
  group: string
  description: string
  keywords: string[]
  reason?: string
  availability: 'schedulable' | 'app_only' | 'interactive'
}
export interface StudioProposal {
  draft?: Pick<TaskDefinition, 'name' | 'skill_file'>
  definition?: TaskDefinition
  clarification?: string
  matching_source?: 'catalog' | 'fake' | 'openai'
  matched_tool_ids: string[]
  selected_tool_ids: string[]
  gaps: string[]
  planner: 'fake' | 'openai'
}
export const fetchStudioProcesses = () => request<{ tools: StudioProcess[] }>(base + '/tools')
export const interpretTask = (instruction: string, selectedTools: string[]) =>
  request<StudioProposal>(base + '/interpret', jsonInit('POST', { instruction, selected_tools: selectedTools }))
export interface ProcessPlan {
  definition: TaskDefinition
  processes: StudioProcess[]
  occurrences: string[]
  gaps: string[]
  plan_token: string | null
  draft_token: string
}
export const planTask = (definition: TaskDefinition, task_id?: number) =>
  request<ProcessPlan>(base + '/preview', jsonInit('POST', { definition, task_id }))
export const dryRunTask = (plan: ProcessPlan, task_id?: number) =>
  request<TaskPreview>(base + '/dry-run', jsonInit('POST', { definition: plan.definition, plan_token: plan.plan_token, task_id }))
export const saveVersion = (preview: Pick<TaskPreview, 'definition' | 'preview_token'>, task_id?: number) =>
  request<StudioTask>(base + '/tasks', jsonInit('POST', { definition: preview.definition, preview_token: preview.preview_token, task_id }))
export const activateVersion = (id: number, version: number, preview_token: string) =>
  request<StudioTask>(base + '/tasks/' + id + '/activate', jsonInit('POST', { version, preview_token }))
export const changeTaskStatus = (id: number, action: 'pause' | 'resume' | 'disable') =>
  request<StudioTask>(base + '/tasks/' + id + '/' + action, { method: 'POST' })
export const taskCounts = (id: number) =>
  request<{ pending_drafts: number; approved_sends: number }>(base + '/tasks/' + id + '/counts')
export const runTask = (id: number, key: string) =>
  request<StudioRun>(base + '/tasks/' + id + '/run', { method: 'POST', headers: { 'Idempotency-Key': key } })
export const fetchRuns = (id: number) => request<{ runs: StudioRun[]; invoice_holds: Record<string, string> }>(base + '/tasks/' + id + '/runs')
export const fetchStudioAttention = () => request<{ findings: AttentionFinding[] }>(base + '/attention')
export const setInvoiceHold = (transactionId: number, reason: string | null) =>
  request<StudioFinding>(base + '/invoices/' + transactionId + '/hold', jsonInit('POST', { reason }))

export const versionSkillUrl = (id: number, version: number) => base + '/tasks/' + id + '/versions/' + version + '/skill'

export const operationNames: Record<StudioTool | 'draft_reminders', string> = {
  inspect_invoice: 'Inspect invoice',
  draft_reminder: 'Prepare reminder draft',
  list_overdue_invoices: 'Find overdue customer invoices',
  draft_reminders: 'Draft a reminder for each invoice',
}

export function localDate(iso: string | null, timeZone?: string) {
  if (!iso) return '—'
  return new Intl.DateTimeFormat('en-MY', {
    weekday: 'short', day: 'numeric', month: 'short', year: 'numeric',
    hour: 'numeric', minute: '2-digit', timeZone: timeZone || 'Asia/Kuala_Lumpur',
  }).format(new Date(iso))
}
