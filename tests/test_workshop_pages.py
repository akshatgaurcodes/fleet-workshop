import logging
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from .factories import make_coordinator, make_order, make_reviewer

pytestmark = pytest.mark.django_db


def test_sidebar_links_to_dedicated_work_order_and_inventory_pages(client):
    client.force_login(make_reviewer())
    dashboard = client.get("/")

    assert b'href="/work-orders/"' in dashboard.content
    assert b'href="/inventory/"' in dashboard.content
    assert client.get("/work-orders/").status_code == 200
    assert client.get("/inventory/").status_code == 200


def test_work_order_page_filters_queue_and_marks_sidebar_link_current(client):
    open_order, completed, cancelled = make_order(), make_order(), make_order()
    completed.status = "completed"
    completed.save(update_fields=["status"])
    cancelled.status = "cancelled"
    cancelled.save(update_fields=["status"])
    client.force_login(make_reviewer())

    active_page = client.get("/work-orders/")
    assert active_page.status_code == 200
    assert [order.pk for order in active_page.context["page"]] == [open_order.pk]
    assert b'href="/work-orders/" aria-current="page"' in active_page.content

    closed_page = client.get("/work-orders/", {"state": "closed"})
    assert closed_page.status_code == 200
    assert {order.pk for order in closed_page.context["page"]} == {completed.pk, cancelled.pk}
    assert b">Closed</a>" in closed_page.content


@pytest.mark.parametrize("query", ["PAD-KIT", "brake pads"])
def test_inventory_page_searches_by_sku_and_part_name(client, query):
    from workshop.models import Part

    match = Part.objects.create(sku="PAD-KIT", name="Brake pads", on_hand=5, reserved=2)
    Part.objects.create(sku="WIPER", name="Wiper", on_hand=10)
    client.force_login(make_reviewer())

    result = client.get("/inventory/", {"q": query})
    assert result.status_code == 200
    assert b'href="/inventory/" aria-current="page"' in result.content
    assert [part.pk for part in result.context["parts"]] == [match.pk]
    assert result.context["parts"][0].available == 3


def test_dashboard_displays_overdue_work_and_persisted_shortage(client):
    from workshop.models import Part

    order = make_order()
    order.due_date = timezone.localdate() - timedelta(days=1)
    order.save(update_fields=["due_date"])
    part = Part.objects.create(sku="EMPTY", name="Brake-pad kit", on_hand=0)
    client.force_login(make_coordinator())

    response = client.post(
        reverse("reserve-order-part", args=[order.pk]),
        {"part_id": part.pk, "quantity": 1},
    )
    assert response.status_code == 302
    assert response["Location"] == reverse("work-order-detail", args=[order.pk])

    page = client.get(reverse("dashboard"))
    assert page.status_code == 200
    assert b"Overdue" in page.content
    assert page.context["totals"]["waiting"] == 1
    assert page.content.count(b"Waiting for parts") == 2
    assert f"/work-orders/{order.pk}/".encode() in page.content
    assert b"Brake-pad kit" in page.content


def test_workshop_form_uses_shared_inventory_rules(client):
    from workshop.models import AuditEvent, Part

    order = make_order()
    part = Part.objects.create(sku="PADS", name="Pads", on_hand=1)
    user = make_coordinator()
    client.force_login(user)
    response = client.post(
        reverse("reserve-order-part", args=[order.pk]),
        {"part_id": part.pk, "quantity": 1},
        follow=True,
    )

    assert response.status_code == 200
    assert b"Reservation confirmed" in response.content
    assert b"Part reserved" in response.content
    part.refresh_from_db()
    assert part.reserved == 1
    assert AuditEvent.objects.get(work_order=order, kind="reserved").actor == user


def test_reviewer_can_open_order_but_cannot_submit_workshop_forms(client):
    order = make_order()
    client.force_login(make_reviewer())
    page = client.get(reverse("work-order-detail", args=[order.pk]))
    assert page.status_code == 200
    assert b"Reserve part" not in page.content

    assert (
        client.post(
            reverse("change-order-status", args=[order.pk]), {"status": "cancelled"}
        ).status_code
        == 403
    )
    order.refresh_from_db()
    assert order.status == "open"


def test_reservation_attempt_on_closed_order_displays_conflict(client):
    from workshop.models import Part

    order = make_order()
    part = Part.objects.create(sku="PAD-CLOSED", name="Pads", on_hand=1)
    client.force_login(make_coordinator())
    assert (
        client.post(
            reverse("change-order-status", args=[order.pk]), {"status": "cancelled"}
        ).status_code
        == 302
    )

    result = client.post(
        reverse("reserve-order-part", args=[order.pk]),
        {"part_id": part.pk, "quantity": 1},
        follow=True,
    )
    assert result.redirect_chain == [(reverse("work-order-detail", args=[order.pk]), 302)]
    assert b"This work order is closed." in result.content


