from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.client_registry.models import Patient
from apps.clinical_encounter.models import Encounter
from apps.tenancy.models import Branch, TenantScopedModel

# Fund attribution — docs/01-OVERVIEW-AND-STANDARDS.md §1.3's SHA benefit funds
# plus the non-SHA payment rails from docs/07-CLINICAL-MODULES-SPEC.md §7.10.
FUND_SOURCE_CHOICES = [
    ("CASH", "Cash"),
    ("MPESA", "M-Pesa"),
    ("CARD", "Card"),
    ("CORPORATE", "Corporate Account"),
    ("PRIVATE_INSURANCE", "Private Insurance"),
    ("SHA_PRIMARY", "SHA Primary Healthcare Fund"),
    ("SHA_SHIF", "SHA Social Health Insurance Fund"),
    ("SHA_ECCIF", "SHA Emergency, Chronic & Critical Illness Fund"),
]


class CostCenter(TenantScopedModel):
    """docs/07-CLINICAL-MODULES-SPEC.md §7.10 — cost-center accounting per department."""

    name = models.CharField(max_length=150)
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True)

    def __str__(self):
        return self.name


class Invoice(TenantScopedModel):
    STATUS_CHOICES = [
        ("DRAFT", "Draft"),
        ("PENDING_PAYMENT", "Pending Payment"),
        ("PARTIALLY_PAID", "Partially Paid"),
        ("PAID", "Paid"),
        ("CANCELLED", "Cancelled"),
    ]

    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="invoices")
    encounter = models.ForeignKey(
        Encounter, on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices"
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="DRAFT")
    currency = models.CharField(max_length=3, default="KES")
    created_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    # Local business identifier (e.g. INV-…-01); a re-issue is a new invoice
    # with the next version that supersedes the previous one, which is
    # cancelled — never edited.
    number = models.CharField(max_length=40, blank=True)
    version = models.PositiveSmallIntegerField(default=1)
    supersedes = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="superseded_by"
    )

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "number"],
                condition=~Q(number=""),
                name="unique_invoice_number_per_org",
            )
        ]

    @property
    def total_amount(self):
        return sum((line.line_total for line in self.lines.all()), start=0)

    @property
    def amount_paid(self):
        """Payments against this invoice and every version it replaced: a
        re-issued invoice is the same bill, so money received against an
        earlier version still counts (the payments themselves never move)."""
        total, invoice, seen = 0, self, set()
        while invoice is not None and invoice.pk not in seen:
            seen.add(invoice.pk)
            total += sum((payment.amount for payment in invoice.payments.all()), start=0)
            invoice = invoice.supersedes
        return total

    def refresh_status(self):
        total, paid = self.total_amount, self.amount_paid
        if total > 0 and paid >= total:
            self.status = "PAID"
        elif paid > 0:
            self.status = "PARTIALLY_PAID"
        elif self.status not in ("DRAFT", "CANCELLED"):
            self.status = "PENDING_PAYMENT"
        self.save(update_fields=["status"])

    def __str__(self):
        return f"Invoice for {self.patient} ({self.status})"


class InvoiceLine(TenantScopedModel):
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="lines")
    cost_center = models.ForeignKey(CostCenter, on_delete=models.SET_NULL, null=True, blank=True)
    description = models.CharField(max_length=255)
    fund_source = models.CharField(max_length=20, choices=FUND_SOURCE_CHOICES, default="CASH")
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=14, decimal_places=2)
    # The documented delivered service this line bills, when generated from
    # the client record (FHIR Invoice.lineItem.chargeItemReference).
    charge_item = models.ForeignKey(
        "care_pathway.ChargeItem",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )

    @property
    def line_total(self):
        return self.quantity * self.unit_price

    def __str__(self):
        return f"{self.description} x{self.quantity}"


class Payment(TenantScopedModel):
    METHOD_CHOICES = [
        ("CASH", "Cash"),
        ("MPESA", "M-Pesa"),
        ("CARD", "Card"),
        ("CORPORATE", "Corporate Account"),
        ("INSURANCE", "Insurance"),
    ]

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    method = models.CharField(max_length=20, choices=METHOD_CHOICES)
    reference = models.CharField(max_length=100, blank=True)
    received_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    paid_at = models.DateTimeField(default=timezone.now)
    # Client-generated key per payment attempt: a retried POST returns the
    # payment already recorded instead of recording it twice.
    idempotency_key = models.CharField(max_length=64, blank=True)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "idempotency_key"],
                condition=~Q(idempotency_key=""),
                name="unique_payment_idempotency_key",
            )
        ]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.invoice.refresh_status()

    def __str__(self):
        return f"{self.amount} {self.invoice.currency} via {self.get_method_display()}"


class PaymentOverride(TenantScopedModel):
    """
    "Emergency — give now, bill later" for one medication or lab order whose
    payment is not cleared (apps.billing.gate.order_clearance). Recorded by a
    senior clinician (`clinical.cosign`) with the clinical reason; the order's
    charge still goes on the client's bill. Append-only: one per order, never
    edited or deleted; audited like every model save.
    """

    prescription_item = models.OneToOneField(
        "clinical_encounter.PrescriptionItem",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="payment_override",
    )
    lab_order = models.OneToOneField(
        "lims.LabOrder",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="payment_override",
    )
    reason = models.TextField()
    overridden_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    overridden_at = models.DateTimeField(default=timezone.now)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(prescription_item__isnull=False, lab_order__isnull=True)
                    | Q(prescription_item__isnull=True, lab_order__isnull=False)
                ),
                name="payment_override_one_order",
            )
        ]

    def __str__(self):
        return f"Emergency override by {self.overridden_by} at {self.overridden_at:%Y-%m-%d %H:%M}"
