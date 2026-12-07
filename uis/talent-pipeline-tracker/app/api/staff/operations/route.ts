import { NextResponse } from "next/server";
import { canAccess } from "@/lib/staff-access";
import { getStaffActor, isDenied } from "@/lib/staff-auth";

export const dynamic = "force-dynamic";
const fail = (error: string, status: number) => NextResponse.json({ error }, { status });
const clean = (value: unknown, limit: number) => typeof value === "string" ? value.trim().slice(0, limit) : "";
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;

export async function GET(request: Request) {
  const actor = await getStaffActor(request);
  if (isDenied(actor)) return actor;
  const manage = canAccess(actor.role, "inventory");
  const location = new URL(request.url).searchParams.get("locationId");
  const service = actor.service;
  const canReadStaffReports = ["admin", "superadmin", "manager_hr"].includes(actor.role);
  let issueQuery = service.from("erp_operations_issues").select("id,kind,location_id,subject,details,created_at").order("created_at", { ascending: false }).limit(100);
  if (location) issueQuery = issueQuery.eq("location_id", location);
  if (!canReadStaffReports) issueQuery = issueQuery.or(`kind.neq.staff,reported_by.eq.${actor.user.id}`);
  if (!manage) issueQuery = issueQuery.eq("reported_by", actor.user.id);
  let recipesQuery = service.from("erp_kitchen_recipes").select("*").order("name");
  if (location) recipesQuery = recipesQuery.eq("location_id", location);
  const results = await Promise.all([
    recipesQuery,
    service.from("Location").select("id,name,city").order("name"),
    issueQuery,
  ]);
  const [recipes, locations, issues] = results;
  if (recipes.error || locations.error || issues.error) {
    console.error("Kitchen operations query failed", results.map((result) => result.error?.code));
    return fail("Kitchen operations could not be loaded. Check the kitchen operations migration.", 503);
  }

  const demand: Record<string, number> = {};
  let salesAvailable = manage;
  if (manage) {
    const since = new Date(Date.now() - 28 * 86400000).toISOString();
    const published = (recipes.data || []).filter((row) => row.published?.menuItemId);
    const recipeByDish = new Map(published.map((row) => [JSON.stringify([row.location_id, row.published.menuItemId]), row.published.ingredients]));
    if (recipeByDish.size) {
      for (let from = 0; ; from += 500) {
        let sales = service.from("OrderItem").select("quantity,menuItemId,Order!inner(locationId,status,createdAt)").eq("Order.status", "COMPLETED").gte("Order.createdAt", since).order("id").range(from, from + 499);
        if (location) sales = sales.eq("Order.locationId", location);
        const result = await sales;
        if (result.error) {
          console.error("Kitchen sales query failed", result.error.code);
          salesAvailable = false;
          break;
        }
        const rows = result.data as unknown as { quantity: number; menuItemId: string; Order: { locationId: string } }[];
        for (const row of rows) {
          const ingredients = recipeByDish.get(JSON.stringify([row.Order.locationId, row.menuItemId])) || [];
          for (const item of ingredients) demand[item.itemId] = (demand[item.itemId] || 0) + item.quantity * row.quantity;
        }
        if (rows.length < 500) break;
      }
    }
  }
  const { data: menuItems } = await service.from("MenuItem").select("id,name,locationId").order("name").limit(1000);
  const canEdit = ["staff", "chef", "admin", "superadmin"].includes(actor.role);
  let ingredientQuery = service.from("inventory_items").select("id,name,unit_of_measure,location_id").order("name").limit(1000);
  if (location) ingredientQuery = ingredientQuery.eq("location_id", location);
  const ingredientResult = canEdit ? await ingredientQuery : null;
  return NextResponse.json({
    ingredientCatalog: ingredientResult?.data || [],
    recipes: manage || actor.role === "staff" ? recipes.data : (recipes.data || []).filter((row) => row.published).map((row) => ({
      id: row.id, name: row.published.name, instructions: row.published.instructions,
      ingredients: row.published.ingredients, location_id: row.location_id, published_at: row.published_at,
    })),
    locations: locations.data, issues: issues.data, demand: salesAvailable ? demand : {}, salesAvailable, menuItems: menuItems || [],
  }, { headers: { "Cache-Control": "no-store" } });
}

