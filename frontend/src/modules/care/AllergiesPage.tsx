import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { useAuth } from "../../auth/useAuth";
import { usePatientContext } from "../../clinical/usePatientContext";
import {
  getIntakeAllergy,
  referAllergy,
  updateAllergyRecord,
  verifyAllergy,
  type IntakeAllergy,
  type IntakeAllergyRecord,
} from "../../lib/carePathwayApi";
import { Breadcrumbs } from "./shared/Breadcrumbs";
import { SafetyBanner } from "./shared/SafetyBanner";
import { clientRecordPath } from "./shared/recordRoutes";
import { BTN, BTN_GHOST, BTN_SM } from "./shared/styles";
import { Card, ErrorNote, PageHeader } from "./shared/ui";
import { notifyClientChanged, useClientBanner } from "./shared/useClientBanner";
import { useValueSets } from "./shared/useValueSets";
import { AllergyTable } from "./record/intake/AllergyTable";
import { errorText } from "./triage/helpers";

/** Catalogue "Clinical / specialist referral" (apps/documents/catalogue.py REF 1). */
const REFERRAL_LETTER = "DOC-REF-01";

/** Where an allergy review task opens: the client's allergies as a plain table. The
 * clinician a suspected allergy was assigned to confirms it, rules it out, or refers
 * the client when unsure. Recording and editing allergies stays in the intake. */
export function AllergiesPage() {
  const { patientId = "" } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const vs = useValueSets();
  const { accessToken } = useAuth();
  const { selectPatient } = usePatientContext();
  const { banner, error: bannerError } = useClientBanner(patientId);
  const [data, setData] = useState<IntakeAllergy | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const back = clientRecordPath(patientId, "snapshot");
  const close = () => (location.key !== "default" ? navigate(-1) : navigate(back));

  useEffect(() => {
    if (!accessToken) return;
    let cancelled = false;
    getIntakeAllergy(accessToken, patientId)
      .then((d) => !cancelled && setData(d))
      .catch((e) => !cancelled && setError(errorText(e, "Couldn't load allergies.")));
    return () => {
      cancelled = true;
    };
  }, [accessToken, patientId]);

  async function act(action: (token: string) => Promise<IntakeAllergy>) {
    if (!accessToken || busy) return;
    setBusy(true);
    setError(null);
    try {
      setData(await action(accessToken));
      notifyClientChanged(patientId);
    } catch (e) {
      setError(errorText(e, "Couldn't save the change."));
    } finally {
      setBusy(false);
    }
  }

  // Not sure: mark the review referred (it stays open and the allergy still warns),
  // then write the referral in the clinical / specialist referral letter.
  async function refer(record: IntakeAllergyRecord) {
    if (!accessToken || busy) return;
    setBusy(true);
    setError(null);
    try {
      await referAllergy(accessToken, record.id, {
        reason: `Suspected allergy to ${record.substance}`,
      });
      notifyClientChanged(patientId);
      selectPatient(patientId, banner?.name.trim() || "Client");
      navigate(`/clinical/documents/new/${REFERRAL_LETTER}`);
    } catch (e) {
      setError(errorText(e, "Couldn't start the referral."));
      setBusy(false);
    }
  }

  return (
    <div className="clinical-readable flex flex-col gap-3">
      <Breadcrumbs
        items={[
          { label: banner ? banner.name.trim() || "Client" : "Client", to: back },
          { label: "Allergies" },
        ]}
      />
      <SafetyBanner banner={banner} error={bannerError} />
      <PageHeader
        title="Allergies"
        actions={
          <button type="button" className={`${BTN_GHOST} ${BTN_SM}`} onClick={close}>
            <X aria-hidden className="h-4 w-4" />
            Close
          </button>
        }
      />
      <Card>
        <ErrorNote>{error}</ErrorNote>
        {!data ? (
          !error && <p className="text-[13px] text-ink-500">Loading…</p>
        ) : (
          <AllergyTable
            records={data.records}
            vs={vs}
            actions={(r) =>
              !r.review ? null : r.review.can_review ? (
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    className={`${BTN} ${BTN_SM}`}
                    disabled={busy}
                    onClick={() => void act((t) => verifyAllergy(t, r.id, "CONFIRMED"))}
                  >
                    Confirm
                  </button>
                  <button
                    type="button"
                    className={`${BTN_GHOST} ${BTN_SM}`}
                    disabled={busy}
                    onClick={() =>
                      void act((t) => updateAllergyRecord(t, r.id, { status: "REFUTED" }))
                    }
                  >
                    Rule out
                  </button>
                  {!r.review.referred && (
                    <button
                      type="button"
                      className={`${BTN_GHOST} ${BTN_SM}`}
                      disabled={busy}
                      onClick={() => void refer(r)}
                    >
                      Refer
                    </button>
                  )}
                </div>
              ) : (
                <span className="text-[12px] text-ink-500">
                  {r.review.referred ? "Referred" : "Under review"} · {r.review.reviewer}
                </span>
              )
            }
          />
        )}
      </Card>
    </div>
  );
}
