from django.db import models
from django.utils import timezone

from apps.clinical_encounter.models import PrescriptionItem
from apps.dha_interop.models import NationalDrugIndex
from apps.tenancy.models import Branch, TenantScopedModel


class Store(TenantScopedModel):
    """Multi-store management — docs/07-CLINICAL-MODULES-SPEC.md §7.6."""

    STORE_TYPE_CHOICES = [
        ("BULK", "Bulk Store"),
        ("SUB_STORE", "Sub-Store"),
        ("WARD", "Ward Pharmacy"),
        ("OUTPATIENT", "Outpatient Dispensing"),
    ]

    name = models.CharField(max_length=150)
    store_type = models.CharField(max_length=20, choices=STORE_TYPE_CHOICES)
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True)

    def __str__(self):
        return f"{self.name} ({self.get_store_type_display()})"


class DrugStockItem(TenantScopedModel):
    """A batch of a drug at a store — docs/07-CLINICAL-MODULES-SPEC.md §7.6's FEFO tracking."""

    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="stock_items")
    drug = models.ForeignKey(NationalDrugIndex, on_delete=models.PROTECT, related_name="+")
    batch_number = models.CharField(max_length=100)
    expiry_date = models.DateField()
    quantity_on_hand = models.PositiveIntegerField(default=0)
    # Cost per unit (KES), the weighted average of what was received into this
    # batch with a cost (apps.pharmacy.valuation). Null until a cost is given.
    unit_cost = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["store", "drug", "batch_number"], name="unique_batch_per_store_drug"
            )
        ]
        ordering = ["expiry_date"]  # FEFO — earliest-expiring batch first, by default query order

    def __str__(self):
        return f"{self.drug.generic_name} batch {self.batch_number} (exp {self.expiry_date})"


class StockLevel(TenantScopedModel):
    """
    The least of a medicine a store should hold — its reorder level — set by the
    pharmacist (apps.pharmacy.stock_alerts). At or below it, the medicine is on
    the store's low-stock list and in the daily stock alert. Configuration, not
    a record: changed in place, every change in the audit trail. Inventory, not
    patient data: no FHIR resource.
    """

    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="levels")
    drug = models.ForeignKey(NationalDrugIndex, on_delete=models.PROTECT, related_name="+")
    minimum = models.PositiveIntegerField()
    set_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    set_at = models.DateTimeField(default=timezone.now)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["store", "drug"], name="one_level_per_store_drug")
        ]

    def __str__(self):
        return f"{self.drug} minimum {self.minimum} at {self.store.name}"


class StockReceipt(TenantScopedModel):
    """
    One delivery received into a store (goods received note): who supplied it,
    under which delivery note or invoice, when it arrived and who received it.
    Append-only. Each line is a RECEIPT StockMovement pointing here, so every
    unit taken into stock can be traced to the delivery it came with. Inventory,
    not patient data: no FHIR resource.
    """

    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="receipts")
    supplier = models.CharField(max_length=200)
    reference = models.CharField(
        max_length=100, help_text="The supplier's delivery note or invoice number."
    )
    received_on = models.DateField()
    note = models.TextField(blank=True)
    received_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    recorded_at = models.DateTimeField(default=timezone.now)
    # Stable id from the client so a retried submission records the delivery once.
    client_request_id = models.UUIDField()

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "client_request_id"],
                name="unique_stock_receipt_request",
            )
        ]
        ordering = ["-received_on", "-recorded_at"]

    def __str__(self):
        return f"{self.supplier} {self.reference} → {self.store.name} ({self.received_on})"


class StockTake(TenantScopedModel):
    """
    A physical count of a store's stock (apps.pharmacy.stocktake). Counted batch
    by batch while OPEN; finalising turns each difference into a stock count
    correction (StockAdjustment) linked here; a batch not counted is left as it
    is. One open stock-take per store. Cancelled with a reason, never deleted.
    Inventory, not patient data: no FHIR resource.
    """

    STATUS_OPEN = "OPEN"
    STATUS_FINALISED = "FINALISED"
    STATUS_CANCELLED = "CANCELLED"
    STATUS_CHOICES = [
        (STATUS_OPEN, "Counting"),
        (STATUS_FINALISED, "Finalised"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="stock_takes")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_OPEN)
    note = models.TextField(blank=True)
    started_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    started_at = models.DateTimeField(default=timezone.now)
    closed_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["store"],
                condition=models.Q(status="OPEN"),
                name="one_open_stock_take_per_store",
            )
        ]
        ordering = ["-started_at"]

    def __str__(self):
        return f"Stock-take {self.store.name} {self.started_at:%Y-%m-%d} ({self.status})"