export async function POST(request: Request) {
  const actor = await getStaffActor(request);
  if (isDenied(actor)) return actor;
  const body = await request.json().catch(() => null);
  if (!body || typeof body !== "object") return fail("Enter valid operations details.", 400);
  const locationId = clean(body.locationId, 120);
  const service = actor.service;
  const location = await service.from("Location").select("id").eq("id", locationId).maybeSingle();
  if (location.error) return fail("Restaurant locations could not be verified.", 503);
  if (!location.data) return fail("Select a restaurant.", 400);

  if (body.action === "issue") {
    const subject = clean(body.subject, 160);
    const details = clean(body.details, 6000);
    if (!["food_quality", "supplier", "staff"].includes(body.kind) || !subject || !details) return fail("Select an issue type and enter a subject and details.", 400);
    const { error } = await service.from("erp_operations_issues").insert({ kind: body.kind, location_id: locationId, subject, details, reported_by: actor.user.id });
    return error ? fail("The issue could not be saved.", 503) : NextResponse.json({ saved: true });
  }

  if (!["staff", "chef", "admin", "superadmin"].includes(actor.role)) return fail("Your role cannot edit recipes.", 403);
  if (!["draft", "publish"].includes(body.action)) return fail("Invalid recipe action.", 400);
  const name = clean(body.name, 160);
  const instructions = clean(body.instructions, 16000);
  const menuItemId = clean(body.menuItemId, 120) || null;
  if (!name || !instructions) return fail("Enter a recipe name and instructions.", 400);
  if (body.id && (typeof body.id !== "string" || !UUID.test(body.id))) return fail("Invalid recipe ID.", 400);
  if (menuItemId) {
    const dish = await service.from("MenuItem").select("id").eq("id", menuItemId).eq("locationId", locationId).maybeSingle();
    if (dish.error || !dish.data) return fail("Select a menu item from this restaurant.", 400);
  }
  if (!Array.isArray(body.ingredients) || body.ingredients.length > 100) return fail("Enter up to 100 ingredient quantities.", 400);
  const ingredients = body.ingredients.map((part: { itemId?: unknown; quantity?: unknown } | null) => ({
    itemId: clean(part?.itemId, 30), quantity: Number(part?.quantity),
  }));
  if (ingredients.some((part: { itemId: string; quantity: number }) => !/^\d+$/.test(part.itemId) || !Number.isFinite(part.quantity) || part.quantity <= 0)) {
    return fail("Each inventory ID must have a positive quantity per serving.", 400);
  }
  if (ingredients.length) {
    const ids = [...new Set<string>(ingredients.map((part: { itemId: string }) => part.itemId))];
    const { data, error } = await service.from("inventory_items").select("id").eq("location_id", locationId).in("id", ids);
    if (error || data?.length !== ids.length) return fail("Use inventory ingredient IDs from this restaurant.", 400);
  }
  const now = new Date().toISOString();
  const row = {
    name, instructions, ingredients, location_id: locationId, menu_item_id: menuItemId, updated_at: now,
    ...(body.action === "publish" ? { published: { name, instructions, ingredients, menuItemId }, published_at: now } : {}),
  };
  const table = service.from("erp_kitchen_recipes");
  const query = body.id ? table.update(row).eq("id", body.id).eq("location_id", locationId) : table.insert(row);
  const saved = await query.select("id").maybeSingle();
  if (saved.error?.code === "23505") return fail("A recipe already exists for this menu item and restaurant.", 409);
  if (saved.error) return fail("The recipe could not be saved.", 503);
  if (!saved.data) return fail("The recipe was not found at this restaurant.", 404);
  return NextResponse.json({ id: saved.data.id });
}
