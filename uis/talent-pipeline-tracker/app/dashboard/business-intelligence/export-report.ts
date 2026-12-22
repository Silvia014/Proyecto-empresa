import forecast from "./forecast-backtest.json";
import outlook from "./sales-outlook.json";
import type { DashboardData, InventoryReport } from "../_components/business-dashboard";

type Cell = string | number | null;
type Format = "csv" | "xlsx" | "html";

export async function exportBusinessReport(format: Format, data: DashboardData, inventory: InventoryReport | null) {
  const sheets: Array<{ name: string; headings: string[]; rows: Cell[][] }> = [];
  function sheet(name: string, headings: string[], rows: Cell[][]) {
    sheets.push({ name, headings, rows });
  }
  const metrics = Object.entries(data.metrics).flatMap<Array<string | number | null>>(([name, value]) => {
    if (typeof value === "number" || value === null) return [[name, null, value]];
    if (Array.isArray(value)) return [];
    return Object.entries(value).map(([currency, amount]) => [name, currency, amount]);
  });
  sheet("Summary", ["Metric", "Currency", "Value"], [
    ["Generated at", null, data.generatedAt], ["Reporting week starts", null, data.reportingPeriod.start],
    ["Reporting week ends", null, data.reportingPeriod.end], ["Customer profiles", null, data.customerCount],
    ["Weekly inventory available", null, inventory ? "Yes" : "No"], ...metrics,
  ]);
  sheet("Monthly sales", ["Month", "Currency", "Revenue", "Paid orders"],
    data.metrics.monthlySales.flatMap((row) => Object.entries(row.revenueByCurrency).map(([currency, amount]) => [row.month, currency, amount, row.paidOrders])));
  sheet("Products sold", ["Product", "Category", "Currency", "Revenue", "Units sold"],
    data.metrics.productsSold.flatMap((row) => Object.entries(row.revenueByCurrency).map(([currency, amount]) => [row.name, row.category, currency, amount, row.quantity])));
  sheet("Online orders", ["Order ID", "Received", "Location", "Currency", "Total", "Order status", "Payment status"],
    data.orders.map((row) => [row.id, row.createdAt, row.locationName, row.currency, row.total, row.status, row.paymentStatus]));
  sheet("Weekly inventory", ["Week", "Location", "Country", "Currency", "Purchase cost", "Waste cost", "Waste rate", "Stockouts", "Price alerts"],
    inventory?.locations.map((row) => [inventory.week_start, row.location_id, row.country, row.currency, row.total_purchase_cost, row.total_waste_cost, row.waste_ratio, row.stockout_events_count, row.price_alert_events_count]) || []);
  sheet("Weekly locations", ["Country", "Restaurant", "Currency", "Orders", "Paid orders", "Paid revenue"],
    data.weeklyLocations.map((row) => [row.country, row.location, row.currency, row.orders, row.paidOrders, row.paidRevenue]));
  sheet("Staff rota", ["Staff member", "Shifts"], data.staffSchedule.staff.map((row) => [row.name, row.shifts]));
  sheet("Forecast backtest", ["Month", "Actual USD", "Forecast USD", "P10 USD", "P90 USD"], forecast.map((row) => [row.month, row.actual, row.forecast, row.low, row.high]));
  sheet("Sales outlook", ["Month", "Estimated USD"], outlook.estimates.map((row) => [row.month, row.revenueUsd]));
  let file: Blob;
  if (format === "xlsx") {
    const { default: writeExcelFile } = await import("write-excel-file/universal");
    file = await writeExcelFile(sheets.map(({ name, headings, rows }) => ({
      sheet: name,
      data: [
        headings.map((value) => ({ value, fontWeight: "bold" as const })),
        ...rows.map((row) => row.map((value, column) => typeof value === "number" && name === "Weekly inventory" && column === 6
          ? { value, format: "0.0%" }
          : value)),
      ],
    }))).toBlob();
  } else if (format === "csv") {
    const records: Cell[][] = [["Section", "Record", "Field", "Value"]];
    sheets.forEach(({ name, headings, rows }) => rows.forEach((row, index) => {
      headings.forEach((heading, column) => records.push([name, index + 1, heading, row[column]]));
    }));
    file = new Blob(["\uFEFF", records.map((row) => row.map(csvCell).join(",")).join("\r\n")], { type: "text/csv;charset=utf-8" });
  } else {
    const tables = sheets.map(({ name, headings, rows }) => `<h2>${escapeHtml(name)}</h2><table><thead><tr>${headings.map((item) => `<th scope="col">${escapeHtml(item)}</th>`).join("")}</tr></thead><tbody>${rows.map((row) => `<tr>${row.map((item) => `<td>${escapeHtml(item)}</td>`).join("")}</tr>`).join("")}</tbody></table>`).join("");
    file = new Blob([`<!doctype html><html lang="en"><meta charset="utf-8"><title>Brasaland business report</title><style>body{font:16px system-ui;margin:2rem;color:#432330}table{border-collapse:collapse}th,td{border:1px solid #dfd4cc;padding:.4rem;text-align:left}th{background:#f5eee7}</style><h1>Brasaland business report</h1>${tables}</html>`], { type: "text/html;charset=utf-8" });
  }
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = `brasaland-business-report-${data.reportingPeriod.start}.${format}`;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}


function csvCell(value: Cell) {
  const safe = typeof value === "string" && /^[\s\uFEFF]*[=+@-]|^[\t\r\n]/.test(value) ? `'${value}` : value;
  return `"${String(safe ?? "").replaceAll('"', '""')}"`;
}

function escapeHtml(value: Cell) {
  return String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
}
