from decimal import Decimal

import requests
from django.conf import settings


MILES_PER_METER = 0.000621371
VEHICLE_MPG = Decimal("10")
MAX_RANGE_MILES = 500


class RoutePlanningError(Exception):
    pass


class InvalidLocationError(RoutePlanningError):
    pass


class ExternalRoutingServiceError(RoutePlanningError):
    pass


class NominatimGeocodingClient:
    def __init__(self, session=None):
        self.session = session or requests.Session()

    def geocode(self, location):
        try:
            response = self.session.get(
                settings.NOMINATIM_SEARCH_URL,
                params={
                    "q": location,
                    "format": "jsonv2",
                    "limit": 1,
                    "countrycodes": "us",
                    "addressdetails": 1,
                },
                headers={"User-Agent": settings.ROUTING_USER_AGENT},
                timeout=settings.ROUTING_HTTP_TIMEOUT,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise ExternalRoutingServiceError(
                "Geocoding service request failed."
            ) from exc

        if not payload:
            raise InvalidLocationError(
                f'Could not geocode location within the USA: "{location}".'
            )

        result = payload[0]
        address = result.get("address", {})
        country_code = address.get("country_code", "").lower()
        if country_code and country_code != "us":
            raise InvalidLocationError(
                f'Location must be within the USA: "{location}".'
            )

        return {
            "query": location,
            "display_name": result["display_name"],
            "latitude": float(result["lat"]),
            "longitude": float(result["lon"]),
        }


class OsrmRoutingClient:
    def __init__(self, session=None):
        self.session = session or requests.Session()

    def get_route(self, *, start, finish):
        coordinates = (
            f'{start["longitude"]},{start["latitude"]};'
            f'{finish["longitude"]},{finish["latitude"]}'
        )
        try:
            response = self.session.get(
                f"{settings.OSRM_ROUTE_BASE_URL}/{coordinates}",
                params={
                    "alternatives": "false",
                    "steps": "false",
                    "overview": "full",
                    "geometries": "geojson",
                },
                headers={"User-Agent": settings.ROUTING_USER_AGENT},
                timeout=settings.ROUTING_HTTP_TIMEOUT,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise ExternalRoutingServiceError("Routing service request failed.") from exc

        if payload.get("code") != "Ok" or not payload.get("routes"):
            raise ExternalRoutingServiceError("Routing service did not return a route.")

        route = payload["routes"][0]
        return {
            "distance_miles": round(route["distance"] * MILES_PER_METER, 2),
            "duration_minutes": round(route["duration"] / 60, 2),
            "geometry": route["geometry"],
        }


class RoutePlannerService:
    geocoding_client_class = NominatimGeocodingClient
    routing_client_class = OsrmRoutingClient

    def plan_route(self, *, start, finish, start_fuel_gallons):
        geocoder = self.geocoding_client_class()
        router = self.routing_client_class()

        start_location = geocoder.geocode(start)
        finish_location = geocoder.geocode(finish)
        route = router.get_route(start=start_location, finish=finish_location)

        gallons_needed = round(
            Decimal(str(route["distance_miles"])) / VEHICLE_MPG,
            2,
        )

        return {
            "start": start_location,
            "finish": finish_location,
            "distance_miles": route["distance_miles"],
            "duration_minutes": route["duration_minutes"],
            "route_geojson": {
                "type": "Feature",
                "properties": {
                    "distance_miles": route["distance_miles"],
                    "duration_minutes": route["duration_minutes"],
                },
                "geometry": route["geometry"],
            },
            "stops": [],
            "fuel_requirements": {
                "mpg": float(VEHICLE_MPG),
                "max_range_miles": MAX_RANGE_MILES,
                "start_fuel_gallons": float(start_fuel_gallons),
                "estimated_gallons_needed": float(gallons_needed),
            },
            "total_fuel_cost": None,
            "notes": [
                "Fuel stop optimization is not implemented yet.",
            ],
        }
