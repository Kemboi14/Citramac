import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toLocalInput } from "../../lib/dates";
import { InviteEmailPill } from "../../components/InviteEmailPill";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import PhoneInput, { phoneProblem } from "../../components/PhoneInput";
import { DocumentActions } from "../../components/DocumentActions";
import { RowActionsMenu, type RowAction } from "../../components/RowActionsMenu";
import {
  BadgeCheck,
  IdCard,
  KeyRound,
  LockOpen,
  Pencil,
  Send,
  ShieldCheck,
  UserCheck,
  UserCog,
  UserPlus,
  UserX,
} from "lucide-react";
import { useAuth } from "../../auth/useAuth";
import { ApiError } from "../../lib/apiClient";
import { listBranches, type Branch } from "../../lib/branchesApi";
import { listDepartments, type Department } from "../../lib/departmentsApi";
import {
  deactivateStaff,
  inviteStaff,
  listRoles,
  listStaff,
  resendStaffInvite,
  resetStaffCredentials,
  toggleStaffDuty,
  unlockStaff,
  updateStaff,
  type Role,
  type Staff,
} from "../../lib/governanceApi";
import { Drawer } from "../../components/Drawer";
import { SaveButton } from "../../components/SaveButton";
import { Pager, usePaged } from "../../components/Pager";
import { ResponsiveTable, type ResponsiveTableColumn } from "../../components/ResponsiveTable";
import { PractitionerCredentialDrawer } from "./PractitionerCredentialDrawer";
import { ProfessionalProfileReviewDrawer } from "./ProfessionalProfileReviewDrawer";
import { StatusPill } from "../care/shared/ui";
import { STATUS_LABEL, STATUS_TONE } from "../../lib/professionalProfileApi";
import {
  assignmentsFromRows,
  coveredBranches,
  rowsFromAssignments,
  StaffAssignmentsEditor,
  type AssignmentRow,
} from "./StaffAssignmentsEditor";
import { describeFilters, STATUS_FILTERS, staffStatusKeys, type StaffFilters } from "./staffList";

const FIELD_CLASS =
  "rounded-sm border border-surface-border bg-surface-card px-3 py-2 text-sm text-ink-900 outline-none transition-colors duration-150 focus:border-brand-green";
const LABEL_CLASS = "flex flex-col gap-1.5 text-sm font-medium text-ink-700";
const BUTTON_CLASS =
  "rounded-md bg-brand-green px-4 py-2 text-sm font-semibold text-on-primary shadow-sm hover:bg-brand-green-dark active:scale-[0.98] disabled:opacity-60 disabled:active:scale-100 transition-all duration-150";
const CARD_CLASS = "rounded-lg border border-surface-border bg-surface-card p-6 shadow-sm";

const ACCESS_STATUS_TINT: Record<string, string> = {
  not_started: "bg-status-amber-tint text-status-amber",
  active: "bg-brand-green-tint text-brand-green-dark",
  expired: "bg-status-red-tint text-status-red",
};
const ACCESS_STATUS_LABEL: Record<string, string> = {
  not_started: "Access not started",
  active: "Access time-limited",
  expired: "Access expired",
};

const NACADA_BADGE: Record<string, { label: string; tint: string }> = {
  EXPIRED: { label: "NACADA expired", tint: "bg-status-red-tint text-status-red" },
  EXPIRING: { label: "NACADA expiring", tint: "bg-status-amber-tint text-status-amber" },
  UNVERIFIED: { label: "NACADA unverified", tint: "bg-status-amber-tint text-status-amber" },
  VALID: { label: "NACADA", tint: "bg-brand-green-tint text-brand-green-dark" },
};

const EMPTY_INVITE = {
  email: "",
  first_name: "",
  last_name: "",
  staff_id: "",
  primary_branch: "",
  department: "",
  limited: false,
  access_starts_at: "",
  access_ends_at: "",
};

const EMPTY_FILTERS: StaffFilters = {
  search: "",
  role: "",
  branch: "",
  department: "",
  duty: "",
  status: "",
};

interface AccessEditState {
  primary_branch: string;
  department: string;
  /** False = unlimited (no access window); true = time-limited. */
  limited: boolean;
  access_starts_at: string;
  access_ends_at: string;
}

function toDatetimeLocalInput(value: string | null) {
  return value ? toLocalInput(new Date(value)) : "";
}

/** A datetime-local value (browser time) as an ISO instant the server reads correctly. */
function toInstant(value: string) {
  return value ? new Date(value).toISOString() : "";
}

/**
 * Org Admin's staff roster — doctors, nurses, therapists, supervisors.
 * citramac_ORG-admin.html "Staff / MHP Team".
 */
