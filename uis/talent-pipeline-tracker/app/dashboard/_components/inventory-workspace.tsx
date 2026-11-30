"use client";

import { useCallback, useEffect, useState } from "react";
import KitchenOperations, { type OperationsView, type PurchasePrice } from "./kitchen-operations";
import { createClient } from "@/lib/supabase/client";

type InventoryItem = { id: string; name: string; category: string; unit: string; currentStock: number | null; minStock: number; price: number | null; currency: string; updatedAt: string; supplierName: string | null; location: { id: string; name: string; city: string; country: string } | null };
type Location = { id: string; name: string; city: string; country: string };
const panel = "rounded-3xl border border-[#eadfce] bg-white p-5 shadow-sm sm:p-7";

export default function InventoryWorkspace({ role }: { role: string }) {
  const [view, setView] = useState<"stock" | OperationsView>(role === "staff" ? "recipes" : "stock");
  const [prices, setPrices] = useState<PurchasePrice[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [items, setItems] = useState<InventoryItem[]>([]);
  const [locations, setLocations] = useState<Location[]>([]);
  const [locationId, setLocationId] = useState("");
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  const load = useCallback(async (filter: string, signal: AbortSignal) => {
    try {
      const supabase = createClient();
      const { data: { session }, error: authError } = await supabase.auth.getSession();
      if (authError || !session) throw new Error("Sign in again to view inventory.");
      const url = new URL("/api/staff/inventory", window.location.origin);
      if (filter) url.searchParams.set("locationId", filter);
      const response = await fetch(url, { headers: { Authorization: `Bearer ${session.access_token}` }, cache: "no-store", signal });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || "Unable to load inventory.");
      if (signal.aborted) return;
      setItems(result.items || []); setLocations(result.locations || []); setPrices(result.prices || []); setWarnings(result.warnings || []); setError("");
    } catch (cause) { if (!signal.aborted) setError(cause instanceof Error ? cause.message : "Unable to load inventory."); }
    finally { if (!signal.aborted) setLoading(false); }
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    if (role !== "staff") {
      void Promise.resolve().then(() => {
        if (!controller.signal.aborted) return load(locationId, controller.signal);
      });
    }
    return () => controller.abort();
  }, [load, locationId, role, revision]);
  const views: { key: "stock" | OperationsView; label: string }[] = [
    { key: "stock", label: "Inventory" }, { key: "orders", label: "Ingredient orders" }, { key: "quality", label: "Food quality" },
    { key: "suppliers", label: "Staff & suppliers" }, { key: "recipes", label: "Recipes" },
  ];
  return <section className={panel}>
    <nav aria-label="Suppliers and inventory" className="mb-5 flex flex-wrap gap-2 border-b pb-4">
      {views.filter(({key}) => role !== "staff" || key === "quality" || key === "suppliers" || key === "recipes").map(({key, label}) => <button key={key} type="button" aria-pressed={view === key} onClick={() => setView(key)} className={`rounded-lg px-3 py-2 text-sm font-medium ${view === key ? "bg-[#5a1f2b] text-white" : "text-[#5a1f2b] hover:bg-[#f7eee5]"}`}>{label}</button>)}
    </nav>
    {role !== "staff" && <label className="block text-sm text-gray-700">Restaurant<select className="ml-2 rounded border bg-white p-2" value={locationId} onChange={(event) => { setLoading(true); setItems([]); setPrices([]); setLocationId(event.target.value); }}><option value="">All restaurants</option>{locations.map((row) => <option key={row.id} value={row.id}>{row.name} · {row.city}</option>)}</select></label>}
    {warnings.map((warning) => <p className="mt-3 text-sm text-amber-800" key={warning}>{warning}</p>)}
    {error && <p role="alert" className="mt-5 rounded-xl bg-red-50 p-4 text-sm text-red-800">{error}</p>}
    {view === "stock" ? <>
    <div className="flex flex-wrap items-end justify-between gap-4"><div><p className="text-xs font-semibold uppercase tracking-[0.2em] text-[#8c6a52]">Stock room · live ERP records</p><h4 className="mt-2 text-2xl font-semibold text-[#5a1f2b]">Inventory</h4><p className="mt-2 text-sm text-gray-600">On-hand amounts are calculated from the existing inbound, outbound, and adjustment movement ledger.</p></div><button type="button" onClick={() => { setLoading(true); setRevision((value) => value + 1); }} className="rounded-lg border px-4 py-2 text-sm">Refresh</button></div>
    {loading ? <p className="mt-5 text-sm text-gray-500">Loading stock records…</p> : !items.length ? <p className="mt-5 rounded-xl bg-[#fdfaf5] p-4 text-sm text-gray-600">No inventory records are stored for this filter.</p> : <div className="mt-5 overflow-x-auto"><table className="w-full min-w-[800px] text-left text-sm"><thead className="text-xs uppercase tracking-wide text-gray-500"><tr><th className="pb-3 pr-4">Item</th><th className="pb-3 pr-4">Restaurant</th><th className="pb-3 pr-4">Stock</th><th className="pb-3 pr-4">Reorder point</th><th className="pb-3 pr-4">Supplier on latest movement</th><th className="pb-3">Updated</th></tr></thead><tbody>{items.map((item) => { const low = item.currentStock !== null && Number(item.currentStock) <= Number(item.minStock); return <tr key={item.id} className="border-t border-[#eadfce] align-top"><td className="py-3 pr-4"><strong className="text-[#5a1f2b]">{item.name}</strong><p className="text-xs text-gray-500">{item.category} · {item.price === null ? "No recorded cost" : `latest cost ${item.price} ${item.currency}/${item.unit}`}</p></td><td className="py-3 pr-4">{item.location?.name || "—"} · {item.location?.city || ""}</td><td className={`py-3 pr-4 font-semibold ${low ? "text-red-700" : "text-gray-800"}`}>{item.currentStock ?? "Unavailable"} {item.currentStock === null ? "" : item.unit}{low ? " · Low stock" : ""}</td><td className="py-3 pr-4">{item.minStock} {item.unit}</td><td className="py-3 pr-4">{item.supplierName || "—"}</td><td className="py-3">{new Date(item.updatedAt).toLocaleDateString()}</td></tr>; })}</tbody></table></div>}
    </> : <KitchenOperations key={locationId} view={view} location={locationId} stock={items.filter((item) => !locationId || item.location?.id === locationId)} prices={items.length ? prices : []} canEdit={["staff", "chef", "admin", "superadmin"].includes(role)} />}
  </section>;
}
