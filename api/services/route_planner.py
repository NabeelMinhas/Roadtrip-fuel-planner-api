import hashlib
import math
from time import sleep
from decimal import Decimal, ROUND_HALF_UP

import requests
from django.core.cache import cache
from django.conf import settings

from api.models import FuelStation


MILES_PER_METER = 0.000621371
VEHICLE_MPG = Decimal("10")
MAX_RANGE_MILES = Decimal("500")
TANK_CAPACITY_GALLONS = MAX_RANGE_MILES / VEHICLE_MPG
ROUTE_CORRIDOR_MILES = 10
EARTH_RADIUS_MILES = 3958.7613


class RoutePlanningError(Exception):
    pass


class InvalidLocationError(RoutePlanningError):
    pass


class ExternalRoutingServiceError(RoutePlanningError):
    pass


class GeoapifyGeocodingClient:
    def __init__(self, session=None):
        self.session = session or requests.Session()

    def geocode(self, location):
        cache_key = self._cache_key(location)
        cached_result = cache.get(cache_key)
        if cached_result is not None:
            return cached_result

        if not settings.GEOAPIFY_API_KEY:
            raise ExternalRoutingServiceError("Geoapify API key is not configured.")

        try:
            response = self._request_with_retries(
                settings.GEOAPIFY_GEOCODE_URL,
                params={
                    "text": location,
                    "format": "json",
                    "limit": 1,
                    "filter": "countrycode:us",
                    "apiKey": settings.GEOAPIFY_API_KEY,
                },
            )
            payload = response.json()
        except requests.RequestException as exc:
            raise ExternalRoutingServiceError(
                "Geocoding service request failed."
            ) from exc

        results = payload.get("results", [])
        if not results:
            raise InvalidLocationError(
                f'Could not geocode location within the USA: "{location}".'
            )

        result = results[0]
        country_code = result.get("country_code", "").lower()
        if country_code and country_code != "us":
            raise InvalidLocationError(
                f'Location must be within the USA: "{location}".'
            )

        result = {
            "query": location,
            "display_name": result.get("formatted") or result.get("address_line1") or location,
            "latitude": float(result["lat"]),
            "longitude": float(result["lon"]),
        }
        cache.set(cache_key, result, settings.GEOCODING_CACHE_TIMEOUT)
        return result

    @staticmethod
    def _cache_key(location):
        normalized = " ".join(location.strip().lower().split())
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        return f"geocode:{digest}"

    def _request_with_retries(self, url, *, params):
        last_exception = None
        for attempt in range(1, settings.ROUTING_MAX_RETRIES + 1):
            try:
                response = self.session.get(
                    url,
                    params=params,
                    headers={"User-Agent": settings.ROUTING_USER_AGENT},
                    timeout=settings.ROUTING_HTTP_TIMEOUT,
                )
                response.raise_for_status()
                return response
            except requests.HTTPError as exc:
                last_exception = exc
                status_code = exc.response.status_code if exc.response else None
                if status_code != 429 or attempt == settings.ROUTING_MAX_RETRIES:
                    raise
                sleep(settings.ROUTING_RETRY_BACKOFF_SECONDS * attempt)
            except requests.RequestException as exc:
                last_exception = exc
                if attempt == settings.ROUTING_MAX_RETRIES:
                    raise
                sleep(settings.ROUTING_RETRY_BACKOFF_SECONDS * attempt)
        raise last_exception