class StockTakeLine(TenantScopedModel):
    """
    One batch counted in a stock-take: what was on the shelf, and what the system
    held at the moment it was counted (so stock dispensed after the count is kept
    when the difference is applied). Recounted in place while the stock-take is open.
    """

    stock_take = models.ForeignKey(StockTake, on_delete=models.PROTECT, related_name="lines")
    stock_item = models.ForeignKey(
        DrugStockItem, on_delete=models.PROTECT, related_name="stock_take_lines"
    )
    expected = models.IntegerField(help_text="Stock on hand when this batch was counted.")
    counted = models.PositiveIntegerField()
    note = models.CharField(max_length=255, blank=True)
    counted_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    counted_at = models.DateTimeField(default=timezone.now)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["stock_take", "stock_item"], name="one_line_per_batch_per_stock_take"
            )
        ]
        ordering = ["stock_item__drug__generic_name", "stock_item__expiry_date"]

    @property
    def difference(self):
        return self.counted - self.expected


class StockAdjustment(TenantScopedModel):
    """
    A correction to one batch's stock on hand, with its reason and who made it.
    Append-only; its ADJUSTMENT StockMovement carries the quantity. The reason
    fixes the direction (apps.pharmacy.adjustments). Inventory, not patient
    data: no FHIR resource.
    """

    REASON_CHOICES = [
        ("COUNT_CORRECTION", "Stock count correction"),
        ("RECEIPT_ERROR", "Delivery entered wrongly"),
        ("DAMAGED", "Damaged"),
        ("LOST_OR_STOLEN", "Lost or stolen"),
        ("EXPIRED_DESTROYED", "Expired and destroyed"),
    ]

    stock_item = models.ForeignKey(
        DrugStockItem, on_delete=models.PROTECT, related_name="adjustments"
    )
    reason = models.CharField(max_length=20, choices=REASON_CHOICES)
    quantity = models.IntegerField(help_text="Positive adds to stock, negative takes from it.")
    note = models.TextField()
    receipt = models.ForeignKey(
        StockReceipt,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="corrections",
        help_text="The delivery being corrected (reason RECEIPT_ERROR).",
    )
    stock_take = models.ForeignKey(
        StockTake,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="adjustments",
        help_text="The stock-take whose count this correction applies.",
    )
    recorded_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    recorded_at = models.DateTimeField(default=timezone.now)
    client_request_id = models.UUIDField()

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "client_request_id"],
                name="unique_stock_adjustment_request",
            )
        ]
        ordering = ["-recorded_at"]

    def __str__(self):
        return f"{self.get_reason_display()} {self.quantity:+d} — {self.stock_item}"


class SupplierReturn(TenantScopedModel):
    """
    Stock sent back to a supplier from one store: supplier, their return or
    credit note, date, reason. Append-only. Each line is a RETURN StockMovement
    pointing here. Inventory, not patient data: no FHIR resource.
    """

    REASON_CHOICES = [
        ("EXPIRED", "Expired or short-dated"),
        ("DAMAGED", "Damaged"),
        ("RECALLED", "Recalled by the manufacturer or regulator"),
        ("WRONG_ITEM", "Not ordered or wrong item"),
        ("OTHER", "Other"),
    ]

    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="supplier_returns")
    supplier = models.CharField(max_length=200)
    reference = models.CharField(
        max_length=100, help_text="The return note or the supplier's credit note number."
    )
    returned_on = models.DateField()
    reason = models.CharField(max_length=20, choices=REASON_CHOICES)
    note = models.TextField(blank=True)
    receipt = models.ForeignKey(
        StockReceipt,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="returns",
        help_text="The delivery the stock came with, when known.",
    )
    returned_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    recorded_at = models.DateTimeField(default=timezone.now)
    client_request_id = models.UUIDField()

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "client_request_id"],
                name="unique_supplier_return_request",
            )
        ]
        ordering = ["-returned_on", "-recorded_at"]

    def __str__(self):
        return f"Return {self.reference} to {self.supplier} from {self.store.name}"


