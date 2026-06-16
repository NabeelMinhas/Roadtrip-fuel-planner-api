from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from api.models import FuelStation


class HealthCheckTests(SimpleTestCase):
    def test_health_check_returns_ok(self):
        response = self.client.get(reverse("api:health-check"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})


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
