# OH-15 Company Brain port

Finance base `8777bfe` includes OH-14. The source is SusunAI2 at `42699f7660e3515fa0c6c70b84eb838959083a00`.

## Source comparison

| Files | Result |
| --- | --- |
| `backend/src/backend/routes/brain.py` | Copied from the pinned Git blob. |
| `backend/tests/test_brain.py`, `test_knowledge.py`, `test_voice_knowledge.py` and `agents/tests/test_knowledge_agents.py`, `test_learner.py` | Copied from the pinned Git blobs, including fixtures and assertions embedded in the tests. |
| Backend models, migrations 0007 and 0008, knowledge and memory services, knowledge seed, demo PDF generator, Policy Gate, agent context builder and Learner | Already byte-identical before the port. |
| All 11 files in `samples/` | Already byte-identical, including the Econsave price list, the faded and clean receipts, and the image-only supplier terms. |

## Integration differences

- Finance registers the original brain router in its own FastAPI application. The existing Knowledge screen already uses native fetch and the Vite proxy for every brain request, including multipart uploads and profile updates. Its two screen components already use Finance branding.
- Finance keeps its Chaser in `finance_agents.chaser`, with existing send-state and locking checks. The pinned agent suites failed collection at their original import path. A small re-export in `finance_agents/chaser.py` points them at the same implementation Finance calls.
- Finance initializes an empty workspace. Chrome showed no profile action when the API returned a null profile. The Company knowledge tab now offers **Add company profile** in that state and uses the existing profile editor and PUT endpoint. This is the only new behavior in a source-derived screen.
- The README and architecture guide identify Knowledge as live. Finance retains its existing provider configuration and test harness. Set `MODEL_PROVIDER=fake`, `EMBEDDING_PROVIDER=fake` and `VOICE_PROVIDER=fake` for a deterministic local run.

## Verification evidence

- With separate PostgreSQL databases, upload `samples/econsave-price-list-dec-2026.pdf` as a price list for Econsave titled “Econsave trade prices”. In **Knowledge → Ask**, search for “Econsave evaporated milk price”. The two apps returned the same six ranked passages, citation labels and scores, excluding database-local IDs. The first passage cited **Price list · Econsave** and quoted RM 129.60 for a carton of 48.
- In a fresh Finance workspace, an owner created a company profile in Chrome, edited it, and reloaded the page to verify the saved text.
- In the synthetic Kopi & Co workspace, changing the category on SA-0416 then SA-0414 to “Poultry purchases” produced a proposed lesson after one correction and an active lesson after two. Chrome showed both evidence records after reload. **Forget this** archived the lesson and a new search excluded it.
- The fake OH-14 Voice CFO answered the Ayam Segar payment question with 30-day terms from the invoice date, paid by DuitNow, and cited **Supplier terms · Ayam Segar**.
- The pinned regression suites compare eight receipt scenarios with memory enabled and disabled, check the effect of an edited supplier price on a subsequent credit-note draft, and exercise Markdown and text-layer PDF uploads and scan refusal.
