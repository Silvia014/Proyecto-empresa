import { NextResponse } from "next/server";
import { canAccess } from "@/lib/staff-access";
import { getStaffActor, isDenied } from "@/lib/staff-auth";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const actor = await getStaffActor(request);
  if (isDenied(actor)) return actor;
  if (!canAccess(actor.role, "inventory")) return NextResponse.json({ error: "You do not have access to inventory." }, { status: 403 });
  const service = actor.service;
  const locationId = new URL(request.url).searchParams.get("locationId");
  async function readItems() {
    const readPage = (offset: number) => {
      const query = service.from("inventory_items").select("id, name, category, location_id, unit_of_measure, reorder_point, updated_at").order("name").order("id").range(offset, offset + 499);
      return locationId ? query.eq("location_id", locationId) : query;
    };
    const first = await readPage(0);
    if (first.error || first.data.length < 500) return first;
    const all = [...first.data];
    for (let offset = 500; ; offset += 500) {
      const page = await readPage(offset);
      if (page.error) return page;
      all.push(...page.data);
      if (page.data.length < 500) return { ...first, data: all };
    }
  }
  const [itemResult, locationResult, supplierResult] = await Promise.all([
    readItems(),
    service.from("Location").select("id, name, city, country, currency").order("name"),
    service.from("supplier_directory").select("id, name, currency").limit(1000),
  ]);
  const warnings: string[] = [];
  const report = (source: string, error: { message: string; code?: string } | null) => {
    if (!error) return;
    console.error("Inventory query failed", source, error.code, error.message);
    warnings.push(`Unable to load ${source}.`);
  };
  const { data: inventory, error } = itemResult;
  const { data: locations } = locationResult;
  const { data: suppliers } = supplierResult;
  report("stock items", error);
  report("restaurant locations", locationResult.error);
  report("supplier details", supplierResult.error);
  type Movement = { item_id: number; movement_type: string; quantity: number; supplier_id?: number; unit_cost?: number; created_at: string };
  const movements: Movement[] = [];
  const ids = (inventory || []).map((item) => item.id);
  let stockAvailable = !error;
  let priceHistoryAvailable = true;
  for (let offset = 0; offset < ids.length; offset += 100) {
    let start = 0;
    for (;;) {
      const base = () => service.from("inventory_movements");
      const selection = priceHistoryAvailable ? "id, item_id, movement_type, quantity, supplier_id, unit_cost, created_at" : "id, item_id, movement_type, quantity, created_at";
      const page = await base().select(selection).in("item_id", ids.slice(offset, offset + 100))
        .order("created_at", { ascending: false }).order("id", { ascending: false }).range(start, start + 999);
      if (page.error?.code === "42703" && priceHistoryAvailable) {
        priceHistoryAvailable = false;
        warnings.push("Purchase costs require the inventory price migration.");
        continue;
      }
      if (page.error) {
        report("stock movements", page.error);
        stockAvailable = false;
        break;
      }
      const rows = (page.data || []) as unknown as Movement[];
      movements.push(...rows);
      if (rows.length < 1000) break;
      start += 1000;
    }
    if (!stockAvailable) break;
  }
  const locationById = new Map((locations || []).map((item) => [item.id, item]));
  const supplierById = new Map((suppliers || []).map((item) => [item.id, item]));
  const prices: Array<{ itemId: number; supplierId: number | null; supplier: string; currency: string; cost: number; date: string }> = [];
  const itemLocations = new Map((inventory || []).map((item) => [item.id, item.location_id]));
  const movementByItem = new Map<number, { onHand: number; supplierId: number | null; unitCost: number | null }>();
  for (const movement of movements || []) {
    const current = movementByItem.get(movement.item_id) || { onHand: 0, supplierId: null, unitCost: null };
    const quantity = Number(movement.quantity || 0);
    current.onHand += movement.movement_type === "inbound" ? quantity : movement.movement_type === "outbound" ? -quantity : movement.movement_type === "adjustment" ? quantity : 0;
    if (movement.movement_type === "inbound" && movement.unit_cost != null) {
      const supplier = supplierById.get(movement.supplier_id ?? -1);
      const currency = supplier?.currency || locationById.get(itemLocations.get(movement.item_id) ?? "")?.currency || "";
      prices.push({ itemId: movement.item_id, supplierId: movement.supplier_id ?? null, supplier: supplier?.name || (movement.supplier_id ? `Supplier #${movement.supplier_id}` : "Unspecified supplier"), currency, cost: Number(movement.unit_cost), date: movement.created_at });
      if (current.unitCost === null) {
        current.unitCost = Number(movement.unit_cost);
        current.supplierId = movement.supplier_id ?? null;
      }
    }
    movementByItem.set(movement.item_id, current);
  }
  const items = (inventory || []).map((item) => {
    const stock = movementByItem.get(item.id) || { onHand: 0, supplierId: null, unitCost: null };
    const location = locationById.get(item.location_id);
    const supplier = stock.supplierId ? supplierById.get(stock.supplierId) : null;
    return {
      id: String(item.id), name: item.name, category: item.category, unit: item.unit_of_measure,
      currentStock: stockAvailable ? stock.onHand : null, minStock: Number(item.reorder_point || 0), price: stockAvailable ? stock.unitCost : null,
      currency: supplier?.currency || location?.currency || "",
      updatedAt: item.updated_at || new Date().toISOString(), supplierName: supplier?.name || null, location: location || null,
    };
  });
  return NextResponse.json({ items, locations: locations || [], warnings, prices: stockAvailable ? prices : [], updatedAt: new Date().toISOString() }, { headers: { "Cache-Control": "no-store" } });
}
