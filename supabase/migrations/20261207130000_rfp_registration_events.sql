create table public.rfp_intake_registrations (
  id integer generated always as identity primary key,
  ticket_id text not null unique references public.rfp_intake_tickets(id),
  payload jsonb not null
);

alter table public.rfp_intake_registrations enable row level security;
revoke all on public.rfp_intake_registrations from public, anon, authenticated;
grant select, insert on public.rfp_intake_registrations to service_role;
grant usage on sequence public.rfp_intake_registrations_id_seq to service_role;