class StockTransfer(TenantScopedModel):
    """
    Stock moved from one store to another, sent and received in one step
    (apps.pharmacy.transfers). Append-only. Each line is a TRANSFER_OUT movement
    at the source and a TRANSFER_IN at the destination, both pointing here.
    Inventory, not patient data: no FHIR resource.
    """

    from_store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="transfers_out")
    to_store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="transfers_in")
    transferred_on = models.DateField()
    note = models.TextField(blank=True)
    transferred_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    recorded_at = models.DateTimeField(default=timezone.now)
    client_request_id = models.UUIDField()
    # A transfer that issues (part of) a ward's request (apps.pharmacy.requests).
    stock_request = models.ForeignKey(
        "StockRequest", on_delete=models.PROTECT, null=True, blank=True, related_name="issues"
    )

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "client_request_id"],
                name="unique_stock_transfer_request",
            )
        ]
        ordering = ["-transferred_on", "-recorded_at"]

    def __str__(self):
        return f"Transfer {self.from_store.name} → {self.to_store.name} ({self.transferred_on})"


class StockMovement(TenantScopedModel):
    MOVEMENT_TYPE_CHOICES = [
        ("RECEIPT", "Receipt"),
        ("TRANSFER_OUT", "Transfer Out"),
        ("TRANSFER_IN", "Transfer In"),
        ("DISPENSE", "Dispense"),
        ("ADJUSTMENT", "Adjustment"),
        ("RETURN", "Return to supplier"),
        ("DISPENSE_REVERSAL", "Dispense reversed"),
        ("IMPORT", "Opening balance import"),
    ]

    stock_item = models.ForeignKey(
        DrugStockItem, on_delete=models.PROTECT, related_name="movements"
    )
    movement_type = models.CharField(max_length=20, choices=MOVEMENT_TYPE_CHOICES)
    quantity = models.IntegerField(help_text="Positive for inbound, negative for outbound.")
    # A receipt line: the cost per unit (KES) and, when received in packs, how many.
    unit_cost = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    packs = models.PositiveIntegerField(null=True, blank=True)
    moved_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    moved_at = models.DateTimeField(default=timezone.now)
    receipt = models.ForeignKey(
        StockReceipt, on_delete=models.PROTECT, null=True, blank=True, related_name="lines"
    )
    adjustment = models.OneToOneField(
        StockAdjustment,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="movement",
    )
    supplier_return = models.ForeignKey(
        SupplierReturn, on_delete=models.PROTECT, null=True, blank=True, related_name="lines"
    )
    transfer = models.ForeignKey(
        StockTransfer, on_delete=models.PROTECT, null=True, blank=True, related_name="movements"
    )
    # DISPENSE / DISPENSE_REVERSAL: the dispense this movement records.
    dispense_record = models.ForeignKey(
        "DispenseRecord",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="movements",
    )

    def __str__(self):
        return f"{self.get_movement_type_display()} {self.quantity} — {self.stock_item}"


