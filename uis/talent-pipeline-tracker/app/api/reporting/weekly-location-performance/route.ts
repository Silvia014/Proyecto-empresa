import { NextResponse } from "next/server";
import { canAccess } from "@/lib/staff-access";
import { getStaffActor, isDenied } from "@/lib/staff-auth";

export const dynamic = "force-dynamic";
const json = (body: unknown, status = 200) => NextResponse.json(body, { status, headers: { "Cache-Control": "no-store" } });
const validReport = (body: unknown): body is { week_start: string | null; locations: unknown[] } =>
  !!body && typeof body === "object" && "locations" in body && Array.isArray(body.locations);

export async function GET(request: Request) {
  const actor = await getStaffActor(request);
  if (isDenied(actor)) return actor;
  if (!canAccess(actor.role, "dashboard")) return json({ detail: "You do not have access to business reporting." }, 403);

  const query = new URL(request.url).searchParams;
  const week = query.get("week_start") || null;
  const location = query.get("location_id") || null;
  const country = query.get("country")?.toUpperCase() || null;
  const limit = Number(query.get("limit") ?? 100);
  if (week) {
    const day = new Date(`${week}T00:00:00Z`);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(week) || !Number.isFinite(day.valueOf()) || day.toISOString().slice(0, 10) !== week || day.getUTCDay() !== 1) {
      return json({ detail: "Week start must be a valid Monday." }, 400);
    }
  }
  if ((country && !["CO", "US"].includes(country)) || !Number.isInteger(limit) || limit < 1 || limit > 1000) {
    return json({ detail: "Use country CO or US and a limit between 1 and 1000." }, 400);
  }

  const saved = await actor.service.rpc("erp_weekly_location_performance", {
    requested_week: week, requested_location: location, requested_country: country, row_limit: limit,
  }).abortSignal(AbortSignal.timeout(7000));
  if (!saved.error && validReport(saved.data)) return json(saved.data);
  console.error("Weekly report database read failed", saved.error?.code);

  const apiBase = process.env.REPORTING_API_URL?.trim().replace(/\/+$/, "");
  if (apiBase) {
    try {
      const upstream = await fetch(`${apiBase}/reporting/weekly-location-performance?${query}`, {
        headers: { Accept: "application/json", Authorization: request.headers.get("Authorization") || "" },
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.timeout(8000),
      });
      const body: unknown = await upstream.json();
      if (upstream.ok && validReport(body)) return json(body);
      console.error("Weekly report upstream returned HTTP", upstream.status);
    } catch (error) {
      console.error("Weekly report upstream request failed", error instanceof Error ? error.name : "Unknown error");
    }
  }
  return json({ detail: "The saved weekly cost and waste report could not be read. Check the ERP reporting migration and database access." }, 503);
}
