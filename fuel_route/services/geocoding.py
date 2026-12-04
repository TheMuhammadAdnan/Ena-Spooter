"""Turn user input ("Chicago, IL", "10001", "41.88,-87.63") into coordinates.

Lookups run against an offline US Census gazetteer first (cities, towns and
ZIP codes, shipped in ``data/``), so the common case needs **no external API
call at all**. Only free-text input that the gazetteer cannot resolve falls
back to the free Nominatim (OpenStreetMap) geocoder.
"""
from __future__ import annotations

import csv
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import requests
from django.conf import settings
from django.core.cache import cache

from .exceptions import LocationNotFound, LocationOutsideUSA, UpstreamServiceError

logger = logging.getLogger(__name__)

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
_STATE_BY_NAME = {name.lower(): code for code, name in US_STATES.items()}

# Rough bounding boxes (min_lat, max_lat, min_lon, max_lon) of US land areas.
_US_BOXES = (
    (24.3, 49.5, -125.0, -66.9),   # contiguous states
    (51.0, 71.6, -180.0, -129.9),  # Alaska
    (18.8, 22.4, -160.4, -154.7),  # Hawaii
)

_COORD_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
_ZIP_RE = re.compile(r"^\s*(\d{5})(?:-\d{4})?\s*$")
# Census place names end with a legal/statistical descriptor ("Austin city").
_GAZ_SUFFIX_RE = re.compile(
    r"\s+(city and borough|consolidated government.*|metropolitan government.*|"
    r"unified government.*|urban county|charter township|city|town|village|borough|"
    r"cdp|ccd|township|municipality|plantation|gore|grant|location|purchase|"
    r"unorganized territory|precinct|district|corporation)(\s*\(.*\))?$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class GeoPoint:
    lat: float
    lon: float
    label: str
    source: str  # "coordinates" | "gazetteer" | "zip" | "nominatim"

    def as_dict(self) -> dict:
        return {"query_resolved_to": self.label, "lat": round(self.lat, 6),
                "lon": round(self.lon, 6), "source": self.source}


def normalize_place(name: str) -> str:
    """Canonical key for a city name: 'Mount St. Joseph' -> 'mtstjoseph'."""
    s = name.lower().strip()
    s = re.sub(r"[.'’]", "", s)
    s = re.sub(r"[-/]", " ", s)
    s = re.sub(r"\bsaint\b", "st", s)
    s = re.sub(r"\bsainte\b", "ste", s)
    s = re.sub(r"\bmount\b", "mt", s)
    s = re.sub(r"\bfort\b", "ft", s)
    return re.sub(r"\s+", "", s)


def strip_gazetteer_suffix(name: str) -> str:
    name = _GAZ_SUFFIX_RE.sub("", name.strip())
    return re.sub(r"\s*\(.*\)$", "", name)


def in_usa(lat: float, lon: float) -> bool:
    return any(a <= lat <= b and c <= lon <= d for a, b, c, d in _US_BOXES)


def _data_dir() -> Path:
    return Path(settings.GEODATA_DIR)


@lru_cache(maxsize=1)
def place_index() -> dict[tuple[str, str], tuple[float, float, str]]:
    """(normalized city, state) -> (lat, lon, display name). ~70k entries."""
    index: dict[tuple[str, str], tuple[float, float, str]] = {}
    with open(_data_dir() / "us_places.csv", newline="") as fh:
        for row in csv.DictReader(fh):
            index[(row["key"], row["state"])] = (float(row["lat"]), float(row["lon"]), row["name"])
    return index


@lru_cache(maxsize=1)
def zip_index() -> dict[str, tuple[float, float]]:
    with open(_data_dir() / "us_zips.csv", newline="") as fh:
        return {r["zip"]: (float(r["lat"]), float(r["lon"])) for r in csv.DictReader(fh)}


def lookup_city(city: str, state: str) -> tuple[float, float, str] | None:
    return place_index().get((normalize_place(city), state.upper()))


def _parse_city_state(text: str) -> tuple[str, str] | None:
    """'Dallas, TX' / 'Dallas TX' / 'Dallas, Texas' / 'Dallas, TX, USA' -> ('Dallas', 'TX')."""
    text = re.sub(r"[,\s]\s*(usa|us|united states( of america)?)\s*$", "", text.strip(), flags=re.I)
    text = re.sub(r"\s+\d{5}(-\d{4})?$", "", text)  # trailing ZIP
    if "," in text:
        city, _, state = text.rpartition(",")
    else:
        parts = text.rsplit(" ", 1)
        if len(parts) != 2:
            return None
        city, state = parts
    state = state.strip()
    code = state.upper() if state.upper() in US_STATES else _STATE_BY_NAME.get(state.lower())
    if not code or not city.strip():
        return None
    # Keep only the locality part of "123 Main St, Dallas".
    return city.split(",")[-1].strip(), code


def geocode(query: str) -> GeoPoint:
    """Resolve *query* to a point inside the USA, or raise."""
    query = (query or "").strip()
    if not query:
        raise LocationNotFound("Location must not be empty.")

    if m := _COORD_RE.match(query):
        lat, lon = float(m.group(1)), float(m.group(2))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise LocationNotFound(f"'{query}' is not a valid 'lat,lon' pair.")
        if not in_usa(lat, lon):
            raise LocationOutsideUSA(f"'{query}' is outside the USA.")
        return GeoPoint(lat, lon, f"{lat:.5f},{lon:.5f}", "coordinates")

    if m := _ZIP_RE.match(query):
        hit = zip_index().get(m.group(1))
        if hit:
            return GeoPoint(hit[0], hit[1], f"ZIP {m.group(1)}", "zip")

    if parsed := _parse_city_state(query):
        if hit := lookup_city(*parsed):
            return GeoPoint(hit[0], hit[1], f"{hit[2]}, {parsed[1]}", "gazetteer")

    return _geocode_nominatim(query)


def _geocode_nominatim(query: str) -> GeoPoint:
    cache_key = f"geocode:nominatim:{normalize_place(query)}"
    if (cached := cache.get(cache_key)) is not None:
        return GeoPoint(**cached)
    try:
        resp = requests.get(
            settings.NOMINATIM_URL,
            params={"q": query, "format": "jsonv2", "limit": 1, "countrycodes": "us"},
            headers={"User-Agent": settings.HTTP_USER_AGENT},
            timeout=settings.HTTP_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        results = resp.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Nominatim lookup failed for %r: %s", query, exc)
        raise UpstreamServiceError("The geocoding service is unavailable; try 'City, ST' or 'lat,lon'.") from exc
    if not results:
        raise LocationNotFound(f"Could not find '{query}' in the USA.")
    lat, lon = float(results[0]["lat"]), float(results[0]["lon"])
    if not in_usa(lat, lon):
        raise LocationOutsideUSA(f"'{query}' is outside the USA.")
    point = GeoPoint(lat, lon, results[0].get("display_name", query), "nominatim")
    cache.set(cache_key, point.__dict__, timeout=60 * 60 * 24 * 30)
    return point
