"""In-memory spatial index over all fuel stations.

The ~6.6k stations are loaded from the database once per process and put into a
KD-tree, so finding the stations along a 3,000-mile route takes milliseconds.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from .geo import chord_to_miles, densify, miles_to_chord, to_unit_vectors


@dataclass(frozen=True)
class StationInfo:
    id: int
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    price: float
    lat: float
    lon: float


@dataclass(frozen=True)
class CorridorStation:
    station: StationInfo
    mile: float              # position along the route
    offset_miles: float      # straight-line distance from the route


class StationIndex:
    def __init__(self, stations: list[StationInfo]):
        self.stations = stations
        coords = np.array([[s.lat, s.lon] for s in stations], dtype=float).reshape(-1, 2)
        self._units = to_unit_vectors(coords) if len(stations) else np.empty((0, 3))

    def along_route(self, coords: np.ndarray, cum_miles: np.ndarray, corridor_miles: float,
                    sample_step_miles: float = 1.0) -> list[CorridorStation]:
        """Stations within *corridor_miles* of the route, ordered by distance along it."""
        if not self.stations:
            return []
        samples, sample_miles = densify(coords, cum_miles, sample_step_miles)
        route_tree = cKDTree(to_unit_vectors(samples))
        chord, idx = route_tree.query(self._units, distance_upper_bound=miles_to_chord(corridor_miles))
        hits = np.flatnonzero(np.isfinite(chord))
        offsets = chord_to_miles(chord[hits])
        result = [
            CorridorStation(self.stations[i], float(sample_miles[idx[i]]), float(off))
            for i, off in zip(hits, offsets)
        ]
        result.sort(key=lambda c: (c.mile, c.station.price))
        return result


_index: StationIndex | None = None
_lock = threading.Lock()


def get_station_index() -> StationIndex:
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                from ..models import FuelStation

                rows = FuelStation.objects.filter(latitude__isnull=False).values_list(
                    "id", "opis_id", "name", "address", "city", "state", "retail_price", "latitude", "longitude"
                )
                _index = StationIndex([
                    StationInfo(r[0], r[1], r[2], r[3], r[4], r[5], float(r[6]), r[7], r[8]) for r in rows
                ])
    return _index


def reset_station_index() -> None:
    """Drop the cached index (called after the station table is reloaded)."""
    global _index
    with _lock:
        _index = None
