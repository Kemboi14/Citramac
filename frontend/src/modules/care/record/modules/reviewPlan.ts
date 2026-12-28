import type { MedicalReviewPlanInput, ReviewActionKind } from "../../../../lib/carePathwayApi";

/** One action being written: every field is kept, only its kind's are sent. */
export interface ActionDraft {
  key: string;
  kind: ReviewActionKind;
  text: string;
  assignee: string;
  due_at: string;
  tests: { code: string; name: string }[];
  priority: string;
  level: string;
  level_name: string;
  reason: string;
  urgency: string;
}

export interface PlanDraft {
  actions: ActionDraft[];
  /** The one action being written, not yet part of the plan. */
  open: ActionDraft | null;
  note: string;
  transfer: { destination: string; reason: string; urgency: string };
}

export const EMPTY_PLAN: PlanDraft = {
  actions: [],
  open: null,
  note: "",
  transfer: { destination: "", reason: "", urgency: "" },
};

export function newAction(kind: ReviewActionKind): ActionDraft {
  return {
    key: crypto.randomUUID(),
    kind,
    text: "",
    assignee: "",
    due_at: "",
    tests: [],
    priority: "routine",
    level: "",
    level_name: "",
    reason: "",
    urgency: "",
  };
}

/** Opened, with nothing entered yet. */
export function isUntouched(action: ActionDraft) {
  return JSON.stringify({ ...newAction(action.kind), key: action.key }) === JSON.stringify(action);
}

const written = (text: string) => text.trim().length >= 3;

export function actionReady(a: ActionDraft) {
  switch (a.kind) {
    case "LAB_TESTS":
      return a.tests.length > 0;
    case "OBSERVATION_LEVEL":
      return a.level !== "" && written(a.reason);
    case "PSYCHIATRIC_REVIEW":
      return a.urgency !== "";
    case "REPEAT_VITALS":
      return a.assignee !== "" && a.due_at !== "";
    default:
      return written(a.text) && a.assignee !== "" && a.due_at !== "";
  }
}

/** Whether the plan can be signed with this outcome. */
export function planReady(plan: PlanDraft, outcome: string) {
  const { destination, reason, urgency } = plan.transfer;
  // An open action is saved or closed first, so none is lost on signing.
  if (plan.open || !plan.actions.every(actionReady)) return false;
  if (outcome === "TRANSFER") return written(destination) && written(reason) && urgency !== "";
  if (outcome === "TREAT_AND_RE_REVIEW") return plan.actions.length > 0 || plan.note.trim() !== "";
  return true;
}

export function planPayload(plan: PlanDraft, outcome: string): MedicalReviewPlanInput {
  return {
    actions: plan.actions.map((a) => {
      switch (a.kind) {
        case "LAB_TESTS":
          return { kind: a.kind, codes: a.tests.map((t) => t.code), priority: a.priority };
        case "OBSERVATION_LEVEL":
          return { kind: a.kind, level: a.level, reason: a.reason };
        case "PSYCHIATRIC_REVIEW":
          return { kind: a.kind, urgent: a.urgency === "urgent" };
        case "REPEAT_VITALS":
          return { kind: a.kind, assignee: a.assignee, due_at: a.due_at };
        default:
          return { kind: a.kind, text: a.text, assignee: a.assignee, due_at: a.due_at };
      }
    }),
    note: plan.note,
    transfer: outcome === "TRANSFER" ? plan.transfer : null,
  };
}

/** The value a date-and-time field takes, `hours` from now. */
export function hoursFromNow(hours: number) {
  const at = new Date(Date.now() + hours * 3_600_000);
  return new Date(at.getTime() - at.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}
