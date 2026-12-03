import logging

import pytest
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from .factories import make_coordinator, make_order, make_reviewer

pytestmark = pytest.mark.django_db


@pytest.fixture
def coordinator_api():
    client = APIClient()
    client.force_authenticate(user=make_coordinator())
    return client


def reserve(client, order_id, part_id, quantity=1):
    return client.post(
        f"/api/work-orders/{order_id}/reservations/",
        {"part_id": part_id, "quantity": quantity},
        format="json",
    )


def change_status(client, order_id, status):
    return client.post(f"/api/work-orders/{order_id}/status/", {"status": status}, format="json")


def test_reservation_retry_keeps_same_balance_and_audit(coordinator_api):
    from workshop.models import AuditEvent, Part

    order = make_order()
    part = Part.objects.create(sku="PAD-01", name="Pads", on_hand=5)
    first = reserve(coordinator_api, order.pk, part.pk, 2)
    retry = reserve(coordinator_api, order.pk, part.pk, 2)
    different_quantity = reserve(coordinator_api, order.pk, part.pk, 3)

    assert first.status_code == 201
    assert retry.status_code == 200
    assert retry.json()["id"] == first.json()["id"]
    assert different_quantity.status_code == 409
    assert different_quantity.json()["code"] == "reservation_quantity_conflict"
    part.refresh_from_db()
    assert (part.on_hand, part.reserved, part.available) == (5, 2, 3)
    assert AuditEvent.objects.filter(work_order=order, kind=AuditEvent.Kind.RESERVED).count() == 1


def test_rejected_quantity_does_not_change_stock(coordinator_api):
    from workshop.models import Part, Reservation

    order = make_order()
    part = Part.objects.create(sku="PAD-02", name="Pads", on_hand=2)
    response = reserve(coordinator_api, order.pk, part.pk, 0)

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_input"
    part.refresh_from_db()
    assert part.reserved == 0
    assert not Reservation.objects.filter(work_order=order).exists()


@pytest.mark.parametrize(
    ("target", "expected_balances", "final_reservation_status"),
    [
        ("cancelled", [(5, 0), (3, 0)], "released"),
        ("completed", [(3, 0), (2, 0)], "consumed"),
    ],
)
def test_terminal_transition_is_atomic_and_repeatable(
    coordinator_api, target, expected_balances, final_reservation_status
):
    from workshop.models import AuditEvent, Part, Reservation

    order = make_order()
    first = Part.objects.create(sku="PART-A", name="Filter", on_hand=5)
    second = Part.objects.create(sku="PART-B", name="Rotor", on_hand=3)
    assert reserve(coordinator_api, order.pk, second.pk, 1).status_code == 201
    assert reserve(coordinator_api, order.pk, first.pk, 2).status_code == 201
    assert change_status(coordinator_api, order.pk, "in_progress").status_code == 200

    assert change_status(coordinator_api, order.pk, target).status_code == 200
    events_after_first_call = list(
        AuditEvent.objects.filter(work_order=order).values_list("kind", flat=True)
    )
    assert change_status(coordinator_api, order.pk, target).status_code == 200
    assert list(AuditEvent.objects.filter(work_order=order).values_list("kind", flat=True)) == (
        events_after_first_call
    )
    assert events_after_first_call.count(final_reservation_status) == 2
    assert set(Reservation.objects.filter(work_order=order).values_list("status", flat=True)) == {
        final_reservation_status
    }
    for part, expected in zip((first, second), expected_balances, strict=True):
        part.refresh_from_db()
        assert (part.on_hand, part.reserved) == expected


def test_inventory_and_audit_roll_back_when_second_audit_insert_fails(coordinator_api, monkeypatch):
    from workshop import services
    from workshop.models import AuditEvent, Part, Reservation

    order = make_order()
    first = Part.objects.create(sku="A", name="Pads", on_hand=2)
    second = Part.objects.create(sku="B", name="Rotor", on_hand=2)
    assert reserve(coordinator_api, order.pk, first.pk).status_code == 201
    assert reserve(coordinator_api, order.pk, second.pk).status_code == 201
    event_count = AuditEvent.objects.filter(work_order=order).count()
    original_create = AuditEvent.objects.create

    def insert_event(**fields):
        if fields.get("part") == second:
            return original_create(**{**fields, "kind": None})
        return original_create(**fields)

    monkeypatch.setattr(AuditEvent.objects, "create", insert_event)

    actor = AuditEvent.objects.filter(work_order=order).first().actor
    with pytest.raises(IntegrityError):
        services.transition_order(order.pk, "cancelled", actor)

    for part in (first, second):
        part.refresh_from_db()
        assert (part.on_hand, part.reserved) == (2, 1)
    order.refresh_from_db()
    assert order.status == "open"
    assert AuditEvent.objects.filter(work_order=order).count() == event_count
    assert Reservation.objects.filter(work_order=order, status="active").count() == 2


def test_inventory_constraint_backs_up_application_rules():
    from workshop.models import Part

    with pytest.raises(IntegrityError), transaction.atomic():
        Part.objects.create(sku="IMPOSSIBLE", name="Pads", on_hand=1, reserved=2)


def test_admin_metadata_edit_preserves_newer_stock_balance(coordinator_api):
    from django.contrib.admin.sites import AdminSite

    from workshop.admin import PartAdmin
    from workshop.models import Part

    order = make_order()
    part = Part.objects.create(sku="ADMIN-01", name="Old name", on_hand=1)
    stale_admin_copy = Part.objects.get(pk=part.pk)
    assert reserve(coordinator_api, order.pk, part.pk).status_code == 201

    stale_admin_copy.name = "New display name"
    PartAdmin(Part, AdminSite()).save_model(None, stale_admin_copy, None, change=True)

    part.refresh_from_db()
    assert part.name == "New display name"
    assert (part.on_hand, part.reserved, part.available) == (1, 1, 0)


