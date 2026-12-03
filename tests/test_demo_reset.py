from io import StringIO

import pytest
from django.core.management import call_command
from django.urls import reverse

from workshop.models import AuditEvent, Part, Vehicle, WorkOrder

from .factories import make_order

pytestmark = pytest.mark.django_db
SECRET = "test-cron-secret-0123456789"


@pytest.fixture
def seeded(monkeypatch):
    monkeypatch.setenv("FLEET_COORDINATOR_PASSWORD", "local-test-coordinator")
    monkeypatch.setenv("FLEET_REVIEWER_PASSWORD", "local-test-reviewer")
    call_command("seed_demo", stdout=StringIO())
    return snapshot()


@pytest.fixture
def cron(settings):
    settings.DEMO_SIGN_IN = True
    settings.CRON_SECRET = SECRET


def snapshot():
    return {
        "vehicles": sorted(Vehicle.objects.values_list("vin", flat=True)),
        "parts": sorted(Part.objects.values_list("sku", "on_hand")),
        "orders": sorted(WorkOrder.objects.values_list("summary", "status")),
        "events": AuditEvent.objects.count(),
    }


def test_reset_removes_visitor_changes_and_restores_the_seed(seeded):
    make_order()
    Part.objects.filter(sku="FLT-204").update(on_hand=5)

    call_command("reset_demo", stdout=StringIO())

    assert snapshot() == seeded
    assert WorkOrder.objects.order_by("pk").first().reference == "WO-0001"


def test_cron_resets_with_the_vercel_secret(client, seeded, cron):
    make_order()

    response = client.get(reverse("reset-demo"), HTTP_AUTHORIZATION=f"Bearer {SECRET}")

    assert response.status_code == 200
    assert response.json() == {"reset": True}
    assert snapshot() == seeded


@pytest.mark.parametrize("header", [None, "Bearer wrong", SECRET, f"Bearer {SECRET}é"])
def test_cron_refuses_a_missing_or_wrong_secret(client, seeded, cron, header):
    make_order()
    extra = {"HTTP_AUTHORIZATION": header} if header else {}

    assert client.get(reverse("reset-demo"), **extra).status_code == 401
    assert WorkOrder.objects.count() == len(seeded["orders"]) + 1


@pytest.mark.parametrize("demo_sign_in, secret", [(False, SECRET), (True, "")])
def test_cron_is_hidden_unless_the_demo_and_secret_are_both_set(
    client, settings, demo_sign_in, secret
):
    settings.DEMO_SIGN_IN = demo_sign_in
    settings.CRON_SECRET = secret

    response = client.get(reverse("reset-demo"), HTTP_AUTHORIZATION=f"Bearer {SECRET}")
    assert response.status_code == 404


def test_cron_only_answers_get(client, cron):
    response = client.post(reverse("reset-demo"), HTTP_AUTHORIZATION=f"Bearer {SECRET}")
    assert response.status_code == 405
