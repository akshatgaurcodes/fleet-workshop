import os
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from rest_framework.authtoken.models import Token

from workshop.demo_data import (
    COORDINATOR,
    DEMO_BRAKE_SKU,
    DEMO_VANS,
    DEMO_WAITING_ORDER_SUMMARY,
    REVIEWER,
)
from workshop.models import Part, Vehicle, WorkOrder
from workshop.permissions import COORDINATORS, REVIEWERS
from workshop.services import WorkshopError, open_order, reserve_part, transition_order


class Command(BaseCommand):
    help = "Create local workshop accounts and a synthetic demonstration dataset."

    @transaction.atomic
    def handle(self, *args, **options):
        coordinator = create_demo_user(
            COORDINATOR, COORDINATORS, os.getenv("FLEET_COORDINATOR_PASSWORD"), staff=True
        )
        create_demo_user(REVIEWER, REVIEWERS, os.getenv("FLEET_REVIEWER_PASSWORD"), staff=False)

        coordinator_group = Group.objects.get(name=COORDINATORS)
        admin_permissions = Permission.objects.filter(
            content_type__app_label="workshop",
            codename__in=[
                "view_vehicle",
                "add_vehicle",
                "change_vehicle",
                "view_part",
                "add_part",
                "change_part",
                "view_workorder",
                "view_reservation",
                "view_auditevent",
            ],
        )
        coordinator_group.permissions.add(*admin_permissions)
        Token.objects.get_or_create(user=coordinator)

        vehicles = [
            Vehicle.objects.get_or_create(
                vin=vin, defaults={"make": make, "model": model, "model_year": year}
            )[0]
            for vin, make, model, year in DEMO_VANS
        ]
        # Serialize repeated runs before checking whether the example orders exist.
        Vehicle.objects.select_for_update().get(pk=vehicles[0].pk)

        parts = {}
        for sku, name, on_hand in (
            (DEMO_BRAKE_SKU, "Brake-pad kit", 1),
            ("FLT-204", "Oil filter", 8),
            ("RIM-118", "Wheel bearing", 3),
            ("WPR-321", "Wiper blade set", 6),
        ):
            parts[sku], _ = Part.objects.get_or_create(
                sku=sku, defaults={"name": name, "on_hand": on_hand}
            )

        now = timezone.localdate()
        examples = (
            (0, "Replace front brake pads", "urgent", -1),
            (1, DEMO_WAITING_ORDER_SUMMARY, "normal", 1),
            (2, "Change engine oil and filter", "normal", 2),
            (0, "Check intermittent steering vibration", "normal", 4),
            (1, "Replace front wiper blades", "low", 5),
        )
        for index, (van, summary, priority, offset) in enumerate(examples):
            vehicle = vehicles[van]
            if WorkOrder.objects.filter(vehicle=vehicle, summary=summary).exists():
                continue
            order = open_order(
                coordinator,
                vehicle=vehicle,
                summary=summary,
                priority=priority,
                due_date=now + timedelta(days=offset),
            )
            if index in (0, 1):
                try:
                    reserve_part(order.pk, parts[DEMO_BRAKE_SKU].pk, 1, coordinator)
                except WorkshopError as exc:
                    if exc.code != "insufficient_stock":
                        raise
            if index == 2:
                order = transition_order(order.pk, WorkOrder.Status.IN_PROGRESS, coordinator)
                reserve_part(order.pk, parts["FLT-204"].pk, 1, coordinator)

        self.stdout.write(
            self.style.SUCCESS(
                "Demo data ready. Sign in as coordinator or reviewer using the passwords in .env."
            )
        )


def create_demo_user(username, group_name, password, *, staff):
    user_model = get_user_model()
    user, created = user_model.objects.get_or_create(
        username=username, defaults={"is_staff": staff}
    )
    if created:
        if not password or password.startswith("replace-this-"):
            raise CommandError(f"Set FLEET_{username.upper()}_PASSWORD in .env before seeding.")
        user.set_password(password)
        user.save(update_fields=["password"])
    group, _ = Group.objects.get_or_create(name=group_name)
    user.groups.add(group)
    return user
