from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.utils import timezone


def make_coordinator(username="coordinator"):
    user = get_user_model().objects.create_user(username=username, is_staff=True)
    group, _ = Group.objects.get_or_create(name="Workshop coordinators")
    user.groups.add(group)
    return user


def make_reviewer(username="reviewer"):
    user = get_user_model().objects.create_user(username=username)
    group, _ = Group.objects.get_or_create(name="Read-only reviewers")
    user.groups.add(group)
    return user


def make_order():
    from workshop.models import Vehicle, WorkOrder

    vehicle = Vehicle.objects.create(
        vin=f"TEST{uuid4().hex[:13].upper()}",
        make="Ford",
        model="Transit",
        model_year=2021,
    )
    return WorkOrder.objects.create(
        vehicle=vehicle,
        summary="Replace brake pads",
        due_date=timezone.localdate(),
    )