class DispenseRecord(TenantScopedModel):
    """
    E-prescription fulfillment — docs/07-CLINICAL-MODULES-SPEC.md §7.6.
    Which batch(es) were used is recorded via the linked StockMovement
    records (apps.pharmacy.fefo picks the earliest-expiring batch with
    enough stock); this row is the dispense event itself.
    """

    prescription_item = models.ForeignKey(
        PrescriptionItem, on_delete=models.PROTECT, related_name="dispense_records"
    )
    stock_item = models.ForeignKey(
        DrugStockItem, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    quantity_dispensed = models.PositiveIntegerField()
    dispensed_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    dispensed_at = models.DateTimeField(default=timezone.now)
    # The browser's id for one Dispense press, so a retry never hands over twice
    # (guide.md §4 "fail safely"). Shared by every batch row of that dispense.
    client_request_id = models.CharField(max_length=64, blank=True, db_index=True)
    # A dispense recorded in error, before the medicine left the pharmacy, is
    # reversed — never deleted: the stock goes back to the same batch
    # (a DISPENSE_REVERSAL movement) and R4 MedicationDispense.status becomes
    # entered-in-error.
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    reversal_reason = models.TextField(blank=True)
    # Why it was dispensed although an allergy recorded after the order was
    # placed matches it (care_pathway.interventions.require_allergy_reason).
    allergy_override_reason = models.CharField(max_length=400, blank=True)
    # The product handed over when the order names an ingredient (Kenya Core
    # ingredient code): stock is held as products, so the pharmacist chooses a
    # product the organisation recorded as containing only that ingredient
    # (ProductIngredient). Empty when the ordered medicine itself was handed
    # over. R4 MedicationDispense.medication[x] (audit 2026-12-19).
    dispensed_drug = models.ForeignKey(
        NationalDrugIndex, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    def __str__(self):
        return f"Dispensed {self.quantity_dispensed} of {self.prescription_item}"


class ProductIngredient(TenantScopedModel):
    """
    Which ingredient(s) a medicine contains, as this organisation's pharmacist
    recorded it. Kenya Core's product codes don't carry their ingredients, so
    this link is what lets a coded allergy (an ingredient) be matched by code to
    a product being prescribed. A link is ended (removed_at, with who and why),
    never deleted or edited; every change is in the audit trail. Organisation-
    wide: a medicine's ingredients don't differ by branch. Not patient data.
    """

    product = models.ForeignKey(NationalDrugIndex, on_delete=models.PROTECT, related_name="+")
    ingredient = models.ForeignKey(NationalDrugIndex, on_delete=models.PROTECT, related_name="+")
    added_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    added_at = models.DateTimeField(default=timezone.now)
    removed_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    removed_at = models.DateTimeField(null=True, blank=True)
    removal_reason = models.CharField(max_length=255, blank=True)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "product", "ingredient"],
                condition=models.Q(removed_at__isnull=True),
                name="unique_active_product_ingredient",
            )
        ]
        ordering = ["product__generic_name", "ingredient__generic_name"]

    def __str__(self):
        return f"{self.product} contains {self.ingredient}"


def ingredient_codes(drug, organization_id):
    """The ingredient codes a drug stands for: itself if it is an ingredient,
    else the active links this organisation recorded for it."""
    if drug is None:
        return set()
    if drug.kind == NationalDrugIndex.KIND_INGREDIENT:
        return {drug.code}
    return set(
        ProductIngredient.all_objects.filter(
            organization_id=organization_id, product=drug, removed_at__isnull=True
        ).values_list("ingredient_id", flat=True)
    )


class ControlledMedicine(TenantScopedModel):
    """
    A medicine the organisation treats as a controlled drug, marked by the
    pharmacist or the Org Admin (apps.pharmacy.controlled). Kenya Core carries no
    controlled-drug schedule, so this is the facility's own list. VERIFY: check
    each against the national controlled-drug schedule. Every order for a marked
    medicine is a controlled-drug order. A mark is removed with a reason, never
    deleted. Inventory configuration, not patient data: no FHIR resource.
    """

    drug = models.ForeignKey(NationalDrugIndex, on_delete=models.PROTECT, related_name="+")
    note = models.CharField(max_length=500, blank=True)
    marked_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    marked_at = models.DateTimeField(default=timezone.now)
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    removed_reason = models.CharField(max_length=500, blank=True)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "drug"],
                condition=models.Q(removed_at__isnull=True),
                name="one_live_controlled_mark_per_drug",
            )
        ]


