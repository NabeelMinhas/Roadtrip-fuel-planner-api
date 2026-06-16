from django.db import models


class FuelStation(models.Model):
    opis_truckstop_id = models.PositiveIntegerField()
    truckstop_name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=120)
    state = models.CharField(max_length=2)
    rack_id = models.PositiveIntegerField()
    retail_price = models.DecimalField(max_digits=6, decimal_places=3)

    class Meta:
        ordering = ["state", "city", "truckstop_name"]
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "opis_truckstop_id",
                    "truckstop_name",
                    "address",
                    "city",
                    "state",
                    "rack_id",
                ],
                name="unique_fuel_station_record",
            )
        ]

    def __str__(self):
        return f"{self.truckstop_name} ({self.city}, {self.state})"
