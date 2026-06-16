from pathlib import Path
from io import StringIO
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import requests
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.core.cache import cache
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from api.models import FuelStation
from api.management.commands.geocode_fuel_stations import Command as GeocodeCommand
from api.services.route_planner import (
    ExternalRoutingServiceError,
    GeoapifyGeocodingClient,
    InvalidLocationError,
    OsrmRoutingClient,
    RoutePlanningError,
    RoutePlannerService,
)


class HealthCheckTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_health_check_returns_ok(self):
        response = self.client.get(reverse("api:health-check"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})


class FuelPlanEndpointTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_fuel_plan_rejects_missing_fields(self):
        response = self.client.post(reverse("api:fuel-plan"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json(),
            {
                "start": ["This field is required."],
                "finish": ["This field is required."],
            },
        )

    def test_fuel_plan_rejects_same_start_and_finish(self):
        response = self.client.post(
            reverse("api:fuel-plan"),
            {"start": "Austin, TX", "finish": "Austin, TX"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json(),
            {"non_field_errors": ["Start and finish locations must be different."]},
        )

    @patch("api.views.RoutePlannerService.plan_route")
    def test_fuel_plan_returns_route_payload(self, plan_route):
        plan_route.return_value = {
            "start": {"query": "Austin, TX", "latitude": 30.0, "longitude": -97.0},
            "finish": {"query": "Dallas, TX", "latitude": 32.0, "longitude": -96.0},
            "distance_miles": 195.5,
            "duration_minutes": 182.25,
            "route_geojson": {
                "type": "Feature",
                "properties": {"distance_miles": 195.5, "duration_minutes": 182.25},
                "geometry": {"type": "LineString", "coordinates": []},
            },
            "stops": [],
            "fuel_requirements": {
                "mpg": 10.0,
                "max_range_miles": 500,
                "start_fuel_gallons": 50.0,
                "estimated_gallons_needed": 19.55,
            },
            "total_fuel_cost": 0.0,
            "notes": [],
        }

        response = self.client.post(
            reverse("api:fuel-plan"),
            {"start": "Austin, TX", "finish": "Dallas, TX"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["distance_miles"], 195.5)
        self.assertEqual(response.json()["stops"], [])

    @patch("api.views.RoutePlannerService.plan_route")
    def test_fuel_plan_returns_bad_request_for_invalid_location(self, plan_route):
        plan_route.side_effect = InvalidLocationError(
            'Could not geocode location within the USA: "Atlantis".'
        )

        response = self.client.post(
            reverse("api:fuel-plan"),
            {"start": "Atlantis", "finish": "Dallas, TX"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json(),
            {'detail': 'Could not geocode location within the USA: "Atlantis".'},
        )

    @patch("api.views.RoutePlannerService.plan_route")
    def test_fuel_plan_returns_bad_gateway_for_routing_failure(self, plan_route):
        plan_route.side_effect = ExternalRoutingServiceError(
            "Routing service did not return a route."
        )

        response = self.client.post(
            reverse("api:fuel-plan"),
            {"start": "Austin, TX", "finish": "Dallas, TX"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertEqual(
            response.json(),
            {"detail": "Routing service did not return a route."},
        )

    @patch("api.views.RoutePlannerService.plan_route")
    def test_fuel_plan_returns_bad_request_for_unreachable_trip(self, plan_route):
        plan_route.side_effect = RoutePlanningError(
            "Trip cannot be completed with the available station data."
        )

        response = self.client.post(
            reverse("api:fuel-plan"),
            {"start": "Austin, TX", "finish": "Dallas, TX"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json(),
            {"detail": "Trip cannot be completed with the available station data."},
        )


class FuelPriceImportCommandTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_import_command_creates_unique_station_records(self):
        call_command("import_fuel_prices")

        self.assertEqual(FuelStation.objects.count(), 6967)
        station = FuelStation.objects.get(opis_truckstop_id=7)
        self.assertEqual(station.truckstop_name, "WOODSHED OF BIG CABIN")
        self.assertEqual(str(station.retail_price), "3.007")

    def test_import_command_is_idempotent_and_updates_prices(self):
        with TemporaryDirectory() as temp_dir:
            csv_path = Path(temp_dir) / "fuel-prices.csv"
            csv_path.write_text(
                "\n".join(
                    [
                        "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price",
                        '7,WOODSHED OF BIG CABIN,"I-44, EXIT 283 & US-69",Big Cabin,OK,307,3.00733333',
                    ]
                ),
                encoding="utf-8",
            )

            call_command("import_fuel_prices", file=str(csv_path))
            call_command(
                "import_fuel_prices",
                file=str(
                    self._rewrite_csv(
                        csv_path,
                        "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
                        '7,WOODSHED OF BIG CABIN,"I-44, EXIT 283 & US-69",Big Cabin,OK,307,3.199\n'
                    )
                ),
            )

        self.assertEqual(FuelStation.objects.count(), 1)
        station = FuelStation.objects.get(opis_truckstop_id=7)
        self.assertEqual(str(station.retail_price), "3.199")

    @staticmethod
    def _rewrite_csv(path, content):
        path.write_text(content, encoding="utf-8")
        return path


class FuelStationGeocodingCommandTests(TestCase):
    def setUp(self):
        cache.clear()
        self.station_one = FuelStation.objects.create(
            opis_truckstop_id=7,
            truckstop_name="WOODSHED OF BIG CABIN",
            address="I-44, EXIT 283 & US-69",
            city="Big Cabin",
            state="OK",
            rack_id=307,
            retail_price="3.007",
        )
        self.station_two = FuelStation.objects.create(
            opis_truckstop_id=8,
            truckstop_name="WOODSHED OF BIG CABIN ALT",
            address="I-44, EXIT 283 & US-69",
            city="Big Cabin",
            state="OK",
            rack_id=308,
            retail_price="3.100",
        )

    @patch("api.management.commands.geocode_fuel_stations.Command.geocoding_client_class")
    def test_geocode_command_updates_all_matching_stations_for_one_address(
        self,
        geocoding_client_class,
    ):
        geocoding_client = Mock()
        geocoding_client.geocode.return_value = {
            "latitude": 36.53647,
            "longitude": -95.22131,
        }
        geocoding_client_class.return_value = geocoding_client

        call_command("geocode_fuel_stations", delay_seconds=0)

        self.station_one.refresh_from_db()
        self.station_two.refresh_from_db()

        self.assertEqual(str(self.station_one.latitude), "36.536470")
        self.assertEqual(str(self.station_one.longitude), "-95.221310")
        self.assertEqual(str(self.station_two.latitude), "36.536470")
        self.assertEqual(str(self.station_two.longitude), "-95.221310")
        self.assertIsNotNone(self.station_one.geocoded_at)
        geocoding_client.geocode.assert_called_once_with(
            "I-44, EXIT 283 & US-69, Big Cabin, OK, USA"
        )

    @patch("api.management.commands.geocode_fuel_stations.Command.geocoding_client_class")
    def test_geocode_command_skips_existing_coordinates_without_force(
        self,
        geocoding_client_class,
    ):
        self.station_one.latitude = "36.536470"
        self.station_one.longitude = "-95.221310"
        self.station_one.save(update_fields=["latitude", "longitude"])
        self.station_two.latitude = "36.536470"
        self.station_two.longitude = "-95.221310"
        self.station_two.save(update_fields=["latitude", "longitude"])

        geocoding_client = Mock()
        geocoding_client_class.return_value = geocoding_client

        call_command("geocode_fuel_stations", delay_seconds=0)

        geocoding_client.geocode.assert_not_called()

    @patch("api.management.commands.geocode_fuel_stations.Command.geocoding_client_class")
    def test_geocode_command_ignores_non_us_rows_by_default(
        self,
        geocoding_client_class,
    ):
        FuelStation.objects.create(
            opis_truckstop_id=9,
            truckstop_name="FLYING J FUEL STOP #813",
            address="HWY 2",
            city="Airdrie",
            state="AB",
            rack_id=309,
            retail_price="3.200",
        )
        geocoding_client = Mock()
        geocoding_client.geocode.return_value = {
            "latitude": 36.53647,
            "longitude": -95.22131,
        }
        geocoding_client_class.return_value = geocoding_client

        call_command("geocode_fuel_stations", delay_seconds=0)

        geocoding_client.geocode.assert_called_once()
        self.assertFalse(
            FuelStation.objects.get(opis_truckstop_id=9).geocoded_at
        )

    @patch("api.management.commands.geocode_fuel_stations.Command.geocoding_client_class")
    def test_geocode_command_uses_fallback_query_when_address_lookup_fails(
        self,
        geocoding_client_class,
    ):
        geocoding_client = Mock()
        geocoding_client.geocode.side_effect = [
            InvalidLocationError("address failed"),
            {"latitude": 36.53647, "longitude": -95.22131},
        ]
        geocoding_client_class.return_value = geocoding_client

        call_command("geocode_fuel_stations", delay_seconds=0)

        self.station_one.refresh_from_db()
        self.assertEqual(str(self.station_one.latitude), "36.536470")
        self.assertEqual(geocoding_client.geocode.call_count, 2)

    @patch("api.management.commands.geocode_fuel_stations.Command.geocoding_client_class")
    def test_geocode_command_records_failure_metadata(
        self,
        geocoding_client_class,
    ):
        geocoding_client = Mock()
        geocoding_client.geocode.side_effect = InvalidLocationError("lookup failed")
        geocoding_client_class.return_value = geocoding_client

        call_command("geocode_fuel_stations", delay_seconds=0)

        self.station_one.refresh_from_db()
        self.station_two.refresh_from_db()
        self.assertEqual(self.station_one.geocode_attempts, 1)
        self.assertIsNotNone(self.station_one.geocode_failed_at)
        self.assertEqual(self.station_one.geocode_error, "lookup failed")
        self.assertEqual(self.station_two.geocode_attempts, 1)

    @patch("api.management.commands.geocode_fuel_stations.Command.geocoding_client_class")
    def test_geocode_command_skips_failed_rows_without_retry_flag(
        self,
        geocoding_client_class,
    ):
        self.station_one.geocode_attempts = 1
        self.station_one.geocode_failed_at = timezone.now()
        self.station_one.geocode_error = "failed before"
        self.station_one.save(
            update_fields=["geocode_attempts", "geocode_failed_at", "geocode_error"]
        )
        self.station_two.geocode_attempts = 1
        self.station_two.geocode_failed_at = timezone.now()
        self.station_two.geocode_error = "failed before"
        self.station_two.save(
            update_fields=["geocode_attempts", "geocode_failed_at", "geocode_error"]
        )

        geocoding_client = Mock()
        geocoding_client_class.return_value = geocoding_client

        call_command("geocode_fuel_stations", delay_seconds=0)

        geocoding_client.geocode.assert_not_called()

    @patch("api.management.commands.geocode_fuel_stations.Command.geocoding_client_class")
    def test_geocode_command_retries_failed_rows_with_retry_flag(
        self,
        geocoding_client_class,
    ):
        self.station_one.geocode_attempts = 1
        self.station_one.geocode_failed_at = timezone.now()
        self.station_one.geocode_error = "failed before"
        self.station_one.save(
            update_fields=["geocode_attempts", "geocode_failed_at", "geocode_error"]
        )
        self.station_two.geocode_attempts = 1
        self.station_two.geocode_failed_at = timezone.now()
        self.station_two.geocode_error = "failed before"
        self.station_two.save(
            update_fields=["geocode_attempts", "geocode_failed_at", "geocode_error"]
        )

        geocoding_client = Mock()
        geocoding_client.geocode.return_value = {
            "latitude": 36.53647,
            "longitude": -95.22131,
        }
        geocoding_client_class.return_value = geocoding_client

        call_command("geocode_fuel_stations", delay_seconds=0, retry_failed=True)

        self.station_one.refresh_from_db()
        self.assertEqual(self.station_one.geocode_attempts, 2)
        self.assertIsNone(self.station_one.geocode_failed_at)
        self.assertEqual(self.station_one.geocode_error, "")

    def test_geocode_status_command_reports_progress(self):
        self.station_one.latitude = "36.536470"
        self.station_one.longitude = "-95.221310"
        self.station_one.save(update_fields=["latitude", "longitude"])
        self.station_two.geocode_failed_at = timezone.now()
        self.station_two.geocode_error = "failed before"
        self.station_two.save(update_fields=["geocode_failed_at", "geocode_error"])

        output = StringIO()
        call_command("geocode_fuel_stations_status", stdout=output)
        status_output = output.getvalue()
        self.assertIn("Total: 2", status_output)
        self.assertIn("Geocoded: 1", status_output)
        self.assertIn("Failed: 1", status_output)

    @patch("api.management.commands.run_geocode_batches.sleep")
    @patch("api.management.commands.run_geocode_batches.call_command")
    def test_run_geocode_batches_runs_batch_and_status_commands(
        self,
        mocked_call_command,
        mocked_sleep,
    ):
        call_command(
            "run_geocode_batches",
            batch_size=25,
            rounds=2,
            delay_seconds=0.1,
            pause_seconds=0.5,
            retry_failed=True,
        )

        self.assertEqual(mocked_call_command.call_count, 4)
        mocked_call_command.assert_any_call(
            "geocode_fuel_stations",
            limit=25,
            delay_seconds=0.1,
            retry_failed=True,
        )
        mocked_call_command.assert_any_call("geocode_fuel_stations_status")
        mocked_sleep.assert_called_once_with(0.5)

    def test_collect_geocode_targets_includes_normalized_name_fallbacks(self):
        targets = GeocodeCommand._collect_geocode_targets([self.station_one])

        self.assertEqual(len(targets), 1)
        queries = targets[0]["queries"]
        self.assertIn("I-44, EXIT 283 & US-69, Big Cabin, OK, USA", queries)
        self.assertIn("WOODSHED OF BIG CABIN, Big Cabin, OK, USA", queries)

    def test_normalize_truckstop_name_removes_store_suffixes(self):
        normalized = GeocodeCommand._normalize_truckstop_name("CIRCLE K #2709337")

        self.assertEqual(normalized, "CIRCLE K")


class RoutingServiceTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    @patch("api.services.route_planner.settings.GEOAPIFY_API_KEY", "test-key")
    def test_geocoding_client_returns_us_location(self):
        response = Mock()
        response.json.return_value = {
            "results": [
                {
                    "formatted": "Austin, Travis County, Texas, United States",
                    "lat": "30.2711286",
                    "lon": "-97.7436995",
                    "country_code": "us",
                }
            ]
        }
        response.raise_for_status.return_value = None
        session = Mock()
        session.get.return_value = response

        result = GeoapifyGeocodingClient(session=session).geocode("Austin, TX")

        self.assertEqual(result["query"], "Austin, TX")
        self.assertEqual(result["display_name"], "Austin, Travis County, Texas, United States")
        self.assertEqual(result["latitude"], 30.2711286)
        self.assertEqual(result["longitude"], -97.7436995)

    @patch("api.services.route_planner.settings.GEOAPIFY_API_KEY", "test-key")
    def test_geocoding_client_uses_cache_for_repeated_location(self):
        response = Mock()
        response.json.return_value = {
            "results": [
                {
                    "formatted": "Austin, Travis County, Texas, United States",
                    "lat": "30.2711286",
                    "lon": "-97.7436995",
                    "country_code": "us",
                }
            ]
        }
        response.raise_for_status.return_value = None
        session = Mock()
        session.get.return_value = response
        client = GeoapifyGeocodingClient(session=session)

        first = client.geocode("Austin, TX")
        second = client.geocode("  austin,   tx ")

        self.assertEqual(first, second)
        session.get.assert_called_once()

    @patch("api.services.route_planner.sleep")
    @patch("api.services.route_planner.settings.GEOAPIFY_API_KEY", "test-key")
    def test_geocoding_client_retries_rate_limited_requests(
        self,
        mocked_sleep,
    ):
        rate_limited_response = Mock()
        rate_limited_response.raise_for_status.side_effect = requests.HTTPError(
            response=Mock(status_code=429)
        )
        success_response = Mock()
        success_response.raise_for_status.return_value = None
        success_response.json.return_value = {
            "results": [
                {
                    "formatted": "Austin, Travis County, Texas, United States",
                    "lat": "30.2711286",
                    "lon": "-97.7436995",
                    "country_code": "us",
                }
            ]
        }
        session = Mock()
        session.get.side_effect = [rate_limited_response, success_response]

        result = GeoapifyGeocodingClient(session=session).geocode("Austin, TX")

        self.assertEqual(result["query"], "Austin, TX")
        self.assertEqual(session.get.call_count, 2)
        mocked_sleep.assert_called_once()

    def test_routing_client_returns_distance_and_geometry(self):
        response = Mock()
        response.json.return_value = {
            "code": "Ok",
            "routes": [
                {
                    "distance": 314465.0,
                    "duration": 10920.0,
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[-97.74, 30.27], [-96.80, 32.78]],
                    },
                }
            ],
        }
        response.raise_for_status.return_value = None
        session = Mock()
        session.get.return_value = response

        result = OsrmRoutingClient(session=session).get_route(
            start={"latitude": 30.27, "longitude": -97.74},
            finish={"latitude": 32.78, "longitude": -96.80},
        )

        self.assertEqual(result["distance_miles"], 195.4)
        self.assertEqual(result["duration_minutes"], 182.0)
        self.assertEqual(result["geometry"]["type"], "LineString")

    def test_routing_client_uses_cache_for_repeated_coordinates(self):
        response = Mock()
        response.json.return_value = {
            "code": "Ok",
            "routes": [
                {
                    "distance": 314465.0,
                    "duration": 10920.0,
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[-97.74, 30.27], [-96.80, 32.78]],
                    },
                }
            ],
        }
        response.raise_for_status.return_value = None
        session = Mock()
        session.get.return_value = response
        client = OsrmRoutingClient(session=session)
        start = {"latitude": 30.27, "longitude": -97.74}
        finish = {"latitude": 32.78, "longitude": -96.80}

        first = client.get_route(start=start, finish=finish)
        second = client.get_route(start=start, finish=finish)

        self.assertEqual(first, second)
        session.get.assert_called_once()

    @patch("api.services.route_planner.sleep")
    def test_routing_client_retries_rate_limited_requests(self, mocked_sleep):
        rate_limited_response = Mock()
        rate_limited_response.raise_for_status.side_effect = requests.HTTPError(
            response=Mock(status_code=429)
        )
        success_response = Mock()
        success_response.raise_for_status.return_value = None
        success_response.json.return_value = {
            "code": "Ok",
            "routes": [
                {
                    "distance": 314465.0,
                    "duration": 10920.0,
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[-97.74, 30.27], [-96.80, 32.78]],
                    },
                }
            ],
        }
        session = Mock()
        session.get.side_effect = [rate_limited_response, success_response]

        result = OsrmRoutingClient(session=session).get_route(
            start={"latitude": 30.27, "longitude": -97.74},
            finish={"latitude": 32.78, "longitude": -96.80},
        )

        self.assertEqual(result["distance_miles"], 195.4)
        self.assertEqual(session.get.call_count, 2)
        mocked_sleep.assert_called_once()


class FuelPlanOptimizationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.station_one = FuelStation.objects.create(
            opis_truckstop_id=101,
            truckstop_name="Budget Fuel 1",
            address="Highway 1",
            city="Testville",
            state="TX",
            rack_id=1,
            retail_price="3.000",
            latitude="0.000000",
            longitude="1.447000",
        )
        self.station_two = FuelStation.objects.create(
            opis_truckstop_id=102,
            truckstop_name="Budget Fuel 2",
            address="Highway 2",
            city="Testville",
            state="TX",
            rack_id=2,
            retail_price="2.500",
            latitude="0.000000",
            longitude="7.960000",
        )
        self.station_three = FuelStation.objects.create(
            opis_truckstop_id=103,
            truckstop_name="Budget Fuel 3",
            address="Highway 3",
            city="Testville",
            state="TX",
            rack_id=3,
            retail_price="3.500",
            latitude="0.000000",
            longitude="14.473000",
        )

    @patch.object(OsrmRoutingClient, "get_route")
    @patch.object(GeoapifyGeocodingClient, "geocode")
    def test_route_planner_service_computes_cost_optimized_stops(
        self,
        geocode,
        get_route,
    ):
        geocode.side_effect = [
            {
                "query": "Start",
                "display_name": "Start",
                "latitude": 0.0,
                "longitude": 0.0,
            },
            {
                "query": "Finish",
                "display_name": "Finish",
                "latitude": 0.0,
                "longitude": 16.643,
            },
        ]
        get_route.return_value = {
            "distance_miles": 1150.0,
            "duration_minutes": 1000.0,
            "geometry": {
                "type": "LineString",
                "coordinates": [
                    [0.0, 0.0],
                    [16.643, 0.0],
                ],
            },
        }

        result = RoutePlannerService().plan_route(
            start="Start",
            finish="Finish",
            start_fuel_gallons=20,
        )

        self.assertEqual(result["total_fuel_cost"], 265.0)
        self.assertEqual(len(result["stops"]), 3)
        self.assertEqual(result["stops"][0]["name"], "Budget Fuel 1")
        self.assertEqual(result["stops"][0]["gallons_to_buy"], 35.0)
        self.assertEqual(result["stops"][0]["cost"], 105.0)
        self.assertEqual(result["stops"][1]["name"], "Budget Fuel 2")
        self.assertEqual(result["stops"][1]["gallons_to_buy"], 50.0)
        self.assertEqual(result["stops"][1]["cost"], 125.0)
        self.assertEqual(result["stops"][2]["name"], "Budget Fuel 3")
        self.assertEqual(result["stops"][2]["gallons_to_buy"], 10.0)
        self.assertEqual(result["stops"][2]["cost"], 35.0)
        self.assertEqual(result["notes"], [])

    @patch.object(OsrmRoutingClient, "get_route")
    @patch.object(GeoapifyGeocodingClient, "geocode")
    def test_route_planner_service_raises_for_unreachable_trip_without_station_data(
        self,
        geocode,
        get_route,
    ):
        FuelStation.objects.all().delete()
        geocode.side_effect = [
            {
                "query": "Start",
                "display_name": "Start",
                "latitude": 0.0,
                "longitude": 0.0,
            },
            {
                "query": "Finish",
                "display_name": "Finish",
                "latitude": 0.0,
                "longitude": 16.643,
            },
        ]
        get_route.return_value = {
            "distance_miles": 1150.0,
            "duration_minutes": 1000.0,
            "geometry": {
                "type": "LineString",
                "coordinates": [
                    [0.0, 0.0],
                    [16.643, 0.0],
                ],
            },
        }

        with self.assertRaises(RoutePlanningError):
            RoutePlannerService().plan_route(
                start="Start",
                finish="Finish",
                start_fuel_gallons=20,
            )

    @patch.object(OsrmRoutingClient, "get_route")
    @patch.object(GeoapifyGeocodingClient, "geocode")
    def test_route_planner_service_returns_route_response(
        self,
        geocode,
        get_route,
    ):
        geocode.side_effect = [
            {
                "query": "Austin, TX",
                "display_name": "Austin, Texas, United States",
                "latitude": 30.27,
                "longitude": -97.74,
            },
            {
                "query": "Dallas, TX",
                "display_name": "Dallas, Texas, United States",
                "latitude": 32.78,
                "longitude": -96.80,
            },
        ]
        get_route.return_value = {
            "distance_miles": 195.4,
            "duration_minutes": 182.0,
            "geometry": {
                "type": "LineString",
                "coordinates": [[-97.74, 30.27], [-96.80, 32.78]],
            },
        }

        result = RoutePlannerService().plan_route(
            start="Austin, TX",
            finish="Dallas, TX",
            start_fuel_gallons=50,
        )

        self.assertEqual(result["distance_miles"], 195.4)
        self.assertEqual(result["duration_minutes"], 182.0)
        self.assertEqual(result["fuel_requirements"]["estimated_gallons_needed"], 19.54)
        self.assertEqual(result["route_geojson"]["geometry"]["type"], "LineString")
        self.assertEqual(result["total_fuel_cost"], 0.0)
        self.assertEqual(result["stops"], [])
        self.assertEqual(result["total_fuel_cost"], 0.0)
