from decimal import Decimal
import re
from time import sleep

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from api.models import FuelStation
from api.services.route_planner import NominatimGeocodingClient

US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
    "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
    "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
    "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    "DC",
}


class Command(BaseCommand):
    help = "Geocode imported fuel stations and persist their coordinates."
    geocoding_client_class = NominatimGeocodingClient

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Maximum number of unique station addresses to geocode.",
        )
        parser.add_argument(
            "--delay-seconds",
            type=float,
            default=1.0,
            help="Delay between geocoding requests to avoid hammering the provider.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Re-geocode stations even if coordinates are already present.",
        )
        parser.add_argument(
            "--include-non-us",
            action="store_true",
            help="Include non-US station rows from the CSV dataset.",
        )
        parser.add_argument(
            "--retry-failed",
            action="store_true",
            help="Retry stations that previously failed geocoding.",
        )
        parser.add_argument(
            "--max-attempts",
            type=int,
            default=3,
            help="Maximum geocoding attempts allowed per station before skipping.",
        )

    def handle(self, *args, **options):
        geocoder = self.geocoding_client_class()
        delay_seconds = options["delay_seconds"]
        limit = options["limit"]
        force = options["force"]
        include_non_us = options["include_non_us"]
        retry_failed = options["retry_failed"]
        max_attempts = options["max_attempts"]

        queryset = FuelStation.objects.all().order_by("state", "city", "truckstop_name")
        if not include_non_us:
            queryset = queryset.filter(state__in=US_STATE_CODES)
        if not force:
            queryset = queryset.filter(
                Q(latitude__isnull=True) | Q(longitude__isnull=True)
            )
            if not retry_failed:
                queryset = queryset.filter(geocode_failed_at__isnull=True)
            if max_attempts >= 0:
                queryset = queryset.filter(geocode_attempts__lt=max_attempts)

        stations = list(queryset)
        geocode_targets = self._collect_geocode_targets(stations)
        if limit is not None:
            geocode_targets = geocode_targets[:limit]

        updated_station_count = 0
        queried_address_count = 0
        skipped_query_count = 0
        now = timezone.now()

        for index, target in enumerate(geocode_targets):
            try:
                result = self._geocode_target(geocoder, target["queries"])
            except Exception as exc:
                skipped_query_count += 1
                FuelStation.objects.filter(id__in=target["station_ids"]).update(
                    geocode_attempts=target["max_attempts"] + 1,
                    geocode_failed_at=timezone.now(),
                    geocode_error=str(exc)[:255],
                )
                self.stderr.write(
                    f"Skipping geocode for '{target['queries'][0]}': {exc}"
                )
                continue

            latitude = Decimal(str(result["latitude"])).quantize(Decimal("0.000001"))
            longitude = Decimal(str(result["longitude"])).quantize(Decimal("0.000001"))

            updated_station_count += FuelStation.objects.filter(
                id__in=target["station_ids"]
            ).update(
                latitude=latitude,
                longitude=longitude,
                geocoded_at=now,
                geocode_attempts=target["max_attempts"] + 1,
                geocode_failed_at=None,
                geocode_error="",
            )
            queried_address_count += 1

            if delay_seconds > 0 and index < len(geocode_targets) - 1:
                sleep(delay_seconds)

        self.stdout.write(
            self.style.SUCCESS(
                f"Geocoded {queried_address_count} address queries and updated "
                f"{updated_station_count} station records. "
                f"Skipped: {skipped_query_count}."
            )
        )

    @staticmethod
    def _collect_geocode_targets(stations):
        seen_queries = {}
        for station in stations:
            key = (station.address, station.city, station.state)
            normalized_name = Command._normalize_truckstop_name(station.truckstop_name)
            target = seen_queries.setdefault(
                key,
                {
                    "station_ids": [],
                    "max_attempts": 0,
                    "queries": [],
                },
            )
            target["station_ids"].append(station.id)
            target["max_attempts"] = max(target["max_attempts"], station.geocode_attempts)
            target["queries"] = Command._unique_queries(
                [
                    f"{station.address}, {station.city}, {station.state}, USA",
                    f"{station.truckstop_name}, {station.city}, {station.state}, USA",
                    f"{station.truckstop_name}, {station.address}, {station.city}, {station.state}, USA",
                    f"{normalized_name}, {station.city}, {station.state}, USA",
                    f"{normalized_name} fuel, {station.city}, {station.state}, USA",
                ]
            )
        return list(seen_queries.values())

    @staticmethod
    def _geocode_target(geocoder, queries):
        last_error = None
        for query in queries:
            try:
                return geocoder.geocode(query)
            except Exception as exc:
                last_error = exc
        raise last_error

    @staticmethod
    def _unique_queries(queries):
        seen = set()
        result = []
        for query in queries:
            normalized = " ".join(query.split())
            if normalized not in seen:
                seen.add(normalized)
                result.append(normalized)
        return result

    @staticmethod
    def _normalize_truckstop_name(name):
        normalized = re.sub(r"#\S+", "", name)
        normalized = re.sub(r"\bdba\b.*", "", normalized, flags=re.IGNORECASE)
        normalized = re.sub(r"[^A-Za-z0-9&' ]+", " ", normalized)
        normalized = " ".join(normalized.split())
        return normalized or name
