import {
  AlertTriangle,
  Archive,
  BarChart3,
  BookUser,
  Brain,
  Building2,
  ClipboardCheck,
  Syringe,
  ClipboardList,
  Download,
  CreditCard,
  FileBarChart,
  FileClock,
  FileText,
  FlaskConical,
  House,
  KeyRound,
  Landmark,
  LayoutDashboard,
  ListChecks,
  Mail,
  MessageCircleHeart,
  MessageSquare,
  MessageSquareText,
  MessagesSquare,
  Network,
  PackagePlus,
  Layers,
  Palette,
  Pill,
  PlugZap,
  Settings,
  Share2,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  UserRoundCheck,
  Users,
  UsersRound,
} from "lucide-react";
import type { ComponentType } from "react";

export interface NavItem {
  label: string;
  /** Absent when this item is purely an expandable group trigger (has `children`). */
  to?: string;
  icon: ComponentType<{ className?: string }>;
  /** Fully disabled/greyed "Soon" treatment — never clickable, never expandable. */
  soon?: boolean;
  /** One level of nested, always-navigable sub-items (expandable accordion group). */
  children?: NavItem[];
  /** An expandable group that starts open. */
  defaultOpen?: boolean;
  /** Stay highlighted on deeper routes too (e.g. /clinical/triage/:id). */
  matchPrefix?: boolean;
  /** Other route prefixes that should highlight this item. */
  alsoActiveFor?: string[];
  /** Shown only to people holding this permission, or any one of these
   * (backend apps/accounts/catalogue.py; enforced by apps/accounts/module_access.py). */
  permission?: string | readonly string[];
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

// Nav structure matches mockups/citramac_SUPER-ADMIN.html exactly — docs/03-DESIGN-SYSTEM.md §3.5.
export const SUPER_ADMIN_NAV: NavGroup[] = [
  {
    label: "Platform",
    items: [
      { label: "Platform Dashboard", to: "/super-admin", icon: LayoutDashboard },
      { label: "Organizations", to: "/super-admin/organizations", icon: Building2 },
      { label: "Branches & Departments", to: "/super-admin/branches", icon: Landmark },
      { label: "Subscriptions", to: "/super-admin/subscriptions", icon: CreditCard },
      { label: "Data Lifecycle", to: "/super-admin/data-lifecycle", icon: Archive },
      { label: "Email Settings", to: "/super-admin/email-settings", icon: Mail },
      { label: "SMS Settings", to: "/super-admin/sms-settings", icon: MessageSquare },
      { label: "AI Settings", to: "/super-admin/ai-settings", icon: Sparkles },
      { label: "DHA / SHA Integration", to: "/super-admin/hie-settings", icon: PlugZap },
      { label: "Theme & Colors", to: "/super-admin/theme", icon: Palette },
      { label: "Service Catalogue", to: "/super-admin/service-catalogue", icon: ListChecks },
      { label: "User Feedback", to: "/super-admin/feedback", icon: MessageSquareText },
    ],
  },
  {
    label: "Governance",
    items: [
      { label: "Platform Roles & Team", to: "/super-admin/roles", icon: ShieldCheck },
      { label: "Audit Log", to: "/super-admin/audit-log", icon: ClipboardList },
      { label: "Security Dashboard", to: "/super-admin/security-dashboard", icon: ShieldCheck },
      { label: "Security Policies", to: "/super-admin/security-policies", icon: KeyRound },
      { label: "Tenant Security", to: "/super-admin/tenant-security", icon: Building2 },
      { label: "Security Audit Logs", to: "/super-admin/security-audit-logs", icon: FileClock },
      { label: "Security Alerts", to: "/super-admin/security-alerts", icon: AlertTriangle },
    ],
  },
  {
    label: "Data Protection",
    items: [
      { label: "Breach Incidents", to: "/super-admin/breach-incidents", icon: ShieldAlert },
      { label: "Support Access", to: "/super-admin/support-access", icon: KeyRound },
      { label: "Tenant Compliance", to: "/super-admin/tenant-compliance", icon: ClipboardCheck },
      { label: "Platform DPO & Warranty", to: "/super-admin/platform-compliance", icon: Landmark },
    ],
  },
];

// Matches mockups/citramac_ORG-admin.html — docs/03-DESIGN-SYSTEM.md §3.5.
export const ORG_ADMIN_NAV: NavGroup[] = [
  {
    label: "Facility",
    items: [
      { label: "Org Dashboard", to: "/org-admin", icon: LayoutDashboard },
      { label: "Ward & Bed Management", to: "/org-admin/wards", icon: Building2 },
      { label: "Branches & Departments", to: "/org-admin/branches", icon: Network },
      { label: "Staff / MHP Team", to: "/org-admin/staff", icon: Users },
      { label: "Branch Settings", to: "/org-admin/branch-settings", icon: Settings },
      { label: "Roles & Permissions", to: "/org-admin/roles", icon: ShieldCheck },
      { label: "Subscription", to: "/org-admin/subscription", icon: CreditCard },
      { label: "Service Tariff", to: "/org-admin/service-tariff", icon: Landmark },
      { label: "Consent Wording", to: "/org-admin/consent-wording", icon: FileText },
      {
        label: "Clinical Assessments",
        to: "/org-admin/clinical-assessments",
        icon: ClipboardCheck,
      },
    ],
  },
  {
    label: "Pharmacy",
    items: [
      { label: "Pharmacy Stock", to: "/org-admin/pharmacy/stock", icon: PackagePlus },
      { label: "Controlled Medicines", to: "/org-admin/pharmacy/controlled", icon: ShieldCheck },
      { label: "Medicine Ingredients", to: "/org-admin/pharmacy/ingredients", icon: Layers },
    ],
  },
  {
    label: "Reports",
    items: [{ label: "MOH Reports", to: "/org-admin/reports/moh", icon: FileBarChart }],
  },
  {
    label: "Governance",
    items: [
      { label: "Audit Log", to: "/org-admin/audit-log", icon: ClipboardList },
      { label: "Download Requests", to: "/org-admin/download-requests", icon: Download },
      { label: "Data Requests", to: "/org-admin/data-requests", icon: Trash2 },
      { label: "Data Protection", to: "/org-admin/data-protection", icon: ClipboardCheck },
      { label: "Breach Incidents", to: "/org-admin/breach-incidents", icon: ShieldAlert },
      { label: "Support Access", to: "/org-admin/support-access", icon: KeyRound },
      { label: "Data Retention & Archive", to: "/org-admin/data-retention", icon: Archive },
    ],
  },
];

// The Auditor role has no portal of its own: it gets the Org Admin shell with
// the audit log as its only screen.
export const AUDITOR_NAV: NavGroup[] = [
  {
    label: "Governance",
    items: [{ label: "Audit Log", to: "/org-admin/audit-log", icon: ClipboardList }],
  },
];

// docs/15-CLINICAL-WORKSPACE-V3.md §1.1 — the owner-approved grouped clinical
// sidebar (mockups/citramac_clinical_workspace.html), item for item and in
// order. Every group starts collapsed and opens when the current route is
// inside it. Client History, Clinical Review, Attachments,
// and MHP sessions keep their routes without sidebar entries. The Audit log is
// deliberately absent here: it is an Org Admin / Auditor screen (ORG_ADMIN_NAV).
// Module permissions (owner's decision of 2026-12-03): each item opens only to
// the people whose roles carry its permission — a Pharmacist sees the pharmacy only.
const CLINICAL = "clinical.care.record";
const REGISTRATION = "records.registration";
const PHARMACY = "pharmacy.dispense";
const LAB = ["laboratory.results.validate", "laboratory.results.unvalidated.view"];
const FINANCE = "finance.manage";
const DOCUMENTS = [
  CLINICAL,
  "documents.administrative",
  "documents.financial",
  "documents.release",
];

export const CLINICAL_NAV: NavGroup[] = [
  {
    label: "",
    items: [
      { label: "Dashboard", to: "/clinical", icon: LayoutDashboard, permission: CLINICAL },
      {
        label: "My Caseload",
        to: "/clinical/caseload",
        icon: UserRoundCheck,
        permission: CLINICAL,
      },
      {
        label: "Client Registry",
        to: "/clinical/registry",
        icon: BookUser,
        permission: [REGISTRATION, CLINICAL],
      },
      {
        label: "Psychiatry",
        to: "/clinical/psychiatry",
        icon: Brain,
        matchPrefix: true,
        permission: CLINICAL,
      },
      {
        label: "Psychotherapy",
        icon: MessagesSquare,
        children: [
          {
            label: "Individual Psychotherapy",
            to: "/clinical/psychotherapy/individual",
            matchPrefix: true,
            icon: MessageCircleHeart,
            permission: "clinical.psychotherapy.deliver",
          },
          {
            label: "Family Psychotherapy",
            to: "/clinical/psychotherapy/family",
            icon: House,
            permission: "clinical.psychotherapy.deliver",
          },
          // Every clinical member of staff runs group sessions; only the "Group
          // psychotherapy" category needs the deliver permission (server-checked).
          {
            label: "Group Psychotherapy",
            to: "/clinical/psychotherapy/group",
            icon: UsersRound,
            permission: CLINICAL,
          },
        ],
      },
      {
        label: "Pharmacy & medication",
        icon: Pill,
        children: [
          {
            label: "Medication orders & review",
            to: "/clinical/pharmacy",
            icon: Pill,
            permission: [CLINICAL, PHARMACY],
          },
          {
            label: "Depot injections due",
            to: "/clinical/pharmacy/depots",
            icon: Syringe,
            permission: CLINICAL,
          },
          {
            label: "Ward stock requests",
            to: "/clinical/pharmacy/requests",
            icon: PackagePlus,
            permission: [CLINICAL, PHARMACY],
          },
          {
            label: "Stock & receiving",
            to: "/clinical/pharmacy/stock",
            icon: PackagePlus,
            permission: PHARMACY,
          },
          {
            label: "Controlled medicines",
            to: "/clinical/pharmacy/controlled",
            icon: ShieldCheck,
            permission: PHARMACY,
          },
          {
            label: "Medicine ingredients",
            to: "/clinical/pharmacy/ingredients",
            icon: Layers,
            permission: PHARMACY,
          },
          {
            label: "Medication administration",
            to: "/clinical/ipd/nursing",
            icon: ClipboardCheck,
            permission: CLINICAL,
          },
        ],
      },
      {
        label: "Laboratory",
        to: "/clinical/lims",
        icon: FlaskConical,
        permission: [CLINICAL, ...LAB],
      },
      { label: "Referrals", to: "/clinical/referrals", icon: Share2, permission: CLINICAL },
      {
        label: "Supervision requests",
        to: "/clinical/mhp/supervision",
        icon: ShieldCheck,
        permission: [CLINICAL, "clinical.supervision.manage"],
      },
      {
        label: "Reports & analytics",
        icon: BarChart3,
        children: [
          {
            label: "Clinical Report",
            to: "/clinical/reports/clinical",
            icon: FileBarChart,
            permission: CLINICAL,
          },
          {
            label: "Operational overview",
            to: "/clinical/reports",
            icon: FileBarChart,
            permission: CLINICAL,
          },
          {
            label: "MOH reports",
            to: "/clinical/reports/moh",
            icon: FileBarChart,
            permission: "reports.moh.compile",
          },
          {
            label: "NACADA report",
            to: "/clinical/mhp/nacada",
            icon: FileBarChart,
            permission: [CLINICAL, "reports.nacada.send"],
          },
        ],
      },
      {
        label: "Documents",
        to: "/clinical/documents",
        icon: FileText,
        matchPrefix: true,
        permission: DOCUMENTS,
      },
      {
        label: "Billing",
        to: "/clinical/billing",
        icon: CreditCard,
        permission: [FINANCE, CLINICAL],
      },
    ],
  },
];

/**
 * The nav without the items the person's permissions don't open. Hiding a menu
 * is convenience only — the server refuses the action either way.
 */
export function holdsAny(
  permission: string | readonly string[] | undefined,
  held: readonly string[] | undefined,
  orgAdmin = false,
) {
  if (!permission || orgAdmin) return true;
  const wanted: readonly string[] = typeof permission === "string" ? [permission] : permission;
  return wanted.some((codename) => (held ?? []).includes(codename));
}

/** Org Admin keeps the access it has always had; the server never refuses it a module. */
export function navForPermissions(
  groups: NavGroup[],
  held: readonly string[] | undefined,
  orgAdmin = false,
) {
  const allowed = (item: NavItem) => holdsAny(item.permission, held, orgAdmin);
  return groups.map((group) => ({
    ...group,
    items: group.items
      .filter(allowed)
      .map((item) => (item.children ? { ...item, children: item.children.filter(allowed) } : item))
      // A group whose every child is hidden is hidden too.
      .filter((item) => !item.children || item.children.length > 0),
  }));
}

/** The first page in the nav the person may open: where the workspace lands
 * when the Dashboard isn't theirs (a Pharmacist lands on the pharmacy). */
export function firstAllowedPath(groups: NavGroup[]): string | null {
  for (const group of groups) {
    for (const item of group.items) {
      if (item.to) return item.to;
      const child = item.children?.find((c) => c.to);
      if (child?.to) return child.to;
    }
  }
  return null;
}
