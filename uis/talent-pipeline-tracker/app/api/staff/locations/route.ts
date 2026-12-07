import { NextResponse } from "next/server";
import { getStaffActor, isDenied } from "@/lib/staff-auth";

export async function GET(request: Request) {
  const actor = await getStaffActor(request);
  if (isDenied(actor)) return actor;
  const { data, error } = await actor.service.from("Location").select("id, name, city, country").order("name");
  if (error) return NextResponse.json({ error: "Could not load restaurant locations." }, { status: 503 });
  return NextResponse.json({ locations: data }, { headers: { "Cache-Control": "no-store" } });
}
