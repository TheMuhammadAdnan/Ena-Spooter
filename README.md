# Fuel Route Planner API (Django)

Give the API a start and a finish anywhere in the USA. It returns:

- the driving route (an encoded polyline, GeoJSON, and a link to an interactive map),
- the **cheapest** places to buy fuel along the route for a vehicle with a **500-mile range** (50 gal tank),
  without tiny top-ups that save only cents,
- how much to buy at each stop, and the **total fuel cost** at **10 MPG**.

Each new trip makes **one** call to the external routing API (OSRM). Locations are geocoded offline.
A repeated trip makes **zero** external calls.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py load_fuel_stations      # loads the pre-geocoded stations (~1 s)
python manage.py runserver
```

Open http://127.0.0.1:8000/ to see a sample map (New York → Los Angeles), or import
`postman_collection.json` into Postman.

Run the tests with `python manage.py test`.

## API

### `POST /api/route/` (or `GET /api/route/?start=…&finish=…`)

```json
{
  "start": "New York, NY",
  "finish": "Los Angeles, CA",
  "corridor_miles": 10,
  "start_fuel_gallons": 50,
  "stop_penalty_usd": 10
}
```

| Field | Required | Description |
|---|---|---|
| `start`, `finish` | yes | `"City, ST"`, `"City, State"`, a 5-digit ZIP, `"lat,lon"`, or any free-text US address |
| `corridor_miles` | no (default 10) | Maximum distance between a station and the route |
| `start_fuel_gallons` | no (default 50 = full tank) | Fuel in the tank at the start |
| `stop_penalty_usd` | no (default 10) | A stop must save at least this much to be made. `0` gives the pure cheapest plan |

Response for New York, NY → Los Angeles, CA (shortened):

```json
{
  "map_url": "http://127.0.0.1:8000/api/route/map/?start=New+York%2C+NY&finish=Los+Angeles%2C+CA&corridor_miles=10.0&stop_penalty_usd=10.0",
  "start":  {"query": "New York, NY", "query_resolved_to": "New York, NY", "lat": 40.66, "lon": -73.94, "source": "gazetteer"},
  "finish": {"query": "Los Angeles, CA", "query_resolved_to": "Los Angeles, CA", "lat": 34.02, "lon": -118.41, "source": "gazetteer"},
  "vehicle": {"tank_gallons": 50.0, "mpg": 10.0, "max_range_miles": 500.0, "start_fuel_gallons": 50.0},
  "summary": {
    "total_distance_miles": 2810.5,
    "estimated_drive_time_hours": 50.31,
    "number_of_fuel_stops": 6,
    "total_gallons_purchased": 231.05,
    "total_fuel_cost_usd": 705.67,
    "average_price_paid_per_gallon": 3.054,
    "total_gallons_used": 281.05,
    "fuel_left_at_destination_gallons": 0.0,
    "stations_considered_along_route": 460
  },
  "fuel_stops": [
    {"stop_number": 1, "name": "SHEETZ #639", "city": "Youngstown", "state": "OH",
     "price_per_gallon": 3.059, "mile_marker": 396.0, "distance_from_route_miles": 3.8,
     "fuel_on_arrival_gallons": 10.4, "gallons_purchased": 35.7, "cost_usd": 109.21, "...": "..."},
    "... 5 more stops: Utica IL, Waco NE, Keenesburg CO, Green River UT, North Las Vegas NV"
  ],
  "route": {"encoded_polyline": "...", "polyline_precision": 5, "geojson": {"type": "FeatureCollection", "features": ["..."]}},
  "meta": {"routing_api_calls": 1, "cache_hit": false, "elapsed_ms": 1934.9, "geocoding_sources": ["gazetteer", "gazetteer"]}
}
```


Errors use one format: `{"error": {"code": "...", "message": "..."}}`.
Codes: `invalid_request` (400), `location_not_found`, `location_outside_usa`, `route_not_found`,
`no_feasible_fuel_plan` (422), `upstream_service_error` (502).

### `GET /api/route/map/?start=…&finish=…`

An HTML page (Leaflet + OpenStreetMap tiles) that shows the route, the fuel stops and the cost per stop.
It reads the cached plan, so opening it after the API call makes no external calls.

### `GET /api/health/`

Liveness check. It also returns the number of loaded stations.

## How it works

```
request ─► geocode start/finish ─► OSRM route (1 call, cached) ─► stations near route ─► fuel optimiser ─► JSON + map
           (offline gazetteer)                                     (KD-tree, in memory)   (greedy, optimal)
