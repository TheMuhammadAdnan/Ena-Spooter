"""Small, vectorised geometry helpers (no GIS stack needed)."""
from __future__ import annotations

import numpy as np

EARTH_RADIUS_MILES = 3958.7613
METERS_PER_MILE = 1609.344


def to_unit_vectors(lat_lon: np.ndarray) -> np.ndarray:
    """[lat, lon] degrees -> 3D unit vectors, so a KD-tree can measure chord distance."""
    lat = np.radians(lat_lon[:, 0])
    lon = np.radians(lat_lon[:, 1])
    cos_lat = np.cos(lat)
    return np.column_stack((cos_lat * np.cos(lon), cos_lat * np.sin(lon), np.sin(lat)))


def miles_to_chord(miles: float) -> float:
    return 2.0 * np.sin(miles / (2.0 * EARTH_RADIUS_MILES))


def chord_to_miles(chord: np.ndarray) -> np.ndarray:
    return 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.clip(chord / 2.0, 0.0, 1.0))


def haversine_miles(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Element-wise great-circle distance between two (N, 2) [lat, lon] arrays."""
    lat1, lon1, lat2, lon2 = map(np.radians, (a[:, 0], a[:, 1], b[:, 0], b[:, 1]))
    h = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(h))


def cumulative_miles(coords: np.ndarray) -> np.ndarray:
    if len(coords) < 2:
        return np.zeros(len(coords))
    return np.concatenate(([0.0], np.cumsum(haversine_miles(coords[:-1], coords[1:]))))


def densify(coords: np.ndarray, cum: np.ndarray, step_miles: float) -> tuple[np.ndarray, np.ndarray]:
    """Resample the line every *step_miles* (linear interpolation in lat/lon).

    Interstates can have vertices many miles apart; sampling evenly makes the
    station-to-route nearest-point search accurate to ~step/2 miles.
    """
    total = cum[-1]
    if total <= 0:
        return coords[:1], cum[:1]
    stations = np.append(np.arange(0.0, total, step_miles), total)
    lat = np.interp(stations, cum, coords[:, 0])
    lon = np.interp(stations, cum, coords[:, 1])
    return np.column_stack((lat, lon)), stations


def simplify(coords: np.ndarray, tolerance_deg: float) -> np.ndarray:
    """Iterative Ramer–Douglas–Peucker, used to shrink the geometry we return to clients."""
    n = len(coords)
    if n < 3:
        return coords
    keep = np.zeros(n, dtype=bool)
    keep[[0, -1]] = True
    stack = [(0, n - 1)]
    while stack:
        first, last = stack.pop()
        if last - first < 2:
            continue
        seg = coords[first + 1:last]
        a, b = coords[first], coords[last]
        ab = b - a
        norm = np.hypot(*ab)
        if norm == 0:
            dists = np.hypot(*(seg - a).T)
        else:
            dists = np.abs(ab[0] * (seg[:, 1] - a[1]) - ab[1] * (seg[:, 0] - a[0])) / norm
        idx = int(np.argmax(dists))
        if dists[idx] > tolerance_deg:
            mid = first + 1 + idx
            keep[mid] = True
            stack.extend(((first, mid), (mid, last)))
    return coords[keep]
