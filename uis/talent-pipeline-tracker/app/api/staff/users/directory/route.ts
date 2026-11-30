import { NextResponse } from "next/server";
import { creatableRoles, isStaffRole, SUPERADMIN_EMAIL } from "@/lib/staff-access";
import { getStaffActor, isDenied } from "@/lib/staff-auth";

export const dynamic = "force-dynamic";
const fail = (error: string, status: number) => NextResponse.json({ error }, { status });
const fields = "user_id,email,role,display_name,contact_phone";
const permitted = (role: string) => role === "admin" || role === "superadmin";
export async function GET(request: Request) {
  const actor = await getStaffActor(request, true);
  if (isDenied(actor)) return actor;
  if (!permitted(actor.role)) return fail("Staff directory is restricted to administrators.", 403);
  const users = [];
  for (let offset = 0; ; offset += 500) {
    const result = await actor.service.from("staff_profiles").select(fields).order("display_name").order("user_id").range(offset, offset + 499);
    if (result.error) return fail("The staff directory could not be loaded. Check the staff directory migration.", 503);
    users.push(...result.data.map((row) => ({ ...row, editable: actor.role === "superadmin" || row.role !== "superadmin" })));
    if (result.data.length < 500) break;
  }
  return NextResponse.json({ users, roles: creatableRoles(actor.role) }, { headers: { "Cache-Control": "no-store" } });
}

export async function PATCH(request: Request) {
  const actor = await getStaffActor(request, true);
  if (isDenied(actor)) return actor;
  if (!permitted(actor.role)) return fail("Staff directory is restricted to administrators.", 403);
  const body = await request.json().catch(() => null);
  const id = body?.id;
  const email = typeof body?.email === "string" ? body.email.trim().toLowerCase() : "";
  const name = typeof body?.name === "string" ? body.name.trim() : "";
  const phone = typeof body?.phone === "string" ? body.phone.trim() : "";
  if (typeof id !== "string" || !name || name.length > 120 || phone.length > 60 || email.length > 254 || !/^\S+@\S+\.\S+$/.test(email)) {
    return fail("Enter a valid name, email and phone number.", 400);
  }
  const profiles = actor.service.from("staff_profiles");
  const target = await profiles.select(fields).eq("user_id", id).maybeSingle();
  if (target.error) return fail("The staff profile could not be read.", 503);
  if (!target.data) return fail("Staff account not found.", 404);
  if (target.data.role === "superadmin" && actor.role !== "superadmin") return fail("Only the superadmin can edit this account.", 403);
  const role = body.role;
  if (target.data.role === "superadmin" ? role !== "superadmin" || email !== SUPERADMIN_EMAIL : !isStaffRole(role) || !creatableRoles(actor.role).includes(role) || email === SUPERADMIN_EMAIL) {
    return fail("This role or email is reserved.", 403);
  }
  const changedEmail = email !== target.data.email;
  if (changedEmail) {
    const auth = await actor.service.auth.admin.updateUserById(id, { email, email_confirm: true });
    if (auth.error) return fail("The sign-in email could not be changed.", 409);
  }
  const saved = await profiles.update({ display_name: name, email, role, contact_phone: phone || null, updated_at: new Date().toISOString() }).eq("user_id", id).eq("role", target.data.role).select(fields).maybeSingle();
  if (saved.error || !saved.data) {
    if (changedEmail) {
      const rollback = await actor.service.auth.admin.updateUserById(id, { email: target.data.email, email_confirm: true });
      if (rollback.error) console.error("Staff directory email rollback failed", id, rollback.error.code);
    }
    return fail("The staff profile could not be saved. Reload before retrying.", 409);
  }
  return NextResponse.json({ user: saved.data });
}
