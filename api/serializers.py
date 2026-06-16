from rest_framework import serializers


class FuelPlanRequestSerializer(serializers.Serializer):
    start = serializers.CharField(max_length=255)
    finish = serializers.CharField(max_length=255)
    start_fuel_gallons = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        max_value=50,
        required=False,
        default="50.00",
    )

    def validate(self, attrs):
        if attrs["start"].strip().lower() == attrs["finish"].strip().lower():
            raise serializers.ValidationError(
                "Start and finish locations must be different."
            )
        return attrs