class ControlledStockCheck(TenantScopedModel):
    """
    A stock change that includes a controlled medicine, held until a second
    person confirms it (apps.pharmacy.controlled). Confirming runs the same
    service with the same payload, as the person who asked, so every check the
    change normally gets is made then. A stock-take's corrections are confirmed
    by an Org Admin. Never the person who asked. Not patient data.
    """

    KIND_RECEIPT = "receipt"
    KIND_ADJUSTMENT = "adjustment"
    KIND_RETURN = "return"
    KIND_TRANSFER = "transfer"
    KIND_STOCKTAKE = "stocktake"
    KIND_CHOICES = [
        (KIND_RECEIPT, "Delivery received"),
        (KIND_ADJUSTMENT, "Stock adjustment"),
        (KIND_RETURN, "Return to supplier"),
        (KIND_TRANSFER, "Transfer between stores"),
        (KIND_STOCKTAKE, "Stock-take corrections"),
    ]
    STATUS_PENDING = "PENDING"
    STATUS_CONFIRMED = "CONFIRMED"
    STATUS_DECLINED = "DECLINED"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Waiting for a second check"),
        (STATUS_CONFIRMED, "Confirmed"),
        (STATUS_DECLINED, "Declined"),
    ]

    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="+")
    payload = models.JSONField()
    summary = models.CharField(max_length=500)
    client_request_id = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING)
    requested_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, related_name="+"
    )
    requested_at = models.DateTimeField(default=timezone.now)
    decided_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decline_reason = models.CharField(max_length=500, blank=True)
    # The receipt / adjustment / return / transfer / stock-take it produced.
    result_id = models.CharField(max_length=64, blank=True)

    class Meta(TenantScopedModel.Meta):
        ordering = ["-requested_at"]


class MedicinePack(TenantScopedModel):
    """
    How a medicine is counted and packed in this organisation: stock is held in
    `base_unit`s and a delivery may be received in packs of `pack_size`
    (apps.pharmacy.valuation). Set by the pharmacist or the Org Admin; changed in
    place, every change audited. Inventory, not patient data: no FHIR resource.
    """

    BASE_UNIT_CHOICES = [
        ("TABLET", "Tablet"),
        ("CAPSULE", "Capsule"),
        ("VIAL", "Vial"),
        ("AMPOULE", "Ampoule"),
        ("BOTTLE", "Bottle"),
        ("SACHET", "Sachet"),
        ("PATCH", "Patch"),
        ("ML", "mL"),
        ("G", "g"),
        ("UNIT", "Unit"),
    ]

    drug = models.ForeignKey(NationalDrugIndex, on_delete=models.PROTECT, related_name="+")
    base_unit = models.CharField(max_length=10, choices=BASE_UNIT_CHOICES)
    pack_size = models.PositiveIntegerField()
    set_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    set_at = models.DateTimeField(default=timezone.now)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["organization", "drug"], name="one_pack_per_drug")
        ]


class StockRequest(TenantScopedModel):
    """
    A ward or sub-store asking a pharmacy store for stock (apps.pharmacy.requests).
    The pharmacy issues it, whole or in parts, as ordinary transfers linked here,
    so stock on hand is still explained by the ledger and a controlled medicine
    still needs its second person. Cancelled with a reason, never deleted.
    Inventory, not patient data: no FHIR resource.
    """

    STATUS_OPEN = "OPEN"
    STATUS_PART_ISSUED = "PART_ISSUED"
    STATUS_ISSUED = "ISSUED"
    STATUS_CANCELLED = "CANCELLED"
    STATUS_CHOICES = [
        (STATUS_OPEN, "Waiting"),
        (STATUS_PART_ISSUED, "Part issued"),
        (STATUS_ISSUED, "Issued"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    requesting_store = models.ForeignKey(
        Store, on_delete=models.PROTECT, related_name="requests_made"
    )
    supplying_store = models.ForeignKey(
        Store, on_delete=models.PROTECT, related_name="requests_received"
    )
    note = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_OPEN)
    requested_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, related_name="+"
    )
    requested_at = models.DateTimeField(default=timezone.now)
    cancelled_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=500, blank=True)
    client_request_id = models.UUIDField()

    class Meta(TenantScopedModel.Meta):
        ordering = ["-requested_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "client_request_id"], name="one_stock_request_per_id"
            )
        ]


class StockRequestLine(TenantScopedModel):
    request = models.ForeignKey(StockRequest, on_delete=models.PROTECT, related_name="lines")
    drug = models.ForeignKey(NationalDrugIndex, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField()
    issued = models.PositiveIntegerField(default=0)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["request", "drug"], name="one_line_per_drug_per_request"
            )
        ]
