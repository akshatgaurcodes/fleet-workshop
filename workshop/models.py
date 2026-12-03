from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models

VIN_PATTERN = r"^[A-HJ-NPR-Z0-9]{17}$"
MAX_PART_QUANTITY = 2_147_483_647
validate_vin = RegexValidator(VIN_PATTERN, "Enter a 17-character VIN using valid VIN characters.")


class Vehicle(models.Model):
    vin = models.CharField("VIN", max_length=17, unique=True, validators=[validate_vin])
    make = models.CharField(max_length=60)
    model = models.CharField(max_length=70)
    model_year = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1886), MaxValueValidator(2100)]
    )

    class Meta:
        ordering = ["make", "model", "vin"]

    def __str__(self):
        return f"{self.model_year} {self.make} {self.model}"


class WorkOrder(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    class Priority(models.TextChoices):
        URGENT = "urgent", "Urgent"
        NORMAL = "normal", "Normal"
        LOW = "low", "Low"

    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="work_orders")
    summary = models.CharField(max_length=160)
    priority = models.CharField(max_length=12, choices=Priority.choices, default=Priority.NORMAL)
    due_date = models.DateField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date", "pk"]
        indexes = [models.Index(fields=["status", "due_date"], name="order_status_due_idx")]

    def __str__(self):
        return f"{self.reference} · {self.summary}"

    @property
    def reference(self):
        return f"WO-{self.pk:04d}" if self.pk is not None else "New work order"


class Part(models.Model):
    sku = models.CharField("SKU", max_length=40, unique=True)
    name = models.CharField(max_length=100)
    on_hand = models.PositiveIntegerField(default=0)
    reserved = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sku"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(reserved__gte=0, on_hand__gte=models.F("reserved")),
                name="part_reserved_within_on_hand",
            )
        ]

    @property
    def available(self):
        return self.on_hand - self.reserved

    def __str__(self):
        return f"{self.name} ({self.sku})"


class Reservation(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        RELEASED = "released", "Released"
        CONSUMED = "consumed", "Consumed"

    work_order = models.ForeignKey(WorkOrder, on_delete=models.PROTECT, related_name="reservations")
    part = models.ForeignKey(Part, on_delete=models.PROTECT, related_name="reservations")
    quantity = models.PositiveIntegerField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="reservation_positive"),
            models.UniqueConstraint(
                fields=["work_order", "part"],
                condition=models.Q(status="active"),
                name="one_active_reservation_per_order_part",
            ),
        ]


class StockReceipt(models.Model):
    reference = models.UUIDField(unique=True, editable=False)
    part = models.ForeignKey(Part, on_delete=models.PROTECT, related_name="stock_receipts")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField()
    part_sku = models.CharField("part SKU", max_length=40)
    part_name = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="stock_receipt_positive"
            )
        ]


class PendingPart(models.Model):
    """Requested quantity awaiting a successful reservation."""

    work_order = models.ForeignKey(
        WorkOrder, on_delete=models.CASCADE, related_name="pending_parts"
    )
    part = models.ForeignKey(Part, on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="pending_positive"),
            models.UniqueConstraint(
                fields=["work_order", "part"], name="one_pending_request_per_order_part"
            ),
        ]


class AuditEvent(models.Model):
    class Kind(models.TextChoices):
        STATUS = "status_changed", "Status changed"
        RESERVED = "reserved", "Part reserved"
        RELEASED = "released", "Part released"
        CONSUMED = "consumed", "Part consumed"

    work_order = models.ForeignKey(WorkOrder, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    part = models.ForeignKey(Part, null=True, blank=True, on_delete=models.PROTECT)
    part_sku = models.CharField("part SKU", max_length=40, null=True, blank=True)
    part_name = models.CharField(max_length=100, null=True, blank=True)
    quantity = models.PositiveIntegerField(null=True, blank=True)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    from_status = models.CharField(max_length=12, choices=WorkOrder.Status.choices, blank=True)
    to_status = models.CharField(max_length=12, choices=WorkOrder.Status.choices, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]


WORK_ORDER_STATUS_CHOICES = WorkOrder.Status.choices
RESERVATION_STATUS_CHOICES = Reservation.Status.choices
