alter table public.rfp_intake_metadata
  add column if not exists proposal_handoff jsonb;

alter table public.rfp_intake_department_sections
  add column if not exists draft_result jsonb;
