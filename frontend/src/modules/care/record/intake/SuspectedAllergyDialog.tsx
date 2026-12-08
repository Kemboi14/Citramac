import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useAuth } from "../../../../auth/useAuth";
import { useDialogA11y } from "../../../../components/useDialogA11y";
import {
  addIntakeAllergy,
  getAllergyReviewers,
  type IntakeAllergy,
} from "../../../../lib/carePathwayApi";
import { BTN, BTN_GHOST, INPUT, INTAKE_LABEL } from "../../shared/styles";
import { ErrorNote } from "../../shared/ui";
import type { ValueSetsApi } from "../../shared/useValueSets";
import { errorText } from "../../triage/helpers";

/** "Suspected allergy": the client may react to something nobody can confirm yet.
 * Records it unconfirmed and gives its review to a named clinician, who confirms or
 * refutes it (and refers on if needed). Prescribing a match only warns. */
export function SuspectedAllergyDialog({
  patientId,
  vs,
  onClose,
  onSaved,
}: {
  patientId: string;
  vs: ValueSetsApi;
  onClose: () => void;
  onSaved: (data: IntakeAllergy) => void;
}) {
  const { accessToken } = useAuth();
  const [people, setPeople] = useState<{ id: string; name: string }[] | null>(null);
  const [form, setForm] = useState({
    substance: "",
    reaction: "",
    criticality: "",
    reviewer: "",
    review_note: "",
  });
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    getAllergyReviewers(accessToken, patientId)
      .then((d) => !cancelled && setPeople(d.people))
      .catch((e) => !cancelled && setError(errorText(e, "Couldn't load the clinicians.")));
    return () => {
      cancelled = true;
    };
  }, [accessToken, patientId]);

  const set = (field: keyof typeof form) => (value: string) =>
    setForm((f) => ({ ...f, [field]: value }));

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!accessToken || saving) return;
    if (!form.substance.trim()) return setError("Enter the substance.");
    if (!form.criticality) return setError("Select the criticality.");
    if (!form.reviewer) return setError("Select the reviewing clinician.");
    setSaving(true);
    setError(null);
    addIntakeAllergy(accessToken, patientId, {
      suspected: true,
      substance: form.substance.trim(),
      reaction: form.reaction.trim(),
      allergy_type: "ALLERGY",
      criticality: form.criticality,
      reviewer: form.reviewer,
      review_note: form.review_note.trim(),
    })
      .then(onSaved)
      .catch((e) => setError(errorText(e, "Couldn't record the suspected allergy.")))
      .finally(() => setSaving(false));
  }

  return (
    <DialogFrame title="Suspected allergy" onClose={onClose}>
      <form className="grid grid-cols-1 gap-3 sm:grid-cols-2" onSubmit={submit} noValidate>
        <label className="flex flex-col gap-1">
          <span className={INTAKE_LABEL}>Substance</span>
          <input
            className={INPUT}
            placeholder="e.g. Penicillin"
            value={form.substance}
            onChange={(e) => set("substance")(e.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className={INTAKE_LABEL}>Reaction</span>
          <input
            className={INPUT}
            placeholder="If known"
            value={form.reaction}
            onChange={(e) => set("reaction")(e.target.value)}
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className={INTAKE_LABEL}>Criticality</span>
          <select
            className={INPUT}
            value={form.criticality}
            onChange={(e) => set("criticality")(e.target.value)}
          >
            <option value="">Select</option>
            {vs.options("allergy-criticality").map((o) => (
              <option key={o.code} value={o.code}>
                {o.display}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className={INTAKE_LABEL}>Review by</span>
          <select
            className={INPUT}
            value={form.reviewer}
            disabled={people === null}
            onChange={(e) => set("reviewer")(e.target.value)}
          >
            <option value="">{people === null ? "Loading…" : "Select clinician"}</option>
            {(people ?? []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 sm:col-span-2">
          <span className={INTAKE_LABEL}>Note (optional)</span>
          <input
            className={INPUT}
            maxLength={1000}
            placeholder="e.g. consider specialist referral"
            value={form.review_note}
            onChange={(e) => set("review_note")(e.target.value)}
          />
        </label>
        {error && (
          <div className="sm:col-span-2">
            <ErrorNote>{error}</ErrorNote>
          </div>
        )}
        <div className="mt-1 flex justify-end gap-2 sm:col-span-2">
          <button type="button" className={BTN_GHOST} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className={BTN} disabled={saving}>
            {saving ? "Saving…" : "Assign review"}
          </button>
        </div>
      </form>
    </DialogFrame>
  );
}

export function DialogFrame({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useDialogA11y<HTMLElement>(true, onClose);
  return createPortal(
    <div className="fixed inset-0 z-[90] grid place-items-center bg-surface-scrim p-4">
      <section
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby="allergy-dialog-title"
        className="max-h-full w-[min(560px,100%)] overflow-auto rounded-xl border border-surface-border bg-surface-card p-[18px] shadow-md"
      >
        <h2 id="allergy-dialog-title" className="mb-4 text-[16px] font-bold text-ink-900">
          {title}
        </h2>
        {children}
      </section>
    </div>,
    document.body,
  );
}
