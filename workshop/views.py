import hmac
from functools import wraps
from uuid import uuid4

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.views import LoginView, redirect_to_login
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Case, Count, Exists, IntegerField, OuterRef, Q, When
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .demo import DEMO_ACCOUNTS, is_shared_demo_account, reset_demo_data
from .forms import (
    PartQuantityForm,
    PendingPartActionForm,
    StatusForm,
    StockReceiptForm,
    VehicleForm,
    WorkOrderForm,
)
from .models import Part, PendingPart, StockReceipt, WorkOrder
from .permissions import can_coordinate, can_view_workshop
from .services import (
    ACTIVE_STATUSES,
    ALLOWED_TRANSITIONS,
    WorkshopError,
    create_vehicle_record,
    open_order,
    receive_stock,
    remove_pending_part,
    reserve_part,
    transition_order,
)

ORDER_FILTERS = {
    "active": ("Active", ACTIVE_STATUSES),
    "closed": ("Closed", (WorkOrder.Status.COMPLETED, WorkOrder.Status.CANCELLED)),
    "all": ("All orders", WorkOrder.Status.values),
}
STATUS_ACTIONS = {
    WorkOrder.Status.IN_PROGRESS: "Start work",
    WorkOrder.Status.COMPLETED: "Complete order",
    WorkOrder.Status.CANCELLED: "Cancel order",
}


def workshop_access(permission, *, login_return=None):
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                destination = (
                    reverse(login_return, kwargs=kwargs)
                    if login_return
                    else request.get_full_path()
                )
                return redirect_to_login(destination)
            if not permission(request.user):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


class WorkshopLoginView(LoginView):
    template_name = "workshop/login.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(demo_accounts=settings.DEMO_SIGN_IN, **kwargs)


@require_POST
def demo_sign_in(request, username):
    if not settings.DEMO_SIGN_IN or username not in DEMO_ACCOUNTS:
        raise Http404
    user = get_object_or_404(get_user_model(), username=username, is_active=True)
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    destination = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        destination, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        destination = reverse("dashboard")
    return redirect(destination)


def admin_password_change(request):
    if is_shared_demo_account(request.user):
        raise PermissionDenied
    return admin.site.admin_view(admin.site.password_change)(request)


@require_GET
def favicon(request):
    return redirect(static("workshop/favicon.svg"))


@require_GET
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse("ok", content_type="text/plain")


@require_GET
def reset_demo(request):
    if not (settings.DEMO_SIGN_IN and settings.CRON_SECRET):
        raise Http404
    expected = f"Bearer {settings.CRON_SECRET}".encode()
    if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), expected):
        return HttpResponse(status=401)
    reset_demo_data()
    return JsonResponse({"reset": True})


def _orders_with_shortages():
    return WorkOrder.objects.annotate(
        has_pending_parts=Exists(PendingPart.objects.filter(work_order_id=OuterRef("pk")))
    )


def _most_urgent_first(orders):
    return orders.annotate(
        priority_rank=Case(
            When(priority=WorkOrder.Priority.URGENT, then=0),
            When(priority=WorkOrder.Priority.NORMAL, then=1),
            default=2,
            output_field=IntegerField(),
        )
    ).order_by("priority_rank", "due_date", "pk")


def _queue_context(request, orders):
    selected = request.GET.get("state", "active")
    if selected not in ORDER_FILTERS:
        selected = "active"
    queue = _most_urgent_first(
        orders.filter(status__in=ORDER_FILTERS[selected][1]).select_related("vehicle")
    )
    return {
        "page": Paginator(queue, 10).get_page(request.GET.get("page")),
        "filters": ORDER_FILTERS,
        "selected": selected,
    }


@require_GET
@workshop_access(can_view_workshop)
def dashboard(request):
    today = timezone.localdate()
    orders = _orders_with_shortages()
    active = Q(status__in=ACTIVE_STATUSES)
    totals = orders.aggregate(
        active=Count("pk", filter=active),
        in_progress=Count("pk", filter=Q(status=WorkOrder.Status.IN_PROGRESS)),
        late=Count("pk", filter=active & Q(due_date__lt=today)),
        waiting=Count("pk", filter=active & Q(has_pending_parts=True)),
    )
    return render(
        request,
        "workshop/dashboard.html",
        {
            **_queue_context(request, orders),
            "parts": Part.objects.all(),
            "next_waiting": _most_urgent_first(
                orders.filter(active, has_pending_parts=True)
            ).first(),
            "recent_closed": WorkOrder.objects.exclude(status__in=ACTIVE_STATUSES).order_by("-pk")[
                :3
            ],
            "totals": totals,
            "today": today,
            "can_edit": can_coordinate(request.user),
        },
    )


@require_GET
@workshop_access(can_view_workshop)
def work_order_list(request):
    return render(
        request,
        "workshop/work_orders.html",
        {
            **_queue_context(request, _orders_with_shortages()),
            "today": timezone.localdate(),
            "can_edit": can_coordinate(request.user),
        },
    )


