# Brasaland RFP proposal generation and evaluation

Marketing opens a released ticket in the existing RFP backoffice and selects **Generate pricing proposal**. The protected `POST /api/rfp-intake/tickets/{id}/proposal` returns HTTP 202. The existing Celery worker receives only the ticket ID and job ID. It loads the Part 1 PostgreSQL handoff and checks that its ticket ID matches. No PDF is opened during drafting.

## Department assignments

| Department | Owner | Section |
| --- | --- | --- |
| marketing | Camila Ospina | Brand terms, co-branding, exclusivity and validity |
| operaciones | Felipe Guerrero | Kitchen capacity, staffing, setup window and cost per event |
| procurement | Lucía Fernández | Ingredient cost by volume and supplier lead times |
| training | Jake Morrison | Recipe development, standards and certification time |

Only departments in `handoff.workstreams` run. Each generator uses the existing 4Geeks-compatible model configuration with a department-specific brief. Unknown amounts, exchange rates and lead times remain open questions. Part 1 routing issues remain visible in the handoff. The optional knowledge-base lookup is omitted so customer proposal content is grounded in the ticket and the briefing rules.

## Design decisions

1. **Evaluator input.** Readability sees the draft and estimates words per sentence. Relevance sees the draft, its department workstream, shared metadata and relevant conflict questions. Compliance also sees the briefing rules and annual-value approval flag. No evaluator receives the full PDF or other departments' drafts. Structured output is validated before use.
2. **Parallel results.** Evaluators return independent results without writing to shared state. The coordinator joins the three results and writes a single `EvaluationResult` per section and attempt. The ticket row is locked during checkpoints, and only the active job and attempt can commit. Celery retries can resume from the last evaluated round.
3. **Provisional drafts.** A section can be drafted up to three times. If it still fails, the last draft and evaluation are retained, the section and ticket become `needs_human_review`, and the backoffice expands and labels the provisional section. A passed section is preserved. When all sections pass, `under_evaluation` plus `job_state=complete` and a populated `proposal_handoff` indicate readiness for Part 3. Part 2 never sets an approval status. A known annual USD figure above $50,000 flags Mariana Restrepo. An unknown amount stays unconfirmed for Sales and Part 3.
4. **Actionable feedback.** The next generator gets the prior draft, the missed requirements, the exact readability limits and the compliance violations. For example, a five-business-day setup promise is flagged with the requirement to allow at least 10 business days. Explicit checks also enforce the two currencies and Marketing's pillars, validity and CEO flag. A semantic evaluator checks competitor mentions, unsupported claims, and contextual policy compliance.

## Run and verify

Apply the response migration after the Part 1 migration in the staging database before restarting the existing API and worker. Configure the worker with the same model gateway, key and generation model used by the rest of the monorepo. The proposal stays internal until Part 3 approval.

```bash
BRASALAND_RFP_SAMPLES=/path/to/official/pdfs uv run pytest -q tests/pipelines/test_rfp_intake.py tests/pipelines/test_rfp_proposal.py
```
