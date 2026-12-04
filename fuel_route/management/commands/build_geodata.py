"""One-off data preparation (outputs are committed in data/, so reviewers can skip this).

1. Downloads the US Census Gazetteer (places, county subdivisions, ZCTAs) and
   writes compact lookup tables: data/us_places.csv and data/us_zips.csv.
2. Geocodes every US station in the fuel price CSV to its city centroid using
   those tables, falling back to Nominatim (1 req/s, results cached on disk)
   for the few unincorporated communities the Census does not list.
   Output: data/fuel_stations_geocoded.csv
"""
import csv
import io
import json
import re
import time
import zipfile
from pathlib import Path

import requests
from django.conf import settings
from django.core.management.base import BaseCommand

from fuel_route.services.geocoding import US_STATES, in_usa, normalize_place, strip_gazetteer_suffix

GAZETTEER_URL = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/{year}_Gazetteer/{year}_Gaz_{kind}_national.zip"


class Command(BaseCommand):
    help = "Build offline geocoding tables and geocode the fuel station CSV."

    def add_arguments(self, parser):
        parser.add_argument("--year", default="2024", help="Census gazetteer vintage.")
        parser.add_argument("--skip-gazetteer", action="store_true", help="Reuse existing us_places/us_zips.")
        parser.add_argument("--no-nominatim", action="store_true", help="Skip the Nominatim fallback.")

    def handle(self, *args, **opts):
        data_dir = Path(settings.GEODATA_DIR)
        if not opts["skip_gazetteer"]:
            self._build_gazetteer(data_dir, opts["year"])
        self._geocode_stations(data_dir, use_nominatim=not opts["no_nominatim"])

    # -- gazetteer ---------------------------------------------------------------
    def _download(self, year: str, kind: str) -> list[dict]:
        url = GAZETTEER_URL.format(year=year, kind=kind)
        self.stdout.write(f"Downloading {url}")
        resp = requests.get(url, timeout=120, headers={"User-Agent": settings.HTTP_USER_AGENT})
        resp.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            text = zf.read(zf.namelist()[0]).decode("utf-8", errors="replace")
        reader = csv.DictReader(io.StringIO(text), delimiter="\t")
        return [{k.strip(): (v or "").strip() for k, v in row.items()} for row in reader]

    def _build_gazetteer(self, data_dir: Path, year: str) -> None:
        places: dict[tuple[str, str], tuple[str, str, str]] = {}
        aliases: dict[tuple[str, str], tuple[str, str, str]] = {}
        # Incorporated places first, so they win over county subdivisions with the same name.
        for kind in ("place", "cousubs"):
            for row in self._download(year, kind):
                state = row["USPS"]
                if state not in US_STATES:
                    continue
                name = strip_gazetteer_suffix(row["NAME"])
                value = (name, row["INTPTLAT"], row["INTPTLONG"])
                places.setdefault((normalize_place(name), state), value)
                # "Nashville-Davidson ..." -> "Nashville"; "Boise City" -> "Boise"
                for alias in (name.split("-")[0], re.sub(r"\s+City$", "", name)):
                    if alias and alias != name:
                        aliases.setdefault((normalize_place(alias), state), (alias, *value[1:]))
        for key, value in aliases.items():
            places.setdefault(key, value)

        with open(data_dir / "us_places.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["key", "state", "name", "lat", "lon"])
            for (key, state), (name, lat, lon) in sorted(places.items()):
                w.writerow([key, state, name, lat, lon])
        self.stdout.write(self.style.SUCCESS(f"Wrote {len(places)} places"))

        zips = self._download(year, "zcta")
        with open(data_dir / "us_zips.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["zip", "lat", "lon"])
            for row in zips:
                w.writerow([row["GEOID"], row["INTPTLAT"], row["INTPTLONG"]])
        self.stdout.write(self.style.SUCCESS(f"Wrote {len(zips)} ZIP codes"))

    # -- stations ------------------------------------------------------------------
    def _geocode_stations(self, data_dir: Path, use_nominatim: bool) -> None:
        places = {}
        with open(data_dir / "us_places.csv", newline="") as fh:
            for row in csv.DictReader(fh):
                places[(row["key"], row["state"])] = (row["lat"], row["lon"])

        cache_path = data_dir / "nominatim_station_cache.json"
        nominatim_cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}

        out_rows, missing, skipped_non_us = [], set(), 0
        with open(settings.FUEL_PRICES_CSV, newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                row = {k.strip(): (v or "").strip() for k, v in row.items()}
                state, city = row["State"].upper(), row["City"]
                if state not in US_STATES:
                    skipped_non_us += 1  # Canadian provinces etc.
                    continue
                hit = places.get((normalize_place(city), state))
                source = "gazetteer"
                if hit is None:
                    hit = nominatim_cache.get(f"{city}|{state}")
                    source = "nominatim"
                    if hit is None:
                        missing.add((city, state))
                out_rows.append((row, hit, source))

        if missing and use_nominatim:
            self.stdout.write(f"Geocoding {len(missing)} remaining cities with Nominatim (1 request/second)...")
            for city, state in sorted(missing):
                nominatim_cache[f"{city}|{state}"] = self._nominatim(city, state)
                cache_path.write_text(json.dumps(nominatim_cache, indent=1, sort_keys=True))
                time.sleep(1.1)
            out_rows = [
                (row, hit or nominatim_cache.get(f"{row['City']}|{row['State'].upper()}"), src)
                for row, hit, src in out_rows
            ]

        written = unresolved = 0
        with open(settings.GEOCODED_STATIONS_CSV, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["opis_id", "name", "address", "city", "state", "rack_id", "retail_price",
                        "latitude", "longitude", "geocode_source"])
            for row, hit, source in out_rows:
                if not hit:
                    unresolved += 1
                    continue
                w.writerow([row["OPIS Truckstop ID"], row["Truckstop Name"], row["Address"], row["City"],
                            row["State"].upper(), row["Rack ID"], row["Retail Price"], hit[0], hit[1], source])
                written += 1
        self.stdout.write(self.style.SUCCESS(
            f"Geocoded {written} US station rows ({unresolved} unresolved, {skipped_non_us} non-US rows skipped)."
        ))

    def _nominatim(self, city: str, state: str):
        try:
            resp = requests.get(
                settings.NOMINATIM_URL,
                params={"city": city, "state": US_STATES[state], "country": "USA", "format": "jsonv2", "limit": 1},
                headers={"User-Agent": settings.HTTP_USER_AGENT},
                timeout=settings.HTTP_TIMEOUT_SECONDS,
            )
            resp.raise_for_status()
            results = resp.json()
        except (requests.RequestException, ValueError) as exc:
            self.stderr.write(f"  {city}, {state}: {exc}")
            return None
        if not results:
            self.stderr.write(f"  {city}, {state}: not found")
            return None
        lat, lon = float(results[0]["lat"]), float(results[0]["lon"])
        return [f"{lat:.6f}", f"{lon:.6f}"] if in_usa(lat, lon) else None
