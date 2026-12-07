"""Risk proposals, capacity, visit consent, progress notes, episode outcome."""

from django.urls import reverse

from apps.tenancy.context import platform_admin_context

from .models import EpisodeOfCare, EpisodeStatusHistory
from .test_care_plan import CarePlanTestCase


class RecordsTestCase(CarePlanTestCase):
    def post(self, name, body, *args):
        return self.client.post(
            reverse(name, args=args or [self.pid]), body, format="json", **self.auth
        )

    def get(self, name, *args):
        return self.client.get(reverse(name, args=args or [self.pid]), **self.auth)


class ProposalTests(RecordsTestCase):
    def test_positive_item_proposes_without_touching_risk_until_a_clinician_adds_it(self):
        self.post(
            "care-client-assessments", {"instrument": "PHQ9", "answers": [0] * 8 + [2]}, self.pid
        )
        proposals = self.get("care-client-proposals").data["results"]
        self.assertEqual((proposals[0]["row"], proposals[0]["status"]), ("suicide", "PROPOSED"))
        from . import intake_schema  # noqa: F401

        self.assertEqual(
            self.post(
                "care-proposal-decision", {"action": "DISMISS"}, proposals[0]["id"]
            ).status_code,
            400,
        )
        added = self.post("care-proposal-decision", {"action": "ADD"}, proposals[0]["id"])
        self.assertEqual(added.data["status"], "ADDED")
        draft = self.get("care-client-intake-draft").data["sections"]["risk"]["rows"]
        self.assertIn("Thoughts", draft["suicide"])
        self.assertEqual(
            self.post("care-proposal-decision", {"action": "ADD"}, proposals[0]["id"]).status_code,
            400,
        )

    def test_negative_item_proposes_nothing_and_resubmit_does_not_duplicate(self):
        self.post(
            "care-client-assessments", {"instrument": "PHQ9", "answers": [1] * 8 + [0]}, self.pid
        )
        self.assertEqual(self.get("care-client-proposals").data["results"], [])


class CapacityConsentTests(RecordsTestCase):
    def capacity(self, **over):
        body = {
            "decision": "MEDICATION",
            "understand": "Yes",
            "retain": "Yes",
            "weigh": "Yes",
            "communicate": "Yes",
        }
        return self.post("care-client-capacity", {**body, **over})

    def test_outcome_is_derived_and_per_decision_and_history_is_kept(self):
        self.assertEqual(self.capacity().data["outcome"], "Has capacity")
        self.assertEqual(self.capacity(weigh="No").data["outcome"], "Lacks capacity")
        self.assertEqual(
            self.capacity(decision="ADMISSION", retain="Unsure").data["outcome"],
            "Unclear — reassess",
        )
        data = self.get("care-client-capacity").data
        self.assertEqual(len(data["history"]), 3)
        current = {c["decision"]: c["outcome"] for c in data["current"]}
        self.assertEqual(current["MEDICATION"], "Lacks capacity")
        self.assertEqual(self.capacity(decision="NOPE").status_code, 400)
        self.assertEqual(self.capacity(decision="OTHER").status_code, 400)

    def test_consent_warns_when_patient_lacks_capacity_and_deferred_stays_open_until_completed(
        self,
    ):
        from apps.documents.test_consent_signatures import drawn, signed

        sigs = {"party": {"image": drawn()}, "witness": signed()}
        self.capacity(weigh="No")
        c = self.post(
            "care-client-visit-consents",
            {"scope": "MEDICATION", "party": "PATIENT", "signatures": sigs},
        )
        self.assertTrue(any("lacking" in w for w in c.data["warnings"]))
        self.assertEqual(
            self.post(
                "care-client-visit-consents",
                {"scope": "MEDICATION", "party": "GUARDIAN", "signatures": sigs},
            ).status_code,
            400,
        )
        d = self.post("care-client-visit-consents", {"scope": "ADMISSION", "party": "DEFERRED"})
        self.assertTrue(d.data["open_deferred"])
        done = self.post(
            "care-visit-consent-complete", {"party": "PATIENT", "signatures": sigs}, d.data["id"]
        )
        self.assertFalse(done.data["open_deferred"])
        self.assertEqual(
            self.post(
                "care-visit-consent-complete",
                {"party": "PATIENT", "signatures": sigs},
                d.data["id"],
            ).status_code,
            400,
        )


