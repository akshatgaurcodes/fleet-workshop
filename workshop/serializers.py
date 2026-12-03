from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from .models import (
    MAX_PART_QUANTITY,
    AuditEvent,
    Part,
    Reservation,
    Vehicle,
    WorkOrder,
    validate_vin,
)


class ErrorSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    fields = serializers.DictField(required=False)


class ReservationInputSerializer(serializers.Serializer):
    part_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_PART_QUANTITY)


class ReservationSerializer(serializers.ModelSerializer):
    part_id = serializers.IntegerField(read_only=True)
    work_order_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = Reservation
        fields = ["id", "work_order_id", "part_id", "quantity", "status", "created_at"]


class VINField(serializers.CharField):
    def __init__(self, **kwargs):
        super().__init__(max_length=17, **kwargs)
        self.validators.append(validate_vin)

    def to_internal_value(self, data):
        return super().to_internal_value(data).upper()


class VehicleSerializer(serializers.ModelSerializer):
    vin = VINField(validators=[UniqueValidator(queryset=Vehicle.objects.all())])

    class Meta:
        model = Vehicle
        fields = ["id", "vin", "make", "model", "model_year"]


class WorkOrderSerializer(serializers.ModelSerializer):
    vehicle_label = serializers.CharField(source="vehicle", read_only=True)

    class Meta:
        model = WorkOrder
        fields = [
            "id",
            "vehicle",
            "vehicle_label",
            "summary",
            "priority",
            "due_date",
            "status",
            "created_at",
        ]
        read_only_fields = ["status", "created_at"]


class StatusInputSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=WorkOrder.Status.choices)


class StockSerializer(serializers.ModelSerializer):
    available = serializers.IntegerField(read_only=True)

    class Meta:
        model = Part
        fields = ["id", "sku", "name", "on_hand", "reserved", "available"]


class HistorySerializer(serializers.ModelSerializer):
    actor = serializers.CharField(source="actor.username", read_only=True)

    class Meta:
        model = AuditEvent
        fields = [
            "id",
            "kind",
            "actor",
            "part_sku",
            "part_name",
            "quantity",
            "from_status",
            "to_status",
            "created_at",
        ]


class VINQuerySerializer(serializers.Serializer):
    vin = VINField()
    model_year = serializers.IntegerField(min_value=1981, max_value=2100, required=False)


class VINDetailsSerializer(VINQuerySerializer):
    make = serializers.CharField()
    model = serializers.CharField()
    model_year = serializers.IntegerField()
