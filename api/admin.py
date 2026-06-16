from django.contrib import admin

from api.models import FuelStation


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    list_display = (
        "truckstop_name",
        "city",
        "state",
        "retail_price",
        "latitude",
        "longitude",
        "geocode_attempts",
        "geocode_failed_at",
        "opis_truckstop_id",
        "rack_id",
    )
    list_filter = ("state", "geocode_failed_at")
    search_fields = ("truckstop_name", "city", "state", "address")

# Register your models here.
