import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { useAuth } from "../../auth/useAuth";
import { DocumentActions } from "../../components/DocumentActions";
import { ApiError } from "../../lib/apiClient";
import {
  compileMohSummary,
  getMohSettings,
  getMohSummary,
  getRegister204,
  getRegister240,
  listMohSummaries,
  mohSummaryPrintPath,
  recordAttendance,
  registerPrintPath,
  submitMohSummary,
  validateMohSummary,
  type Moh204Row,
  type Moh240Row,
  type MohGroup,
  type MohRegister,
  type MohSettings,
  type MohSummary,
  type MohSummaryCode,
} from "../../lib/mohApi";
import { formatDate, formatDateTime } from "../care/shared/format";
import { BTN, BTN_GHOST, BTN_SM, FIELD_LABEL, INPUT, TABLE, TD, TH } from "../care/shared/styles";
import { TabBar } from "../care/shared/TabBar";
import { Callout, Card, ErrorNote, PageHeader, StatusPill } from "../care/shared/ui";
import { CountSectionTable } from "./CountSectionTable";

type Tab = "204" | "705" | "240";

function lastMonth() {
  const now = new Date();
  const d = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function monthLabel(month: string) {
  const [year, m] = month.split("-").map(Number);
  if (!year || !m) return month;
  return new Date(year, m - 1, 1).toLocaleDateString("en-GB", { month: "long", year: "numeric" });
}

function message(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

const STATUS_TONE = { DRAFT: "neutral", VALIDATED: "info", SUBMITTED: "success" } as const;
const NEXT_STEP = {
  DRAFT: "Draft · validate next",
  VALIDATED: "Validated · enter into KHIS",
  SUBMITTED: "Submitted to KHIS",
} as const;
const GROUP_TABS: { key: MohGroup; label: string }[] = [
  { key: "B", label: "204B — 5 years and over" },
  { key: "A", label: "204A — under 5" },
  { key: "unknown", label: "Age not recorded" },
];

/**
 * Kenya MOH reporting for the health records officer (backend apps/moh_reporting):
 * the MOH 204 outpatient register (where new / revisit is recorded), the MOH 705A /
 * 705B monthly summaries compiled from it (validated, then marked submitted once
 * entered into KHIS), and the MOH 240 laboratory register.
 */
export function MohReportsPage() {
  const { accessToken } = useAuth();
  const [settings, setSettings] = useState<MohSettings | null>(null);
  const [branch, setBranch] = useState("");
  const [month, setMonth] = useState(lastMonth());
  const [tab, setTab] = useState<Tab>("204");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!accessToken) return;
    getMohSettings(accessToken)
      .then((next) => {
        setSettings(next);
        const working = next.branches.find((b) => b.branch_id === next.working_branch);
        setBranch((working ?? next.branches[0])?.branch_id ?? "");
      })
      .catch((err) => setError(message(err, "Couldn't open MOH reports.")));
  }, [accessToken]);

  const facility = settings?.branches.find((b) => b.branch_id === branch);
  const inOrgAdmin = useLocation().pathname.startsWith("/org-admin");

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Reports & analytics"
        title="MOH reports"
        subtitle="The outpatient and laboratory registers, and the monthly outpatient morbidity summaries for KHIS."
      />
      <ErrorNote>{error}</ErrorNote>

      <Card title="Facility and month">
        <div className="flex flex-wrap items-end gap-3">
          {(settings?.branches.length ?? 0) > 1 && (
            <label className="flex flex-col gap-1.5">
              <span className={FIELD_LABEL}>Branch</span>
              <select className={INPUT} value={branch} onChange={(e) => setBranch(e.target.value)}>
                {settings?.branches.map((b) => (
                  <option key={b.branch_id} value={b.branch_id}>
                    {b.branch_name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="flex flex-col gap-1.5">
            <span className={FIELD_LABEL}>Month</span>
            <input
              type="month"
              className={INPUT}
              value={month}
              max={lastMonth()}
              onChange={(e) => setMonth(e.target.value)}
              required
            />
          </label>
        </div>
        {facility && (
          <p className="mt-3 text-xs text-ink-500">
            MFL {facility.mfl_code || "—"} · KHIS org unit {facility.khis_org_unit_uid || "—"} ·{" "}
            {[facility.county, facility.sub_county, facility.ward].map((p) => p || "—").join(" / ")}
          </p>
        )}
        {facility && facility.missing.length > 0 && (
          <Callout tone="warning" label="Facility details" className="mt-3">
            Not yet entered for this branch: {facility.missing.join(", ")}. They print on every MOH
            form.{" "}
            {inOrgAdmin ? (
              <Link to="/org-admin/branches" className="font-medium underline">
                Add them in Branches &amp; Departments
              </Link>
            ) : (
              "An Org Admin adds them in Branches & Departments."
            )}
          </Callout>
        )}
      </Card>

      <TabBar
        label="MOH forms"
        tabs={[
          { key: "204", label: "MOH 204 — Outpatient register" },
          { key: "705", label: "MOH 705 — Morbidity summaries" },
          { key: "240", label: "MOH 240 — Laboratory register" },
        ]}
        value={tab}
        onChange={setTab}
      />

      {branch && tab === "204" && <Register204 branch={branch} month={month} />}
      {branch && tab === "705" && <Summaries branch={branch} month={month} />}
      {branch && tab === "240" && <Register240 branch={branch} month={month} />}
    </div>
  );
}

function Register204({ branch, month }: { branch: string; month: string }) {
  const { accessToken } = useAuth();
  const [group, setGroup] = useState<MohGroup>("B");
  const [register, setRegister] = useState<MohRegister<Moh204Row> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState<string | null>(null);

  useEffect(() => {
    if (!accessToken || !month) return;
    let cancelled = false;
    getRegister204(accessToken, { month, branch, group })
      .then((next) => {
        if (cancelled) return;
        setRegister(next);
        setError(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setRegister(null);
        setError(message(err, "Couldn't open the register."));
      });
    return () => {
      cancelled = true;
    };
  }, [accessToken, branch, month, group]);

  const mark = async (row: Moh204Row, attendance: "NEW" | "REVISIT") => {
    if (!accessToken) return;
    const key = `${row.patient_id}-${row.date}`;
    setSaving(key);
    try {
      await recordAttendance(accessToken, {
        patient: row.patient_id,
        date: row.date,
        branch,
        attendance,
      });
      setRegister(
        (current) =>
          current && {
            ...current,
            rows: current.rows.map((r) =>
              r.patient_id === row.patient_id && r.date === row.date
                ? {
                    ...r,
                    attendance,
                    attendance_label: attendance === "NEW" ? "New" : "Revisit",
                  }
                : r,
            ),
          },
      );
    } catch (err) {
      setError(message(err, "Couldn't record the attendance."));
    } finally {
      setSaving(null);
    }
  };

  const total = register?.rows.length ?? 0;
  const unmarked = register?.rows.filter((r) => !r.attendance).length ?? 0;

  return (
    <Card
      title={register?.title ?? "MOH 204 — Outpatient register"}
      aside={
        register && (
          <DocumentActions
            path={registerPrintPath("204", { month, branch, group })}
            filename={`moh-204${group}-${month}`}
            label={register.title}
          />
        )
      }
    >
      <div className="flex flex-col gap-3">
        <TabBar label="Age group" tabs={GROUP_TABS} value={group} onChange={setGroup} />
        <p className="text-xs text-ink-500">
          One row is one client on one day here. Contacts while the client was admitted are not
          listed. Mark each visit New or Revisit. The previous visit here is shown to help you
          decide; the system does not decide for you. Every opening of this register is recorded in
          the audit log.
        </p>
        <ErrorNote>{error}</ErrorNote>
        {register && unmarked > 0 && (
          <Callout tone="warning" label="Not marked">
            {total - unmarked} of {total} visits marked. {unmarked} still need New or Revisit before
            the MOH 705 is compiled.
          </Callout>
        )}
        {register && total > 0 && unmarked === 0 && (
          <Callout tone="success" label="Ready">
            All {total} visits marked New or Revisit.
          </Callout>
        )}
        {register && (
          <div className="overflow-x-auto rounded-lg border border-surface-border">
            <table className={TABLE}>
              <thead>
                <tr>
                  <th className={TH}>Date</th>
                  <th className={TH}>Client</th>
                  <th className={TH}>Sex · age</th>
                  <th className={TH}>Seen by</th>
                  <th className={TH}>Diagnoses (ICD-11)</th>
                  <th className={TH}>Previous visit here</th>
                  <th className={TH}>New / revisit</th>
                </tr>
              </thead>
              <tbody>
                {register.rows.map((row) => {
                  const key = `${row.patient_id}-${row.date}`;
                  return (
                    <tr key={key}>
                      <td className={TD}>{formatDate(row.date)}</td>
                      <td className={TD}>
                        {row.client_name}
                        <div className="text-xs text-ink-500">{row.client_number || "—"}</div>
                      </td>
                      <td className={TD}>
                        {row.sex} · {row.age}
                      </td>
                      <td className={TD}>{row.contacts.join(", ")}</td>
                      <td className={TD}>
                        {row.diagnoses.length === 0
                          ? "—"
                          : row.diagnoses.map((d) => (
                              <div key={`${d.code}-${d.label}`}>
                                {d.code && <span className="font-semibold">{d.code} </span>}
                                {d.label}
                              </div>
                            ))}
                      </td>
                      <td className={TD}>
                        {row.previous_visit ? formatDate(row.previous_visit) : "None before"}
                      </td>
                      <td className={TD}>
                        <div className="flex gap-1.5">
                          {(["NEW", "REVISIT"] as const).map((value) => (
                            <button
                              key={value}
                              type="button"
                              aria-pressed={row.attendance === value}
                              className={`${row.attendance === value ? BTN : BTN_GHOST} ${BTN_SM}`}
                              disabled={saving === key}
                              onClick={() => void mark(row, value)}
                            >
                              {value === "NEW" ? "New" : "Revisit"}
                            </button>
                          ))}
                        </div>
                      </td>
                    </tr>
                  );
                })}
                {register.rows.length === 0 && (
                  <tr>
                    <td colSpan={7} className={`${TD} text-ink-500`}>
                      No outpatient visits in this month.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Card>
  );
}

function Register240({ branch, month }: { branch: string; month: string }) {
  const { accessToken } = useAuth();
  const [register, setRegister] = useState<MohRegister<Moh240Row> | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!accessToken || !month) return;
    let cancelled = false;
    getRegister240(accessToken, { month, branch })
      .then((next) => {
        if (cancelled) return;
        setRegister(next);
        setError(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setRegister(null);
        setError(message(err, "Couldn't open the register."));
      });
    return () => {
      cancelled = true;
    };
  }, [accessToken, branch, month]);

  return (
    <Card
      title="MOH 240 — Laboratory register"
      aside={
        register && (
          <DocumentActions
            path={registerPrintPath("240", { month, branch })}
            filename={`moh-240-${month}`}
            label="MOH 240 — Laboratory register"
          />
        )
      }
    >
      <div className="flex flex-col gap-3">
        <p className="text-xs text-ink-500">
          Every laboratory order placed here in the month. Only validated results are shown.
          Turnaround runs from sample collection to validation. Every opening is recorded in the
          audit log.
        </p>
        <ErrorNote>{error}</ErrorNote>
        {register && (
          <div className="overflow-x-auto rounded-lg border border-surface-border">
            <table className={TABLE}>
              <thead>
                <tr>
                  <th className={TH}>Date</th>
                  <th className={TH}>Lab no.</th>
                  <th className={TH}>Client</th>
                  <th className={TH}>OP / IP</th>
                  <th className={TH}>Test</th>
                  <th className={TH}>Sample</th>
                  <th className={TH}>Result</th>
                  <th className={TH}>TAT (h)</th>
                  <th className={TH}>Status</th>
                </tr>
              </thead>
              <tbody>
                {register.rows.map((row, index) => (
                  <tr key={`${row.lab_number}-${index}`}>
                    <td className={TD}>{formatDate(row.date)}</td>
                    <td className={TD}>{row.lab_number || "—"}</td>
                    <td className={TD}>
                      {row.client_name}
                      <div className="text-xs text-ink-500">
                        {row.sex} · {row.age}
                      </div>
                    </td>
                    <td className={TD}>{row.setting}</td>
                    <td className={TD}>
                      {row.test}
                      <div className="text-xs text-ink-500">
                        {row.priority}
                        {row.requested_by && ` · ${row.requested_by}`}
                      </div>
                    </td>
                    <td className={TD}>
                      {row.collected_at || "—"}
                      {row.samples_rejected.length > 0 && (
                        <div className="text-xs text-ink-500">
                          Rejected: {row.samples_rejected.join(", ")}
                        </div>
                      )}
                    </td>
                    <td className={TD}>
                      {row.result || "—"}
                      {row.flag && <div className="text-xs text-ink-500">{row.flag}</div>}
                      {row.corrected && <div className="text-xs text-ink-500">Corrected</div>}
                    </td>
                    <td className={`${TD} tabular-nums`}>{row.turnaround_hours ?? "—"}</td>
                    <td className={TD}>{row.status}</td>
                  </tr>
                ))}
                {register.rows.length === 0 && (
                  <tr>
                    <td colSpan={9} className={`${TD} text-ink-500`}>
                      No laboratory orders in this month.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Card>
  );
}

function Summaries({ branch, month }: { branch: string; month: string }) {
  const { accessToken } = useAuth();
  const [reports, setReports] = useState<MohSummary[]>([]);
  const [open, setOpen] = useState<MohSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState("");
  const [submittedOn, setSubmittedOn] = useState("");
  const [note, setNote] = useState("");
  const openRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open) openRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  }, [open?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const refresh = useCallback(
    () =>
      accessToken
        ? listMohSummaries(accessToken, branch)
            .then(setReports)
            .catch((err) => setError(message(err, "Couldn't load the summaries.")))
        : Promise.resolve(),
    [accessToken, branch],
  );

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    listMohSummaries(accessToken, branch)
      .then((next) => !cancelled && setReports(next))
      .catch((err) => !cancelled && setError(message(err, "Couldn't load the summaries.")));
    return () => {
      cancelled = true;
    };
  }, [accessToken, branch]);

  const view = async (id: string) => {
    if (!accessToken) return;
    setError(null);
    try {
      setOpen(await getMohSummary(accessToken, id));
    } catch (err) {
      setError(message(err, "Couldn't open the summary."));
    }
  };

  const act = async (work: () => Promise<MohSummary>) => {
    setBusy(true);
    setError(null);
    try {
      const report = await work();
      setReason("");
      await refresh();
      await view(report.id);
    } catch (err) {
      setError(message(err, "That didn't work."));
    } finally {
      setBusy(false);
    }
  };

  const monthStart = `${month}-01`;
  const current = (code: MohSummaryCode) =>
    reports.find(
      (r) => r.report_code === code && r.period_start === monthStart && !r.superseded_by_id,
    );
  const needsReason = (["MOH705A", "MOH705B"] as const).some(
    (code) => current(code)?.status === "SUBMITTED",
  );

  return (
    <div className="flex flex-col gap-5">
      <Card title={`MOH 705 · ${monthLabel(month)}`}>
        <div className="flex flex-col gap-4">
          <ol className="grid gap-2 text-xs text-ink-600 sm:grid-cols-4">
            {[
              "Mark each visit New or Revisit in MOH 204",
              "Compile the summary",
              "Validate the figures",
              "Enter into KHIS, then mark submitted",
            ].map((step, index) => (
              <li
                key={step}
                className="flex items-start gap-2 rounded-md border border-surface-border px-3 py-2"
              >
                <span className="font-semibold text-ink-900">{index + 1}</span>
                {step}
              </li>
            ))}
          </ol>

          <div className="divide-y divide-surface-border rounded-lg border border-surface-border">
            {(["MOH705B", "MOH705A"] as const).map((code) => {
              const report = current(code);
              return (
                <div key={code} className="flex flex-wrap items-center gap-3 px-4 py-3">
                  <div className="min-w-48 flex-1">
                    <div className="text-sm font-semibold text-ink-900">
                      {code.replace("MOH", "MOH ")}
                    </div>
                    <div className="text-xs text-ink-500">
                      {code === "MOH705B" ? "5 years and over" : "Under 5"}
                    </div>
                  </div>
                  {report ? (
                    <StatusPill tone={STATUS_TONE[report.status]}>
                      {NEXT_STEP[report.status]}
                    </StatusPill>
                  ) : (
                    <StatusPill>Not compiled</StatusPill>
                  )}
                  <div className="flex gap-2">
                    {report && (
                      <button
                        type="button"
                        className={`${report.status === "SUBMITTED" ? BTN_GHOST : BTN} ${BTN_SM}`}
                        onClick={() => void view(report.id)}
                      >
                        Open
                      </button>
                    )}
                    <button
                      type="button"
                      className={`${report ? BTN_GHOST : BTN} ${BTN_SM}`}
                      disabled={busy || (report?.status === "SUBMITTED" && !reason.trim())}
                      onClick={() =>
                        accessToken &&
                        void act(() =>
                          compileMohSummary(accessToken, {
                            report_code: code,
                            month,
                            branch,
                            amendment_reason: reason || undefined,
                          }),
                        )
                      }
                    >
                      {report ? "Compile again" : "Compile"}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>

          {needsReason && (
            <label className="flex flex-col gap-1.5">
              <span className={FIELD_LABEL}>
                Reason for compiling again (replaces a submitted report as an amendment)
              </span>
              <input
                className={INPUT}
                value={reason}
                maxLength={500}
                onChange={(e) => setReason(e.target.value)}
              />
            </label>
          )}
          <p className="text-xs text-ink-500">
            MOH&rsquo;s 705 tally lines have not been supplied, so diagnoses are listed by WHO
            ICD-11 code. Counts are exact; check them with the county health records officer before
            entering them into KHIS. Compiling never changes a clinical record.
          </p>
          <ErrorNote>{error}</ErrorNote>
        </div>
      </Card>

      <Card title="All summaries for this branch" bodyClassName="p-0">
        <div className="overflow-x-auto">
          <table className={TABLE}>
            <thead>
              <tr>
                <th className={TH}>Form</th>
                <th className={TH}>Month</th>
                <th className={TH}>Status</th>
                <th className={TH}>Compiled</th>
                <th className={TH} />
              </tr>
            </thead>
            <tbody>
              {reports.map((r) => (
                <tr key={r.id}>
                  <td className={TD}>{r.report_code.replace("MOH", "MOH ")}</td>
                  <td className={TD}>{r.period_start.slice(0, 7)}</td>
                  <td className={TD}>
                    <div className="flex flex-wrap gap-1.5">
                      <StatusPill tone={STATUS_TONE[r.status]}>
                        {r.status.charAt(0) + r.status.slice(1).toLowerCase()}
                      </StatusPill>
                      {r.superseded_by_id && <StatusPill>Replaced</StatusPill>}
                      {r.supersedes && <StatusPill tone="info">Amendment</StatusPill>}
                    </div>
                  </td>
                  <td className={TD}>
                    {formatDateTime(r.compiled_at)}
                    <div className="text-xs text-ink-500">{r.compiled_by_name}</div>
                  </td>
                  <td className={`${TD} text-right`}>
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      onClick={() => void view(r.id)}
                    >
                      Open
                    </button>
                  </td>
                </tr>
              ))}
              {reports.length === 0 && (
                <tr>
                  <td colSpan={5} className={`${TD} text-ink-500`}>
                    No summaries compiled for this branch yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </Card>

      {open && (
        <div ref={openRef} className="scroll-mt-4">
          <Card
            title={`${open.report_title} · ${open.period_start.slice(0, 7)}`}
            aside={
              <DocumentActions
                path={mohSummaryPrintPath(open.id)}
                filename={`${open.report_code.toLowerCase()}-${open.period_start.slice(0, 7)}`}
                label={open.report_title}
                formats={["pdf", "xlsx", "csv"]}
              />
            }
          >
            <div className="flex flex-col gap-4">
              <p className="text-xs text-ink-500">
                Compiled {formatDateTime(open.compiled_at)} by {open.compiled_by_name}
                {open.validated_at &&
                  ` · validated ${formatDateTime(open.validated_at)} by ${open.validated_by_name}`}
                {open.submitted_on &&
                  ` · entered into KHIS ${formatDate(open.submitted_on)} (recorded by ${open.submitted_by_name})`}
                {open.submission_note && ` · ${open.submission_note}`}
              </p>
              {open.amendment_reason && (
                <Callout tone="info" label="Amendment">
                  {open.amendment_reason}
                </Callout>
              )}
              {open.superseded_by_id && (
                <Callout tone="warning" label="Replaced">
                  A newer summary for this month replaced this one.
                </Callout>
              )}
              {open.differs_from_records && !open.superseded_by_id && (
                <Callout tone="warning" label="Differs from the records">
                  Records for this month have changed since this summary was compiled. Compile it
                  again{open.status === "SUBMITTED" ? " as an amendment, with a reason," : ""} so
                  the figures match.
                </Callout>
              )}
              {!open.superseded_by_id && open.status === "DRAFT" && (
                <div>
                  <button
                    type="button"
                    className={BTN}
                    disabled={busy}
                    onClick={() =>
                      accessToken && void act(() => validateMohSummary(accessToken, open.id))
                    }
                  >
                    Validate — figures checked
                  </button>
                </div>
              )}
              {!open.superseded_by_id && open.status === "VALIDATED" && (
                <form
                  className="flex flex-wrap items-end gap-3"
                  onSubmit={(event) => {
                    event.preventDefault();
                    if (accessToken)
                      void act(() =>
                        submitMohSummary(accessToken, open.id, {
                          submitted_on: submittedOn,
                          submission_note: note,
                        }),
                      );
                  }}
                >
                  <label className="flex flex-col gap-1.5">
                    <span className={FIELD_LABEL}>Entered into KHIS on</span>
                    <input
                      type="date"
                      className={INPUT}
                      value={submittedOn}
                      onChange={(e) => setSubmittedOn(e.target.value)}
                      required
                    />
                  </label>
                  <label className="flex flex-col gap-1.5">
                    <span className={FIELD_LABEL}>Note (optional)</span>
                    <input
                      className={INPUT}
                      value={note}
                      maxLength={255}
                      onChange={(e) => setNote(e.target.value)}
                    />
                  </label>
                  <button type="submit" className={BTN} disabled={busy}>
                    Mark submitted
                  </button>
                </form>
              )}
              <p className="text-xs text-ink-500">{open.summary_data.definition_label}</p>
              <div className="grid gap-5 lg:grid-cols-2">
                {open.summary_data.sections.map((section) => (
                  <CountSectionTable key={section.code} section={section} />
                ))}
              </div>
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