```

1. **Geocoding without API calls.** The fuel price CSV has no coordinates. `build_geodata` downloads
   the free US Census Gazetteer (cities, towns and ZIP codes) and gives every station the coordinates
   of the centre of its city. It uses Nominatim only for the ~130 small places that the Census does not list.
   The results are committed in `data/`. User input such as `"Dallas, TX"`, a ZIP code or `"lat,lon"` is resolved
   from the same tables in memory. Only other free text goes to Nominatim, and the result is cached.
2. **Routing.** One request to the public [OSRM](https://project-osrm.org/) server, which is free and needs no API key.
   The route is cached for 24 hours.
3. **Stations along the route.** All stations are kept in a SciPy `cKDTree` in memory. The route is sampled
   every mile, and each station gets its nearest route point. This gives its *mile marker* and its distance
   from the route. Stations that are more than `corridor_miles` from the route are ignored.
4. **Cheapest fuel plan** (`fuel_route/services/optimizer.py`). This is the classic "gas station problem".
   - *Pure cheapest* (`stop_penalty_usd: 0`), a greedy method: at each stop, if a cheaper station is less than
     one full tank ahead, buy only enough fuel to reach it. If not, fill the tank (or buy just enough to reach the
     destination) and continue to the cheapest station in range.
   - *Practical* (default): the pure plan makes 1–2-gallon top-ups to save cents. From New York to LA it makes
     15 stops. When each stop counts as $10, the plan has **6 stops for $7 more (+1%)**. This is an exact dynamic
     program. It uses the known result that some optimal plan, at every stop, either fills the tank or buys just
     enough to reach the next stop (Khuller, Malekian & Mestre, *To fill or not to fill*, 2007). It runs in milliseconds.
   - The tests check both methods against an exhaustive search on 150 random trips each. The costs are equal.
5. **Speed.** A new trip takes about 1.5–2 s, almost all of it the OSRM call. A repeated trip takes about 10 ms.
   The place, ZIP and station indexes are loaded once per process, at WSGI/ASGI start.
   Responses are cached in the file cache, which all workers share. The returned geometry is simplified
   with Ramer–Douglas–Peucker, and responses are gzipped.

### Assumptions

- The vehicle starts with a full tank by default, so `total_fuel_cost_usd` is the money spent on fuel
  *during the trip*. To include the cost of the first fill-up, send `"start_fuel_gallons": 0`.
  The vehicle can then start only if a station is near the start.
- The vehicle can arrive at the destination with an empty tank.
- Stations are placed at the centre of their city, because the CSV has only city-level location data.
  For this reason the default corridor is 10 miles. The detour to a station is not added to the distance.
- When the CSV lists one OPIS station more than once, the lowest price is used. Canadian stations are ignored.
  6 of the 7,531 US rows could not be geocoded and are left out.

## Project layout

```
config/                     Django project (settings, urls, wsgi/asgi with index warm-up)
fuel_route/
  models.py                 FuelStation
  views.py, serializers.py  REST API (DRF) and the map view
  services/
    geocoding.py            offline gazetteer, ZIP and lat,lon parsing, Nominatim fallback
    routing.py              OSRM client and polyline decoder
    stations.py             in-memory KD-tree of stations, corridor search
    optimizer.py            cheapest fuel plan
    planner.py              puts the steps together, caching, response shape
    geo.py                  vectorised geometry helpers
  management/commands/
    build_geodata.py        one-off: build gazetteer tables and geocode the CSV
    load_fuel_stations.py   load the geocoded CSV into the database
  templates/fuel_route/map.html
data/                       fuel price CSV and the generated lookup tables
```
