"""SusunAI2 multi-agent finance workforce.

Specialist agents built incrementally across vertical slices:
- Slice 1: Collector (receipts, invoices, DuitNow slips, text, voice notes)
- Slice 2: Auditor (bank CSV matching, 3-way proof check, duplicates, price creep)
- Slice 3: Chaser (Telegram missing-receipt pings, AR reminders, supplier disputes)
- Slice 4: Treasury Sentinel (14/30/60-day cash runway & gap-closing recommendations)
- Slice 5: Voice CFO (OpenAI Realtime WebRTC advisor & verbal approvals)

Note: Import name is ``susunai_agents`` so it never shadows the OpenAI Agents SDK
top-level package ``agents``.
"""

from susunai_agents.orchestrator import AGENT_ROSTER, AgentProfile

__all__ = ["AGENT_ROSTER", "AgentProfile"]
