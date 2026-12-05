# Copy and states

Write for a Malaysian small-business owner. Use sentence case and plain English or the user's selected language. Keep the visible sidebar labels from the implementation map. Implementation names and route identifiers can remain stable when a visible label changes.

## Explain the money and the next action

- Use the business name and concrete issue in the title. “Ayam Segar charged more than quoted” sets up the evidence better than “Variance detected.”
- Pair a number with what it describes. “RM 2,650.00 · held so you don't pay it twice” supplies both the amount and the reason.
- Format every customer-facing amount as RM, such as **RM 1,234.50**. Preserve sign and cents. Keep integer sen in domain state and format at the display boundary. Use tabular numerals so amounts align.
- Name the consequence on buttons. Use **Approve & send**, **Confirm duplicate**, **Open proof check**, or **Post RM 148.50** when each label accurately describes the outcome.
- For an item in Follow-ups waiting on the owner, use **In Approvals · waiting for your OK ›**. Link to its approval or Approvals if a specific destination is unavailable.

## Policy and evidence

| Policy tier | Display examples | Show with it |
| --- | --- | --- |
| Auto | **Auto-posted**, **Done for you** | What was completed and the source record. |
| Ask | **Needs approval**, **Waiting for your OK** | Why the owner is needed, the impact, and the evidence or outgoing draft. |
| Block | **Blocked**, **Held back** | The rule or discrepancy that caused the hold and the available next step. |

Keep agent identity separate from policy. “Auditor” names who found a duplicate. “Held back” describes what happened. Keep both visible when relevant. Explain rules using **Your rules** or the specific rule name. Keep implementation details such as model names, raw event keys, provider errors, and server addresses in diagnostics.

## State copy

| State | Example |
| --- | --- |
| Approval queue empty | “Nothing waiting for your approval.” |
| Filters return no matches | “No records match these filters.” Offer to clear them. |
| Loading | “Checking what your team prepared…” |
| Unavailable | “Couldn't load your approvals. Try again.” Provide the retry action. |
| Backend still sending | “Reminder scheduled to send.” Offer Undo while it can still be canceled. |
| Backend confirms send | “Reminder sent.” Show a reversible action only if the backend still supports one. |

Render zero as a known amount with context, such as **RM 0.00 · No deposits yet this month**. Represent a missing or unavailable value with the appropriate state. When an owner action fails, keep the draft or selected item where possible so they can retry from the same place.
