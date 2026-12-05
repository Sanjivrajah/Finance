import { Icon } from '../components/Icon.tsx'
import { TabUnderline } from '../components/MotionPrimitives.tsx'
import type { FocusRequest } from './ApprovalsScreen.tsx'
import { AuditTrail } from './AuditTrail.tsx'
import { PolicyRules } from './PolicyRules.tsx'

export type AuditPolicyTab = 'audit' | 'policy'

interface Props {
  tab: AuditPolicyTab
  onTabChange: (tab: AuditPolicyTab) => void
  refreshKey: number
  focus: FocusRequest<string> | null
  onToast: (message: string) => void
  onAddSomething: () => void
  onOpenLedger?: (transactionId: number) => void
}

const TABS: { key: AuditPolicyTab; label: string }[] = [
  { key: 'audit', label: 'Audit trail' },
  { key: 'policy', label: 'Policy rules' },
]

export function AuditPolicyScreen(props: Props) {
  return (
    <div className="screen audit-screen">
      {/* V2 flush top bar: eyebrow, 28px title, underline tabs sitting on a full-width bottom border */}
      <div className="ap-topbar">
        <header className="screen-header">
          <div>
            <div className="breadcrumb">Kopi &amp; Co · Trust</div>
            <h1 className="screen-title">Audit &amp; Policy</h1>
          </div>
          <div className="header-actions">
            <button type="button" className="btn-dark" onClick={props.onAddSomething}>
              <Icon name="plus" size={14} /> Add something
            </button>
          </div>
        </header>
        <nav className="tabs tabs-flush" aria-label="Audit and policy">
          {TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              className={`tab ${props.tab === t.key ? 'active' : ''}`}
              aria-current={props.tab === t.key ? 'page' : undefined}
              onClick={() => props.onTabChange(t.key)}
            >
              {t.label}
              {props.tab === t.key && <TabUnderline layoutId="ap-tabs" />}
            </button>
          ))}
        </nav>
      </div>
      {props.tab === 'audit' ? (
        <AuditTrail refreshKey={props.refreshKey} focus={props.focus} onOpenLedger={props.onOpenLedger} />
      ) : (
        <PolicyRules refreshKey={props.refreshKey} onToast={props.onToast} />
      )}
    </div>
  )
}
