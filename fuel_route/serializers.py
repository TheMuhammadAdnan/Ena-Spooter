from django.conf import settings
from rest_framework import serializers


class TripRequestSerializer(serializers.Serializer):
    start = serializers.CharField(
        max_length=200, help_text="Start in the USA: 'City, ST', a 5-digit ZIP, 'lat,lon' or a free-text address."
    )
    finish = serializers.CharField(max_length=200, help_text="Finish in the USA, same formats as start.")
    corridor_miles = serializers.FloatField(
        required=False, min_value=0.5, max_value=settings.MAX_CORRIDOR_MILES,
        help_text="How far off the route a station may be (default 10).",
    )
    start_fuel_gallons = serializers.FloatField(
        required=False, allow_null=True, min_value=0, max_value=settings.VEHICLE_TANK_GALLONS,
        help_text="Fuel in the tank at the start (default: full tank).",
    )

    stop_penalty_usd = serializers.FloatField(
        required=False, min_value=0, max_value=200,
        help_text="Each stop must save at least this much to be worth making (default 10; 0 = pure cheapest).",
    )

    def validate(self, attrs):
        attrs.setdefault("corridor_miles", settings.DEFAULT_CORRIDOR_MILES)
        attrs.setdefault("start_fuel_gallons", None)
        attrs.setdefault("stop_penalty_usd", settings.DEFAULT_STOP_PENALTY_USD)
        return attrs
