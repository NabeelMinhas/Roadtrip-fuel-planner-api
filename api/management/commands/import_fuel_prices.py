import csv
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from api.models import FuelStation


DEFAULT_CSV_PATH = settings.BASE_DIR / "fuel-prices-for-be-assessment.csv"


class Command(BaseCommand):
    help = "Import fuel station prices from the assessment CSV file."

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            default=str(DEFAULT_CSV_PATH),
            help="Path to the fuel price CSV file.",
        )

    def handle(self, *args, **options):
        csv_path = Path(options["file"]).expanduser().resolve()
        if not csv_path.exists():
            raise CommandError(f"CSV file does not exist: {csv_path}")

        created_count = 0
        updated_count = 0

        with csv_path.open(newline="", encoding="utf-8-sig") as csv_file:
            reader = csv.DictReader(csv_file)
            required_columns = {
                "OPIS Truckstop ID",
                "Truckstop Name",
                "Address",
                "City",
                "State",
                "Rack ID",
                "Retail Price",
            }
            missing_columns = required_columns.difference(reader.fieldnames or [])
            if missing_columns:
                missing = ", ".join(sorted(missing_columns))
                raise CommandError(f"CSV is missing required columns: {missing}")

            for row in reader:
                lookup = {
                    "opis_truckstop_id": int(row["OPIS Truckstop ID"]),
                    "truckstop_name": row["Truckstop Name"].strip(),
                    "address": row["Address"].strip(),
                    "city": row["City"].strip(),
                    "state": row["State"].strip(),
                    "rack_id": int(row["Rack ID"]),
                }
                defaults = {
                    "retail_price": Decimal(row["Retail Price"]),
                }
                _, created = FuelStation.objects.update_or_create(
                    **lookup,
                    defaults=defaults,
                )
                if created:
                    created_count += 1
                else:
                    updated_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Imported fuel prices successfully. "
                f"Created: {created_count}, updated: {updated_count}."
            )
        )