def _wait_for_part(order, part):
    from workshop.models import PendingPart

    PendingPart.objects.create(work_order=order, part=part, quantity=1)


def test_dashboard_links_to_the_most_urgent_order_waiting_for_parts(client):
    from workshop.models import Part

    part = Part.objects.create(sku="WAIT-KIT", name="Brake kit", on_hand=0)
    normal, urgent, closed = make_order(), make_order(), make_order()
    urgent.priority = "urgent"
    urgent.save(update_fields=["priority"])
    closed.priority = "urgent"
    closed.status = "cancelled"
    closed.save(update_fields=["priority", "status"])
    for order in (normal, urgent, closed):
        _wait_for_part(order, part)
    client.force_login(make_reviewer())

    page = client.get(reverse("dashboard"))
    assert page.context["next_waiting"] == urgent
    assert f'href="/work-orders/{urgent.pk}/">Next waiting order'.encode() in page.content


def test_dashboard_hides_the_waiting_link_when_no_order_needs_parts(client):
    make_order()
    client.force_login(make_reviewer())

    page = client.get(reverse("dashboard"))
    assert page.context["next_waiting"] is None
    assert b"Next waiting order" not in page.content


def test_seeded_dashboard_points_at_the_seeded_waiting_order(client, monkeypatch):
    from workshop.models import WorkOrder

    monkeypatch.setenv("FLEET_COORDINATOR_PASSWORD", "local-test-coordinator")
    monkeypatch.setenv("FLEET_REVIEWER_PASSWORD", "local-test-reviewer")
    call_command("seed_demo", stdout=StringIO())
    client.force_login(make_reviewer("portfolio"))

    page = client.get(reverse("dashboard"))
    assert page.context["next_waiting"] == WorkOrder.objects.get(summary="Inspect rear brake noise")


def test_forbidden_page_uses_the_workshop_layout(client):
    client.force_login(make_reviewer())

    response = client.get(reverse("register-vehicle"))
    assert response.status_code == 403
    assert b"You don't have access to this page" in response.content
    assert b'class="app-rail"' in response.content
    assert f'href="{reverse("dashboard")}"'.encode() in response.content


def test_forbidden_requests_do_not_log_tracebacks(client, caplog):
    client.force_login(make_reviewer())

    with caplog.at_level(logging.WARNING):
        assert client.get(reverse("register-vehicle")).status_code == 403
    assert not [record for record in caplog.records if record.name == "django.request"]


def test_cancelling_an_order_asks_for_confirmation(client):
    order = make_order()
    client.force_login(make_coordinator())

    page = client.get(reverse("work-order-detail", args=[order.pk])).content.decode()
    assert 'value="cancelled" data-confirm="Cancel ' in page
    assert 'value="in_progress" data-confirm' not in page
    assert "workshop/confirm" in page


def test_a_rejected_order_action_returns_to_a_page_that_is_safe_to_refresh(client):
    order = make_order()
    client.force_login(make_coordinator())
    detail = reverse("work-order-detail", args=[order.pk])

    rejected = client.post(
        reverse("change-order-status", args=[order.pk]), {"status": "completed"}, follow=True
    )
    assert rejected.redirect_chain == [(detail, 302)]
    assert b"cannot move to completed" in rejected.content

    order.refresh_from_db()
    assert order.status == "open"


def test_favicon_is_served_for_every_page(client):
    response = client.get("/favicon.ico")
    assert response.status_code == 302
    assert response["Location"].startswith("/static/workshop/favicon.")
    assert response["Location"].endswith(".svg")

    page = client.get(reverse("login")).content.decode()
    assert '<link rel="icon" href="/static/workshop/favicon.' in page


def test_vin_and_sku_are_labelled_in_capitals(client, admin_client):
    from workshop.models import Vehicle

    vehicle = make_order().vehicle
    client.force_login(make_coordinator())

    duplicate = client.post(
        reverse("register-vehicle"),
        {"vin": vehicle.vin, "make": "Ford", "model": "Transit", "model_year": 2021},
    )
    assert b"Vehicle with this VIN already exists." in duplicate.content
    assert Vehicle.objects.filter(vin=vehicle.vin).count() == 1

    part_form = admin_client.get("/admin/workshop/part/add/").content
    assert b">SKU:</label>" in part_form
