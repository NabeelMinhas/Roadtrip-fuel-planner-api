from django.core.management.base import BaseCommand
from django.db.models import Q

from api.models import FuelStation


class Command(BaseCommand):
    help = "Show geocoding progress for fuel stations."

    def handle(self, *args, **options):
        total = FuelStation.objects.count()
        geocoded = FuelStation.objects.exclude(latitude__isnull=True).exclude(
            longitude__isnull=True
        ).count()
        failed = FuelStation.objects.filter(geocode_failed_at__isnull=False).count()
        pending = FuelStation.objects.filter(
            Q(latitude__isnull=True) | Q(longitude__isnull=True),
            geocode_failed_at__isnull=True,
        ).count()

        progress = round((geocoded / total) * 100, 2) if total else 0.0

        self.stdout.write(
            self.style.SUCCESS(
                f"Total: {total} | Geocoded: {geocoded} | "
                f"Pending: {pending} | Failed: {failed} | "
                f"Progress: {progress}%"
            )
        )
