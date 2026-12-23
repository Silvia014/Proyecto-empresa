export const SUPERADMIN_EMAIL = "roldansilvi@gmail.com";

export const STAFF_ROLES = [
  "superadmin",
  "admin",
  "manager_hr",
  "marketing",
  "economato",
  "chef",
  "staff",
] as const;

export type StaffRole = (typeof STAFF_ROLES)[number];
export type StaffPermission =
  | "dashboard"
  | "suppliers"
  | "locations"
  | "customers"
  | "orders"
  | "reservations"
  | "candidates"
  | "inventory"
  | "hr"
  | "brasapuntos"
  | "profile"
  | "knowledge";

const rolePermissions: Record<StaffRole, StaffPermission[]> = {
  superadmin: ["dashboard", "suppliers", "locations", "customers", "orders", "reservations", "candidates", "inventory", "hr", "brasapuntos", "profile", "knowledge"],
  admin: ["dashboard", "suppliers", "locations", "customers", "orders", "reservations", "candidates", "inventory", "hr", "brasapuntos", "profile", "knowledge"],
  manager_hr: ["suppliers", "locations", "customers", "candidates", "inventory", "hr", "profile", "knowledge"],
  marketing: ["locations", "customers", "suppliers", "profile", "knowledge"],
  economato: ["locations", "suppliers", "orders", "inventory", "profile", "knowledge"],
  chef: ["suppliers", "locations", "customers", "orders", "reservations", "inventory", "brasapuntos", "profile", "knowledge"],
  staff: ["locations", "customers", "orders", "reservations", "brasapuntos", "profile", "knowledge"],
};

export function isStaffRole(value: unknown): value is StaffRole {
  return typeof value === "string" && STAFF_ROLES.includes(value as StaffRole);
}

export function canAccess(role: StaffRole, permission: StaffPermission) {
  return rolePermissions[role].includes(permission);
}

export function creatableRoles(role: StaffRole): StaffRole[] {
  return role === "superadmin"
    ? STAFF_ROLES.filter((item) => item !== "superadmin")
    : role === "admin"
      ? STAFF_ROLES.filter((item) => item !== "superadmin")
      : [];
}

export const roleLabels: Record<StaffRole, string> = {
  superadmin: "Superadmin",
  admin: "Admin (CEO / CTO)",
  manager_hr: "Manager HR",
  marketing: "Marketing",
  economato: "Economato",
  chef: "Chef",
  staff: "Staff",
};

export function canOpenRfpIntake(role: StaffRole, email?: string): boolean {
  return role === "superadmin" && email?.trim().toLowerCase() === SUPERADMIN_EMAIL;
}