class OsrmRoutingClient:
    def __init__(self, session=None):
        self.session = session or requests.Session()

    def get_route(self, *, start, finish):
        cache_key = self._cache_key(start=start, finish=finish)
        cached_result = cache.get(cache_key)
        if cached_result is not None:
            return cached_result

        coordinates = (
            f'{start["longitude"]},{start["latitude"]};'
            f'{finish["longitude"]},{finish["latitude"]}'
        )
        try:
            response = self._request_with_retries(
                f"{settings.OSRM_ROUTE_BASE_URL}/{coordinates}",
                params={
                    "alternatives": "false",
                    "steps": "false",
                    "overview": "full",
                    "geometries": "geojson",
                },
            )
            payload = response.json()
        except requests.RequestException as exc:
            raise ExternalRoutingServiceError("Routing service request failed.") from exc

        if payload.get("code") != "Ok" or not payload.get("routes"):
            raise ExternalRoutingServiceError("Routing service did not return a route.")

        route = payload["routes"][0]
        result = {
            "distance_miles": round(route["distance"] * MILES_PER_METER, 2),
            "duration_minutes": round(route["duration"] / 60, 2),
            "geometry": route["geometry"],
        }
        cache.set(cache_key, result, settings.ROUTE_CACHE_TIMEOUT)
        return result

    @staticmethod
    def _cache_key(*, start, finish):
        normalized = ":".join(
            [
                str(round(float(start["latitude"]), 6)),
                str(round(float(start["longitude"]), 6)),
                str(round(float(finish["latitude"]), 6)),
                str(round(float(finish["longitude"]), 6)),
            ]
        )
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        return f"route:{digest}"

    def _request_with_retries(self, url, *, params):
        last_exception = None
        for attempt in range(1, settings.ROUTING_MAX_RETRIES + 1):
            try:
                response = self.session.get(
                    url,
                    params=params,
                    headers={"User-Agent": settings.ROUTING_USER_AGENT},
                    timeout=settings.ROUTING_HTTP_TIMEOUT,
                )
                response.raise_for_status()
                return response
            except requests.HTTPError as exc:
                last_exception = exc
                status_code = exc.response.status_code if exc.response else None
                if status_code != 429 or attempt == settings.ROUTING_MAX_RETRIES:
                    raise
                sleep(settings.ROUTING_RETRY_BACKOFF_SECONDS * attempt)
            except requests.RequestException as exc:
                last_exception = exc
                if attempt == settings.ROUTING_MAX_RETRIES:
                    raise
                sleep(settings.ROUTING_RETRY_BACKOFF_SECONDS * attempt)
        raise last_exception


