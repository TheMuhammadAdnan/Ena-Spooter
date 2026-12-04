"""Driving route from the free public OSRM server — exactly one HTTP call per route.

Routes are cached (keyed by rounded coordinates), so repeat requests for the
same trip make zero external calls.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import requests
from django.conf import settings
from django.core.cache import cache

from .exceptions import RouteNotFound, UpstreamServiceError
from .geo import METERS_PER_MILE, cumulative_miles
from .geocoding import GeoPoint

logger = logging.getLogger(__name__)


@dataclass
class Route:
    coords: np.ndarray        # (N, 2) array of [lat, lon]
    cum_miles: np.ndarray     # (N,) distance along the route at each vertex
    distance_miles: float     # OSRM's road distance
    duration_seconds: float
    polyline: str             # OSRM's encoded polyline (precision 5)


def decode_polyline(encoded: str, precision: int = 5) -> np.ndarray:
    """Decode a Google encoded polyline into an (N, 2) [lat, lon] array."""
    coords, index, lat, lon = [], 0, 0, 0
    factor = 10 ** precision
    length = len(encoded)
    while index < length:
        for axis in (0, 1):
            result, shift = 0, 0
            while True:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if axis == 0:
                lat += delta
            else:
                lon += delta
        coords.append((lat / factor, lon / factor))
    return np.array(coords, dtype=float)


def get_route(start: GeoPoint, finish: GeoPoint) -> tuple[Route, bool]:
    """Return (route, served_from_cache)."""
    key = "route:osrm:{:.5f},{:.5f};{:.5f},{:.5f}".format(start.lat, start.lon, finish.lat, finish.lon)
    data = cache.get(key)
    from_cache = data is not None
    if data is None:
        data = _fetch_osrm(start, finish)
        cache.set(key, data, timeout=settings.ROUTE_CACHE_SECONDS)

    coords = decode_polyline(data["geometry"])
    cum = cumulative_miles(coords)
    # Scale haversine distances so the last vertex matches OSRM's road distance.
    road_miles = data["distance"] / METERS_PER_MILE
    if cum[-1] > 0:
        cum = cum * (road_miles / cum[-1])
    return Route(coords, cum, road_miles, data["duration"], data["geometry"]), from_cache


def _fetch_osrm(start: GeoPoint, finish: GeoPoint) -> dict:
    url = f"{settings.OSRM_URL}/route/v1/driving/{start.lon},{start.lat};{finish.lon},{finish.lat}"
    params = {"overview": "full", "geometries": "polyline", "steps": "false", "alternatives": "false"}
    try:
        resp = requests.get(url, params=params, timeout=settings.HTTP_TIMEOUT_SECONDS,
                            headers={"User-Agent": settings.HTTP_USER_AGENT})
        payload = resp.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning("OSRM request failed: %s", exc)
        raise UpstreamServiceError("The routing service is unavailable, please retry.") from exc

    if resp.status_code == 400 or payload.get("code") in {"NoRoute", "NoSegment"}:
        raise RouteNotFound("No drivable route exists between these locations.")
    if resp.status_code != 200 or payload.get("code") != "Ok" or not payload.get("routes"):
        raise UpstreamServiceError(f"Routing service error: {payload.get('message') or resp.status_code}")

    best = payload["routes"][0]
    return {"geometry": best["geometry"], "distance": best["distance"], "duration": best["duration"]}
