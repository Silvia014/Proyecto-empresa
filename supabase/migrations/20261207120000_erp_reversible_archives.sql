alter table public.candidate_applications add column if not exists archived_at timestamptz;
alter table public."Customer" add column if not exists erp_archived_at timestamptz;