class RoutePlannerService:
    geocoding_client_class = GeoapifyGeocodingClient
    routing_client_class = OsrmRoutingClient

    def plan_route(self, *, start, finish, start_fuel_gallons):
        geocoder = self.geocoding_client_class()
        router = self.routing_client_class()

        start_location = geocoder.geocode(start)
        finish_location = geocoder.geocode(finish)
        route = router.get_route(start=start_location, finish=finish_location)

        total_distance = self._to_decimal(route["distance_miles"])
        start_fuel = self._to_decimal(start_fuel_gallons)
        gallons_needed = self._quantize(total_distance / VEHICLE_MPG)

        route_points, cumulative_miles = self._build_route_profile(route["geometry"])
        candidate_stations = self._find_candidate_stations(route_points, cumulative_miles)
        stops, total_cost = self._build_fuel_plan(
            candidate_stations=candidate_stations,
            total_distance=total_distance,
            start_fuel_gallons=start_fuel,
        )

        notes = []
        if not candidate_stations:
            notes.append("No geocoded fuel stations were found within the route corridor.")

        return {
            "start": start_location,
            "finish": finish_location,
            "distance_miles": float(total_distance),
            "duration_minutes": route["duration_minutes"],
            "route_geojson": {
                "type": "Feature",
                "properties": {
                    "distance_miles": float(total_distance),
                    "duration_minutes": route["duration_minutes"],
                },
                "geometry": route["geometry"],
            },
            "stops": stops,
            "fuel_requirements": {
                "mpg": float(VEHICLE_MPG),
                "max_range_miles": float(MAX_RANGE_MILES),
                "start_fuel_gallons": float(start_fuel),
                "estimated_gallons_needed": float(gallons_needed),
            },
            "total_fuel_cost": float(total_cost),
            "notes": notes,
        }

    def _build_fuel_plan(self, *, candidate_stations, total_distance, start_fuel_gallons):
        current_mile = Decimal("0")
        current_fuel = start_fuel_gallons
        total_cost = Decimal("0")
        stops = []

        if total_distance <= current_fuel * VEHICLE_MPG:
            return stops, total_cost

        first_stop = self._choose_initial_station(
            candidate_stations=candidate_stations,
            reachable_miles=current_fuel * VEHICLE_MPG,
        )
        if not first_stop:
            raise RoutePlanningError(
                "Trip cannot be completed with the current starting fuel and available station data."
            )

        current_fuel -= self._fuel_needed_for_leg(current_mile, first_stop["route_mile"])
        current_mile = first_stop["route_mile"]
        current_station = first_stop

        while True:
            if total_distance <= current_mile + current_fuel * VEHICLE_MPG:
                break

            reachable_limit = current_mile + MAX_RANGE_MILES
            future_stations = [
                station
                for station in candidate_stations
                if current_mile < station["route_mile"] <= reachable_limit
            ]

            destination_within_tank = total_distance <= reachable_limit
            cheaper_station = next(
                (
                    station
                    for station in future_stations
                    if station["price_per_gallon"] < current_station["price_per_gallon"]
                ),
                None,
            )

            if cheaper_station:
                target_mile = cheaper_station["route_mile"]
                next_station = cheaper_station
                gallons_to_buy = max(
                    Decimal("0"),
                    self._fuel_needed_for_leg(current_mile, target_mile) - current_fuel,
                )
            elif destination_within_tank:
                target_mile = total_distance
                next_station = None
                gallons_to_buy = max(
                    Decimal("0"),
                    self._fuel_needed_for_leg(current_mile, target_mile) - current_fuel,
                )
            elif future_stations:
                next_station = max(future_stations, key=lambda station: station["route_mile"])
                target_mile = next_station["route_mile"]
                gallons_to_buy = TANK_CAPACITY_GALLONS - current_fuel
            else:
                raise RoutePlanningError(
                    "Trip cannot be completed with the available station data."
                )

            gallons_to_buy = min(gallons_to_buy, TANK_CAPACITY_GALLONS - current_fuel)
            gallons_to_buy = self._quantize(gallons_to_buy)
            current_fuel += gallons_to_buy
            stop_cost = self._quantize(gallons_to_buy * current_station["price_per_gallon"])
            total_cost += stop_cost

            stops.append(
                {
                    "station_id": current_station["id"],
                    "name": current_station["name"],
                    "city": current_station["city"],
                    "state": current_station["state"],
                    "price_per_gallon": float(current_station["price_per_gallon"]),
                    "route_mile": float(self._quantize(current_station["route_mile"])),
                    "gallons_to_buy": float(gallons_to_buy),
                    "cost": float(stop_cost),
                }
            )

            leg_fuel = self._fuel_needed_for_leg(current_mile, target_mile)
            current_fuel = self._quantize(current_fuel - leg_fuel)
            current_mile = target_mile

            if next_station is None:
                break
            current_station = next_station

        return stops, self._quantize(total_cost)

    @staticmethod
    def _choose_initial_station(*, candidate_stations, reachable_miles):
        reachable_stations = [
            station
            for station in candidate_stations
            if Decimal("0") < station["route_mile"] <= reachable_miles
        ]
        if not reachable_stations:
            return None
        return min(
            reachable_stations,
            key=lambda station: (station["price_per_gallon"], -station["route_mile"]),
        )

    def _find_candidate_stations(self, route_points, cumulative_miles):
        stations = FuelStation.objects.exclude(latitude__isnull=True).exclude(
            longitude__isnull=True
        )
        candidates = []
        for station in stations.iterator():
            projection = self._project_station_onto_route(
                route_points=route_points,
                cumulative_miles=cumulative_miles,
                station_lat=float(station.latitude),
                station_lon=float(station.longitude),
            )
            if projection["offset_miles"] > ROUTE_CORRIDOR_MILES:
                continue

            candidates.append(
                {
                    "id": station.id,
                    "name": station.truckstop_name,
                    "city": station.city,
                    "state": station.state,
                    "price_per_gallon": self._to_decimal(station.retail_price),
                    "route_mile": projection["route_mile"],
                    "offset_miles": projection["offset_miles"],
                }
            )

        candidates.sort(
            key=lambda station: (
                station["route_mile"],
                station["price_per_gallon"],
                station["offset_miles"],
            )
        )
        return candidates

    def _project_station_onto_route(
        self,
        *,
        route_points,
        cumulative_miles,
        station_lat,
        station_lon,
    ):
        best_projection = {
            "route_mile": Decimal("0"),
            "offset_miles": Decimal("Infinity"),
        }

        for index in range(len(route_points) - 1):
            start_point = route_points[index]
            end_point = route_points[index + 1]
            projection = self._project_point_onto_segment(
                station_lat=station_lat,
                station_lon=station_lon,
                start_point=start_point,
                end_point=end_point,
            )
            segment_length = self._segment_miles(start_point, end_point)
            route_mile = cumulative_miles[index] + (segment_length * projection["t"])
            offset_miles = projection["distance_miles"]
            if offset_miles < best_projection["offset_miles"]:
                best_projection = {
                    "route_mile": route_mile,
                    "offset_miles": offset_miles,
                }

        return best_projection

    def _build_route_profile(self, geometry):
        coordinates = geometry.get("coordinates", [])
        if len(coordinates) < 2:
            raise RoutePlanningError("Routing geometry is incomplete.")

        route_points = [(lat, lon) for lon, lat in coordinates]
        cumulative_miles = [Decimal("0")]
        total = Decimal("0")
        for index in range(1, len(route_points)):
            total += self._segment_miles(route_points[index - 1], route_points[index])
            cumulative_miles.append(total)
        return route_points, cumulative_miles

    def _project_point_onto_segment(self, *, station_lat, station_lon, start_point, end_point):
        mean_lat = math.radians((start_point[0] + end_point[0] + station_lat) / 3)
        scale_x = 69.172 * math.cos(mean_lat)
        scale_y = 69.0

        ax, ay = start_point[1] * scale_x, start_point[0] * scale_y
        bx, by = end_point[1] * scale_x, end_point[0] * scale_y
        px, py = station_lon * scale_x, station_lat * scale_y

        abx = bx - ax
        aby = by - ay
        ab_length_squared = (abx * abx) + (aby * aby)
        if ab_length_squared == 0:
            distance = Decimal(str(math.hypot(px - ax, py - ay)))
            return {"distance_miles": distance, "t": Decimal("0")}

        t = ((px - ax) * abx + (py - ay) * aby) / ab_length_squared
        t = max(0.0, min(1.0, t))
        projection_x = ax + (abx * t)
        projection_y = ay + (aby * t)
        distance = math.hypot(px - projection_x, py - projection_y)
        return {
            "distance_miles": Decimal(str(distance)),
            "t": Decimal(str(t)),
        }

    def _segment_miles(self, start_point, end_point):
        start_lat, start_lon = start_point
        end_lat, end_lon = end_point

        lat_delta = math.radians(end_lat - start_lat)
        lon_delta = math.radians(end_lon - start_lon)
        a = (
            math.sin(lat_delta / 2) ** 2
            + math.cos(math.radians(start_lat))
            * math.cos(math.radians(end_lat))
            * math.sin(lon_delta / 2) ** 2
        )
        c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
        return Decimal(str(EARTH_RADIUS_MILES * c))

    def _fuel_needed_for_leg(self, start_mile, end_mile):
        return self._quantize((end_mile - start_mile) / VEHICLE_MPG)

    @staticmethod
    def _to_decimal(value):
        return Decimal(str(value))

    @staticmethod
    def _quantize(value):
        return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
