"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { erpStaffRequest } from "@/lib/erp-staff-request";

export type StockItem = { id: string; name: string; unit: string; currentStock: number | null; minStock: number; location: { id: string; name: string } | null };
export type PurchasePrice = { itemId: number; supplierId: number | null; supplier: string; currency: string; cost: number; date: string };
type Ingredient = { itemId: string; quantity: number };
type Recipe = { id: string; name: string; instructions: string; location_id: string; menu_item_id?: string; ingredients: Ingredient[]; published_at?: string; published?: { name: string; instructions: string; ingredients: Ingredient[]; menuItemId?: string } };
type Operations = {
  ingredientCatalog: { id: number; name: string; unit_of_measure: string; location_id: string }[];
  recipes: Recipe[]; locations: { id: string; name: string }[];
  menuItems: { id: string; name: string; locationId: string }[];
  issues: { id: string; kind: string; subject: string; details: string; location_id: string; created_at: string }[];
  demand: Record<string, number>; salesAvailable: boolean;
};
export type OperationsView = "orders" | "quality" | "suppliers" | "recipes";
const input = "block w-full rounded-lg border border-[#d8c9b5] bg-white p-2 text-gray-900";
const button = "rounded-lg border border-[#5a1f2b] px-3 py-2 font-medium text-[#5a1f2b] disabled:opacity-50";
const issueLabels: Record<string, string> = { food_quality: "Food quality", staff: "Staff", supplier: "Supplier" };

