-- Read the pipeline's saved output without exposing the reporting schema.
create schema if not exists reporting;
grant usage on schema reporting to service_role;

CREATE TABLE IF NOT EXISTS reporting.weekly_location_performance (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    location_id TEXT NOT NULL,
    country TEXT NOT NULL,
    week_start DATE NOT NULL,
    total_purchase_cost NUMERIC NOT NULL DEFAULT 0,
    total_waste_cost NUMERIC NOT NULL DEFAULT 0,
    waste_ratio NUMERIC NOT NULL DEFAULT 0,
    stockout_events_count INTEGER NOT NULL DEFAULT 0,
    price_alert_events_count INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (location_id, week_start)
);
grant select on reporting.weekly_location_performance to service_role;

create or replace function public.erp_weekly_location_performance(
  requested_week date default null,
  requested_location text default null,
  requested_country text default null,
  row_limit integer default 100
) returns jsonb
language plpgsql stable security invoker set search_path = ''
as $$
declare
  result jsonb;
begin
  if to_regclass('reporting.weekly_location_performance') is null then
    return jsonb_build_object('week_start', requested_week, 'locations', '[]'::jsonb);
  end if;
  execute $query$
    with latest as (
      select coalesce($1, max(week_start)) as week_start
      from reporting.weekly_location_performance
      where ($2 is null or location_id = $2) and ($3 is null or country = $3)
    ), rows as (
      select p.location_id, p.country, p.total_purchase_cost, p.total_waste_cost,
             p.waste_ratio, p.stockout_events_count, p.price_alert_events_count, p.currency
      from reporting.weekly_location_performance p join latest using (week_start)
      where ($2 is null or p.location_id = $2) and ($3 is null or p.country = $3)
      order by p.location_id limit least(greatest($4, 1), 500)
    )
    select jsonb_build_object('week_start', latest.week_start, 'locations',
      coalesce((select jsonb_agg(to_jsonb(rows) order by rows.location_id) from rows), '[]'::jsonb))
    from latest
  $query$ into result using requested_week, requested_location, requested_country, row_limit;
  return result;
end
$$;

revoke all on function public.erp_weekly_location_performance(date,text,text,integer) from public, anon, authenticated;
grant execute on function public.erp_weekly_location_performance(date,text,text,integer) to service_role;
