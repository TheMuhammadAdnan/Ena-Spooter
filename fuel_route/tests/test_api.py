from decimal import Decimal
from unittest import mock

import numpy as np
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from fuel_route.models import FuelStation
from fuel_route.services.geo import METERS_PER_MILE, cumulative_miles
from fuel_route.services.routing import decode_polyline
from fuel_route.services.stations import reset_station_index


def encode_polyline(coords, precision=5):
    factor, out, prev = 10 ** precision, [], [0, 0]
    for lat, lon in coords:
        for i, value in enumerate((round(lat * factor), round(lon * factor))):
            delta, prev[i] = value - prev[i], value
            delta = ~(delta << 1) if delta < 0 else delta << 1
            while delta >= 0x20:
                out.append(chr((0x20 | (delta & 0x1F)) + 63))
                delta >>= 5
            out.append(chr(delta + 63))
    return "".join(out)


# A straight east-west "road" along latitude 39 from Denver-ish to Indianapolis-ish (~1,000 mi).
LINE = [(39.0, lon) for lon in np.linspace(-104.9, -86.2, 60)]
ROUTE_MILES = float(cumulative_miles(np.array(LINE))[-1])
FAKE_OSRM = {"geometry": encode_polyline(LINE), "distance": ROUTE_MILES * METERS_PER_MILE, "duration": 54000.0}


def station(opis_id, lon, price, lat=39.02):
    return FuelStation(opis_id=opis_id, name=f"Stop {opis_id}", address="I-70", city="X", state="KS",
                       retail_price=Decimal(str(price)), latitude=lat, longitude=lon, geocode_source="gazetteer")


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class RoutePlanApiTests(TestCase):
    def setUp(self):
        cache.clear()
        FuelStation.objects.bulk_create([
            station(1, -101.0, 3.50),   # ~205 mi
            station(2, -99.0, 3.10),    # ~310 mi
            station(3, -96.5, 3.90),    # ~445 mi
            station(4, -94.0, 2.95),    # ~575 mi
            station(5, -91.0, 3.40),    # ~730 mi
            station(6, -95.0, 1.00, lat=41.0),  # cheap but 138 mi off-route: must be ignored
        ])
        reset_station_index()
        self.addCleanup(reset_station_index)
        patcher = mock.patch("fuel_route.services.routing._fetch_osrm", return_value=FAKE_OSRM)
        self.osrm = patcher.start()
        self.addCleanup(patcher.stop)

    def test_polyline_round_trip(self):
        decoded = decode_polyline(FAKE_OSRM["geometry"])
        np.testing.assert_allclose(decoded, np.array(LINE), atol=1e-5)

    def test_plans_route_with_cheapest_stops(self):
        resp = self.client.post(reverse("fuel_route:route-plan"),
                                {"start": "39.0,-104.9", "finish": "39.0,-86.2"}, content_type="application/json")
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        summary = body["summary"]
        self.assertAlmostEqual(summary["total_distance_miles"], ROUTE_MILES, delta=0.1)
        self.assertAlmostEqual(summary["total_gallons_used"], ROUTE_MILES / 10, delta=0.01)
        opis_ids = [s["opis_id"] for s in body["fuel_stops"]]
        self.assertNotIn(6, opis_ids)
        self.assertIn(4, opis_ids)  # the cheapest on-route station is used
        self.assertEqual(summary["total_fuel_cost_usd"], round(sum(s["cost_usd"] for s in body["fuel_stops"]), 2))
        self.assertEqual(body["meta"]["routing_api_calls"], 1)
        self.assertEqual(body["route"]["geojson"]["type"], "FeatureCollection")
        self.assertIn("/api/route/map/", body["map_url"])

    def test_second_request_and_map_make_no_new_routing_calls(self):
        url = reverse("fuel_route:route-plan")
        params = {"start": "39.0,-104.9", "finish": "39.0,-86.2"}
        self.client.get(url, params)
        second = self.client.get(url, params).json()
        page = self.client.get(reverse("fuel_route:route-map"), params)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "leaflet")
        self.assertEqual(self.osrm.call_count, 1)
        self.assertTrue(second["meta"]["cache_hit"])
        self.assertEqual(second["meta"]["routing_api_calls"], 0)

    def test_validation_error(self):
        resp = self.client.post(reverse("fuel_route:route-plan"), {"start": "Denver, CO"},
                                content_type="application/json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("finish", resp.json()["error"]["fields"])

    def test_location_outside_usa_is_rejected(self):
        resp = self.client.get(reverse("fuel_route:route-plan"), {"start": "51.5,-0.12", "finish": "39.0,-86.2"})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.json()["error"]["code"], "location_outside_usa")
        self.osrm.assert_not_called()

    def test_infeasible_when_no_stations(self):
        FuelStation.objects.all().delete()
        reset_station_index()
        resp = self.client.get(reverse("fuel_route:route-plan"), {"start": "39.0,-104.9", "finish": "39.0,-86.2"})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.json()["error"]["code"], "no_feasible_fuel_plan")
