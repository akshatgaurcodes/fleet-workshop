from django.contrib import admin
from django.db import IntegrityError
from django.urls import reverse
from django.utils.html import format_html

from .forms import VehicleForm
from .models import AuditEvent, Part, Reservation, Vehicle, WorkOrder

admin.site.site_header = "Fleet Workshop administration"
admin.site.site_title = "Fleet Workshop admin"
admin.site.index_title = "Workshop records"


class CatalogAdmin(admin.ModelAdmin):
    unique_constraint: str

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        try:
            return super().changeform_view(request, object_id, form_url, extra_context)
        except IntegrityError as exc:
            diagnostics = getattr(exc.__cause__, "diag", None)
            if getattr(diagnostics, "constraint_name", None) != self.unique_constraint:
                raise

        # The losing save rolled back. Revalidate the submitted form against the winning row.
        return super().changeform_view(request, object_id, form_url, extra_context)


@admin.register(Vehicle)
class VehicleAdmin(CatalogAdmin):
    unique_constraint = "workshop_vehicle_vin_key"
    form = VehicleForm
    list_display = ("vin", "make", "model", "model_year")
    search_fields = ("vin", "make", "model")
    list_filter = ("make", "model_year")


@admin.register(Part)
class PartAdmin(CatalogAdmin):
    unique_constraint = "workshop_part_sku_key"
    list_display = ("sku", "name", "on_hand", "reserved", "available")
    search_fields = ("sku", "name")

    def get_readonly_fields(self, request, obj=None):
        return ("on_hand", "reserved") if obj is not None else ("reserved",)

    def save_model(self, request, obj, form, change):
        if change:
            obj.save(update_fields=["sku", "name"])
        else:
            super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        return False


class ReadOnlyRecordAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(WorkOrder)
class WorkOrderAdmin(ReadOnlyRecordAdmin):
    list_display = ("reference", "summary", "vehicle", "status", "due_date", "open_in_workshop")
    list_filter = ("status", "priority")
    search_fields = ("summary", "vehicle__vin")
    list_select_related = ("vehicle",)

    @admin.display(description="Workshop")
    def open_in_workshop(self, obj):
        return format_html(
            '<a href="{}">Open order</a>', reverse("work-order-detail", args=[obj.pk])
        )


@admin.register(Reservation)
class ReservationAdmin(ReadOnlyRecordAdmin):
    list_display = ("work_order", "part", "quantity", "status", "created_at")
    list_filter = ("status",)
    list_select_related = ("work_order", "part")


@admin.register(AuditEvent)
class AuditEventAdmin(ReadOnlyRecordAdmin):
    list_display = ("work_order", "kind", "actor", "part_at_event", "created_at")
    list_filter = ("kind",)
    list_select_related = ("work_order", "actor")

    @admin.display(description="Part at the time of event")
    def part_at_event(self, event):
        if event.part_sku is not None:
            return f"{event.part_name} ({event.part_sku})"
        return None