def test_illegal_transitions_and_terminal_reservations_are_conflicts(coordinator_api):
    from workshop.models import Part

    order = make_order()
    part = Part.objects.create(sku="C", name="Pads", on_hand=2)
    assert change_status(coordinator_api, order.pk, "completed").json()["code"] == (
        "invalid_status_transition"
    )
    assert change_status(coordinator_api, order.pk, "cancelled").status_code == 200
    assert change_status(coordinator_api, order.pk, "in_progress").status_code == 409
    assert reserve(coordinator_api, order.pk, part.pk).json()["code"] == "work_order_closed"


def test_completing_an_order_clears_unfulfilled_requests_without_consuming_stock(coordinator_api):
    from workshop.models import Part

    order = make_order()
    part = Part.objects.create(sku="LAST", name="Pads", on_hand=0)
    assert reserve(coordinator_api, order.pk, part.pk).status_code == 409
    assert change_status(coordinator_api, order.pk, "in_progress").status_code == 200
    assert change_status(coordinator_api, order.pk, "completed").status_code == 200
    assert not order.pending_parts.exists()
    part.refresh_from_db()
    assert (part.on_hand, part.reserved) == (0, 0)


def test_api_requires_a_role_and_protects_workshop_writes():
    order = make_order()
    from django.contrib.auth import get_user_model

    client = APIClient()
    assert client.get("/api/parts/").status_code == 401
    client.force_authenticate(user=get_user_model().objects.create_user("no_role"))
    assert client.get("/api/parts/").status_code == 403

    client.force_authenticate(user=make_reviewer())
    assert client.get("/api/parts/").status_code == 200
    assert client.get(f"/api/work-orders/{order.pk}/history/").status_code == 200
    assert change_status(client, order.pk, "cancelled").status_code == 403


def test_vehicle_manual_registration_normalizes_vin_and_reports_duplicate(coordinator_api):
    fields = {"vin": "1m8gdm9axkp042788", "make": "Example", "model": "Van", "model_year": 2021}

    response = coordinator_api.post("/api/vehicles/", fields, format="json")
    assert response.status_code == 201
    assert response.json()["vin"] == "1M8GDM9AXKP042788"
    duplicate = coordinator_api.post("/api/vehicles/", fields, format="json")
    assert duplicate.status_code == 400
    assert "vin" in duplicate.json()["fields"]


def test_vehicle_creation_handles_a_duplicate_insert_after_validation():
    from rest_framework.exceptions import ValidationError

    from workshop.api import VehicleListView
    from workshop.models import Vehicle
    from workshop.serializers import VehicleSerializer

    fields = {"vin": "1M8GDM9AXKP042788", "make": "MCI", "model": "MC-9", "model_year": 1989}
    first = VehicleSerializer(data=fields)
    second = VehicleSerializer(data=fields)
    assert first.is_valid() and second.is_valid()
    view = VehicleListView()
    view.perform_create(first)
    with pytest.raises(ValidationError) as duplicate:
        view.perform_create(second)
    assert "vin" in duplicate.value.detail
    assert Vehicle.objects.filter(vin=fields["vin"]).count() == 1


def test_list_endpoints_are_paginated(coordinator_api):
    from workshop.models import Part

    for index in range(3):
        Part.objects.create(sku=f"PAGE-{index}", name="Filter", on_hand=1)

    first_page = coordinator_api.get("/api/parts/", {"page_size": 2}).json()
    assert first_page["count"] == 3
    assert [part["sku"] for part in first_page["results"]] == ["PAGE-0", "PAGE-1"]
    assert first_page["next"].endswith("/api/parts/?page=2&page_size=2")

    second_page = coordinator_api.get("/api/parts/", {"page": 2, "page_size": 2}).json()
    assert [part["sku"] for part in second_page["results"]] == ["PAGE-2"]
    assert second_page["next"] is None


def test_work_orders_can_be_filtered_by_status(coordinator_api):
    open_order, started = make_order(), make_order()
    change_status(coordinator_api, started.pk, "in_progress")

    response = coordinator_api.get("/api/work-orders/", {"status": "in_progress"})
    assert response.status_code == 200
    assert [order["id"] for order in response.json()["results"]] == [started.pk]

    everything = coordinator_api.get("/api/work-orders/").json()["results"]
    assert {order["id"] for order in everything} == {open_order.pk, started.pk}


def test_unknown_work_order_status_filter_is_rejected(coordinator_api):
    response = coordinator_api.get("/api/work-orders/", {"status": "parked"})

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_input"
    assert "status" in response.json()["fields"]


def test_stock_shortage_and_status_changes_are_logged(coordinator_api, caplog):
    from workshop.models import Part

    order = make_order()
    part = Part.objects.create(sku="LOG-KIT", name="Brake kit", on_hand=0)
    with caplog.at_level(logging.INFO, logger="workshop"):
        reserve(coordinator_api, order.pk, part.pk, 2)
        change_status(coordinator_api, order.pk, "cancelled")

    shortage, transition = (
        (record.levelname, record.getMessage())
        for record in caplog.records
        if record.name == "workshop.services"
    )
    assert shortage == ("WARNING", f"{order.reference} is waiting for 2 x LOG-KIT; 0 available")
    assert transition == ("INFO", f"{order.reference} moved from open to cancelled by coordinator")
