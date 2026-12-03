create table public.rfp_intake_approval_runs (
    ticket_id text primary key references public.rfp_intake_tickets(id),
    state jsonb not null,
    final_document jsonb
);
alter table public.rfp_intake_approval_runs enable row level security;
revoke all on public.rfp_intake_approval_runs from public, anon, authenticated;
grant select, insert, update on public.rfp_intake_approval_runs to service_role;
