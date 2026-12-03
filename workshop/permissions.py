from rest_framework.permissions import SAFE_METHODS, BasePermission

COORDINATORS = "Workshop coordinators"
REVIEWERS = "Read-only reviewers"


def can_coordinate(user):
    return user.is_authenticated and (
        user.is_superuser or user.groups.filter(name=COORDINATORS).exists()
    )


def can_view_workshop(user):
    return user.is_authenticated and (
        user.is_superuser or user.groups.filter(name__in=[COORDINATORS, REVIEWERS]).exists()
    )


class WorkshopPermission(BasePermission):
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return can_view_workshop(request.user)
        return can_coordinate(request.user)


class CoordinatorPermission(BasePermission):
    def has_permission(self, request, view):
        return can_coordinate(request.user)
