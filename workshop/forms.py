from django import forms

from .models import MAX_PART_QUANTITY, Part, Vehicle, WorkOrder


class VehicleForm(forms.ModelForm):
    class Meta:
        model = Vehicle
        fields = ["vin", "make", "model", "model_year"]
        labels = {"vin": "VIN"}

    def clean_vin(self):
        return self.cleaned_data["vin"].upper()


class VehicleChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, vehicle):
        return f"{vehicle} · {vehicle.vin}"


class WorkOrderForm(forms.ModelForm):
    vehicle = VehicleChoiceField(queryset=Vehicle.objects.all())

    class Meta:
        model = WorkOrder
        fields = ["vehicle", "summary", "priority", "due_date"]
        widgets = {"due_date": forms.DateInput(attrs={"type": "date"})}


class PartQuantityForm(forms.Form):
    part_id = forms.ModelChoiceField(queryset=Part.objects.all(), label="Part")
    quantity = forms.IntegerField(
        min_value=1,
        max_value=MAX_PART_QUANTITY,
        initial=1,
    )


class StockReceiptForm(PartQuantityForm):
    reference = forms.UUIDField(widget=forms.HiddenInput)


class PendingPartActionForm(forms.Form):
    part_id = forms.IntegerField(min_value=1)
    action = forms.ChoiceField(choices=[("retry", "Retry"), ("remove", "Remove")])


class StatusForm(forms.Form):
    status = forms.ChoiceField(choices=WorkOrder.Status.choices)
