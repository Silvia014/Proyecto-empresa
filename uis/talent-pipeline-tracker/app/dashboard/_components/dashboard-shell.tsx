"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { createClient } from "@/lib/supabase/client";
import IntakeHub from "./intake-hub";
import OrdersWorkspace from "./orders-workspace";
import CandidatesFrame from "../candidates/CandidatesFrame";
import StaffRequirements from "../hr/StaffRequirements";
import SuppliersWorkspace from "./suppliers-workspace";
import CustomersWorkspace from "./customers-workspace";
import LocationsWorkspace from "./locations-workspace";
import InventoryWorkspace from "./inventory-workspace";
import PayrollRotaWorkspace from "../hr/PayrollRotaWorkspace";
import KnowledgeAssistant from "./knowledge-assistant";
import { erpStaffRequest } from "@/lib/erp-staff-request";
import { canAccess, canOpenRfpIntake, roleLabels, type StaffPermission, type StaffRole } from "@/lib/staff-access";
import {
  crmSectionSlugs,
  getCrmSectionBySlug,
  getCrmSections,
  type LocationSummary,
} from "../crm-sections";

type User = {
  email?: string;
  role: StaffRole;
  displayName: string | null;
};

type DashboardShellProps = {
  initialSectionSlug: string;
};

export default function DashboardShell({
  initialSectionSlug,
}: DashboardShellProps) {
  const pathname = usePathname();
  const router = useRouter();
  const supabase = useMemo(() => createClient(), []);

  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [locations, setLocations] = useState<LocationSummary[]>([]);

  useEffect(() => {
    async function loadDashboardContext() {
      try {
        const { data: { session }, error: authError } = await supabase.auth.getSession();

        if (authError) {
          throw authError;
        }

        if (!session) {
          router.push("/login");
          return;
        }

        const response = await fetch("/api/staff/me", {
          headers: { Authorization: `Bearer ${session.access_token}` },
          cache: "no-store",
        });
        const staff = await response.json().catch(() => ({}));
        if (!response.ok) {
          await supabase.auth.signOut();
          router.replace("/login");
          throw new Error(staff.error || "This account does not have staff access.");
        }
        setUser({ email: staff.email, role: staff.role, displayName: staff.displayName });

        const locationsResponse = await fetch("/api/staff/locations", {
          headers: { Authorization: `Bearer ${session.access_token}` },
          cache: "no-store",
        });
        if (!locationsResponse.ok) throw new Error("Could not load restaurant locations.");
        const { locations } = await locationsResponse.json();
        setLocations(locations ?? []);
      } catch (err) {
        console.error("Dashboard error:", err);
        setError(
          err instanceof Error ? err.message : "Unable to load dashboard."
        );
      } finally {
        setLoading(false);
      }
    }

    loadDashboardContext();
  }, [router, supabase]);

  const [rfpError, setRfpError] = useState("");
  const [openingRfp, setOpeningRfp] = useState(false);
  const sections = useMemo(() => getCrmSections(locations).filter((section) => {
    if (!user) return false;
    if (section.slug === "rfp-intake") return canOpenRfpIntake(user.role, user.email);
    return (section.slug === "inventory" && user.role === "staff") ||
      canAccess(user.role, (section.slug === "online-orders" ? "orders" : section.slug) as StaffPermission);
  }), [locations, user]);

  async function openRfpIntake() {
    setRfpError("");
    setOpeningRfp(true);
    try {
      const { url } = await erpStaffRequest<{ url: string }>("/api/staff/rfp-intake");
      window.location.assign(url);
    } catch (failure) {
      setRfpError(failure instanceof Error ? failure.message : "Could not open RFP Intake.");
      setOpeningRfp(false);
    }
  }
  const activeSection =
    getCrmSectionBySlug(initialSectionSlug, locations) && sections.some((section) => section.slug === initialSectionSlug)
      ? getCrmSectionBySlug(initialSectionSlug, locations)!
      : sections[0] ?? getCrmSectionBySlug("locations", locations)!;

  useEffect(() => {
    const current = sections.find((section) => section.route === pathname) ||
      (pathname.startsWith("/dashboard/inventory/") && sections.some((section) => section.slug === "inventory") ? true : undefined);
    if (user && pathname.startsWith("/dashboard/") && !current) router.replace("/dashboard");
  }, [pathname, router, sections, user]);

  async function handleLogout() {
    await supabase.auth.signOut();
    router.push("/login");
  }

  if (loading) {
    return (
      <main className="min-h-screen flex items-center justify-center bg-[#f5f0e8]">
        <p className="text-[#5a1f2b]">Loading...</p>
      </main>
    );
  }

  if (error) {
    return (
      <main className="min-h-screen flex items-center justify-center bg-[#f5f0e8]">
        <div className="rounded-2xl bg-white p-8 text-center shadow-sm">
          <h1 className="text-2xl font-semibold text-[#5a1f2b]">
            We couldn&apos;t load your dashboard
          </h1>

          <p className="mt-3 text-sm text-gray-600">{error}</p>

          <button
            onClick={() => router.push("/login")}
            className="mt-6 rounded-lg bg-[#5a1f2b] px-4 py-2 text-sm font-medium text-white hover:bg-[#4a1a28]"
          >
            Back to login
          </button>
        </div>
      </main>
    );
  }

  if (!user) {
    return null;
  }

  return (
    <main className="min-h-screen bg-[#f5f0e8]">
      <header className="border-b border-[#d8c9b5] bg-white">
        <div className="mx-auto flex max-w-7xl flex-col gap-4 px-4 py-5 sm:px-6 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <h1 className="font-serif text-3xl font-bold text-[#5a1f2b]">
              Brasaland CRM
            </h1>

            <p className="mt-1 text-sm text-gray-500">Backoffice · {roleLabels[user.role]}</p>
          </div>

          <div className="flex flex-col gap-3 sm:flex-row">
            {(user.role === "admin" || user.role === "superadmin") && <Link href="/register" className="rounded-lg border border-[#5a1f2b] px-4 py-2 text-center text-sm font-medium text-[#5a1f2b] hover:bg-[#5a1f2b] hover:text-white">Create staff account</Link>}
            {(user.role === "admin" || user.role === "superadmin") && <Link href="/dashboard/staff" className="rounded-lg border border-[#5a1f2b] px-4 py-2 text-center text-sm font-medium text-[#5a1f2b] hover:bg-[#5a1f2b] hover:text-white">Staff directory</Link>}
            <button
              onClick={handleLogout}
              className="w-full rounded-lg border border-[#5a1f2b] px-4 py-2 text-sm font-medium text-[#5a1f2b] hover:bg-[#5a1f2b] hover:text-white sm:w-auto"
            >
              Logout
            </button>
          </div>
        </div>
      </header>

      <section className={`mx-auto px-4 py-6 sm:px-6 sm:py-8 lg:py-10 ${activeSection?.slug === "inventory" ? "max-w-[1700px]" : "max-w-7xl"}`}>
        <div className="mb-8 flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <p className="text-sm text-gray-500">Welcome back</p>

            <h2 className="mt-1 break-all text-3xl font-semibold text-gray-900">
              {user.displayName || user.email}
            </h2>

            <p className="mt-2 max-w-2xl text-sm text-gray-600">
              Browse the CRM from the left rail. Hover or focus each card to
              preview the module, then open the section page when you want to
              work on it.
            </p>
          </div>

          <div className="rounded-2xl bg-white px-5 py-4 shadow-sm">
            <p className="text-xs font-semibold uppercase tracking-[0.2em] text-[#5a1f2b]">
              Current preview
            </p>

            <p className="mt-2 text-lg font-semibold text-gray-900">
              {activeSection.title}
            </p>

            <p className="mt-1 text-sm text-gray-600">
              {activeSection.description}
            </p>
          </div>
        </div>

        <div className={`grid gap-6 ${activeSection?.slug === "inventory" ? "lg:grid-cols-[220px_minmax(0,1fr)]" : "lg:grid-cols-[320px_minmax(0,1fr)]"}`}>
          <aside className="rounded-3xl bg-white p-4 shadow-sm">
            <div className="mb-4 px-2">
              <p className="text-xs font-semibold uppercase tracking-[0.24em] text-[#5a1f2b]">
                CRM navigation
              </p>

              <p className="mt-2 text-sm text-gray-600">
                Each card opens a different module page.
              </p>
            </div>

            <div className="flex flex-col gap-3 lg:block lg:space-y-3">
              {sections.map((section) => {
                const isCurrentRoute =
                  pathname === section.route ||
                  (pathname === "/dashboard" && initialSectionSlug === section.slug);

                return (
                  <Link
                    key={section.slug}
                    href={section.route}
                    prefetch={false}
                    aria-current={isCurrentRoute ? "page" : undefined}
                    className={[
                      "block w-full rounded-2xl border p-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#5a1f2b]",
                      isCurrentRoute
                        ? "border-[#5a1f2b] bg-[#5a1f2b] text-white shadow-md"
                        : "border-[#eadfce] bg-[#fdfaf5] text-gray-900",
                    ].join(" ")}
                  >
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                      <div>
                        <p
                          className={[
                            "text-xs font-semibold uppercase tracking-[0.2em]",
                            isCurrentRoute
                              ? "text-[#f8e9d8]"
                              : "text-[#8c6a52]",
                          ].join(" ")}
                        >
                          {section.slug === "dashboard" ? "00" : String(crmSectionSlugs.indexOf(section.slug)).padStart(2, "0")}
                        </p>

                        <h3 className="mt-2 text-lg font-semibold">
                          {section.title}
                        </h3>
                      </div>

                      <div>
                        <span
                          className={[
                            "inline-flex rounded-full px-2 py-1 text-[11px] font-medium",
                            isCurrentRoute
                              ? "bg-white/15 text-white"
                              : "bg-[#efe2d3] text-[#5a1f2b]",
                          ].join(" ")}
                        >
                          {section.navLabel}
                        </span>
                      </div>
                    </div>

                    <p
                      className={[
                        "mt-3 text-sm",
                        isCurrentRoute
                          ? "text-[#fdf3ea]"
                          : "text-gray-600",
                      ].join(" ")}
                    >
                      {section.description}
                    </p>
                  </Link>
                );
              })}
            </div>
          </aside>

          <div className="space-y-6">
            <section className="rounded-3xl bg-white p-6 shadow-sm lg:p-8">
              <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
                <div className="max-w-2xl">
                  <p className="text-xs font-semibold uppercase tracking-[0.2em] text-[#8c6a52]">
                    {activeSection.navLabel}
                  </p>

                  <h3 className="mt-3 text-3xl font-semibold text-[#5a1f2b]">
                    {activeSection.panelTitle}
                  </h3>

                  <p className="mt-3 text-sm leading-6 text-gray-600">
                    {activeSection.panelDescription}
                  </p>
                </div>

                <div className="flex flex-col gap-3 sm:flex-row lg:flex-col lg:items-stretch">
                  {activeSection.slug === "rfp-intake" ? (
                    <>
                      <button type="button" onClick={openRfpIntake} disabled={openingRfp}
                        className="rounded-xl bg-[#5a1f2b] px-5 py-3 text-sm font-medium text-white hover:bg-[#4a1a28] disabled:opacity-60">
                        {openingRfp ? "Opening RFP Intake…" : activeSection.ctaLabel}
                      </button>
                      {rfpError && <p role="alert" className="text-sm text-red-700">{rfpError}</p>}
                    </>
                  ) : (
                  <Link
                    href={activeSection.slug === "dashboard" ? "/dashboard/business-intelligence" : activeSection.slug === "candidates" ? `${activeSection.route}#staff-requirements` : activeSection.route}
                    className="rounded-xl bg-[#5a1f2b] px-5 py-3 text-center text-sm font-medium text-white transition hover:bg-[#4a1a28] sm:flex-1 lg:flex-none"
                  >
                    {activeSection.ctaLabel}
                  </Link>
                  )}


                </div>
              </div>
            </section>

            {["dashboard", "rfp-intake"].includes(activeSection.slug) ? null :
             activeSection?.slug === "suppliers" ? <SuppliersWorkspace canManage={["admin", "superadmin"].includes(user.role)} /> :
             activeSection?.slug === "customers" ? <CustomersWorkspace canArchive={["admin", "superadmin"].includes(user.role)} /> :
             activeSection?.slug === "locations" ? <LocationsWorkspace locations={locations} /> :
             activeSection?.slug === "inventory" ? <InventoryWorkspace role={user.role} restaurants={locations} /> :
             activeSection?.slug === "orders" ? <OrdersWorkspace /> :
             activeSection?.slug === "brasapuntos" ? <IntakeHub view="members" /> :
             activeSection?.slug === "knowledge" ? <KnowledgeAssistant embedded /> :
             activeSection?.slug === "reservations" ? <IntakeHub view="reservations" /> :
             activeSection?.slug === "online-orders" ? <IntakeHub view="orders" /> :
             activeSection?.slug === "candidates" ? <>
               <CandidatesFrame />
               <StaffRequirements locations={locations} />
               <PayrollRotaWorkspace locations={locations} />
             </> : <>
            {activeSection.metrics.length > 0 && <section className="grid gap-4 md:grid-cols-3">
              {activeSection.metrics.map((metric) => (
                <article
                  key={metric.label}
                  className="rounded-2xl bg-white p-5 shadow-sm"
                >
                  <p className="text-sm text-gray-500">{metric.label}</p>

                  <p className="mt-3 text-3xl font-semibold text-gray-900">
                    {metric.value}
                  </p>
                </article>
              ))}
            </section>}

            <section className="rounded-3xl bg-white p-6 shadow-sm lg:p-8">
              <div className="flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
                <div>
                  <p className="text-xs font-semibold uppercase tracking-[0.2em] text-[#8c6a52]">
                    Module data
                  </p>

                  <h4 className="mt-2 text-2xl font-semibold text-gray-900">
                    {activeSection.recordsTitle}
                  </h4>
                </div>

                <p className="text-sm text-gray-500">Live database records</p>
              </div>

              {activeSection.records.length > 0 ? <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                {activeSection.records.map((record) => (
                  <article
                    key={`${activeSection.slug}-${record.name}`}
                    className="rounded-2xl bg-[#f5f0e8] p-5"
                  >
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                      <h5 className="text-lg font-semibold text-[#5a1f2b]">
                        {record.name}
                      </h5>

                      {record.status && <span className="rounded-full bg-white px-3 py-1 text-xs font-medium text-[#5a1f2b]">{record.status}</span>}
                    </div>

                    <p className="mt-3 text-sm leading-6 text-gray-600">
                      {record.meta}
                    </p>
                  </article>
                ))}
              </div> : <p className="mt-6 rounded-xl bg-[#f5f0e8] p-5 text-sm text-gray-600">
                {activeSection.slug === "locations" ? "No locations are currently stored in the database." : "No live database records are connected to this module yet."}
              </p>}
            </section>
            </>}
          </div>
        </div>
      </section>
    </main>
  );
}
