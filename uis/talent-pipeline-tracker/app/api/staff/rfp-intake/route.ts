import { NextResponse } from "next/server";
import { canOpenRfpIntake } from "@/lib/staff-access";
import { getStaffActor, isDenied } from "@/lib/staff-auth";

export async function GET(request: Request) {
  const actor = await getStaffActor(request);
  if (isDenied(actor)) return actor;
  if (!canOpenRfpIntake(actor.role, actor.user.email)) {
    return NextResponse.json({ error: "RFP Intake is reserved for the ERP owner." }, { status: 403 });
  }

  const configured = process.env.RFP_BACKOFFICE_URL?.trim() ||
    (process.env.NODE_ENV === "development" ? "http://localhost:3001/backoffice/rfp-intake.html" : "");
  try {
    const url = new URL(configured);
    if (url.protocol === "https:" || (process.env.NODE_ENV === "development" && url.protocol === "http:" && url.hostname === "localhost")) {
      return NextResponse.json({ url: url.href }, { headers: { "Cache-Control": "no-store" } });
    }
  } catch {
    // Missing or malformed deployment configuration.
  }
  return NextResponse.json({ error: "Set RFP_BACKOFFICE_URL to the HTTPS address of the deployed RFP intake page." }, { status: 503 });
}
