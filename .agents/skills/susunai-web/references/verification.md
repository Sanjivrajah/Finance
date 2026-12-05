# Verification

## Run the relevant checks

For frontend code changes, run from the repository root:

```bash
(cd frontend && npm run lint && npm run build)
python3 .agents/skills/susunai-web/scripts/check_web_design.py frontend/src
```

You can pass changed files or a smaller directory to the design checker. It reports likely hard-coded CSS or React colors and a short list of phrases in literal JSX copy. Review warnings in context. A clean result still needs visual and interaction checks.

Use the local backend and synthetic demo data for a flow with live state. Follow the startup steps in [README.md](../../../../README.md). For a design-only ticket, review the visual reference or a labeled synthetic preview as available. Report the flows and states you actually exercised.

## Browser checks for the touched surface

| Surface | What to verify |
| --- | --- |
| Logo and shell | Mark and lockup match the reference. Current route, icon labels, badges, sidebar collapse, keyboard focus, and footer order work at desktop and a narrow width. |
| Overview or Cashflow | Key amounts are legible and use tabular figures. A zero amount and a missing amount are distinguishable. Summary rows take users to the correct screen. |
| Approvals | Open an item from its row and read the reason, evidence, and outgoing draft before the action. Try success and a recoverable error. Confirm counts reflect the backend result. |
| Follow-ups | An item waiting for the owner links to Approvals. The row retains its customer, amount, and status. |
| Records | Missing receipts is discoverable. Selecting an item opens the expected proof with the same amount and identifier as the row. |
| Audit & History | One event per row. Time, actor, result, and record link are understandable without internal event keys. |
| Ask Susun AI or Undo | Ready, working, and result states fit without covering content. Test Undo before expiry and an outcome after expiry if the feature supports delayed sends. |
| Shared table or drawer | Test keyboard-only navigation, selection and filters, drawer dismissal, focus return, and a long name or translation. |

## Visual review

- Compare the relevant pattern to [the V2 + V3 kit](../assets/component-kit-v2-v3.png). Check neutral surfaces, light title hierarchy, a single primary action, and status labels alongside color.
- Read the page as an owner. Remove decorative counts and repetitive copy. Keep counts that help navigation or support a decision.
- Follow a displayed amount to its evidence. Verify that identifiers, amounts, and statuses agree between rows, drawers, and audit entries.
- Check common viewport widths and use the keyboard. Confirm that badges, overlay controls, and focus outlines remain visible.
