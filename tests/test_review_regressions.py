from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from django.forms import ModelForm
from django.test import Client
from rest_framework.test import APIClient

from workshop.models import Part, PendingPart, Reservation, Vehicle
from workshop.services import WorkshopError, reserve_part

from .factories import make_coordinator, make_order, make_reviewer

pytestmark = pytest.mark.django_db


def receipt_payload(part, quantity):
    return {"part_id": part.pk, "quantity": quantity, "reference": str(uuid4())}


def test_waiting_quantity_survives_a_smaller_retry_and_can_be_retried_in_full(client):
    actor = make_coordinator()
    order = make_order()
    part = Part.objects.create(sku="WAITING-PART", name="Brake kit", on_hand=1)
    client.force_login(actor)
    reservation_url = f"/work-orders/{order.pk}/reserve/"

    with pytest.raises(WorkshopError, match="waiting for 3"):
        reserve_part(order.pk, part.pk, 3, actor)
    small_retry = client.post(reservation_url, {"part_id": part.pk, "quantity": 1}, follow=True)
    assert small_retry.redirect_chain == [(f"/work-orders/{order.pk}/", 302)]
    assert b"already waiting for 3" in small_retry.content
    assert PendingPart.objects.get(work_order=order, part=part).quantity == 3
    assert not Reservation.objects.filter(work_order=order, part=part).exists()
    assert b"Retry reservation" in small_retry.content

    receipt = client.post("/inventory/receive/", receipt_payload(part, 2))
    assert receipt.status_code == 302
    retry = client.post(
        f"/work-orders/{order.pk}/pending/",
        {"part_id": part.pk, "action": "retry"},
        follow=True,
    )
    assert retry.status_code == 200
    assert b"Reservation confirmed" in retry.content
    assert Reservation.objects.get(work_order=order, part=part).quantity == 3
    assert not PendingPart.objects.filter(work_order=order, part=part).exists()


def test_a_pending_request_can_be_removed_without_closing_the_order(client):
    actor = make_coordinator()
    order = make_order()
    part = Part.objects.create(sku="CORRECTED-PART", name="Brake kit", on_hand=1)
    client.force_login(actor)
    with pytest.raises(WorkshopError, match="waiting for 3"):
        reserve_part(order.pk, part.pk, 3, actor)

    pending_url = f"/work-orders/{order.pk}/pending/"
    response = client.post(pending_url, {"part_id": part.pk, "action": "remove"}, follow=True)
    assert response.status_code == 200
    assert b"Pending request removed." in response.content
    order.refresh_from_db()
    assert order.status == "open"
    assert not PendingPart.objects.filter(work_order=order, part=part).exists()

    stale = client.post(pending_url, {"part_id": part.pk, "action": "retry"}, follow=True)
    assert b"This pending request is no longer open." in stale.content
    assert not PendingPart.objects.filter(work_order=order, part=part).exists()
    assert not Reservation.objects.filter(work_order=order, part=part).exists()

    correction = client.post(
        f"/work-orders/{order.pk}/reserve/", {"part_id": part.pk, "quantity": 1}, follow=True
    )
    assert correction.status_code == 200
    assert Reservation.objects.get(work_order=order, part=part).quantity == 1


def test_receiving_stock_records_the_receipt_and_preserves_reservations(client):
    actor = make_coordinator()
    order = make_order()
    part = Part.objects.create(sku="RECEIVE-PART", name="Oil filter", on_hand=3)
    reserve_part(order.pk, part.pk, 2, actor)
    client.force_login(actor)

    payload = receipt_payload(part, 5)
    response = client.post("/inventory/receive/", payload, follow=True)
    assert response.status_code == 200
    assert b"Received 5 units of RECEIVE-PART." in response.content
    part.refresh_from_db()
    assert (part.on_hand, part.reserved, part.available) == (8, 2, 6)

    from workshop.models import StockReceipt

    repeated = client.post("/inventory/receive/", payload, follow=True)
    assert b"This receipt was already recorded." in repeated.content
    changed = client.post("/inventory/receive/", {**payload, "quantity": 6})
    assert changed.status_code == 409
    part.refresh_from_db()
    assert part.on_hand == 8
    receipt = StockReceipt.objects.get(part=part)
    assert (receipt.quantity, receipt.actor) == (5, actor)


def test_read_only_reviewer_cannot_receive_stock(client):
    part = Part.objects.create(sku="REVIEWER-PART", name="Oil filter", on_hand=3)
    client.force_login(make_reviewer())

    assert b"Receive stock" not in client.get("/inventory/").content
    response = client.post("/inventory/receive/", receipt_payload(part, 5))
    assert response.status_code == 403
    part.refresh_from_db()
    assert part.on_hand == 3


