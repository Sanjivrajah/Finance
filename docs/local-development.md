# Local development

The local demo uses synthetic data and fake model, Telegram, and mail providers. Install Docker with the Compose plugin, Python 3.12 or newer, `uv`, and Node.js 22.12 or newer. Run these commands from the repository root.

## Start the database and API

```bash
docker compose -f deploy/docker-compose.yml up -d --wait
uv sync --locked --all-packages
(cd backend && uv run alembic upgrade head)
```

In a terminal, start the API with the demo seed and the two inbound simulators enabled.

```bash
(
  cd backend
  AUTO_SEED_DEMO=true MODEL_PROVIDER=fake EMBEDDING_PROVIDER=fake \
    TELEGRAM_PROVIDER=fake TELEGRAM_SIMULATOR_ENABLED=true \
    MAIL_PROVIDER=fake MAIL_INBOUND_PROVIDER=fake MAIL_SIMULATOR_ENABLED=true \
    uv run uvicorn backend.app:app --reload
)
```

`AUTO_SEED_DEMO=true` adds the Kopi & Co demo workspace when no workspace exists in the migrated database. Subsequent starts keep the existing data. When starting from `backend/`, the default upload directory is `backend/uploads/`. Keep that directory alongside the database to retain original evidence.

## Start the web app

In another terminal, run these commands and open the [local finance workspace](http://localhost:5173/#mission-control). The [account landing page](http://localhost:5173/auth) previews email sign-in and sign-up.

```bash
(cd frontend && npm ci && VITE_RECEIPT_API=true npm run dev)
```

In **Settings → Local services**, select **Check local services**. The API and database should both read **Connected**. You can also query the API directly.

```bash
curl --fail --silent --show-error http://localhost:8000/api/health
```

A reachable database returns HTTP 200 with `status: ok` and `database: ready`. If the database is unavailable, the endpoint returns HTTP 503. Open [FastAPI's interactive reference](http://localhost:8000/docs) for request and response shapes. Try the [sample capture workflow](intake-and-approvals.md) once both services are ready.

To run the standalone preview, start Vite without `VITE_RECEIPT_API=true`. Restart Vite after changing the flag.

## Try Follow-ups and Inbox

1. Open **Follow-ups**, select the **Kedai Maju** reminder, then review, edit, and approve the draft. Select **Undo** within eight seconds to restore it. Approve it again and wait for the window to close. The fake delivery appears in the conversation and audit trail.
2. Open **Inbox → Simulate incoming → Supplier invoice PDF email** using the simulator flags above. Open the thread to view its attachment and captured record, then select **Ask AI to reply** to generate an editable draft. Sending the reply uses the same eight-second Undo window.

The API process runs the delivery dispatcher alongside the configured inbound workers. Keep `CHASER_LOOP_ENABLED=true` (the default) for the delivery demo.

## Try customer invoicing

Add `FINANCE_INVOICE_WORKER=1` to the local API command above and `VITE_INVOICE_API=true` to the Vite command. Keep `MAIL_PROVIDER=fake` for the demo. Invoices and logos use the same `UPLOAD_DIR` as other stored documents. The web app uses the Invoice Design route and composer from SusunAI2 at `42699f7660e3515fa0c6c70b84eb838959083a00`.

1. Open **Invoice Design**, upload a company logo, and save the template.
2. Choose **New invoice**, enter a customer such as `accounts@example.test`, and add a line item. Save a draft or preview its PDF.
3. Review the email in the composer and choose **Send invoice**. Use **Undo** within eight seconds.
4. Schedule the invoice again and let the worker dispatch it. Check **Inbox → Sent**, **Records**, and **Audit & History**. The fake provider records the email locally.

In **Ask Finance**, try `Invoice Kedai Maju RM 240 for coffee beans, due in 14 days`. In the local fake session, the invoice stays in draft until you confirm the card.

## Configuration

| Setting | What to configure |
| --- | --- |
| `DATABASE_URL` | Export the same SQLAlchemy `postgresql+asyncpg` URL for Alembic and the API when using another database. See [`backend/.env.example`](../backend/.env.example). If you set `FINANCE_POSTGRES_PORT` for Compose, update the port in this URL. |
| `UPLOAD_DIR` | Set a stable path for original uploads. The database stores file references, with the bytes stored in this directory. |
| `TELEGRAM_PROVIDER` | Use `fake` with `TELEGRAM_SIMULATOR_ENABLED=true` for the local simulator. To poll a real bot, set `telegram`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_CHAT_ID`, and `TELEGRAM_STAFF_CHAT_IDS` as comma-separated `chat_id:Name` entries. Run one API process for that bot. |
| `MAIL_INBOUND_PROVIDER` | Use `fake` with `MAIL_SIMULATOR_ENABLED=true` for the local simulator. To poll a configured inbox, set `imap`, `IMAP_HOST`, `IMAP_USER`, and `IMAP_PASSWORD`. The worker polls the inbox, and **Capture → Check inbox** triggers a check on demand. |

See [`backend/src/backend/config.py`](../backend/src/backend/config.py) for all runtime settings. Keep secrets in the shell environment or `backend/.env`. Use the simulators on localhost with synthetic inputs.

## Verification

Start Postgres before running the Python checks. The tests use the dedicated `finance_receipt_test` database by default, plus deterministic providers and temporary upload storage. If you set `TEST_DATABASE_URL`, point it to a disposable test database because the fixtures reset its data.

```bash
(cd backend && SUSUNAI_REQUIRE_DB=1 uv run pytest)
(cd agents && SUSUNAI_REQUIRE_DB=1 uv run pytest)
(cd frontend && npm run lint && npm run build)
```

`SUSUNAI_REQUIRE_DB=1` makes a missing Postgres instance fail the database-backed checks. Without it, those checks can skip when Postgres is unreachable.

| Symptom | Check |
| --- | --- |
| `/api/health` returns 503 | Check that Compose reports a healthy database and confirm the host and port in `DATABASE_URL`. |
| Capture still updates preview data | Restart Vite with `VITE_RECEIPT_API=true` and check that the API is listening on port `8000`. |
| Capture fails on missing tables | Run Alembic against the API's database. The health endpoint checks connectivity and can pass before migrations are applied. |
| Telegram or email simulator is missing | Enable its simulator flag with the fake provider, then restart the API. |
| A saved document preview cannot open | Confirm that `UPLOAD_DIR` still points to the directory containing the original files. |
