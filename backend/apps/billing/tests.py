"""Payment clearance for medication and lab orders (apps.billing.gate,
apps.billing.order_payments; owner decisions 2026-11-30): ordering is never
blocked; the lab collects, and the pharmacy dispenses, once the order is cleared."""

from unittest.mock import patch

from django.urls import reverse
from rest_framework.test import APITestCase

from apps.accounts.models import Role, User
from apps.accounts.tokens import issue_tokens
from apps.client_registry.models import Patient
from apps.clinical_encounter.models import Encounter
from apps.insurance_claims.models import Insurer, PreAuthorization
from apps.tenancy.context import clear_tenant_context, platform_admin_context
from apps.tenancy.models import Organization

from .gate import order_clearance, payer_clearance
from .models import PaymentOverride


class OrderPaymentFixture(APITestCase):
    def setUp(self):
        from apps.care_pathway.models import BillingService
        from apps.dha_interop.models import LoincCodeIndex

        self.addCleanup(clear_tenant_context)
        with platform_admin_context():
            self.org = Organization.objects.create(
                name="Org", slug="org", facility_type="MENTAL_HEALTH_MHP"
            )
            self.doctor = self._user("doctor@org.test", "Doctor")
            self.cashier = self._user("cashier@org.test", "Billing Clerk")
            self.senior = self._user("psych@org.test", "Psychiatrist")
            self.lab = self._user("lab@org.test", "Lab Technician")
            self.patient = Patient.objects.create(
                organization=self.org,
                first_name="Faith",
                last_name="Mwangi",
                gender="FEMALE",
                date_of_birth="1997-03-14",
                payer="SELF_PAY",
            )
            self.encounter = Encounter.objects.create(organization=self.org, patient=self.patient)
            self.loinc = LoincCodeIndex.objects.get(code="2345-7")
            self.glucose = BillingService.objects.create(
                organization=self.org, name="Blood glucose", category="Laboratory", rate="500.00"
            )
            self.unpriced = BillingService.objects.create(
                organization=self.org, name="HbA1c", category="Laboratory"
            )

    def _user(self, email, role):
        user = User.objects.create_user(
            email=email, password="Password123!", organization=self.org, is_active=True
        )
        user.roles.add(Role.objects.get(name=role, organization=None))
        return user

    def auth(self, user):
        return {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(user)[0]}"}

    def order_lab(self):
        response = self.client.post(
            reverse("lab-order-list"),
            {"encounter": str(self.encounter.id), "loinc_code": self.loinc.code},
            format="json",
            **self.auth(self.doctor),
        )
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["id"]

    def collect(self, order_id):
        return self.client.post(
            reverse("lab-specimen-list"),
            {"lab_order": order_id, "specimen_type": "Venous blood"},
            format="json",
            **self.auth(self.lab),
        )

    def clearance(self, order_id):
        from apps.lims.models import LabOrder

        with platform_admin_context():
            return order_clearance(lab_order=LabOrder.objects.get(pk=order_id))


