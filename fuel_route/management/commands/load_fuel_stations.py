"""Load the geocoded fuel station CSV into the database (idempotent)."""
import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from fuel_route.models import FuelStation
from fuel_route.services.stations import reset_station_index


class Command(BaseCommand):
    help = "Load data/fuel_stations_geocoded.csv into the FuelStation table."

    def add_arguments(self, parser):
        parser.add_argument("--path", default=str(settings.GEOCODED_STATIONS_CSV))

    def handle(self, *args, path, **opts):
        path = Path(path)
        if not path.exists():
            raise CommandError(f"{path} not found. Run `python manage.py build_geodata` first.")

        # The price list repeats some stations (same OPIS id); keep the cheapest price.
        best: dict[int, FuelStation] = {}
        with open(path, newline="") as fh:
            for row in csv.DictReader(fh):
                try:
                    price = Decimal(row["retail_price"])
                    opis_id = int(row["opis_id"])
                except (InvalidOperation, ValueError):
                    continue
                current = best.get(opis_id)
                if current is not None and current.retail_price <= price:
                    continue
                best[opis_id] = FuelStation(
                    opis_id=opis_id,
                    name=row["name"],
                    address=row["address"],
                    city=row["city"],
                    state=row["state"],
                    rack_id=int(row["rack_id"]) if row["rack_id"].isdigit() else None,
                    retail_price=price,
                    latitude=float(row["latitude"]),
                    longitude=float(row["longitude"]),
                    geocode_source=row["geocode_source"],
                )

        with transaction.atomic():
            FuelStation.objects.all().delete()
            FuelStation.objects.bulk_create(best.values(), batch_size=1000)
        reset_station_index()
        self.stdout.write(self.style.SUCCESS(f"Loaded {len(best)} fuel stations."))
