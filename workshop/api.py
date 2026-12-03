from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.views import exception_handler as drf_exception_handler

from .models import Part, Vehicle, WorkOrder
from .permissions import CoordinatorPermission, WorkshopPermission
from .serializers import (
    ErrorSerializer,
    HistorySerializer,
    ReservationInputSerializer,
    ReservationSerializer,
    StatusInputSerializer,
    StockSerializer,
    VehicleSerializer,
    VINDetailsSerializer,
    VINQuerySerializer,
    WorkOrderSerializer,
)
from .services import (
    WorkshopError,
    create_vehicle_record,
    open_order,
    reserve_part,
    transition_order,
)
from .vin import decode_vin

API_ERRORS = {401: ErrorSerializer, 403: ErrorSerializer}


def api_exception_handler(exc, context):
    if isinstance(exc, WorkshopError):
        return Response({"code": exc.code, "message": str(exc)}, status=exc.status)

    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, ValidationError):
        response.data = {
            "code": "invalid_input",
            "message": "Review the highlighted fields.",
            "fields": response.data,
        }
    else:
        codes = {
            400: "invalid_request",
            401: "authentication_required",
            403: "forbidden",
            404: "not_found",
            405: "method_not_allowed",
        }
        response.data = {
            "code": codes.get(response.status_code, "request_failed"),
            "message": str(response.data.get("detail", "The request could not be completed.")),
        }
    return response


class ReservationView(APIView):
    permission_classes = [WorkshopPermission]

    @extend_schema(
        tags=["Reservations"],
        description=(
            "Reserve stock atomically. An identical active reservation returns 200. "
            "Retry a pending request with its saved quantity."
        ),
        request=ReservationInputSerializer,
        responses={
            200: ReservationSerializer,
            201: ReservationSerializer,
            400: ErrorSerializer,
            404: ErrorSerializer,
            409: ErrorSerializer,
            **API_ERRORS,
        },
    )
    def post(self, request, order_id):
        payload = ReservationInputSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        reservation, created = reserve_part(order_id, actor=request.user, **payload.validated_data)
        return Response(
            ReservationSerializer(reservation).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


@extend_schema_view(
    get=extend_schema(
        tags=["Vehicles"], responses={200: VehicleSerializer(many=True), **API_ERRORS}
    ),
    post=extend_schema(
        tags=["Vehicles"], responses={201: VehicleSerializer, 400: ErrorSerializer, **API_ERRORS}
    ),
)
class VehicleListView(generics.ListCreateAPIView):
    serializer_class = VehicleSerializer
    queryset = Vehicle.objects.all()
    permission_classes = [WorkshopPermission]

    def perform_create(self, serializer):
        vehicle, created = create_vehicle_record(**serializer.validated_data)
        if not created:
            raise ValidationError({"vin": ["A vehicle with this VIN is already registered."]})
        serializer.instance = vehicle


@extend_schema_view(
    get=extend_schema(
        tags=["Work orders"],
        parameters=[OpenApiParameter("status", str, enum=WorkOrder.Status.values, required=False)],
        responses={200: WorkOrderSerializer(many=True), 400: ErrorSerializer, **API_ERRORS},
    ),
    post=extend_schema(
        tags=["Work orders"],
        responses={201: WorkOrderSerializer, 400: ErrorSerializer, **API_ERRORS},
    ),
)
class WorkOrderListView(generics.ListCreateAPIView):
    serializer_class = WorkOrderSerializer
    permission_classes = [WorkshopPermission]

    def get_queryset(self):
        orders = WorkOrder.objects.select_related("vehicle")
        wanted = self.request.query_params.get("status")
        if wanted is None:
            return orders
        if wanted not in WorkOrder.Status.values:
            choices = ", ".join(WorkOrder.Status.values)
            raise ValidationError({"status": [f"Choose one of: {choices}."]})
        return orders.filter(status=wanted)

    def perform_create(self, serializer):
        serializer.instance = open_order(actor=self.request.user, **serializer.validated_data)


@extend_schema_view(
    get=extend_schema(
        tags=["Work orders"],
        responses={200: WorkOrderSerializer, 404: ErrorSerializer, **API_ERRORS},
    ),
)
class WorkOrderDetailView(generics.RetrieveAPIView):
    serializer_class = WorkOrderSerializer
    queryset = WorkOrder.objects.select_related("vehicle")
    lookup_url_kwarg = "order_id"
    permission_classes = [WorkshopPermission]


class WorkOrderStatusView(APIView):
    permission_classes = [WorkshopPermission]

    @extend_schema(
        tags=["Work orders"],
        description="Start, complete, or cancel a work order. Repeating its status is safe.",
        request=StatusInputSerializer,
        responses={
            200: WorkOrderSerializer,
            400: ErrorSerializer,
            404: ErrorSerializer,
            409: ErrorSerializer,
            **API_ERRORS,
        },
    )
    def post(self, request, order_id):
        payload = StatusInputSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        order = transition_order(order_id, payload.validated_data["status"], request.user)
        return Response(WorkOrderSerializer(order).data)


class WorkOrderHistoryView(APIView):
    permission_classes = [WorkshopPermission]

    @extend_schema(
        tags=["Work orders"],
        responses={200: HistorySerializer(many=True), 404: ErrorSerializer, **API_ERRORS},
    )
    def get(self, request, order_id):
        order = get_object_or_404(WorkOrder, pk=order_id)
        return Response(HistorySerializer(order.events.select_related("actor"), many=True).data)


@extend_schema_view(
    get=extend_schema(tags=["Stock"], responses={200: StockSerializer(many=True), **API_ERRORS}),
)
class StockListView(generics.ListAPIView):
    serializer_class = StockSerializer
    queryset = Part.objects.all()
    permission_classes = [WorkshopPermission]


@extend_schema_view(
    get=extend_schema(
        tags=["Stock"], responses={200: StockSerializer, 404: ErrorSerializer, **API_ERRORS}
    ),
)
class StockDetailView(generics.RetrieveAPIView):
    serializer_class = StockSerializer
    queryset = Part.objects.all()
    permission_classes = [WorkshopPermission]


class VINLookupView(APIView):
    permission_classes = [CoordinatorPermission]

    @extend_schema(
        tags=["Vehicles"],
        parameters=[VINQuerySerializer],
        responses={
            200: VINDetailsSerializer,
            400: ErrorSerializer,
            422: ErrorSerializer,
            502: ErrorSerializer,
            503: ErrorSerializer,
            **API_ERRORS,
        },
    )
    def get(self, request):
        payload = VINQuerySerializer(data=request.query_params)
        payload.is_valid(raise_exception=True)
        return Response(decode_vin(**payload.validated_data))
