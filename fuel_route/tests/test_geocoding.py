from unittest import mock

from django.test import SimpleTestCase, override_settings

from fuel_route.services import geocoding
from fuel_route.services.exceptions import LocationOutsideUSA


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class GeocodingTests(SimpleTestCase):
    """Uses the committed offline gazetteer in data/ — no network."""

    def setUp(self):
        patcher = mock.patch.object(geocoding, "_geocode_nominatim", side_effect=AssertionError("network used"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_city_state_variants_resolve_offline(self):
        for query in ("Chicago, IL", "chicago il", "Chicago, Illinois", "Chicago, IL, USA"):
            point = geocoding.geocode(query)
            self.assertEqual(point.source, "gazetteer", query)
            self.assertAlmostEqual(point.lat, 41.84, delta=0.2)
            self.assertAlmostEqual(point.lon, -87.68, delta=0.2)

    def test_name_normalisation(self):
        self.assertIsNotNone(geocoding.lookup_city("Saint Louis", "MO"))
        self.assertIsNotNone(geocoding.lookup_city("St. Louis", "MO"))
        self.assertIsNotNone(geocoding.lookup_city("Nashville", "TN"))  # consolidated city name

    def test_zip_code(self):
        point = geocoding.geocode("10001")
        self.assertEqual(point.source, "zip")
        self.assertAlmostEqual(point.lat, 40.75, delta=0.05)

    def test_coordinates(self):
        point = geocoding.geocode(" 34.05 , -118.24 ")
        self.assertEqual((point.lat, point.lon, point.source), (34.05, -118.24, "coordinates"))

    def test_outside_usa(self):
        with self.assertRaises(LocationOutsideUSA):
            geocoding.geocode("48.85,2.35")

    def test_unknown_text_falls_back_to_nominatim(self):
        with self.assertRaisesMessage(AssertionError, "network used"):
            geocoding.geocode("Statue of Liberty")
