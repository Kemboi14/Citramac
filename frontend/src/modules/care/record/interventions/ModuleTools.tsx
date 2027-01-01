import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { DocumentLibrary } from "../../../../components/DocumentLibrary";
import { getClientFollowUps } from "../../../../lib/carePlanOutcomesApi";
import { clientRecordPath, psychiatryAssessmentPath } from "../../shared/recordRoutes";
import { BTN_GHOST, BTN_SM } from "../../shared/styles";
import { ErrorNote } from "../../shared/ui";
import { OatModule } from "../modules/ClinicalExtras";
import { LabsModule } from "../modules/LabsModule";
import { MarModule } from "../modules/MarModule";
import { ObservationModule } from "../modules/ObservationModule";
import { PrescribingModule } from "../modules/PrescribingModule";
import { RestrictiveModule } from "../modules/RestrictiveModule";
import { SafetyPlanModule } from "../modules/SafetyPlanModule";
import { SbarModule } from "../modules/SmallModules";
import { WithdrawalModule } from "../modules/WithdrawalModule";
import { FollowUpPanel } from "../outcomes/FollowUpPanel";
import { useRecordData } from "../useRecordData";

interface Target {
  patientId: string;
  clientName: string;
}

interface Tool {
  title: string;
  render: (target: Target) => ReactNode;
}

interface FullPage {
  label: string;
  to: (patientId: string) => string;
}

interface ModuleDef {
  tools: Tool[];
  page?: FullPage;
}

/** This client's follow-ups, as the record's Follow-up stage shows them. */
function ClientFollowUps({ patientId, clientName }: Target) {
  const [version, setVersion] = useState(0);
  const { data, error } = useRecordData(
    patientId,
    version,
    (token) => getClientFollowUps(token, patientId),
    "Couldn't load this client's follow-up.",
  );
  return (
    <>
      <ErrorNote>{error}</ErrorNote>
      <FollowUpPanel
        patientId={patientId}
        clientName={clientName}
        data={data}
        onChanged={() => setVersion((v) => v + 1)}
      />
    </>
  );
}

/** Each intervention module opens the system's own module for this client —
 * the same components and pages the record and sidebar use, so each concept
 * keeps one store (guide.md §4). Pages outside the record open scoped to the
 * client: the record selects it in the shared patient context, and the
 * admissions page takes `?patient=`. Medical review is drawn by the drawer:
 * its summary and its own form (MedicalReviewModule). Modules with no dedicated
 * module yet (psychosocial support, nutrition & fitness) record through the
 * delivery form only. Psychotherapy is a launcher (TherapyModule) drawn
 * by the drawer instead of a tool here; its sessions open on their own page.
 * Admission opens Inpatient Admissions for the client (InterventionsStage). */
const MODULES = new Map<string, ModuleDef>(
  Object.entries({
    emergency_care: {
      tools: [
        {
          title: "SBAR handover",
          render: ({ patientId }: Target) => <SbarModule patientId={patientId} />,
        },
      ],
    },
    observation_safety: {
      tools: [
        {
          title: "Observation & safety",
          render: ({ patientId }: Target) => <ObservationModule patientId={patientId} />,
        },
        {
          title: "Safety planning",
          render: ({ patientId }: Target) => <SafetyPlanModule patientId={patientId} />,
        },
      ],
    },
    blood_work: {
      tools: [
        {
          title: "Blood work",
          render: ({ patientId }: Target) => <LabsModule patientId={patientId} />,
        },
      ],
      page: { label: "Open Laboratory records", to: () => "/clinical/lims" },
    },
    appointments: {
      tools: [],
      page: {
        label: "Open this client's appointments",
        to: (patientId: string) => clientRecordPath(patientId, "follow-up"),
      },
    },
    psychiatry: {
      tools: [
        {
          title: "Medication orders",
          render: ({ patientId }: Target) => <PrescribingModule patientId={patientId} />,
        },
      ],
      page: {
        label: "Open psychiatric assessment & diagnosis",
        to: (patientId: string) => psychiatryAssessmentPath(patientId),
      },
    },
    withdrawal_management: {
      tools: [
        {
          title: "Withdrawal chart",
          render: ({ patientId }: Target) => <WithdrawalModule patientId={patientId} />,
        },
      ],
    },
    opioid_agonist_therapy: {
      tools: [
        {
          title: "OAT & naloxone",
          render: ({ patientId }: Target) => <OatModule patientId={patientId} />,
        },
      ],
    },
    psychiatric_nursing: {
      tools: [
        {
          title: "Medication administration (MAR)",
          render: ({ patientId }: Target) => <MarModule patientId={patientId} />,
        },
      ],
      page: {
        label: "Open Medication administration & nursing notes",
        to: () => "/clinical/ipd/nursing",
      },
    },
    restrictive_practice: {
      tools: [
        {
          title: "Restrictive practice",
          render: ({ patientId }: Target) => <RestrictiveModule patientId={patientId} />,
        },
      ],
    },
    attachments: {
      tools: [
        {
          title: "Client documents",
          render: ({ patientId }: Target) => <DocumentLibrary patientId={patientId} />,
        },
      ],
    },
    discharge: {
      tools: [],
      page: {
        label: "Open this client's discharge",
        to: (patientId: string) => `${clientRecordPath(patientId, "outcomes")}?tab=discharge`,
      },
    },
    follow_up_aftercare: {
      tools: [
        {
          title: "Follow-up",
          render: (target: Target) => <ClientFollowUps {...target} />,
        },
      ],
      page: {
        label: "Open this client's follow-up",
        to: (patientId: string) => clientRecordPath(patientId, "follow-up"),
      },
    },
  }),
);

export function ModuleTools({
  code,
  patientId,
  clientName,
}: {
  code: string;
  patientId: string;
  clientName: string;
}) {
  const def = MODULES.get(code);
  if (!def) return null;
  const { tools, page } = def;
  return (
    <div className="mt-4 flex flex-col gap-6">
      {tools.map((tool) => (
        <section
          key={tool.title}
          aria-label={tool.title}
          className="border-t border-surface-border pt-4 first:border-t-0 first:pt-0"
        >
          <h3 className="mb-3 text-sm font-bold text-ink-900">{tool.title}</h3>
          {tool.render({ patientId, clientName })}
        </section>
      ))}
      {page && (
        <Link to={page.to(patientId)} className={`${BTN_GHOST} ${BTN_SM} self-start`}>
          {page.label} ↗
        </Link>
      )}
    </div>
  );
}
