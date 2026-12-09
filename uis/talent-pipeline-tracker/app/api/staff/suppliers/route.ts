import { NextResponse } from "next/server";
import { canAccess } from "@/lib/staff-access";
import { getStaffActor, isDenied } from "@/lib/staff-auth";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const actor = await getStaffActor(request);
  if (isDenied(actor)) return actor;
  if (!canAccess(actor.role, "suppliers")) {
    return NextResponse.json({ error: "You do not have access to suppliers." }, { status: 403 });
  }

  const country = new URL(request.url).searchParams.get("country");
  let query = actor.service.from("supplier_directory")
    .select("id, name, country, categories, rate_per_unit, currency, status, contact_email, notes, updated_at")
    .order("name", { ascending: true });
  if (country) {
    const values = country === "United States" ? ["USA", "United States", "US"] : [country];
    query = query.in("country", values);
  }

  const { data, error } = await query;
  if (error) {
    console.error("Supplier workspace query failed:", error.message);
    return NextResponse.json({ error: "Unable to load the existing supplier_directory records." }, { status: 503 });
  }
  return NextResponse.json({ suppliers: data || [] }, { headers: { "Cache-Control": "no-store" } });
}

export async function PATCH(request: Request) {
  return modify(request, false);
}

export async function DELETE(request: Request) {
  return modify(request, true);
}

async function modify(request: Request, remove: boolean) {
  const actor = await getStaffActor(request);
  if (isDenied(actor)) return actor;
  const fail = (error: string, status: number) => NextResponse.json({ error }, { status });
  if (!["admin", "superadmin"].includes(actor.role)) return fail("Only administrators can manage suppliers.", 403);
  const id = Number(new URL(request.url).searchParams.get("id"));
  if (!Number.isSafeInteger(id) || id < 1) return fail("Choose a valid supplier.", 400);
  const table = actor.service.from("supplier_directory");
  if (remove) {
    const { data: receipts, error: receiptError } = await actor.service.from("inventory_movements").select("id").eq("supplier_id", id).limit(1);
    if (receiptError) return fail("Could not check the supplier’s stock history.", 503);
    if (receipts.length) return fail("This supplier has stock history. Set its status to Suspended instead.", 409);
    const { data, error } = await table.delete().eq("id", id).select("id").maybeSingle();
    if (error?.code === "23503") return fail("This supplier is still linked to other records. Set its status to Suspended instead.", 409);
    if (error) return fail("Could not delete the supplier.", 503);
    return data ? NextResponse.json({ deleted: true }) : fail("Supplier not found.", 404);
  }

  const body = await request.json().catch(() => null);
  const read = (key: string) => typeof body?.[key] === "string" ? body[key].trim() as string : "";
  const name = read("name"), country = read("country"), currency = read("currency").toUpperCase();
  const status = read("status").toLowerCase(), email = read("contact_email"), notes = read("notes");
  const categories = [...new Set(read("categories").split(",").map((value) => value.trim()).filter(Boolean))];
  const rate = Number(read("rate_per_unit"));
  if (!name || name.length > 200 || !country || country.length > 100 || !/^[A-Z]{3}$/.test(currency) ||
      !["active", "suspended"].includes(status.toLowerCase()) ||
      !read("rate_per_unit") || !Number.isFinite(rate) || rate < 0 ||
      (email && !/^\S+@\S+\.\S+$/.test(email)) || notes.length > 4000) {
    return fail("Check the supplier name, country, rate, currency, status and email.", 400);
  }
  const { data, error } = await table.update({ name, country, currency, status, categories, rate_per_unit: rate,
    contact_email: email || null, notes: notes || null, updated_at: new Date().toISOString(),
  }).eq("id", id).select("id").maybeSingle();
  if (error) return fail("Could not save your supplier changes.", 503);
  return data ? NextResponse.json({ updated: true }) : fail("Supplier not found.", 404);
}