@require_GET
@workshop_access(can_view_workshop)
def inventory(request):
    inventory_query = request.GET.get("q", "").strip()
    parts = Part.objects.all()
    if inventory_query:
        parts = parts.filter(Q(sku__icontains=inventory_query) | Q(name__icontains=inventory_query))
    return render(
        request,
        "workshop/inventory.html",
        {
            "parts": parts,
            "inventory_query": inventory_query,
            "can_receive": can_coordinate(request.user),
        },
    )


@require_http_methods(["GET", "POST"])
@workshop_access(can_coordinate)
def receive_inventory(request):
    form = StockReceiptForm(
        request.POST if request.method == "POST" else None, initial={"reference": uuid4()}
    )
    status = 200
    if form.is_valid():
        selected_part = form.cleaned_data["part_id"]
        quantity = form.cleaned_data["quantity"]
        try:
            receipt, created = receive_stock(
                selected_part.pk, quantity, request.user, form.cleaned_data["reference"]
            )
        except WorkshopError as exc:
            form.add_error(None, str(exc))
            status = exc.status
        else:
            if created:
                messages.success(
                    request, f"Received {receipt.quantity} units of {receipt.part_sku}."
                )
            else:
                messages.info(request, "This receipt was already recorded.")
            return redirect("inventory")
    elif form.is_bound:
        status = 400
    return render(
        request,
        "workshop/receive_inventory.html",
        {"form": form, "receipts": StockReceipt.objects.select_related("actor")[:8]},
        status=status,
    )


def _order_page(request, order_id, *, form=None, status=200):
    order = get_object_or_404(WorkOrder.objects.select_related("vehicle"), pk=order_id)
    can_edit = can_coordinate(request.user) and order.status in ACTIVE_STATUSES
    return render(
        request,
        "workshop/order_detail.html",
        {
            "order": order,
            "can_edit": can_edit,
            "reserve_form": form if form is not None else PartQuantityForm(),
            "reservations": order.reservations.select_related("part"),
            "pending": order.pending_parts.select_related("part"),
            "events": order.events.select_related("actor"),
            "status_actions": [
                (target, STATUS_ACTIONS[target])
                for target in ALLOWED_TRANSITIONS.get(order.status, ())
            ],
        },
        status=status,
    )


@require_GET
@workshop_access(can_view_workshop)
def order_detail(request, order_id):
    return _order_page(request, order_id)


def _back_to_order(request, order_id, exc):
    messages.error(request, str(exc))
    return redirect("work-order-detail", order_id=order_id)


def _reserve_on_order(request, order_id, part_id, quantity):
    try:
        _, created = reserve_part(order_id, part_id, quantity, request.user)
    except WorkshopError as exc:
        return _back_to_order(request, order_id, exc)

    messages.success(request, "Reservation confirmed." if created else "Part already reserved.")
    return redirect("work-order-detail", order_id=order_id)


@require_POST
@workshop_access(can_coordinate, login_return="work-order-detail")
def reserve_order_part(request, order_id):
    form = PartQuantityForm(request.POST)
    if not form.is_valid():
        return _order_page(request, order_id, form=form, status=400)
    return _reserve_on_order(
        request, order_id, form.cleaned_data["part_id"].pk, form.cleaned_data["quantity"]
    )


@require_POST
@workshop_access(can_coordinate, login_return="work-order-detail")
def manage_pending_part(request, order_id):
    form = PendingPartActionForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Choose a valid pending request action.")
    part_id = form.cleaned_data["part_id"]
    if form.cleaned_data["action"] == "retry":
        return _reserve_on_order(request, order_id, part_id, None)

    try:
        removed = remove_pending_part(order_id, part_id)
    except WorkshopError as exc:
        return _back_to_order(request, order_id, exc)
    messages.success(
        request, "Pending request removed." if removed else "Request already resolved."
    )
    return redirect("work-order-detail", order_id=order_id)


@require_POST
@workshop_access(can_coordinate, login_return="work-order-detail")
def change_order_status(request, order_id):
    form = StatusForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("Choose a valid status.")

    try:
        order = transition_order(order_id, form.cleaned_data["status"], request.user)
    except WorkshopError as exc:
        return _back_to_order(request, order_id, exc)

    messages.success(request, f"Work order is {order.get_status_display().lower()}.")
    return redirect("work-order-detail", order_id=order_id)


@require_http_methods(["GET", "POST"])
@workshop_access(can_coordinate)
def create_order(request):
    form = WorkOrderForm(
        request.POST if request.method == "POST" else None,
        initial={"vehicle": request.GET.get("vehicle")},
    )
    if form.is_valid():
        order = open_order(request.user, **form.cleaned_data)
        messages.success(request, f"{order.reference} created.")
        return redirect("work-order-detail", order_id=order.pk)
    return render(request, "workshop/create_order.html", {"form": form})


@require_http_methods(["GET", "POST"])
@workshop_access(can_coordinate)
def register_vehicle(request):
    form = VehicleForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        vehicle, created = create_vehicle_record(**form.cleaned_data)
        if created:
            messages.success(request, "Vehicle registered. You can open a work order for it now.")
            return redirect(reverse("create-order", query={"vehicle": vehicle.pk}))
        form.add_error("vin", "A vehicle with this VIN is already registered.")
    return render(request, "workshop/register_vehicle.html", {"form": form})
