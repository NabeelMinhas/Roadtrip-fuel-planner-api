from time import sleep

from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run geocoding in repeated batches and report progress after each round."

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-size",
            type=int,
            default=100,
            help="Number of unique address queries to geocode per round.",
        )
        parser.add_argument(
            "--rounds",
            type=int,
            default=1,
            help="Number of batch rounds to run.",
        )
        parser.add_argument(
            "--delay-seconds",
            type=float,
            default=0.2,
            help="Per-request delay passed into geocode_fuel_stations.",
        )
        parser.add_argument(
            "--pause-seconds",
            type=float,
            default=2.0,
            help="Pause between batch rounds.",
        )
        parser.add_argument(
            "--retry-failed",
            action="store_true",
            help="Retry previously failed station rows.",
        )

    def handle(self, *args, **options):
        batch_size = options["batch_size"]
        rounds = options["rounds"]
        delay_seconds = options["delay_seconds"]
        pause_seconds = options["pause_seconds"]
        retry_failed = options["retry_failed"]

        for round_index in range(1, rounds + 1):
            self.stdout.write(self.style.SUCCESS(f"Starting geocode batch round {round_index}/{rounds}"))
            command_options = {
                "limit": batch_size,
                "delay_seconds": delay_seconds,
            }
            if retry_failed:
                command_options["retry_failed"] = True

            call_command("geocode_fuel_stations", **command_options)
            call_command("geocode_fuel_stations_status")

            if round_index < rounds and pause_seconds > 0:
                sleep(pause_seconds)
