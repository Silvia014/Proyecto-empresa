create table if not exists public.rfp_intake_tickets (
  id text primary key,
  created_by text not null,
  raw_pdf_path text not null,
  filename text not null,
  status text not null,
  job_state text not null check (job_state in ('queued', 'running', 'failed', 'complete')),
  job_id text not null,
  attempt integer not null check (attempt >= 0),
  released boolean not null,
  reason text,
  created_at timestamptz not null,
  updated_at timestamptz not null
);
create index if not exists ix_rfp_intake_tickets_created_by on public.rfp_intake_tickets (created_by);
create index if not exists ix_rfp_intake_tickets_created_at on public.rfp_intake_tickets (created_at desc);

create table if not exists public.rfp_intake_metadata (
  ticket_id text primary key references public.rfp_intake_tickets(id),
  details jsonb not null,
  handoff jsonb not null
);
create table if not exists public.rfp_intake_department_sections (
  ticket_id text not null references public.rfp_intake_tickets(id),
  department_id text not null check (department_id in ('marketing', 'operaciones', 'procurement', 'training')),
  owner text not null,
  key_aspects jsonb not null,
  primary key (ticket_id, department_id)
);
create table if not exists public.rfp_intake_audit (
  id text primary key,
  ticket_id text not null references public.rfp_intake_tickets(id),
  job_id text not null,
  event text not null,
  detail text,
  created_at timestamptz not null
);
create index if not exists ix_rfp_intake_audit_ticket_id on public.rfp_intake_audit (ticket_id);
alter table public.rfp_intake_tickets enable row level security;
alter table public.rfp_intake_metadata enable row level security;
alter table public.rfp_intake_department_sections enable row level security;
alter table public.rfp_intake_audit enable row level security;

revoke all on public.rfp_intake_tickets, public.rfp_intake_metadata, public.rfp_intake_department_sections, public.rfp_intake_audit
  from public, anon, authenticated;
grant select, insert, update, delete on public.rfp_intake_tickets, public.rfp_intake_metadata,
  public.rfp_intake_department_sections, public.rfp_intake_audit to service_role;
