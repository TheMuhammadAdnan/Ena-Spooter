from urllib.parse import urlencode

from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import FuelStation
from .serializers import TripRequestSerializer
from .services.exceptions import RoutePlanningError
from .services.planner import TripRequest, plan_trip


def _error(exc: RoutePlanningError) -> Response:
    return Response({"error": {"code": exc.code, "message": exc.message}}, status=exc.status_code)


def _build_trip(data) -> tuple[TripRequest | None, dict | None]:
    serializer = TripRequestSerializer(data=data)
    if not serializer.is_valid():
        return None, serializer.errors
    return TripRequest(**serializer.validated_data), None


def _map_url(request, trip: TripRequest) -> str:
    params = {"start": trip.start, "finish": trip.finish, "corridor_miles": trip.corridor_miles,
              "stop_penalty_usd": trip.stop_penalty_usd}
    if trip.start_fuel_gallons is not None:
        params["start_fuel_gallons"] = trip.start_fuel_gallons
    return request.build_absolute_uri(f"{reverse('fuel_route:route-map')}?{urlencode(params)}")


class RoutePlanView(APIView):
    """Plan a trip: route + cheapest fuel stops + total fuel cost.

    POST a JSON body (or GET with query parameters):
    `{"start": "New York, NY", "finish": "Los Angeles, CA"}`
    """

    def get(self, request):
        return self._handle(request, request.query_params)

    def post(self, request):
        return self._handle(request, request.data)

    def _handle(self, request, data):
        trip, errors = _build_trip(data)
        if errors:
            return Response({"error": {"code": "invalid_request", "fields": errors}},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            payload = plan_trip(trip)
        except RoutePlanningError as exc:
            return _error(exc)
        return Response({"map_url": _map_url(request, trip), **payload})


def route_map(request):
    """Interactive Leaflet map of the planned trip (reuses the cached plan)."""
    trip, errors = _build_trip(request.GET)
    if errors:
        return HttpResponse(f"Invalid request: {errors}", status=400, content_type="text/plain")
    try:
        payload = plan_trip(trip)
    except RoutePlanningError as exc:
        return HttpResponse(exc.message, status=exc.status_code, content_type="text/plain")
    return render(request, "fuel_route/map.html", {"plan": payload})


class HealthView(APIView):
    def get(self, request):
        return Response({"status": "ok", "fuel_stations_loaded": FuelStation.objects.exclude(latitude=None).count()})
