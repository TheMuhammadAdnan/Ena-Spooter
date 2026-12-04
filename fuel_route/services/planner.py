"""Orchestrates geocoding -> routing -> corridor search -> fuel optimisation."""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache

from .geo import simplify
from .geocoding import geocode
from .optimizer import Stop, plan_with_stop_penalty
from .routing import get_route
from .stations import CorridorStation, get_station_index


@dataclass(frozen=True)
class TripRequest:
    start: str
    finish: str
    corridor_miles: float
    start_fuel_gallons: float | None = None  # None = full tank
    stop_penalty_usd: float = 0.0

    def cache_key(self) -> str:
        raw = json.dumps([self.start.strip().lower(), self.finish.strip().lower(),
                          self.corridor_miles, self.start_fuel_gallons, self.stop_penalty_usd])
        return "trip:" + hashlib.sha1(raw.encode()).hexdigest()


def plan_trip(req: TripRequest) -> dict:
    """Build the full API payload. Cached, so the map view can reuse it for free."""
    started = time.perf_counter()
    key = req.cache_key()
    if (cached := cache.get(key)) is not None:
        cached["meta"] = {**cached["meta"], "cache_hit": True, "routing_api_calls": 0,
                          "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
        return cached

    tank = settings.VEHICLE_TANK_GALLONS
    mpg = settings.VEHICLE_MPG
    start_fuel = tank if req.start_fuel_gallons is None else req.start_fuel_gallons

    start = geocode(req.start)
    finish = geocode(req.finish)
    route, route_cached = get_route(start, finish)

    corridor = get_station_index().along_route(route.coords, route.cum_miles, req.corridor_miles)
    stops = [Stop(c.mile, c.station.price, c) for c in corridor]
    plan = plan_with_stop_penalty(stops, route.distance_miles, tank, mpg, start_fuel, req.stop_penalty_usd)

    fuel_stops = [_stop_payload(n, p) for n, p in enumerate(plan.purchases, start=1)]
    simplified = simplify(route.coords, settings.ROUTE_SIMPLIFY_TOLERANCE_DEG)
    line = [[round(lon, 5), round(lat, 5)] for lat, lon in simplified]

    payload = {
        "start": {"query": req.start, **start.as_dict()},
        "finish": {"query": req.finish, **finish.as_dict()},
        "vehicle": {"tank_gallons": tank, "mpg": mpg, "max_range_miles": tank * mpg,
                    "start_fuel_gallons": round(start_fuel, 2)},
        "summary": {
            "total_distance_miles": round(route.distance_miles, 1),
            "estimated_drive_time_hours": round(route.duration_seconds / 3600, 2),
            "number_of_fuel_stops": len(fuel_stops),
            "total_gallons_purchased": round(plan.total_gallons_purchased, 2),
            "total_fuel_cost_usd": round(plan.total_cost, 2),
            "average_price_paid_per_gallon": (
                round(plan.total_cost / plan.total_gallons_purchased, 3) if plan.total_gallons_purchased else None
            ),
            "total_gallons_used": round(plan.gallons_used, 2),
            "fuel_left_at_destination_gallons": round(plan.fuel_at_destination, 2),
            "stations_considered_along_route": len(corridor),
        },
        "fuel_stops": fuel_stops,
        "route": {
            "encoded_polyline": route.polyline,
            "polyline_precision": 5,
            "geojson": _feature_collection(line, start, finish, fuel_stops),
        },
        "meta": {
            "routing_provider": "OSRM (router.project-osrm.org)",
            "routing_api_calls": 0 if route_cached else 1,
            "geocoding_sources": [start.source, finish.source],
            "corridor_miles": req.corridor_miles,
            "stop_penalty_usd": req.stop_penalty_usd,
            "cache_hit": False,
        },
    }
    payload["meta"]["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
    cache.set(key, payload, timeout=settings.ROUTE_CACHE_SECONDS)
    return payload


def _stop_payload(n: int, purchase) -> dict:
    c: CorridorStation = purchase.stop.payload
    s = c.station
    return {
        "stop_number": n,
        "station_id": s.id,
        "opis_id": s.opis_id,
        "name": s.name,
        "address": s.address,
        "city": s.city,
        "state": s.state,
        "lat": round(s.lat, 6),
        "lon": round(s.lon, 6),
        "price_per_gallon": round(s.price, 3),
        "mile_marker": round(c.mile, 1),
        "distance_from_route_miles": round(c.offset_miles, 1),
        "fuel_on_arrival_gallons": round(purchase.fuel_on_arrival, 2),
        "gallons_purchased": round(purchase.gallons, 2),
        "cost_usd": round(purchase.cost, 2),
    }


def _feature_collection(line, start, finish, fuel_stops) -> dict:
    def point(lat, lon, props):
        return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": props}

    features = [
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": line}, "properties": {"kind": "route"}},
        point(start.lat, start.lon, {"kind": "start", "label": start.label}),
        point(finish.lat, finish.lon, {"kind": "finish", "label": finish.label}),
    ]
    features += [
        point(s["lat"], s["lon"], {"kind": "fuel_stop", **{k: v for k, v in s.items() if k not in ("lat", "lon")}})
        for s in fuel_stops
    ]
    return {"type": "FeatureCollection", "features": features}