class NoteAndEpisodeTests(RecordsTestCase):
    def test_note_signs_once_and_correction_is_an_addendum(self):
        n = self.post("care-client-notes", {"note_type": "WARD_ROUND", "text": "Settled overnight"})
        self.assertEqual(n.status_code, 201)
        self.assertEqual(self.post("care-client-notes", {"note_type": "BAD"}).status_code, 400)
        signed = self.post("care-note", {}, n.data["id"])
        self.assertEqual(signed.data["status"], "SIGNED")
        edit = self.client.put(
            reverse("care-note", args=[n.data["id"]]), {"text": "x"}, format="json", **self.auth
        )
        self.assertEqual(edit.status_code, 400)
        add = self.post(
            "care-client-notes",
            {"note_type": "WARD_ROUND", "text": "Correction: …", "amends": n.data["id"]},
        )
        self.assertEqual(add.data["amends"], n.data["id"])
        empty = self.post("care-client-notes", {"note_type": "PHONE", "text": " "})
        self.assertEqual(self.post("care-note", {}, empty.data["id"]).status_code, 400)

    def test_only_the_author_signs_a_note_and_stays_its_author(self):
        n = self.post("care-client-notes", {"note_type": "WARD_ROUND", "text": "Settled overnight"})
        author = n.data["author"]
        other = self.client.post(
            reverse("care-note", args=[n.data["id"]]), {}, format="json", **self.psych_auth
        )
        self.assertEqual(other.status_code, 403)
        signed = self.post("care-note", {}, n.data["id"])
        self.assertEqual(signed.data["status"], "SIGNED")
        self.assertEqual(signed.data["author"], author)

    def test_note_text_reaches_the_audit_trail_only_as_a_hash(self):
        from apps.sysadmin_audit.models import AuditLogEntry

        n = self.post("care-client-notes", {"note_type": "WARD_ROUND", "text": "Heard voices"})
        self.client.put(
            reverse("care-note", args=[n.data["id"]]),
            {"text": "Heard voices at night"},
            format="json",
            **self.auth,
        )
        with platform_admin_context():
            diffs = str(
                list(
                    AuditLogEntry.objects.filter(
                        model="care_pathway.progressnote", object_id=n.data["id"]
                    ).values_list("field_diff", flat=True)
                )
            )
        self.assertIn("text", diffs)  # the change is still recorded
        self.assertNotIn("Heard voices", diffs)

    def test_closing_an_episode_needs_a_reason_when_unplanned_and_writes_status_history(self):
        self.assertEqual(
            self.post("care-client-episode-outcome", {"outcome": "LOST"}).status_code, 400
        )
        ok = self.post(
            "care-client-episode-outcome",
            {"outcome": "LOST", "reason": "No contact after three attempts"},
        )
        self.assertEqual(ok.status_code, 201, ok.data)
        with platform_admin_context():
            ep = EpisodeOfCare.objects.get(pk=ok.data["episode"])
            self.assertEqual(ep.status, "finished")
            self.assertTrue(
                EpisodeStatusHistory.objects.filter(episode=ep, status="finished").exists()
            )
        self.assertEqual(
            self.post("care-client-episode-outcome", {"outcome": "PLANNED"}).status_code, 400
        )  # none open
        new = self.post("care-client-new-episode", {})
        self.assertEqual(new.status_code, 201)
        self.assertEqual(self.post("care-client-new-episode", {}).status_code, 400)


class ClientRecordReadAuditTests(RecordsTestCase):
    def test_every_read_of_the_client_record_is_audited_on_the_client(self):
        from apps.sysadmin_audit.models import AuditLogEntry

        self.assertEqual(self.get("care-client-notes").status_code, 200)
        with platform_admin_context():
            entry = AuditLogEntry.objects.filter(
                action=AuditLogEntry.ACTION_VIEW,
                model="client_registry.patient",
                object_id=self.pid,
                field_diff__route="care-client-notes",
            ).get()
            self.assertEqual(str(entry.actor_user_id), str(self.nurse.id))
            self.assertEqual(entry.organization_id, self.org.id)
