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
        "opis_truckstop_id",
        "rack_id",
    )
    list_filter = ("state",)
    search_fields = ("truckstop_name", "city", "state", "address")

# Register your models here.
