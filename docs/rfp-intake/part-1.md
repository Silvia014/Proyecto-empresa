# Brasaland RFP intake · Part 1

Camila Ospina’s Marketing team owns corporate RFP intake. The [Brasaland briefing](https://github.com/4GeeksAcademy/ai-engineering-syllabus/blob/main/content/contexts/09-agentic-workflows/brasaland-BRIEFING.md) defines the four department IDs, the handoff contract, and the sample PDFs.

## Run the workflow

1. Apply `supabase/migrations/20261201194000_rfp_intake.sql` to the PostgreSQL database configured as `DATABASE_URL` for the existing API and Celery worker. The migration installs the tables with RLS and revokes direct browser-role access.
2. Set the normal API, Supabase and Redis configuration in `.env.local`. Run `docker compose up -d --build api worker interfaces`. Both processes mount the same named volume at `/app/data/raw/rfp-intake`. Outside Compose, give them access to the same persistent `data/raw/rfp-intake` directory. Back up this directory with the database and restrict file access to the server processes.
3. Sign in to the ERP with a Marketing or administrator account on the same origin. Open `/backoffice/rfp-intake.html` on the existing backoffice server (port 3001 in Compose), choose a text PDF, and upload it. The page polls every five seconds and shows classification, source evidence, readability, department tasks and unresolved questions.

`POST /api/rfp-intake/tickets` accepts a multipart PDF and replies with HTTP 202. The application allows up to 10 MiB and the converter handles up to 100 text pages. A scanned PDF without a text layer needs OCR upstream. The API preserves PDF contents under an opaque UUID. Uploaded PDFs are excluded from Git and Docker build contexts.

`GET /api/rfp-intake/tickets` lists recent tickets, and `GET /api/rfp-intake/tickets/{id}` returns details, audit history and the handoff. `POST /api/rfp-intake/tickets/{id}/reprocess` requeues a discarded, failed or stalled ticket. The same ticket ID identifies the RFP record and the handoff. Part 2 should start only when `status=intake_complete` and use the persisted `handoff.ticket_id` and `handoff.workstreams[*].key_aspects`.

## Design decisions

1. **Unknown departments.** The orchestrator uses the briefing IDs `marketing`, `operaciones`, `procurement`, and `training`. Marketing owns every valid ticket. A recognized reference can inform the appropriate workstream, while an unfamiliar named department is recorded with its source and sent to Marketing for routing. It never becomes a new worker ID. Training is selected for work involving a new menu, recipe or certification.
2. **Worker inputs.** pypdf extracts text in page order, and the converter adds Markdown page headings before classification. LangGraph fans out work orders with metadata and a bounded set of relevant page excerpts. Workers record source quotes, explicitly stated headcounts and cadence, missing figures as open questions, and a department-specific action for the named owner. Estimated token count and approximate Flesch–Kincaid and Gunning Fog scores are rough processing estimates, particularly for Spanish. They do not determine RFP validity.
3. **Classification and false negatives.** The rule-based classifier requires a supported commercial proposal request and concrete scope. A formal label or budget is optional. Rejections include a reason and stop before fan-out. For a false negative, Marketing can reprocess the same ticket after the rule is corrected, preserving the previous decision in audit, or upload a corrected document if the actual request was incomplete. A deterministic retry of an unchanged file and classifier will give the same result. Conversion errors are job failures, never classifier rejections.
4. **Contradictions.** The synthesizer compares structured headcount and cadence claims. Conflicting values retain both citations and generate a question for Camila before pricing. Part 1 does not resolve them or generate the proposal. Missing or unverified figures stay unset.
5. **Async and crashes.** The API persists the file and ticket before publishing to the existing Redis-backed Celery worker. A DB-backed job state distinguishes queued, running, failed, complete and stale jobs (reported as stalled). Retries and superseding job IDs prevent an old worker from publishing over a newer attempt. Results, department sections and terminal status commit in one transaction. If a worker crashes, the ticket remains `analyzing` until a valid completion or rejection; processing failure or a stale lease is shown separately. Broker acknowledgement failures are visible and can be reprocessed. A ticket committed just before an API crash without dispatch becomes eligible for reprocessing once its queue wait ages out.

## Verification

Uploaded all three [official Brasaland sample PDFs](https://github.com/4GeeksAcademy/ai-engineering-syllabus/tree/main/content/contexts/09-agentic-workflows/rfp-requests/brasaland) using the browser form and observed the following states:

| PDF | Ticket | Observed outcome |
| --- | --- | --- |
| `brasaland-request-1.pdf` | `b29d0ecb-9a19-4831-8be4-a1f6a5078f87` | `intake_complete`, Florida, all four departments |
| `brasaland-request-2.pdf` | `f62e0f9f-c2bd-4f28-92db-c8aaf89e3c4c` | `intake_complete`, Medellín, Marketing, Operations and Procurement |
| `brasaland-request-3.pdf` | `c70c28ff-6e2d-4258-8f30-7586ff0bfa9c` | `discarded`, no department handoff |

The UI run used the actual backoffice code, FastAPI routes, Celery task and LangGraph workflow with isolated test authentication, SQLite and an in-memory Celery broker. The PostgreSQL migration, real Supabase sign-in and Redis deployment still need a staging run. Docker Desktop could not launch in the local environment used for verification.

```bash
BRASALAND_RFP_SAMPLES=/path/to/official/pdfs uv run pytest -q tests/pipelines/test_rfp_intake.py
```
