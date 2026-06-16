from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from api.models import FuelStation


class HealthCheckTests(SimpleTestCase):
    def test_health_check_returns_ok(self):
        response = self.client.get(reverse("api:health-check"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})


class FuelPlanEndpointTests(SimpleTestCase):
    def setUp(self):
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

    def test_fuel_plan_returns_not_implemented_for_valid_request(self):
        response = self.client.post(
            reverse("api:fuel-plan"),
            {"start": "Austin, TX", "finish": "Dallas, TX"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_501_NOT_IMPLEMENTED)
        self.assertEqual(
            response.json(),
            {"detail": "Route planning service is not implemented yet."},
        )


class FuelPriceImportCommandTests(TestCase):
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
