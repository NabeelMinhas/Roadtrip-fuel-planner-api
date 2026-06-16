# Loom Demo Checklist

Keep the recording under 5 minutes.

## Before Recording

- Make sure migrations have been applied.
- Make sure `import_fuel_prices` has been run.
- Make sure station geocoding has been run for enough rows to cover your demo route.
- Start the Django server.
- Open Postman with the prepared request.

## Recommended Flow

1. Show the project root and recent commit history.
2. Open [README.md](/Users/apple/Desktop/fuel-calculations/README.md).
3. Show:
   - [api/services/route_planner.py](/Users/apple/Desktop/fuel-calculations/api/services/route_planner.py)
   - [api/management/commands/import_fuel_prices.py](/Users/apple/Desktop/fuel-calculations/api/management/commands/import_fuel_prices.py)
   - [api/management/commands/geocode_fuel_stations.py](/Users/apple/Desktop/fuel-calculations/api/management/commands/geocode_fuel_stations.py)
4. Run:
   - `python manage.py geocode_fuel_stations_status`
5. In Postman:
   - `GET /api/health/`
   - `POST /api/fuel-plan/`
6. Explain:
   - one route call per uncached request
   - local station data is used for stop selection
   - geocoding and routing responses are cached
   - station geocoding is resumable and retryable

## Suggested Demo Payload

```json
{
  "start": "Austin, TX",
  "finish": "Dallas, TX",
  "start_fuel_gallons": 50
}
```
