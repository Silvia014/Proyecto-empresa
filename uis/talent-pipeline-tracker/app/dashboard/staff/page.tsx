"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { erpStaffRequest } from "@/lib/erp-staff-request";
import { roleLabels, type StaffRole } from "@/lib/staff-access";

type Member = { user_id: string; display_name: string | null; email: string; contact_phone: string | null; role: StaffRole; editable: boolean };
type Directory = { users: Member[]; roles: StaffRole[] };

export default function StaffDirectoryPage() {
  const [directory, setDirectory] = useState<Directory>();
  const [editing, setEditing] = useState<Member>();
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);
  const [filter, setFilter] = useState("");
  useEffect(() => {
    erpStaffRequest<Directory>("/api/staff/users/directory").then(setDirectory).catch((error) => setMessage(error.message));
  }, []);
  async function save(form: FormData, member: Member) {
    setSaving(true);
    try {
      const { user } = await erpStaffRequest<{ user: Member }>("/api/staff/users/directory", "PATCH", {
        id: member.user_id, name: form.get("name"), email: form.get("email"), role: form.get("role"), phone: form.get("phone"),
      });
      setDirectory((previous) => previous && ({ ...previous, users: previous.users.map((row) => row.user_id === member.user_id ? { ...row, ...user } : row) }));
      setEditing(undefined);
      setMessage("Staff details saved.");
    } catch (error) { setMessage(error instanceof Error ? error.message : "Could not save staff details."); }
    finally { setSaving(false); }
  }
  const field = "w-full rounded-lg border border-[#d8c9b5] bg-white px-3 py-2 text-gray-900";
  return <main className="mx-auto max-w-5xl space-y-6 p-6">
    <Link href="/dashboard" className="underline">Back to dashboard</Link>
    <h1 className="text-3xl font-semibold">Staff directory</h1>
    {message && <p role="status">{message}</p>}
    {directory && <>
      <input className={field} aria-label="Search staff by name or email" placeholder="Search by name or email" value={filter} onChange={(event) => setFilter(event.target.value)} />
      {editing && <form key={editing.user_id} className="grid gap-3 rounded-xl border p-4 sm:grid-cols-2" onSubmit={(event) => { event.preventDefault(); void save(new FormData(event.currentTarget), editing); }}>
        <label>Name<input className={field} name="name" defaultValue={editing.display_name || ""} required maxLength={120} /></label>
        <label>Email<input className={field} name="email" type="email" defaultValue={editing.email} readOnly={editing.role === "superadmin"} required /></label>
        <label>Phone<input className={field} name="phone" type="tel" defaultValue={editing.contact_phone || ""} maxLength={60} /></label>
        <label>Role<select className={field} name="role" defaultValue={editing.role}>{(editing.role === "superadmin" ? [editing.role] : directory.roles).map((role) => <option key={role} value={role}>{roleLabels[role]}</option>)}</select></label>
        <button disabled={saving} className="rounded-lg bg-[#5a1f2b] px-4 py-2 text-white">Save details</button>
        <button type="button" onClick={() => setEditing(undefined)} disabled={saving}>Cancel</button>
      </form>}
      <div className="overflow-x-auto"><table className="w-full text-left text-sm">
        <thead><tr><th>Name</th><th>Email</th><th>Phone</th><th>Role</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{directory.users.filter((row) => `${row.display_name || ""} ${row.email}`.toLowerCase().includes(filter.trim().toLowerCase())).map((row) => <tr className="border-t" key={row.user_id}>
          <td className="p-2">{row.display_name || "—"}</td><td>{row.email}</td><td>{row.contact_phone || "—"}</td><td>{roleLabels[row.role]}</td><td>{row.editable && <button className="p-2 underline" type="button" disabled={saving} onClick={() => { setEditing(row); setMessage(""); }}>Edit details</button>}</td>
        </tr>)}</tbody>
      </table></div>
    </>}
  </main>;
}
