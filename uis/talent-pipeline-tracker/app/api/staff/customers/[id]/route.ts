import { NextResponse } from "next/server";
import { canAccess } from "@/lib/staff-access";
import { getStaffActor, isDenied } from "@/lib/staff-auth";

export async function PATCH(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const actor = await getStaffActor(request);
  if (isDenied(actor)) return actor;
  if (!canAccess(actor.role, "customers")) return NextResponse.json({ error: "Customer access required." }, { status: 403 });
  const { id } = await params;
  const body = await request.json().catch(() => null);
  const fields = ["name", "email", "phone", "country", "city", "preferences"] as const;
  if (!body || fields.some((key) => typeof body[key] !== "string" || body[key].length > (key === "preferences" ? 2000 : 254)) || !body.name.trim() ||
      (body.email.trim() && !/^\S+@\S+\.\S+$/.test(body.email.trim()))) {
    return NextResponse.json({ error: "Enter a valid customer name, email and details." }, { status: 400 });
  }
  const values = Object.fromEntries(fields.map((key) => [key, body[key].trim() || null]));
  const { data, error } = await actor.service.from("Customer")
    .update({ ...values, updatedAt: new Date().toISOString() }).eq("id", id).is("erp_archived_at", null).select("id").maybeSingle();
  if (error?.code === "23505") return NextResponse.json({ error: "This email belongs to another customer." }, { status: 409 });
  if (error) return NextResponse.json({ error: "Could not update the customer." }, { status: 503 });
  if (!data) return NextResponse.json({ error: "Customer not found." }, { status: 404 });
  return NextResponse.json({ updated: true });
}

export async function DELETE(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const actor = await getStaffActor(request);
  if (isDenied(actor)) return actor;
  if (!["admin", "superadmin"].includes(actor.role)) return NextResponse.json({ error: "Only administrators can archive customers." }, { status: 403 });
  const { id } = await params;
  const { data, error } = await actor.service.from("Customer")
    .update({ erp_archived_at: new Date().toISOString() }).eq("id", id).select("id").maybeSingle();
  if (error) return NextResponse.json({ error: "Could not archive this customer." }, { status: 503 });
  if (!data) return NextResponse.json({ error: "Customer not found." }, { status: 404 });
  return NextResponse.json({ archived: true });
}