class OrderPaymentTests(OrderPaymentFixture):
    def test_ordering_is_never_blocked_and_collection_waits_for_payment(self):
        order_id = self.order_lab()
        refused = self.collect(order_id)
        self.assertEqual(refused.status_code, 402)
        error = refused.data["error"]
        self.assertEqual(error["code"], "PAYMENT_NOT_CLEARED")
        self.assertEqual(error["clearance"]["basis"], "NOT_ON_BILL")
        self.assertIn("Orders awaiting payment", error["message"])

    def test_the_cashier_adds_it_to_the_bill_and_payment_clears_it(self):
        from apps.insurance_claims import workspace

        order_id = self.order_lab()
        listed = self.client.get(
            reverse("billing-orders-awaiting-payment"), **self.auth(self.cashier)
        ).data["orders"]
        self.assertEqual([(o["kind"], o["id"]) for o in listed], [("lab", order_id)])
        url = reverse("billing-order-add-to-bill", args=["lab", order_id])
        self.assertEqual(
            self.client.post(
                url, {"service": str(self.glucose.id)}, **self.auth(self.doctor)
            ).status_code,
            403,
        )
        unpriced = self.client.post(
            url, {"service": str(self.unpriced.id)}, **self.auth(self.cashier)
        )
        self.assertEqual(unpriced.status_code, 400)
        self.assertIn("no price", str(unpriced.data["service"]))
        added = self.client.post(
            url, {"service": str(self.glucose.id), "quantity": 1}, **self.auth(self.cashier)
        )
        self.assertEqual(added.status_code, 201, added.data)
        self.assertEqual(added.data["clearance"]["basis"], "AWAITING_PAYMENT")
        self.assertEqual(
            self.client.post(
                url, {"service": str(self.glucose.id)}, **self.auth(self.cashier)
            ).status_code,
            400,
        )  # once per order
        self.assertEqual(self.collect(order_id).status_code, 402)
        with platform_admin_context():
            workspace.issue_invoice(self.cashier, self.patient)
            workspace.record_payment(
                self.cashier, self.patient, {"method": "CASH", "amount": "500"}
            )
        self.assertEqual(self.clearance(order_id)["basis"], "PAID")
        self.assertEqual(self.collect(order_id).status_code, 201)
        self.assertEqual(
            self.client.get(
                reverse("billing-orders-awaiting-payment"), **self.auth(self.cashier)
            ).data["orders"],
            [],
        )

    def test_payers_that_clear_without_paying_item_by_item(self):
        with platform_admin_context():
            self.assertIsNone(payer_clearance(self.patient))
            for payer, basis in (("EMPLOYER", "EMPLOYER"), ("WAIVER", "WAIVER")):
                self.patient.payer = payer
                self.assertEqual(payer_clearance(self.patient)["basis"], basis)
            insurer = Insurer.objects.create(organization=self.org, name="CIC")
            self.patient.payer, self.patient.insurer = "PRIVATE", insurer
            self.assertEqual(payer_clearance(self.patient)["label"], "Insurance — CIC")
            insurer.active = False
            self.assertIsNone(payer_clearance(self.patient))  # a retired insurer clears nothing
            self.patient.payer, self.patient.insurer = "SELF_PAY", None
            self.patient.insurance_coverages.create(
                organization=self.org,
                scheme_type="SHA_SHIF",
                sha_verified=True,
                sha_premium_compliant=True,
            )
            self.assertEqual(payer_clearance(self.patient)["basis"], "SHA")

    def test_an_inpatient_is_billed_to_the_admission(self):
        with patch("apps.care_pathway.services.current_admission", return_value=object()):
            with platform_admin_context():
                self.assertEqual(payer_clearance(self.patient)["basis"], "INPATIENT")

    def test_an_approved_pre_authorisation_clears_its_encounter(self):
        order_id = self.order_lab()
        with platform_admin_context():
            PreAuthorization.objects.create(
                organization=self.org,
                patient=self.patient,
                encounter=self.encounter,
                status="APPROVED",
            )
        self.assertEqual(self.collect(order_id).status_code, 201)

    def test_emergency_override_is_senior_only_reasoned_and_once(self):
        order_id = self.order_lab()
        url = reverse("billing-order-emergency", args=["lab", order_id])
        self.assertEqual(
            self.client.post(
                url, {"reason": "Suspected hypoglycaemia"}, **self.auth(self.doctor)
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(url, {"reason": ""}, **self.auth(self.senior)).status_code, 400
        )
        done = self.client.post(
            url, {"reason": "Suspected hypoglycaemia"}, **self.auth(self.senior)
        )
        self.assertEqual(done.status_code, 201, done.data)
        self.assertEqual(done.data["clearance"]["basis"], "EMERGENCY")
        self.assertIn("Suspected hypoglycaemia", done.data["clearance"]["detail"])
        self.assertEqual(
            self.client.post(url, {"reason": "Again"}, **self.auth(self.senior)).status_code, 400
        )
        self.assertEqual(self.collect(order_id).status_code, 201)
        with platform_admin_context():
            self.assertEqual(PaymentOverride.objects.get().overridden_by, self.senior)

    def test_the_awaiting_list_is_not_for_everyone(self):
        receptionist = None
        with platform_admin_context():
            receptionist = User.objects.create_user(
                email="desk@org.test",
                password="Password123!",
                organization=self.org,
                is_active=True,
            )
        self.assertEqual(
            self.client.get(
                reverse("billing-orders-awaiting-payment"), **self.auth(receptionist)
            ).status_code,
            403,
        )


class ChargeOnHandoverTests(OrderPaymentFixture):
    """Cleared orders are charged when handed over, at the linked tariff line."""

    def setUp(self):
        super().setUp()
        with platform_admin_context():
            Patient.objects.filter(pk=self.patient.pk).update(payer="WAIVER")

    def charges(self):
        from apps.care_pathway.models import ChargeItem

        with platform_admin_context():
            return list(ChargeItem.objects.filter(patient=self.patient))

    def test_a_collected_sample_is_charged_at_the_linked_line(self):
        with platform_admin_context():
            type(self.glucose).objects.filter(pk=self.glucose.pk).update(lab_test=self.loinc)
        order_id = self.order_lab()
        self.assertEqual(self.collect(order_id).status_code, 201)
        [charge] = self.charges()
        self.assertEqual((str(charge.lab_order_id), charge.service_id), (order_id, self.glucose.id))
        self.assertEqual(str(charge.unit_price), "500.00")

    def test_without_a_link_it_is_listed_and_the_cashier_can_teach_the_line(self):
        first = self.order_lab()
        self.collect(first)
        self.assertEqual(self.charges(), [])
        listed = self.client.get(
            reverse("billing-orders-awaiting-payment"), **self.auth(self.cashier)
        ).data["not_charged"]
        self.assertEqual([(r["kind"], r["id"]) for r in listed], [("lab", first)])
        added = self.client.post(
            reverse("billing-order-add-to-bill", args=["lab", first]),
            {"service": str(self.glucose.id), "quantity": 1, "remember": True},
            format="json",
            **self.auth(self.cashier),
        )
        self.assertEqual(added.status_code, 201, added.data)
        with platform_admin_context():
            self.glucose.refresh_from_db()
        self.assertEqual(self.glucose.lab_test_id, self.loinc.code)
        second = self.order_lab()
        self.collect(second)
        self.assertEqual(len(self.charges()), 2)  # the next one charged automatically
        self.assertEqual(
            self.client.get(
                reverse("billing-orders-awaiting-payment"), **self.auth(self.cashier)
            ).data["not_charged"],
            [],
        )

    def test_a_self_pay_order_paid_upfront_is_not_charged_twice(self):
        from apps.insurance_claims import workspace

        with platform_admin_context():
            Patient.objects.filter(pk=self.patient.pk).update(payer="SELF_PAY")
            type(self.glucose).objects.filter(pk=self.glucose.pk).update(lab_test=self.loinc)
            self.patient.refresh_from_db()
        order_id = self.order_lab()
        self.client.post(
            reverse("billing-order-add-to-bill", args=["lab", order_id]),
            {"service": str(self.glucose.id)},
            **self.auth(self.cashier),
        )
        with platform_admin_context():
            workspace.issue_invoice(self.cashier, self.patient)
            workspace.record_payment(
                self.cashier, self.patient, {"method": "CASH", "amount": "500"}
            )
        self.assertEqual(self.collect(order_id).status_code, 201)
        self.assertEqual(len(self.charges()), 1)

    def test_paying_for_an_order_clears_it_despite_an_older_debt(self):
        from apps.care_pathway import pricing
        from apps.care_pathway.models import ChargeItem
        from apps.insurance_claims import workspace

        with platform_admin_context():
            Patient.objects.filter(pk=self.patient.pk).update(payer="SELF_PAY")
            self.patient.refresh_from_db()
            ChargeItem.objects.create(  # an older consultation, still unpaid
                organization=self.org,
                patient=self.patient,
                quantity=2,
                **pricing.charge_fields(self.glucose, self.patient),
            )
        order_id = self.order_lab()
        self.client.post(
            reverse("billing-order-add-to-bill", args=["lab", order_id]),
            {"service": str(self.glucose.id)},
            **self.auth(self.cashier),
        )
        with platform_admin_context():
            workspace.issue_invoice(self.cashier, self.patient)
            workspace.record_payment(
                self.cashier, self.patient, {"method": "CASH", "amount": "500"}
            )
        self.assertEqual(self.collect(order_id).status_code, 201)

    def test_an_order_on_the_bill_is_not_charged_again_after_an_override(self):
        """Audit 2026-12-07: add to bill → emergency override → hand over → one charge."""
        with platform_admin_context():
            Patient.objects.filter(pk=self.patient.pk).update(payer="SELF_PAY")
            type(self.glucose).objects.filter(pk=self.glucose.pk).update(lab_test=self.loinc)
        order_id = self.order_lab()
        self.client.post(
            reverse("billing-order-add-to-bill", args=["lab", order_id]),
            {"service": str(self.glucose.id)},
            **self.auth(self.cashier),
        )
        self.client.post(
            reverse("billing-order-emergency", args=["lab", order_id]),
            {"reason": "Suspected hypoglycaemia"},
            **self.auth(self.senior),
        )
        self.assertEqual(self.collect(order_id).status_code, 201)
        self.assertEqual(len(self.charges()), 1)
