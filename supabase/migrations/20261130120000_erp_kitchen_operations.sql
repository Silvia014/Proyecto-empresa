create table if not exists public.erp_kitchen_recipes (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  instructions text not null,
  ingredients jsonb not null default '[]'::jsonb,
  location_id text not null,
  menu_item_id text,
  published jsonb,
  published_at timestamptz,
  updated_at timestamptz not null default now()
);
create table if not exists public.erp_operations_issues (
  id uuid primary key default gen_random_uuid(),
  kind text not null check (kind in ('food_quality', 'supplier', 'staff')),
  location_id text not null,
  subject text not null,
  details text not null,
  reported_by uuid not null references auth.users(id) on delete cascade,
  created_at timestamptz not null default now()
);
alter table public.erp_kitchen_recipes enable row level security;
alter table public.erp_operations_issues enable row level security;
revoke all on public.erp_kitchen_recipes, public.erp_operations_issues from anon, authenticated;
grant select, insert, update on public.erp_kitchen_recipes to service_role;
grant select, insert on public.erp_operations_issues to service_role;
do $$
declare relation text;
begin
  foreach relation in array array['public.inventory_items', 'public.inventory_movements', 'public.supplier_directory', 'public."Location"'] loop
    if to_regclass(relation) is not null then
      execute format('grant select on %s to service_role', to_regclass(relation));
    end if;
  end loop;
end $$;
create unique index if not exists erp_kitchen_recipes_published_menu
  on public.erp_kitchen_recipes (location_id, (published->>'menuItemId'))
  where published->>'menuItemId' is not null;
alter table public.staff_profiles add column if not exists contact_phone text;
