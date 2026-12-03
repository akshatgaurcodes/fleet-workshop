import logging

from django.db import transaction

from .models import (
    MAX_PART_QUANTITY,
    AuditEvent,
    Part,
    PendingPart,
    Reservation,
    StockReceipt,
    Vehicle,
    WorkOrder,
)

logger = logging.getLogger(__name__)

Status = WorkOrder.Status
ACTIVE_STATUSES = (Status.OPEN, Status.IN_PROGRESS)
ALLOWED_TRANSITIONS = {
    Status.OPEN: (Status.IN_PROGRESS, Status.CANCELLED),
    Status.IN_PROGRESS: (Status.COMPLETED, Status.CANCELLED),
}


class WorkshopError(Exception):
    def __init__(self, code, message, status=409):
        super().__init__(message)
        self.code = code
        self.status = status


def create_vehicle_record(vin, **details):
    return Vehicle.objects.get_or_create(vin=vin, defaults=details)


def _locked_record(model, record_id):
    try:
        return model.objects.select_for_update().get(pk=record_id)
    except model.DoesNotExist as exc:
        name = model._meta.verbose_name.capitalize()
        raise WorkshopError("not_found", f"{name} not found.", 404) from exc


@transaction.atomic
def receive_stock(part_id, quantity, actor, reference):
    if quantity <= 0:
        raise WorkshopError("invalid_input", "Quantity must be greater than zero.", 400)

    part = _locked_record(Part, part_id)
    receipt, created = StockReceipt.objects.get_or_create(
        reference=reference,
        defaults={
            "part": part,
            "quantity": quantity,
            "actor": actor,
            "part_sku": part.sku,
            "part_name": part.name,
        },
    )
    if not created:
        if (receipt.part_id, receipt.quantity, receipt.actor_id) != (part.pk, quantity, actor.pk):
            raise WorkshopError(
                "receipt_reference_conflict", "Start a new receipt to change the part or quantity."
            )
        return receipt, False

    if part.on_hand + quantity > MAX_PART_QUANTITY:
        raise WorkshopError(
            "stock_limit", "The resulting stock exceeds the maximum supported quantity."
        )
    part.on_hand += quantity
    part.save(update_fields=["on_hand"])
    logger.info("Received %s x %s from %s", quantity, part.sku, actor)
    return receipt, True


def _record_part_event(order, actor, part, quantity, kind):
    AuditEvent.objects.create(
        work_order=order,
        actor=actor,
        part=part,
        part_sku=part.sku,
        part_name=part.name,
        quantity=quantity,
        kind=kind,
    )


def reserve_part(order_id, part_id, quantity: int | None, actor):
    if quantity is not None and quantity <= 0:
        raise WorkshopError("invalid_input", "Quantity must be greater than zero.", 400)

    with transaction.atomic():
        order = _locked_record(WorkOrder, order_id)
        if order.status not in ACTIVE_STATUSES:
            raise WorkshopError("work_order_closed", "This work order is closed.")

        part = _locked_record(Part, part_id)
        active = order.reservations.filter(part=part, status=Reservation.Status.ACTIVE).first()
        if active:
            if quantity is not None and quantity != active.quantity:
                raise WorkshopError(
                    "reservation_quantity_conflict",
                    "This part already has an active reservation for a different quantity.",
                )
            return active, False

        pending = order.pending_parts.filter(part=part).first()
        if quantity is None:
            if pending is None:
                raise WorkshopError(
                    "pending_request_gone", "This pending request is no longer open."
                )
            quantity = pending.quantity
        elif pending and pending.quantity != quantity:
            raise WorkshopError(
                "pending_quantity_conflict",
                f"This work order is already waiting for {pending.quantity} of {part.sku}. "
                "Retry the saved quantity or remove the pending request to enter a new one.",
            )

        if part.available >= quantity:
            part.reserved += quantity
            part.save(update_fields=["reserved"])
            reservation = order.reservations.create(part=part, quantity=quantity)
            if pending is not None:
                pending.delete()
            _record_part_event(order, actor, part, quantity, AuditEvent.Kind.RESERVED)
            logger.info("Reserved %s x %s for %s", quantity, part.sku, order.reference)
            return reservation, True

        # Record demand even though the stock allocation was declined.
        if pending is None:
            PendingPart.objects.create(work_order=order, part=part, quantity=quantity)
        available = part.available

    logger.warning(
        "%s is waiting for %s x %s; %s available", order.reference, quantity, part.sku, available
    )
    raise WorkshopError(
        "insufficient_stock",
        f"Only {available} available for {part.sku}. The work order is waiting for {quantity}.",
    )


@transaction.atomic
def remove_pending_part(order_id, part_id):
    order = _locked_record(WorkOrder, order_id)
    if order.status not in ACTIVE_STATUSES:
        raise WorkshopError("work_order_closed", "This work order is closed.")
    removed, _ = order.pending_parts.filter(part_id=part_id).delete()
    return bool(removed)


@transaction.atomic
def open_order(actor, **fields):
    order = WorkOrder.objects.create(**fields)
    AuditEvent.objects.create(
        work_order=order, actor=actor, kind=AuditEvent.Kind.STATUS, to_status=Status.OPEN
    )
    return order


@transaction.atomic
def transition_order(order_id, target, actor):
    order = _locked_record(WorkOrder, order_id)
    previous = order.status
    if previous == target:
        return order
    if target not in ALLOWED_TRANSITIONS.get(previous, ()):
        raise WorkshopError(
            "invalid_status_transition",
            f"An order in {order.get_status_display().lower()} cannot move to {Status(target).label.lower()}.",
        )
    if target in (Status.CANCELLED, Status.COMPLETED):
        _settle_reservations(order, actor, consume=target == Status.COMPLETED)
        order.pending_parts.all().delete()

    order.status = target
    order.save(update_fields=["status"])
    AuditEvent.objects.create(
        work_order=order,
        actor=actor,
        kind=AuditEvent.Kind.STATUS,
        from_status=previous,
        to_status=target,
    )
    logger.info("%s moved from %s to %s by %s", order.reference, previous, target, actor)
    return order


def _settle_reservations(order, actor, *, consume):
    reservations = {
        reservation.part_id: reservation
        for reservation in order.reservations.filter(status=Reservation.Status.ACTIVE)
    }
    parts = Part.objects.select_for_update().filter(pk__in=reservations).order_by("pk")
    for part in parts:
        reservation = reservations[part.pk]
        part.reserved -= reservation.quantity
        if consume:
            part.on_hand -= reservation.quantity
        part.save(update_fields=["reserved", "on_hand"])
        reservation.status = Reservation.Status.CONSUMED if consume else Reservation.Status.RELEASED
        reservation.save(update_fields=["status"])
        _record_part_event(
            order,
            actor,
            part,
            reservation.quantity,
            AuditEvent.Kind.CONSUMED if consume else AuditEvent.Kind.RELEASED,
        )