export function StaffTeamPage() {
  const { accessToken } = useAuth();
  const [staff, setStaff] = useState<Staff[]>([]);
  const [roles, setRoles] = useState<Role[]>([]);
  const [branches, setBranches] = useState<Branch[]>([]);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [resendingId, setResendingId] = useState<string | null>(null);
  const [unlockingId, setUnlockingId] = useState<string | null>(null);
  const [activatingId, setActivatingId] = useState<string | null>(null);
  const [resettingId, setResettingId] = useState<string | null>(null);

  // Links from notifications and the setup checklist:
  // ?credential=<user id> opens that person's professional profile;
  // ?credential_status=SUBMITTED|DRAFT filters the roster to match.
  const [searchParams, setSearchParams] = useSearchParams();
  const [filters, setFilters] = useState<StaffFilters>(() => {
    const wanted = searchParams.get("credential_status");
    const status =
      wanted === "SUBMITTED" ? "profile_submitted" : wanted === "DRAFT" ? "profile_incomplete" : "";
    return { ...EMPTY_FILTERS, status };
  });
  const [profileUserId, setProfileUserId] = useState<string | null>(() =>
    searchParams.get("credential"),
  );
  const [showInviteForm, setShowInviteForm] = useState(false);
  const [inviteForm, setInviteForm] = useState(EMPTY_INVITE);
  const [inviteRows, setInviteRows] = useState<AssignmentRow[]>([{ role: "", branch: "" }]);
  const [accessRows, setAccessRows] = useState<AssignmentRow[]>([]);
  const [inviteError, setInviteError] = useState<string | null>(null);

  const [accessDrawer, setAccessDrawer] = useState<{ open: boolean; staff: Staff | null }>({
    open: false,
    staff: null,
  });
  const [accessForm, setAccessForm] = useState<AccessEditState>({
    primary_branch: "",
    department: "",
    limited: false,
    access_starts_at: "",
    access_ends_at: "",
  });
  const [accessError, setAccessError] = useState<string | null>(null);
  const [credentialStaff, setCredentialStaff] = useState<Staff | null>(null);
  const [pendingAction, setPendingAction] = useState<{
    kind: "reset" | "deactivate" | "activate" | "unlock" | "resend";
    staff: Staff;
  } | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [editStaff, setEditStaff] = useState<Staff | null>(null);
  const [editForm, setEditForm] = useState({ first_name: "", last_name: "", email: "", phone: "" });
  const [editError, setEditError] = useState<string | null>(null);
  const closeProfileDrawer = () => {
    setProfileUserId(null);
    if (searchParams.has("credential")) {
      const next = new URLSearchParams(searchParams);
      next.delete("credential");
      setSearchParams(next, { replace: true });
    }
  };

  const refreshStaff = async () => {
    if (!accessToken) return;
    const res = await listStaff(accessToken);
    setStaff(res.results);
  };

  useEffect(() => {
    if (!accessToken) return;
    void Promise.resolve().then(() => {
      setError(null);
      return Promise.all([
        listStaff(accessToken),
        listRoles(accessToken),
        listBranches(accessToken),
        listDepartments(accessToken),
      ])
        .then(([staffRes, roleRes, branchRes, deptRes]) => {
          setStaff(staffRes.results);
          setRoles(roleRes.filter((r) => r.is_active));
          setBranches(branchRes.results);
          setDepartments(deptRes.results);
        })
        .catch((err) => setError(err instanceof ApiError ? err.message : "Couldn't load staff."))
        .finally(() => setLoading(false));
    });
  }, [accessToken]);

  const submitInvite = async (event: React.FormEvent) => {
    event.preventDefault();
    const assignments = assignmentsFromRows(inviteRows);
    if (!accessToken || assignments.length === 0) return;
    setInviteError(null);
    setBusy(true);
    try {
      await inviteStaff(accessToken, {
        email: inviteForm.email,
        first_name: inviteForm.first_name,
        last_name: inviteForm.last_name,
        staff_id: inviteForm.staff_id || undefined,
        assignments,
        primary_branch: inviteForm.primary_branch || undefined,
        department: inviteForm.department || undefined,
        access_starts_at: inviteForm.limited
          ? toInstant(inviteForm.access_starts_at) || undefined
          : undefined,
        access_ends_at: inviteForm.limited
          ? toInstant(inviteForm.access_ends_at) || undefined
          : undefined,
      });
      setInviteForm(EMPTY_INVITE);
      setInviteRows([{ role: "", branch: "" }]);
      setShowInviteForm(false);
      await refreshStaff();
    } catch (err) {
      setInviteError(err instanceof ApiError ? err.message : "Couldn't invite this staff member.");
    } finally {
      setBusy(false);
    }
  };

  const openAccessDrawer = (s: Staff) => {
    setAccessError(null);
    setAccessForm({
      primary_branch: s.primary_branch ?? "",
      department: s.department ?? "",
      limited: Boolean(s.access_starts_at || s.access_ends_at),
      access_starts_at: toDatetimeLocalInput(s.access_starts_at),
      access_ends_at: toDatetimeLocalInput(s.access_ends_at),
    });
    setAccessRows(
      s.assignments.length
        ? rowsFromAssignments(s.assignments)
        : s.roles.map((role) => ({ role: String(role), branch: "" })),
    );
    setAccessDrawer({ open: true, staff: s });
  };

  const saveAccessDrawer = async () => {
    if (!accessToken || !accessDrawer.staff) return;
    setAccessError(null);
    try {
      const updated = await updateStaff(accessToken, accessDrawer.staff.id, {
        assignments: assignmentsFromRows(accessRows),
        primary_branch: accessForm.primary_branch || null,
        department: accessForm.department || null,
        access_starts_at: accessForm.limited
          ? toInstant(accessForm.access_starts_at) || null
          : null,
        access_ends_at: accessForm.limited ? toInstant(accessForm.access_ends_at) || null : null,
      });
      setStaff((prev) => prev.map((row) => (row.id === updated.id ? updated : row)));
      setAccessDrawer({ open: false, staff: null });
    } catch (err) {
      setAccessError(
        err instanceof ApiError ? err.message : "Couldn't update this staff member's assignment.",
      );
      throw err;
    }
  };

  const openEditDetails = (s: Staff) => {
    setEditError(null);
    setEditForm({
      first_name: s.first_name,
      last_name: s.last_name,
      email: s.email,
      phone: s.phone ?? "",
    });
    setEditStaff(s);
  };

  const editEmailChanged =
    !!editStaff && editForm.email.trim().toLowerCase() !== editStaff.email.trim().toLowerCase();

  const saveEditDetails = async () => {
    if (!accessToken || !editStaff) return;
    setEditError(null);
    const phoneError = editForm.phone ? phoneProblem(editForm.phone) : null;
    if (!editForm.first_name.trim() || !editForm.last_name.trim() || !editForm.email.trim()) {
      setEditError("First name, last name and email are required.");
      throw new Error("invalid");
    }
    if (phoneError) {
      setEditError(phoneError);
      throw new Error("invalid");
    }
    try {
      const updated = await updateStaff(accessToken, editStaff.id, {
        first_name: editForm.first_name.trim(),
        last_name: editForm.last_name.trim(),
        email: editForm.email.trim(),
        phone: editForm.phone,
      });
      setStaff((prev) => prev.map((row) => (row.id === updated.id ? updated : row)));
      if (editEmailChanged) {
        setNotice(
          `${updated.first_name} ${updated.last_name} has been signed out. An invitation was sent to ${updated.email}.`,
        );
      }
      setEditStaff(null);
    } catch (err) {
      const fieldMessage =
        err instanceof ApiError
          ? Object.values(err.fields ?? {})
              .flat()
              .find((m): m is string => typeof m === "string")
          : undefined;
      setEditError(
        fieldMessage ?? (err instanceof ApiError ? err.message : "Couldn't save these details."),
      );
      throw err;
    }
  };

  const handleActivate = async (s: Staff) => {
    if (!accessToken) return;
    setError(null);
    setActivatingId(s.id);
    try {
      const updated = await updateStaff(accessToken, s.id, { is_active: true });
      setStaff((prev) => prev.map((row) => (row.id === s.id ? updated : row)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't reactivate this account.");
    } finally {
      setActivatingId(null);
    }
  };

  const handleResetCredentials = async (s: Staff) => {
    if (!accessToken) return;
    setError(null);
    setNotice(null);
    setResettingId(s.id);
    try {
      await resetStaffCredentials(accessToken, s.id);
      setNotice(`A password reset code has been emailed to ${s.email}.`);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Couldn't reset this account's credentials.",
      );
    } finally {
      setResettingId(null);
    }
  };

  const handleToggleDuty = async (id: string) => {
    if (!accessToken) return;
    setError(null);
    try {
      const updated = await toggleStaffDuty(accessToken, id);
      setStaff((prev) => prev.map((s) => (s.id === id ? updated : s)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't update duty status.");
    }
  };

  const handleResendInvite = async (s: Staff) => {
    if (!accessToken) return;
    setError(null);
    setNotice(null);
    setResendingId(s.id);
    try {
      const updated = await resendStaffInvite(accessToken, s.id);
      setStaff((prev) => prev.map((row) => (row.id === s.id ? updated : row)));
      setNotice(`A new invite email to ${s.email} is queued. Its status shows on their row.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't resend the invite.");
    } finally {
      setResendingId(null);
    }
  };

  const handleUnlock = async (s: Staff) => {
    if (!accessToken) return;
    setError(null);
    setNotice(null);
    setUnlockingId(s.id);
    try {
      const updated = await unlockStaff(accessToken, s.id);
      setStaff((prev) => prev.map((row) => (row.id === s.id ? updated : row)));
      setNotice(`${s.first_name} ${s.last_name}'s account has been unlocked.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't unlock this account.");
    } finally {
      setUnlockingId(null);
    }
  };

  const handleDeactivate = async (id: string) => {
    if (!accessToken) return;
    setError(null);
    setBusy(true);
    try {
      await deactivateStaff(accessToken, id);
      await refreshStaff();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't deactivate this staff member.");
    } finally {
      setBusy(false);
    }
  };

  const visibleStaff = useMemo(() => {
    const search = filters.search.trim().toLowerCase();
    return staff.filter((s) => {
      if (
        search &&
        ![s.first_name, s.last_name, s.email, s.staff_id].join(" ").toLowerCase().includes(search)
      )
        return false;
      if (filters.role && !s.role_names.includes(filters.role)) return false;
      if (filters.branch) {
        const atBranch =
          s.assignments.length > 0
            ? s.assignments.some((a) => a.branch === null || a.branch === filters.branch)
            : s.branch_access.includes(filters.branch) || s.primary_branch === filters.branch;
        if (!atBranch) return false;
      }
      if (filters.department && s.department !== filters.department) return false;
      if (filters.duty === "on" && !s.is_on_duty) return false;
      if (filters.duty === "off" && s.is_on_duty) return false;
      if (filters.status && !staffStatusKeys(s).includes(filters.status)) return false;
      return true;
    });
  }, [staff, filters]);
  const { rows: staffPageRows, pager: staffPager } = usePaged(visibleStaff);

  const filtersActive = Object.values(filters).some(Boolean);
  const setFilter = (patch: Partial<StaffFilters>) => setFilters((f) => ({ ...f, ...patch }));

  const branchOptionsFor = (rows: AssignmentRow[]) => {
    const covered = coveredBranches(rows, roles);
    return covered === null ? branches : branches.filter((b) => covered.has(b.id));
  };

  const initials = (s: Staff) => `${s.first_name.charAt(0)}${s.last_name.charAt(0)}`.toUpperCase();

  const staffColumns: ResponsiveTableColumn<Staff>[] = [
    {
      key: "member",
      header: "Staff Member",
      cardTitle: true,
      cell: (s) => (
        <div className="flex items-center gap-3">
          <span className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-md bg-brand-green-tint text-xs font-bold text-brand-green-dark">
            {initials(s)}
          </span>
          <div>
            <div className="font-medium text-ink-900">
              {s.first_name} {s.last_name}
            </div>
            <div className="text-xs text-ink-500">{s.email}</div>
          </div>
        </div>
      ),
    },
    {
      key: "roles",
      header: "Role(s)",
      cell: (s) => s.role_names.join(", ") || "—",
    },
    {
      key: "branch",
      header: "Branches / Department",
      cell: (s) => (
        <div>
          {s.assignments.length > 0 ? (
            <ul>
              {s.assignments.map((a) => (
                <li key={a.id ?? `${a.role}-${a.branch}`}>
                  {a.role_name}{" "}
                  <span className="text-ink-500">· {a.branch_name ?? "All branches"}</span>
                </li>
              ))}
            </ul>
          ) : (
            <div>{s.primary_branch_name ?? "—"}</div>
          )}
          {s.department_name && <div className="text-xs text-ink-500">{s.department_name}</div>}
        </div>
      ),
    },
    {
      key: "duty",
      header: "Duty Status",
      cell: (s) => (
        <button
          type="button"
          onClick={() => handleToggleDuty(s.id)}
          className={`rounded-sm px-2 py-0.5 text-xs font-semibold ${
            s.is_on_duty
              ? "bg-brand-green-tint text-brand-green-dark"
              : "bg-surface-bg text-ink-500"
          }`}
        >
          {s.is_on_duty ? "On Duty" : "Off Duty"}
        </button>
      ),
    },
    {
      key: "status",
      header: "Status",
      cardBadge: true,
      cell: (s) => (
        <div className="flex flex-wrap items-center gap-1.5">
          <span
            className={`rounded-sm px-2 py-0.5 text-xs font-semibold ${
              s.is_active
                ? "bg-brand-green-tint text-brand-green-dark"
                : "bg-status-red-tint text-status-red"
            }`}
          >
            {s.is_active ? "Active" : "Inactive"}
          </span>
          {s.is_locked && (
            <span className="rounded-sm bg-status-red-tint px-2 py-0.5 text-xs font-semibold text-status-red">
              Locked
            </span>
          )}
          {s.access_status && (
            <span
              className={`rounded-sm px-2 py-0.5 text-xs font-semibold ${ACCESS_STATUS_TINT[s.access_status]}`}
            >
              {ACCESS_STATUS_LABEL[s.access_status]}
            </span>
          )}
          <InviteEmailPill invite={s.invite_email} />
          {s.nacada_status && (
            <span
              className={`rounded-sm px-2 py-0.5 text-xs font-semibold ${NACADA_BADGE[s.nacada_status].tint}`}
            >
              {NACADA_BADGE[s.nacada_status].label}
            </span>
          )}
          {s.professional_profile?.status && s.professional_profile.status !== "VERIFIED" && (
            <StatusPill tone={STATUS_TONE[s.professional_profile.status]}>
              Profile: {STATUS_LABEL[s.professional_profile.status]}
            </StatusPill>
          )}
          {s.professional_profile?.licence_status === "EXPIRED" && (
            <StatusPill tone="danger">Licence expired</StatusPill>
          )}
          {s.professional_profile?.licence_status === "EXPIRING" && (
            <StatusPill tone="warning">Licence expiring</StatusPill>
          )}
        </div>
      ),
    },
    {
      key: "actions",
      header: "Actions",
      hideInCard: true,
      cell: (s) => (
        <div className="flex items-center justify-end gap-1.5">
          <button
            type="button"
            onClick={() => openAccessDrawer(s)}
            className="inline-flex h-8 items-center gap-1.5 whitespace-nowrap rounded-md border border-surface-border bg-surface-card px-3 text-[13px] font-semibold text-ink-900 transition-colors hover:border-brand-green hover:text-brand-green"
          >
            <ShieldCheck aria-hidden className="h-3.5 w-3.5" />
            Roles & access
          </button>
          <RowActionsMenu
            label={`More actions for ${s.first_name} ${s.last_name}`}
            title={`${s.first_name} ${s.last_name}`}
            actions={staffMenuActions(s)}
          />
        </div>
      ),
    },
  ];

  function staffMenuActions(s: Staff): RowAction[] {
    const icon = (Icon: typeof UserCog) => <Icon aria-hidden className="h-4 w-4" />;
    const actions: RowAction[] = [
      { label: "Edit details", icon: icon(Pencil), onSelect: () => openEditDetails(s) },
      {
        label: "Professional profile",
        icon: icon(IdCard),
        onSelect: () => setProfileUserId(s.id),
      },
      { label: "Credential", icon: icon(BadgeCheck), onSelect: () => setCredentialStaff(s) },
    ];
    if (s.is_active) {
      actions.push({
        label: "Reset credentials",
        icon: icon(KeyRound),
        disabledReason: resettingId === s.id ? "Sending…" : undefined,
        onSelect: () => setPendingAction({ kind: "reset", staff: s }),
      });
    }
    if (s.is_locked) {
      actions.push({
        label: "Unlock account",
        icon: icon(LockOpen),
        disabledReason: unlockingId === s.id ? "Unlocking…" : undefined,
        onSelect: () => setPendingAction({ kind: "unlock", staff: s }),
      });
    }
    if (s.is_active) {
      actions.push({
        label: "Deactivate",
        icon: icon(UserX),
        tone: "danger",
        disabledReason: busy ? "Working…" : undefined,
        onSelect: () => setPendingAction({ kind: "deactivate", staff: s }),
      });
    } else if (s.last_login && !s.awaiting_activation) {
      actions.push({
        label: "Activate",
        icon: icon(UserCheck),
        disabledReason: activatingId === s.id ? "Activating…" : undefined,
        onSelect: () => setPendingAction({ kind: "activate", staff: s }),
      });
    } else {
      actions.push({
        label: "Resend invite",
        icon: icon(Send),
        disabledReason: resendingId === s.id ? "Sending…" : undefined,
        onSelect: () => setPendingAction({ kind: "resend", staff: s }),
      });
    }
    return actions;
  }

  function staffRowActions(s: Staff, cardLayout = false) {
    const itemClass = cardLayout
      ? "flex-1 text-center text-sm font-semibold"
      : "text-sm font-semibold";
    return (
      <>
        {s.is_active ? (
          <button
            type="button"
            disabled={busy}
            className={`${itemClass} text-status-red hover:underline`}
            onClick={() => setPendingAction({ kind: "deactivate", staff: s })}
          >
            Deactivate
          </button>
        ) : s.last_login && !s.awaiting_activation ? (
          <button
            type="button"
            disabled={activatingId === s.id}
            className={`${itemClass} text-brand-green hover:underline disabled:opacity-60`}
            onClick={() => setPendingAction({ kind: "activate", staff: s })}
          >
            {activatingId === s.id ? "Activating…" : "Activate"}
          </button>
        ) : (
          <button
            type="button"
            disabled={resendingId === s.id}
            className={`${itemClass} text-brand-green hover:underline disabled:opacity-60`}
            onClick={() => setPendingAction({ kind: "resend", staff: s })}
          >
            {resendingId === s.id ? "Sending…" : "Resend Invite"}
          </button>
        )}
        {s.is_active && (
          <button
            type="button"
            disabled={resettingId === s.id}
            className={`${itemClass} text-brand-green hover:underline disabled:opacity-60`}
            onClick={() => setPendingAction({ kind: "reset", staff: s })}
          >
            {resettingId === s.id ? "Sending…" : "Reset Credentials"}
          </button>
        )}
        {s.is_locked && (
          <button
            type="button"
            disabled={unlockingId === s.id}
            className={`${itemClass} text-brand-green hover:underline disabled:opacity-60`}
            onClick={() => setPendingAction({ kind: "unlock", staff: s })}
          >
            {unlockingId === s.id ? "Unlocking…" : "Unlock"}
          </button>
        )}
        <button
          type="button"
          className={`${itemClass} text-ink-700 hover:underline`}
          onClick={() => openEditDetails(s)}
        >
          Edit details…
        </button>
        <button
          type="button"
          className={`${itemClass} text-ink-700 hover:underline`}
          onClick={() => openAccessDrawer(s)}
        >
          Roles, Branches & Access…
        </button>
        <button
          type="button"
          className={`${itemClass} text-ink-700 hover:underline`}
          onClick={() => setProfileUserId(s.id)}
        >
          Professional profile…
        </button>
        <button
          type="button"
          className={`${itemClass} text-ink-700 hover:underline`}
          onClick={() => setCredentialStaff(s)}
        >
          Credential…
        </button>
      </>
    );
  }

  const confirmCopy = pendingAction
    ? (() => {
        const name = `${pendingAction.staff.first_name} ${pendingAction.staff.last_name}`;
        return {
          reset: {
            title: "Reset credentials?",
            body: `${name} will be emailed a code to set a new password.`,
            label: "Reset credentials",
            tone: "primary" as const,
          },
          deactivate: {
            title: "Deactivate this account?",
            body: `${name} won't be able to sign in.`,
            label: "Deactivate",
            tone: "danger" as const,
          },
          activate: {
            title: "Activate this account?",
            body: `${name} will be able to sign in again.`,
            label: "Activate",
            tone: "primary" as const,
          },
          unlock: {
            title: "Unlock this account?",
            body: `${name} can try signing in again straight away.`,
            label: "Unlock",
            tone: "primary" as const,
          },
          resend: {
            title: "Resend the invitation?",
            body: `The invitation will be emailed to ${pendingAction.staff.email} again.`,
            label: "Resend invite",
            tone: "primary" as const,
          },
        }[pendingAction.kind];
      })()
    : null;

  const runPendingAction = async () => {
    if (!pendingAction) return;
    const { kind, staff } = pendingAction;
    setConfirming(true);
    try {
      if (kind === "reset") await handleResetCredentials(staff);
      else if (kind === "deactivate") await handleDeactivate(staff.id);
      else if (kind === "activate") await handleActivate(staff);
      else if (kind === "unlock") await handleUnlock(staff);
      else await handleResendInvite(staff);
    } finally {
      setConfirming(false);
      setPendingAction(null);
    }
  };

  const staffCardActions = (s: Staff) => <>{staffRowActions(s, true)}</>;

  return (
    <div className="flex flex-col gap-6 animate-fade-in">
      <div>
        <div className="mb-1.5 text-[11px] font-bold uppercase tracking-wide text-brand-green-dark">
          Org Admin · Team
        </div>
        <h1 className="font-display text-2xl font-bold text-ink-900">Staff / MHP Team</h1>
      </div>

      <div className="flex flex-wrap items-center justify-end gap-3">
        <DocumentActions
          path={`/staff/print/?${new URLSearchParams({
            ids: visibleStaff.map((s) => s.id).join(","),
            described: describeFilters({ filters, branches, departments }),
          }).toString()}`}
          filename="staff-list"
          label="Staff list"
          formats={["pdf", "xlsx", "csv"]}
          disabled={loading || visibleStaff.length === 0}
        />
        <button
          type="button"
          className={`${BUTTON_CLASS} flex items-center gap-2`}
          onClick={() => setShowInviteForm((v) => !v)}
        >
          <UserPlus size={16} />
          Add Staff Member
        </button>
      </div>

      <div className="grid grid-cols-1 gap-3 rounded-lg border border-surface-border bg-surface-card p-4 sm:grid-cols-2 lg:grid-cols-6">
        <label className={`${LABEL_CLASS} lg:col-span-2`}>
          Search
          <input
            type="search"
            className={FIELD_CLASS}
            placeholder="Name, email or staff ID"
            value={filters.search}
            onChange={(e) => setFilter({ search: e.target.value })}
          />
        </label>
        <label className={LABEL_CLASS}>
          Role
          <select
            className={FIELD_CLASS}
            value={filters.role}
            onChange={(e) => setFilter({ role: e.target.value })}
          >
            <option value="">All roles</option>
            {roles.map((r) => (
              <option key={r.id} value={r.name}>
                {r.name}
              </option>
            ))}
          </select>
        </label>
        <label className={LABEL_CLASS}>
          Branch
          <select
            className={FIELD_CLASS}
            value={filters.branch}
            onChange={(e) => setFilter({ branch: e.target.value })}
          >
            <option value="">All branches</option>
            {branches.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
        </label>
        <label className={LABEL_CLASS}>
          Department
          <select
            className={FIELD_CLASS}
            value={filters.department}
            onChange={(e) => setFilter({ department: e.target.value })}
          >
            <option value="">All departments</option>
            {departments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
        </label>
        <label className={LABEL_CLASS}>
          Duty
          <select
            className={FIELD_CLASS}
            value={filters.duty}
            onChange={(e) => setFilter({ duty: e.target.value as StaffFilters["duty"] })}
          >
            <option value="">On or off duty</option>
            <option value="on">On duty</option>
            <option value="off">Off duty</option>
          </select>
        </label>
        <label className={`${LABEL_CLASS} lg:col-span-2`}>
          Status
          <select
            className={FIELD_CLASS}
            value={filters.status}
            onChange={(e) => setFilter({ status: e.target.value })}
          >
            <option value="">Any status</option>
            {STATUS_FILTERS.map((f) => (
              <option key={f.key} value={f.key}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
        <div className="flex items-end justify-between gap-3 text-sm text-ink-500 sm:col-span-2 lg:col-span-4">
          <span>
            Showing {visibleStaff.length} of {staff.length} staff
          </span>
          <span className="flex flex-wrap items-center gap-3">
            {filtersActive && (
              <button
                type="button"
                className="font-semibold text-brand-green hover:underline"
                onClick={() => setFilters(EMPTY_FILTERS)}
              >
                Clear filters
              </button>
            )}
            {visibleStaff.length > 0 && <Pager {...staffPager} />}
          </span>
        </div>
      </div>

      {showInviteForm && (
        <form onSubmit={submitInvite} className={CARD_CLASS}>
          <h2 className="mb-4 font-display text-base font-semibold text-ink-900">
            Invite Staff Member
          </h2>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <label className={LABEL_CLASS}>
              Email
              <input
                type="email"
                className={FIELD_CLASS}
                value={inviteForm.email}
                onChange={(e) => setInviteForm((f) => ({ ...f, email: e.target.value }))}
                required
              />
            </label>
            <label className={LABEL_CLASS}>
              First Name
              <input
                className={FIELD_CLASS}
                value={inviteForm.first_name}

                spellCheck={false}

                autoCorrect="off"
                onChange={(e) => setInviteForm((f) => ({ ...f, first_name: e.target.value }))}
                required
              />
            </label>
            <label className={LABEL_CLASS}>
              Last Name
              <input
                className={FIELD_CLASS}
                value={inviteForm.last_name}

                spellCheck={false}

                autoCorrect="off"
                onChange={(e) => setInviteForm((f) => ({ ...f, last_name: e.target.value }))}
                required
              />
            </label>
            <label className={LABEL_CLASS}>
              Staff ID (optional)
              <input
                className={FIELD_CLASS}
                value={inviteForm.staff_id}

                spellCheck={false}

                autoCorrect="off"
                onChange={(e) => setInviteForm((f) => ({ ...f, staff_id: e.target.value }))}
              />
            </label>
            <label className={LABEL_CLASS}>
              Primary Branch
              <select
                className={FIELD_CLASS}
                value={inviteForm.primary_branch}
                onChange={(e) => setInviteForm((f) => ({ ...f, primary_branch: e.target.value }))}
              >
                <option value="">Select a branch…</option>
                {branchOptionsFor(inviteRows).map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </select>
            </label>
            <label className={LABEL_CLASS}>
              Department
              <select
                className={FIELD_CLASS}
                value={inviteForm.department}
                onChange={(e) => setInviteForm((f) => ({ ...f, department: e.target.value }))}
              >
                <option value="">Select a department…</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="mt-4">
            <h3 className="mb-2 text-[11.5px] font-semibold text-ink-700">Roles and branches</h3>
            <StaffAssignmentsEditor
              rows={inviteRows}
              onChange={setInviteRows}
              roles={roles}
              branches={branches}
            />
          </div>

          <div className="mt-4">
            <AccessWindowFields
              limited={inviteForm.limited}
              startsAt={inviteForm.access_starts_at}
              endsAt={inviteForm.access_ends_at}
              onChange={(patch) => setInviteForm((f) => ({ ...f, ...patch }))}
            />
          </div>

          {inviteError && (
            <p className="mt-4 rounded-sm bg-status-red-tint px-3 py-2 text-sm text-status-red">
              {inviteError}
            </p>
          )}

          <div className="mt-4 flex gap-3">
            <button type="submit" disabled={busy} className={BUTTON_CLASS}>
              Send Invite
            </button>
            <button
              type="button"
              className="rounded-md border border-surface-border px-4 py-2 text-sm font-semibold text-ink-700 hover:bg-surface-bg"
              onClick={() => {
                setShowInviteForm(false);
                setInviteError(null);
                setInviteForm(EMPTY_INVITE);
                setInviteRows([{ role: "", branch: "" }]);
              }}
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      {loading && <p className="text-sm text-ink-500">Loading…</p>}

      {error && (
        <p className="rounded-sm bg-status-red-tint px-3 py-2 text-sm text-status-red">{error}</p>
      )}
      {notice && (
        <p className="rounded-sm bg-brand-green-tint px-3 py-2 text-sm text-brand-green-dark">
          {notice}
        </p>
      )}

      {!loading && (
        <ResponsiveTable
          columns={staffColumns}
          rows={staffPageRows}
          rowKey={(s) => s.id}
          renderCardActions={staffCardActions}
          emptyMessage="No staff members found."
        />
      )}

      <Drawer
        open={accessDrawer.open}
        title="Roles, Branches & Access"
        subtitle={
          accessDrawer.staff
            ? `${accessDrawer.staff.first_name} ${accessDrawer.staff.last_name}`
            : undefined
        }
        onClose={() => setAccessDrawer({ open: false, staff: null })}
        footer={
          <>
            <button
              type="button"
              className="rounded-md border border-surface-border px-4 py-2 text-sm font-semibold text-ink-700 hover:bg-surface-bg"
              onClick={() => setAccessDrawer({ open: false, staff: null })}
            >
              Cancel
            </button>
            <SaveButton onSave={saveAccessDrawer} className="flex-1">
              Save changes
            </SaveButton>
          </>
        }
      >
        <div className="flex flex-col gap-4">
          <div>
            <h3 className="mb-2 text-sm font-medium text-ink-700">Roles and branches</h3>
            <StaffAssignmentsEditor
              rows={accessRows}
              onChange={setAccessRows}
              roles={roles}
              branches={branches}
            />
            <p className="mt-2 text-xs text-ink-500">
              Each role applies only at its branch. Org Admin always covers every branch.
            </p>
          </div>
          <label className={LABEL_CLASS}>
            Primary Branch
            <select
              className={FIELD_CLASS}
              value={accessForm.primary_branch}
              onChange={(e) => setAccessForm((f) => ({ ...f, primary_branch: e.target.value }))}
            >
              <option value="">Unassigned</option>
              {branchOptionsFor(accessRows).map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </select>
          </label>
          <label className={LABEL_CLASS}>
            Department
            <select
              className={FIELD_CLASS}
              value={accessForm.department}
              onChange={(e) => setAccessForm((f) => ({ ...f, department: e.target.value }))}
            >
              <option value="">Unassigned</option>
              {departments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
          </label>
          <AccessWindowFields
            limited={accessForm.limited}
            startsAt={accessForm.access_starts_at}
            endsAt={accessForm.access_ends_at}
            onChange={(patch) => setAccessForm((f) => ({ ...f, ...patch }))}
          />
          {accessError && (
            <p className="rounded-sm bg-status-red-tint px-3 py-2 text-sm text-status-red">
              {accessError}
            </p>
          )}
        </div>
      </Drawer>

      <Drawer
        open={!!editStaff}
        title="Edit details"
        subtitle={editStaff ? `${editStaff.first_name} ${editStaff.last_name}` : undefined}
        onClose={() => setEditStaff(null)}
        footer={
          <>
            <button
              type="button"
              className="rounded-md border border-surface-border px-4 py-2 text-sm font-semibold text-ink-700 hover:bg-surface-bg"
              onClick={() => setEditStaff(null)}
            >
              Cancel
            </button>
            <SaveButton onSave={saveEditDetails} className="flex-1">
              {editEmailChanged ? "Save and send invitation" : "Save changes"}
            </SaveButton>
          </>
        }
      >
        <div className="flex flex-col gap-4">
          <div className="grid grid-cols-2 gap-3">
            <label className={LABEL_CLASS}>
              First name
              <input
                className={FIELD_CLASS}
                value={editForm.first_name}

                spellCheck={false}

                autoCorrect="off"
                onChange={(e) => setEditForm((f) => ({ ...f, first_name: e.target.value }))}
              />
            </label>
            <label className={LABEL_CLASS}>
              Last name
              <input
                className={FIELD_CLASS}
                value={editForm.last_name}

                spellCheck={false}

                autoCorrect="off"
                onChange={(e) => setEditForm((f) => ({ ...f, last_name: e.target.value }))}
              />
            </label>
          </div>
          <label className={LABEL_CLASS}>
            Email
            <input
              type="email"
              className={FIELD_CLASS}
              value={editForm.email}
              onChange={(e) => setEditForm((f) => ({ ...f, email: e.target.value }))}
            />
          </label>
          {editEmailChanged && editStaff && (
            <p className="rounded-md bg-status-amber-tint px-3 py-2 text-sm text-ink-900">
              {editStaff.first_name} will be signed out and must accept an invitation sent to the
              new email before signing in again.
            </p>
          )}
          <label className={LABEL_CLASS}>
            Phone
            <PhoneInput
              className={FIELD_CLASS}
              value={editForm.phone}
              onChange={(phone) => setEditForm((f) => ({ ...f, phone }))}
            />
          </label>
          {editError && (
            <p className="rounded-sm bg-status-red-tint px-3 py-2 text-sm text-status-red">
              {editError}
            </p>
          )}
        </div>
      </Drawer>
      <ConfirmDialog
        open={!!pendingAction}
        compact
        title={confirmCopy?.title ?? ""}
        confirmLabel={confirmCopy?.label ?? "Confirm"}
        tone={confirmCopy?.tone ?? "primary"}
        busy={confirming}
        onConfirm={runPendingAction}
        onCancel={() => setPendingAction(null)}
      >
        <p className="text-sm text-ink-700">{confirmCopy?.body}</p>
      </ConfirmDialog>
      <PractitionerCredentialDrawer
        userId={credentialStaff?.id ?? null}
        staffName={
          credentialStaff ? `${credentialStaff.first_name} ${credentialStaff.last_name}` : undefined
        }
        onClose={() => setCredentialStaff(null)}
      />

      <ProfessionalProfileReviewDrawer
        userId={profileUserId}
        staffName={(() => {
          const s = staff.find((row) => row.id === profileUserId);
          return s ? `${s.first_name} ${s.last_name}` : undefined;
        })()}
        onClose={closeProfileDrawer}
        onChanged={() => void refreshStaff()}
      />
    </div>
  );
}

/** Unlimited (the default) or a time-limited window, e.g. for a locum or fixed-term account. */
function AccessWindowFields({
  limited,
  startsAt,
  endsAt,
  onChange,
}: {
  limited: boolean;
  startsAt: string;
  endsAt: string;
  onChange: (patch: {
    limited?: boolean;
    access_starts_at?: string;
    access_ends_at?: string;
  }) => void;
}) {
  return (
    <fieldset>
      <legend className="mb-2 text-[11.5px] font-semibold text-ink-700">Access time</legend>
      <div className="mb-3 flex flex-wrap gap-4 text-sm text-ink-700">
        <label className="flex items-center gap-2">
          <input
            type="radio"
            className="accent-brand-green"
            checked={!limited}
            onChange={() => onChange({ limited: false })}
          />
          Unlimited
        </label>
        <label className="flex items-center gap-2">
          <input
            type="radio"
            className="accent-brand-green"
            checked={limited}
            onChange={() => onChange({ limited: true })}
          />
          Time-limited (locum or fixed-term)
        </label>
      </div>
      {limited && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <label className={LABEL_CLASS}>
            Access starts
            <input
              type="datetime-local"
              className={FIELD_CLASS}
              value={startsAt}
              onChange={(e) => onChange({ access_starts_at: e.target.value })}
            />
          </label>
          <label className={LABEL_CLASS}>
            Access ends
            <input
              type="datetime-local"
              className={FIELD_CLASS}
              value={endsAt}
              onChange={(e) => onChange({ access_ends_at: e.target.value })}
            />
          </label>
        </div>
      )}
    </fieldset>
  );
}