export default function KitchenOperations({ view, stock, prices, location, canEdit }: { view: OperationsView; stock: StockItem[]; prices: PurchasePrice[]; location: string; canEdit: boolean }) {
  const [data, setData] = useState<Operations>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState("");
  const [editing, setEditing] = useState(false);
  const [recipeLocation, setRecipeLocation] = useState("");
  const [filter, setFilter] = useState("");
  const [ingredients, setIngredients] = useState<Ingredient[]>([]);
  const instructionsRef = useRef<HTMLTextAreaElement>(null);
  const [lead, setLead] = useState(3);
  useEffect(() => {
    let active = true;
    erpStaffRequest<Operations>(`/api/staff/operations?locationId=${encodeURIComponent(location)}`)
      .then((result) => { if (active) { setData(result); setError(""); } })
      .catch((cause) => { if (active) setError(cause.message); });
    return () => { active = false; };
  }, [location, revision]);
  const recipe = data?.recipes.find((row) => row.id === selected);
  const visibleRecipe = recipe?.published || recipe;
  const itemById = new Map<string, { name: string; unit: string }>((data?.ingredientCatalog || []).map((row) => [String(row.id), { name: row.name, unit: row.unit_of_measure }]));
  for (const row of stock) itemById.set(row.id, row);
  async function save(payload: Record<string, unknown>) {
    setBusy(true);
    setError("");
    try {
      const result = await erpStaffRequest<{ id?: string }>("/api/staff/operations", "POST", payload);
      if (result.id) { setSelected(result.id); setEditing(false); }
      setNotice(payload.action === "publish" ? "Recipe published to the kitchen." : payload.action === "issue" ? "Issue reported." : "Recipe draft saved.");
      setRevision((value) => value + 1);
      return true;
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Changes could not be saved."); }
    finally { setBusy(false); }
    return false;
  }
  const latestPrice = new Map<string, PurchasePrice>();
  const increases = new Map<PurchasePrice, number>();
  for (const row of [...prices].sort((a, b) => b.date.localeCompare(a.date))) {
    if (!row.currency || row.supplierId === null) continue;
    const key = JSON.stringify([row.itemId, row.supplierId, row.currency]);
    const latest = latestPrice.get(key);
    if (!latest) latestPrice.set(key, row);
    else if (!increases.has(latest) && row.cost > 0) increases.set(latest, (latest.cost / row.cost - 1) * 100);
  }
  const issueForm = (kind: "quality" | "other") => <form className="grid gap-3 rounded-xl border p-4 md:grid-cols-2" onSubmit={(event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    void save({ action: "issue", kind: kind === "quality" ? "food_quality" : values.get("kind"), locationId: kind === "quality" ? location : (location || values.get("location")), subject: values.get("subject"), details: values.get("details") }).then((saved) => { if (saved) form.reset(); });
  }}>
    {kind === "quality" && !location && <p className="text-gray-700">Choose a restaurant in the filter above before reporting an issue.</p>}{kind === "other" && !location && <label>Restaurant<select className={input} name="location" required defaultValue={location}><option value="">Select a restaurant</option>{data?.locations.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>}
    {kind === "other" && <label>Type<select className={input} name="kind"><option value="supplier">Supplier</option><option value="staff">Staff</option></select></label>}
    <label>Subject<input className={input} name="subject" required maxLength={160} /></label>
    <label className="md:col-span-2">Details<textarea className={input} name="details" rows={3} required maxLength={6000} /></label>
    <button className={button} disabled={busy || (kind === "quality" && !location)}>Report issue</button>
  </form>;
  return <div className="mt-5 space-y-5 text-sm text-gray-900">
    {error && <p role="alert" className="rounded-lg bg-red-50 p-3 text-red-800">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {view === "orders" && <>
      <h2 className="text-xl font-semibold">Ingredient order suggestions</h2>
      <p>Uses the last 28 days of completed sales for published recipes linked to menu items. Suggested orders cover demand during supplier lead time plus seven days, with the reorder point as reserve stock.</p>
      <label className="block max-w-xs">Supplier lead time in days<input className={input} type="number" min={1} max={60} value={lead} onChange={(event) => setLead(Math.max(1, Math.min(60, Number(event.target.value))))} /></label>
      {!stock.length && <p>No ingredients are available for this selection.</p>}
      <div className="overflow-auto"><table className="w-full min-w-[680px] text-left">
        <thead><tr><th>Ingredient</th><th>Restaurant</th><th>On hand</th><th>Suggested order</th><th>Order timing</th></tr></thead>
        <tbody>{stock.map((item) => {
          const daily = (data?.demand[item.id] || 0) / 28;
          const target = daily * (lead + 7) + item.minStock;
          const order = item.currentStock === null ? null : Math.max(0, Math.ceil((target - item.currentStock) * 100) / 100);
          const days = daily && item.currentStock !== null ? Math.floor((item.currentStock - item.minStock) / daily - lead) : null;
          const timing = order === null ? "Stock unavailable" : days !== null ? (days <= 0 ? "Order now" : `In ${days} day(s)`) : order > 0 ? "Below reorder point" : "Monitor stock";
          return <tr className="border-t" key={item.id}><td className="py-3">{item.name}<small className="block text-gray-600">{daily ? "Based on sales" : "Stock only"}</small></td><td>{item.location?.name || "—"}</td><td>{item.currentStock ?? "—"}</td><td>{order === null ? "—" : `${order} ${item.unit}`}</td><td>{timing}</td></tr>;
        })}</tbody>
      </table></div>
    </>}
    {view === "quality" && <><h2 className="text-xl font-semibold">Food quality reports</h2>{issueForm("quality")}</>}
    {view === "suppliers" && <>
      <h2 className="text-xl font-semibold">Staff and supplier issues</h2>{issueForm("other")}
      <Link className="inline-block underline" href="/dashboard/suppliers">Open supplier directory</Link>
      <h3 className="text-lg font-semibold">Ingredient purchase price history</h3>
      <p>Price alerts compare the latest purchase with the preceding purchase from the same supplier in the same currency.</p>
      {!prices.length && <p>No purchases with a recorded unit cost for these restaurants.</p>}
      <div className="max-h-96 overflow-auto"><table className="w-full min-w-[580px] text-left">
        <thead><tr><th>Ingredient</th><th>Supplier</th><th>Unit cost</th><th>Date</th><th>Alert</th></tr></thead>
        <tbody>{prices.map((row, index) => <tr className="border-t" key={index}><td className="py-2">{itemById.get(String(row.itemId))?.name || row.itemId}</td><td>{row.supplier}</td><td>{row.cost} {row.currency || "(currency unknown)"}</td><td>{new Date(row.date).toLocaleDateString()}</td><td className="text-red-800">{(increases.get(row) || 0) > 0 ? `+${increases.get(row)?.toFixed(2)}%` : "—"}</td></tr>)}</tbody>
      </table></div>
    </>}
    {(view === "quality" || view === "suppliers") && <ul>{data?.issues.filter((row) => (row.kind === "food_quality") === (view === "quality") && (!location || row.location_id === location)).map((row) => <li className="border-t py-3" key={row.id}><strong>{row.subject}</strong> · {issueLabels[row.kind]} · {data.locations.find((place) => place.id === row.location_id)?.name || row.location_id} · {new Date(row.created_at).toLocaleDateString()}<p className="whitespace-pre-wrap">{row.details}</p></li>)}</ul>}
    {view === "recipes" && <>
      <div className="flex flex-wrap justify-between gap-2"><h2 className="text-xl font-semibold">Kitchen recipes</h2>{canEdit && <button className={button} onClick={() => { setSelected(""); setRecipeLocation(location); setIngredients([]); setEditing(true); }}>New recipe</button>}</div>
      <div className="grid gap-5 md:grid-cols-[minmax(14rem,1fr)_2fr]">
        <div className="space-y-2"><input className={input} aria-label="Find a recipe" placeholder="Find a recipe" value={filter} onChange={(event) => setFilter(event.target.value)} />
          <ul className="max-h-96 overflow-auto rounded-lg border">{data?.recipes.filter((row) => row.name.toLowerCase().includes(filter.toLowerCase())).map((row) => <li className="border-b" key={row.id}><button className={`block w-full p-3 text-left ${selected === row.id ? "bg-[#f7eee5]" : ""}`} onClick={() => { setSelected(row.id); setEditing(false); }}>{row.published?.name || row.name}<small className="block">{row.published_at ? "Published" : "Draft"}</small></button></li>)}</ul>
          {data && !data.recipes.length && <p>No recipes saved yet.</p>}
        </div>
        {editing ? <form key={selected || "new"} className="space-y-3 rounded-lg border p-4" onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          const submitter = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement;
          void save({ id: recipe?.id, action: submitter?.value || "draft", locationId: recipeLocation, name: form.get("name"), instructions: form.get("instructions"), menuItemId: form.get("menuItemId"), ingredients });
        }}>
          <label>Recipe name<input className={input} name="name" defaultValue={recipe?.name} required /></label>
          <label>Restaurant<select className={input} value={recipeLocation} disabled={Boolean(recipe)} required onChange={(event) => { setRecipeLocation(event.target.value); setIngredients([]); }}><option value="">Select a restaurant</option>{data?.locations.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
          <label>Menu item for sales forecasting<select key={recipeLocation} name="menuItemId" defaultValue={recipe?.menu_item_id || ""} className={input}><option value="">No linked menu item</option>{data?.menuItems.filter((row) => row.locationId === recipeLocation).map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
          <label>Import instructions from a text file<input className={input} type="file" accept=".txt,.md,text/plain,text/markdown" onChange={async (event) => {
            const file = event.target.files?.[0];
            const field = instructionsRef.current;
            if (!file || !field) return;
            if (file.size > 64000) { setError("Choose a recipe text file smaller than 64 KB."); return; }
            try { const content = await file.text(); if (field === instructionsRef.current) field.value = content.slice(0, 16000); }
            catch { setError("The recipe text file could not be read."); }
          }} /></label>
          <label>Instructions<textarea ref={instructionsRef} maxLength={16000} className={input} name="instructions" rows={7} defaultValue={recipe?.instructions} required /></label>
          <fieldset className="space-y-2"><legend>Inventory quantities per serving</legend>{ingredients.map((part, index) => <div key={index} className="grid grid-cols-[1fr_6rem_auto] gap-2">
            <select className={input} aria-label="Ingredient" value={part.itemId} required onChange={(event) => setIngredients((rows) => rows.map((row, i) => i === index ? { ...row, itemId: event.target.value } : row))}><option value="">Select ingredient</option>{!data?.ingredientCatalog.some((row) => String(row.id) === part.itemId) && part.itemId && <option value={part.itemId}>Ingredient #{part.itemId}</option>}{data?.ingredientCatalog.filter((row) => row.location_id === recipeLocation).map((row) => <option key={row.id} value={row.id}>{row.name} ({row.unit_of_measure})</option>)}</select>
            <input className={input} aria-label="Quantity per serving" type="number" min="0.0001" step="any" required value={part.quantity || ""} onChange={(event) => setIngredients((rows) => rows.map((row, i) => i === index ? { ...row, quantity: Number(event.target.value) } : row))} />
            <button type="button" className={button} onClick={() => setIngredients((rows) => rows.filter((_, i) => i !== index))}>Remove</button>
          </div>)}<button type="button" className={button} onClick={() => setIngredients((rows) => [...rows, { itemId: "", quantity: 0 }])}>Add ingredient</button></fieldset>
          <div className="flex flex-wrap gap-2"><button className={button} disabled={busy} value="draft">Save draft</button><button className="rounded-lg bg-[#5a1f2b] px-3 py-2 text-white" disabled={busy} value="publish">Publish recipe</button><button type="button" className={button} onClick={() => setEditing(false)}>Cancel</button></div>
        </form> : visibleRecipe ? <article className="space-y-3 rounded-lg border p-4"><h3 className="text-lg font-semibold">{visibleRecipe.name}</h3><p className="whitespace-pre-wrap">{visibleRecipe.instructions}</p><ul>{visibleRecipe.ingredients.map((part, i) => <li key={i}>{itemById.get(part.itemId)?.name || `Ingredient #${part.itemId}`} · {part.quantity} {itemById.get(part.itemId)?.unit}</li>)}</ul>{canEdit && <button className={button} onClick={() => { if (recipe) { setRecipeLocation(recipe.location_id); setIngredients(recipe.ingredients); setEditing(true); } }}>Edit recipe</button>}</article> : <p>Select a recipe to see its instructions and ingredients.</p>}
      </div>
    </>}
  </div>;
}
