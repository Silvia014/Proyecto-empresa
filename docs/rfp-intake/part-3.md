# Brasaland RFP approvals and completion

Marketing selects **Request approvals** on a completed Part 2 proposal. The request keeps the original ticket ID and creates one LangGraph approval thread per active department and draft version. SQLite persists `interrupt()` and `Command(resume=...)` state. PostgreSQL persists the approval state, node trace and final document under the same ticket. In Compose the existing API volume at `/app/.local` stores the checkpoint file. Run this SQLite configuration on a single API instance with persistent disk.

Configure the named staff accounts using their Supabase Auth user UUIDs.

| Environment variable | Approver |
| --- | --- |
| `RFP_APPROVER_MARKETING_ID` | Camila Ospina |
| `RFP_APPROVER_OPERACIONES_ID` | Felipe Guerrero |
| `RFP_APPROVER_PROCUREMENT_ID` | Lucía Fernández |
| `RFP_APPROVER_TRAINING_ID` | Jake Morrison |
| `RFP_APPROVER_CEO_ID` | Mariana Restrepo |

A reviewer can resume only their own versioned branch. A departmental rejection or request for changes keeps the ticket at `waiting_for_approval`. That department's approver can propose a revised section and submit it to the Part 2 evaluators. The new version gets a fresh checkpoint on that section alone, with a maximum of three revisions. Other approvals remain effective unless a detected conflict implicates their sections. A CEO rejection blocks synthesis and leaves the decision visible for Marketing follow-up.

## Design decisions

1. **Rejection and resume.** A reviewer decides on a specific version. A rejection or change request preserves the previous decision in the trace and sends that section through bounded human revision and reevaluation. Revising a section does not regenerate the other drafts or reopen intake.
2. **Approval context.** The review shows the exact draft, version, structured prices and setup time when available, evaluation results, unresolved questions and department source excerpts. The CEO sees all approved sections and the intake budget evidence.
3. **Arbitration.** The `arbitrate` node compares structured USD/COP unit amounts when Operations and Procurement use the same event or cover basis. Camila owns the resulting `cost-vs-feasibility` issue and both mismatched sections require correction. A structured setup commitment below 10 business days, or the Part 2 `setup_sla` violation, triggers `setup-sla-breach` under Felipe, with Camila escalation for other departments. For `ceo-threshold`, the Part 2 intake flag or a structured annual estimate over USD 50,000 opens Mariana's branch after department sign-off. Missing figures remain unconfirmed. Price comparisons with missing or different units require human review of the source inputs.

The trace records node, actor, inputs, outputs and UTC timestamps for preparation, decisions, arbitration, revisions and synthesis. Use `GET /api/rfp-intake/tickets/{id}` as Marketing to inspect it. Once all required people approve, the final document is stored atomically with `done`. It includes the ticket ID, approved sections, total estimated value in USD/COP when confirmed, and generation timestamp. Marketing can download it as Markdown.

## Verification

Apply the approval migration after Parts 1 and 2, configure the named accounts and restart the API and worker. Upload the official Sunset Bay Resorts PDF from the RFP backoffice, generate a proposal, then request approvals. Sign in as each named approver and approve Operations while Marketing is still waiting. Complete departmental review and verify the download stays unavailable until Mariana approves.

Run the reproducible suite from the repository root with the folder containing the three official Brasaland PDFs.

```bash
BRASALAND_RFP_SAMPLES=/path/to/official/pdfs uv run pytest -q \
  tests/pipelines/test_rfp_intake.py \
  tests/pipelines/test_rfp_proposal.py \
  tests/pipelines/test_rfp_approval.py
```

The HTTP integration test uploads the formal PDF, processes it with the real intake and proposal tasks using direct local dispatch, rejects an unauthorized signature, resumes the named departments and CEO, and downloads the finished document. Test authentication, model output and the broker boundary are simulated. SQLite stores both the test ticket and durable graph checkpoints. Verify PostgreSQL, Redis and Supabase staff sign-in in staging.

## ERP dashboard entry

Set `RFP_BACKOFFICE_URL` in the ERP server environment to the full HTTPS URL of the deployed `/backoffice/rfp-intake.html` page. Local Next.js development defaults to port 3001. After deployment, the ERP dashboard shows **RFP Intake** only for the verified owner account with the `superadmin` role. The existing backoffice continues to authorize its assigned reviewers independently. When the dashboard and backoffice are on different origins, the backoffice needs its own signed-in browser session.
