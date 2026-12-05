# Intake and approvals

Use [local development](local-development.md) to start the API with the demo seed and simulators, then open the live web app. The examples below assume the seeded policy rules and a fresh demo workspace.

## Try capture and review

| Action | Expected result |
| --- | --- |
| Use **Capture** to upload the [99 Speed Mart receipt](../samples/99speedmart-cleaning-supplies.pdf). | Green. See the auto-posted record, then select **Open** to inspect its extracted fields, rule, and source in Approvals. |
| Upload the [faded Econsave receipt](../samples/econsave-faded-receipt.pdf). | Amber. Open the approval, pick one of the proposed amounts, and see the choice recorded in **Audit & History → Audit trail**. |
| Upload the [seeded Syarikat Maju duplicate](../samples/syarikat-maju-INV-204.pdf), or upload the 99 Speed Mart receipt again. | Red. The new capture shows a duplicate hold and links back to the earlier record. An identical file reuses the original stored bytes. |
| Open **Settings → Telegram → Simulate Telegram receipt**. | The synthetic Lim Chong receipt enters the shared capture flow. Select **Open audit trail** to see its source and recorded steps. |
| Select **Capture → Simulate invoice email**. | The synthetic email's invoice is filed through the same flow. Select **Open audit trail** to see the email capture. |
| Select **Capture → Bank statement (CSV)** and upload the [sample Maybank statement](../samples/maybank-statement-nov-2026.csv). | The summary counts new and previously imported lines, matches, missing receipts, and mismatches. Upload the same statement again to verify that it adds zero new lines. Open Records to see the imported lines and reconciliation results. |

## How evidence is handled

Web Capture accepts JPEG, PNG, WebP, and PDF files, typed notes, and supported audio. Audio goes through transcription before extraction. The Collector keeps the source context, extracts fields and amount candidates, and checks for existing evidence and likely duplicates. Quotations are filed as supporting evidence. Telegram and inbound email reuse the capture flow for eligible files. Bank CSVs go through the statement parser and Auditor matching, which can link bank lines to existing proof and surface mismatches.

## How policy decides

The first enabled rule that matches wins. The seeded order is duplicates, three-way total mismatches, large amounts, external messages, price variance, then small high-confidence amounts. When no rule matches, the gate requests review.

| Tier | Outcome |
| --- | --- |
| Green | Eligible transactions are posted automatically. The approval record preserves the reason and source. |
| Amber | The item waits for an owner decision. Depending on the item, the owner can approve, edit and approve, choose an amount, or reject. |
| Red | The item is blocked. The owner can reject it or explicitly override the hold with a reason. |

Messages prepared by the Chaser require explicit owner approval before scheduling delivery, even when the external-message rule is disabled. The [Follow-ups and Inbox demo](local-development.md#try-follow-ups-and-inbox) shows the approval, Undo, and delivery flow.

## API entry points

| Request | Purpose |
| --- | --- |
| `POST /api/capture/file`, `/api/capture/text`, `/api/capture/voice` | Create a capture and return its record code, policy outcome, and approval and audit data. |
| `GET /api/documents/{document_id}/file` | Retrieve original evidence when the stored file is available. |
| `GET /api/approvals` and `POST /api/approvals/{approval_id}/decide` | List queue items and submit an owner decision. A repeated decision on a closed item returns HTTP 409. |
| `POST /api/bank/import` | Parse a bank statement, deduplicate rows, run matching, and return an import summary. |
| `GET /api/audit/{record_code}` | Read persisted steps for a record. |

See the [architecture guide](architecture.md) for the package boundaries and the live event path.
