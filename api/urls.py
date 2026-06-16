from django.urls import path

from api.views import FuelPlanView, health_check

app_name = "api"

urlpatterns = [
    path("health/", health_check, name="health-check"),
    path("fuel-plan/", FuelPlanView.as_view(), name="fuel-plan"),
]
