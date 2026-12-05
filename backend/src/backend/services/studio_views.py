"""Resolve Studio run findings against current invoice and approval state for Mission Control."""

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import Approval, FollowUp, StudioRun, StudioTask, StudioTaskVersion, Transaction
from backend.services.receivables import verified_balance


async def invoice_holds(session: AsyncSession, workspace_id: int, invoice_ids: set[int]) -> dict[int, str]:
    if not invoice_ids:
        return {}
    return dict((await session.execute(select(FollowUp.transaction_id, FollowUp.reminder_hold_reason).where(
        FollowUp.workspace_id == workspace_id, FollowUp.tab == "ar_overdue",
        FollowUp.transaction_id.in_(invoice_ids), FollowUp.reminder_hold_reason.is_not(None),
    ))).all())


async def attention(session: AsyncSession, workspace_id: int) -> list[dict]:
    # The newest execution supersedes previous findings, including when it found nothing.
    latest_ids = (
        select(func.max(StudioRun.id))
        .join(StudioTask, StudioTask.id == StudioRun.task_id)
        .where(StudioTask.workspace_id == workspace_id, StudioRun.outcome.in_(("completed", "incomplete")))
        .group_by(StudioRun.task_id)
    )
    query = (
        select(StudioRun, StudioTaskVersion.definition["name"].astext)
        .join(StudioTaskVersion, and_(
            StudioTaskVersion.task_id == StudioRun.task_id, StudioTaskVersion.version == StudioRun.version,
        ))
        .where(StudioRun.id.in_(latest_ids))
        .order_by(StudioRun.id.desc())
    )
    items = []
    for run, task_name in (await session.execute(query)).all():
        for finding in run.result.get("findings", []):
            if finding["status"] in {"draft", "pending", "held", "review", "overdue"}:
                items.append({**finding, "task_id": run.task_id, "task_name": task_name, "run_id": run.id})
    if not items:
        return []
    # Decisions made since the run remain authoritative. Keep historical snapshots on the run itself.
    invoice_ids = {item["transaction_id"] for item in items}
    approvals = {
        approval.id: approval for approval in await session.scalars(select(Approval).where(
            Approval.workspace_id == workspace_id,
            Approval.id.in_([item["approval_id"] for item in items if item.get("approval_id")]),
        ))
    }
    holds = await invoice_holds(session, workspace_id, invoice_ids)
    invoices = await session.scalars(select(Transaction).where(
        Transaction.workspace_id == workspace_id, Transaction.paid_at.is_(None), Transaction.id.in_(invoice_ids),
    ))
    unsettled = set()
    for invoice in invoices:
        if (await verified_balance(session, invoice)).amount_sen != 0:
            unsettled.add(invoice.id)
    visible = []
    for item in items:
        invoice_id = item["transaction_id"]
        if invoice_id not in unsettled:
            continue
        if invoice_id in holds:
            visible.append({**item, "status": "held", "reason": holds[invoice_id], "approval_id": None})
            continue
        if item["status"] == "held":
            continue
        approval = approvals.get(item.get("approval_id"))
        if approval and approval.status not in {"pending", "blocked"}:
            if (approval.payload_json or {}).get("send_state") != "failed":
                continue
        visible.append(item)
    return visible