def test_receipt_above_stock_field_capacity_is_rejected(client):
    from workshop.models import MAX_PART_QUANTITY

    part = Part.objects.create(sku="FULL-STOCK", name="Oil filter", on_hand=MAX_PART_QUANTITY)
    client.force_login(make_coordinator())
    response = client.post("/inventory/receive/", receipt_payload(part, 1))
    assert response.status_code == 409
    assert b"maximum supported quantity" in response.content
    part.refresh_from_db()
    assert part.on_hand == MAX_PART_QUANTITY


def test_work_order_vehicle_choices_show_unique_vins(client):
    def add_vehicle(vin):
        return Vehicle.objects.create(vin=vin, make="Demo", model="Van", model_year=2022)

    first = add_vehicle("1M8GDM9AXKP042788")
    second = add_vehicle("1M8GDM9AXKP042789")
    client.force_login(make_coordinator())

    response = client.get("/work-orders/new/")
    field = response.context["form"].fields["vehicle"]
    assert first.vin in field.label_from_instance(first)
    assert second.vin in field.label_from_instance(second)


def test_successfully_registered_vehicle_is_selected_in_the_work_order_form(client):
    client.force_login(make_coordinator())
    vin = "1M8GDM9AXKP042788"
    response = client.post(
        "/vehicles/new/",
        {"vin": vin, "make": "Demo", "model": "Van", "model_year": 2022},
        follow=True,
    )

    assert response.status_code == 200
    new_vehicle = Vehicle.objects.get(vin=vin)
    assert str(response.context["form"]["vehicle"].value()) == str(new_vehicle.pk)


def test_audit_history_keeps_the_part_sku_and_name_at_the_time_of_each_event(client):
    actor = make_coordinator()
    order = make_order()
    part = Part.objects.create(sku="ORIGINAL-SKU", name="Original part", on_hand=1)
    reserve_part(order.pk, part.pk, 1, actor)
    part.sku, part.name = "UPDATED-SKU", "Updated part"
    part.save(update_fields=["sku", "name"])
    client.force_login(actor)
    api = APIClient()
    api.force_authenticate(user=actor)

    page = client.get(f"/work-orders/{order.pk}/")
    assert b"1 \xc3\x97 Original part" in page.content
    events = api.get(f"/api/work-orders/{order.pk}/history/").json()
    assert events[0]["part_sku"] == "ORIGINAL-SKU"
    assert events[0]["part_name"] == "Original part"


@pytest.mark.parametrize("action", ["status", "reserve"])
def test_expired_order_post_returns_to_the_order_after_login(action):
    order = make_order()
    actor = make_coordinator()
    password = "synthetic-password-for-review"
    actor.set_password(password)
    actor.save(update_fields=["password"])
    client = Client(enforce_csrf_checks=True)
    client.force_login(actor)
    order_url = f"/work-orders/{order.pk}/"
    client.get(order_url)
    del client.cookies[settings.SESSION_COOKIE_NAME]
    token = client.cookies[settings.CSRF_COOKIE_NAME].value

    response = client.post(
        order_url + action + "/", {"status": "in_progress", "csrfmiddlewaretoken": token}
    )
    assert response.status_code == 302
    assert client.get(response.url).status_code == 200
    signed_in = client.post(
        response.url,
        {"username": actor.username, "password": password, "csrfmiddlewaretoken": token},
        follow=True,
    )
    assert signed_in.status_code == 200
    assert signed_in.request["PATH_INFO"] == order_url
    order.refresh_from_db()
    assert order.status == "open"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("model", "path", "fields"),
    [
        (
            Vehicle,
            "/admin/workshop/vehicle/add/",
            {
                "vin": "1M8GDM9AXKP042788",
                "make": "Demo",
                "model": "Van",
                "model_year": 2022,
            },
        ),
        (
            Part,
            "/admin/workshop/part/add/",
            {"sku": "CONCURRENT-SKU", "name": "Filter", "on_hand": 1},
        ),
    ],
)
def test_duplicate_admin_records_get_inline_validation_after_concurrent_posts(
    model, path, fields, monkeypatch
):
    actor = get_user_model().objects.create_superuser(username="catalog-review")
    gate = Barrier(2)
    original = ModelForm.is_valid

    def validate(form):
        valid = original(form)
        if valid and form._meta.model is model:
            gate.wait(timeout=8)
        return valid

    monkeypatch.setattr(ModelForm, "is_valid", validate)

    def submit():
        close_old_connections()
        try:
            client = Client(raise_request_exception=False)
            client.force_login(actor)
            return client.post(path, {**fields, "_save": "Save"})
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(submit) for _ in range(2)]
        responses = [future.result(timeout=20) for future in futures]
    assert sorted(response.status_code for response in responses) == [200, 302]
    rejected = next(response for response in responses if response.status_code == 200)
    assert b"already exists" in rejected.content
    assert model.objects.count() == 1
