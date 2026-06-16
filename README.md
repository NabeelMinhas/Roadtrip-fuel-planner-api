# Fuel Route Planning API

Django REST API for planning a US road trip route, choosing cost-oriented fuel stops, and estimating total fuel spend from the provided fuel-price CSV.

## Stack

- Python 3.12
- Django 6.0.6
- Django REST Framework 3.17.1
- SQLite
- OSRM public routing API
- Geoapify geocoding API

## What It Does

- Accepts `start` and `finish` locations within the USA
- Geocodes both locations
- Fetches route geometry and trip distance from OSRM
- Projects locally stored fuel stations onto the route corridor
- Chooses fuel stops using:
  - `10 mpg`
  - `500 mile` max range
  - `50 gallon` tank capacity
- Returns:
  - route geometry
  - recommended fuel stops
  - estimated total fuel cost

## Current Project State

The core API is implemented.

Important operational note:
- Long-route quality depends on how much of the local station dataset has been geocoded.
- The CSV includes non-US rows even though the assignment says USA only.
- The `geocode_fuel_stations` command defaults to US rows only.

For a strong demo, run the import and bulk geocode steps before recording Loom/Postman.

## Setup

```bash
/opt/homebrew/bin/python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python manage.py migrate
```

Optional environment setup:

```bash
cp .env.example .env
```

## Load Data

Import the provided CSV into the local database:

```bash
.venv/bin/python manage.py import_fuel_prices
```

Geocode station rows:

```bash
.venv/bin/python manage.py geocode_fuel_stations
```

Useful command variants:

```bash
.venv/bin/python manage.py geocode_fuel_stations --limit 100 --delay-seconds 0
.venv/bin/python manage.py geocode_fuel_stations --force
.venv/bin/python manage.py geocode_fuel_stations --include-non-us
.venv/bin/python manage.py run_geocode_batches --batch-size 100 --rounds 5 --delay-seconds 0.2
.venv/bin/python manage.py geocode_fuel_stations_status
```

Notes:
- Default delay is `1.0` second between geocoding requests.
- The command falls back from raw address lookup to truck-stop-name lookup.
- Failed geocodes are skipped and reported instead of aborting the whole run.
- `run_geocode_batches` is the easiest way to process the dataset in resumable chunks.

## Run The API

```bash
.venv/bin/python manage.py runserver
```

Base URL:

```text
http://127.0.0.1:8000
```

## Endpoints

### Health Check

`GET /api/health/`

Example:

```bash
curl http://127.0.0.1:8000/api/health/
```

Response:

```json
{
  "status": "ok"
}
```

### Fuel Plan

`POST /api/fuel-plan/`

Request body:

```json
{
  "start": "Austin, TX",
  "finish": "Dallas, TX",
  "start_fuel_gallons": 50
}
```

Example:

```bash
curl -X POST http://127.0.0.1:8000/api/fuel-plan/ \
  -H "Content-Type: application/json" \
  -d '{
    "start": "Austin, TX",
    "finish": "Dallas, TX",
    "start_fuel_gallons": 50
  }'
```

Example response shape:

```json
{
  "start": {
    "query": "Austin, TX",
    "display_name": "Austin, Travis County, Texas, United States",
    "latitude": 30.2711286,
    "longitude": -97.7436995
  },
  "finish": {
    "query": "Dallas, TX",
    "display_name": "Dallas, Dallas County, Texas, United States",
    "latitude": 32.7762719,
    "longitude": -96.7968559
  },
  "distance_miles": 195.16,
  "duration_minutes": 207.47,
  "route_geojson": {
    "type": "Feature",
    "properties": {
      "distance_miles": 195.16,
      "duration_minutes": 207.47
    },
    "geometry": {
      "type": "LineString",
      "coordinates": []
    }
  },
  "stops": [],
  "fuel_requirements": {
    "mpg": 10.0,
    "max_range_miles": 500.0,
    "start_fuel_gallons": 50.0,
    "estimated_gallons_needed": 19.52
  },
  "total_fuel_cost": 0.0,
  "notes": [
    "No geocoded fuel stations were found within the route corridor."
  ]
}
```

## Validation Rules

- `start` is required
- `finish` is required
- `start` and `finish` must be different
- `start_fuel_gallons` is optional
- `start_fuel_gallons` defaults to `50.00`
- `start_fuel_gallons` must be between `0` and `50`

## Error Cases

`400 Bad Request`
- invalid input
- start/finish not found in the USA
- trip cannot be completed with current starting fuel and available station data

`502 Bad Gateway`
- upstream routing/geocoding request failed

## Performance Notes

- Geocoding responses are cached by normalized location string
- Route responses are cached by normalized coordinate pair
- The planner computes stop selection from the local database after the route call
- Repeated requests should avoid unnecessary calls to public routing services

## Environment Variables

- `DJANGO_SECRET_KEY`: Django secret key
- `DJANGO_DEBUG`: `true` or `false`
- `DJANGO_ALLOWED_HOSTS`: comma-separated host list
- `DJANGO_CACHE_LOCATION`: file-based cache directory
- `GEOAPIFY_GEOCODE_URL`: Geoapify geocoding endpoint
- `GEOAPIFY_API_KEY`: Geoapify API key
- `OSRM_ROUTE_BASE_URL`: routing endpoint
- `ROUTING_HTTP_TIMEOUT`: upstream request timeout in seconds
- `ROUTING_USER_AGENT`: user agent for external HTTP requests
- `GEOCODING_CACHE_TIMEOUT`: geocode cache TTL in seconds
- `ROUTE_CACHE_TIMEOUT`: route cache TTL in seconds
- `ROUTING_MAX_RETRIES`: max retry attempts for upstream requests
- `ROUTING_RETRY_BACKOFF_SECONDS`: retry backoff multiplier for upstream requests

## Tests

```bash
.venv/bin/python manage.py test
.venv/bin/python manage.py check
```

## Suggested Loom Flow

Keep the video under 5 minutes:

1. Show `requirements.txt`, `api/services/route_planner.py`, and the two management commands.
2. Show that the database is loaded with station rows.
3. Run a Postman request to `POST /api/fuel-plan/`.
4. Explain that route/geocode calls are cached.
5. Mention that the fuel-stop quality improves after bulk geocoding the station dataset.

Supporting assets:
- `postman/Fuel-Route-Planning.postman_collection.json`
- `docs/loom-demo-checklist.md`

## Suggested Submission Notes

- Built on latest stable Django `6.0.6`
- Uses one route API call per uncached request
- Uses local station data for stop selection after route retrieval
- Caches upstream geocoding and routing responses
- Includes automated tests for import, geocoding, routing, caching, and fuel optimization
