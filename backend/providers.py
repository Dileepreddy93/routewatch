"""Fixed-host adapters. Raw provider errors and keys never reach clients."""
import json
import logging
import math
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import urlopen

from .domain import MILE_M

logger = logging.getLogger(__name__)
weather_lock = Lock()


class ProviderError(Exception):
    pass


def get_json(base, params, *, label):
    try:
        with urlopen(f"{base}?{urlencode(params, doseq=True)}", timeout=10) as response:
            data = response.read(12_000_001)
            if len(data) > 12_000_000:
                raise ProviderError(f"{label} response exceeded the size limit.")
            return json.loads(data)
    except HTTPError as error:
        logger.warning("%s upstream returned HTTP %s", label, error.code)
        raise ProviderError(f"{label} is temporarily unavailable. No substituted data was used.") from error
    except (URLError, TimeoutError, UnicodeError, ValueError, OSError) as error:
        logger.warning("%s upstream request failed (%s)", label, type(error).__name__)
        raise ProviderError(f"{label} is temporarily unavailable. No substituted data was used.") from error


def geocode(query, key):
    result = get_json(
        f"https://api.tomtom.com/search/2/geocode/{quote(query, safe='')}.json",
        {"key": key, "limit": 1, "countrySet": "US"}, label="Geocoding",
    )
    if not result.get("results"):
        raise ValueError(f"No US location found for {query}. Add a state or ZIP code.")
    pos = result["results"][0]["position"]
    return f"{pos['lat']},{pos['lon']}"


def haversine(a, b):
    ax, ay, bx, by = map(math.radians, (*a, *b))
    v = math.sin((by-ay)/2)**2 + math.cos(ay)*math.cos(by)*math.sin((bx-ax)/2)**2
    return 12_742_000 * math.asin(math.sqrt(min(1, v)))


def normalize_progress(route):
    coords = [(p["longitude"], p["latitude"]) for leg in route["legs"] for p in leg["points"]]
    progress = route["progress"]
    if len(coords) < 2 or len(progress) < 2 or progress[0]["pointIndex"] != 0 or progress[-1]["pointIndex"] != len(coords)-1:
        raise ProviderError("Routing service returned incomplete travel progress.")
    result = []
    for a, b in zip(progress, progress[1:]):
        if any(a[k]>b[k] for k in ("distanceInMeters","travelTimeInSeconds")):
            raise ProviderError("Routing service returned non-monotonic travel progress.")
        low, high = a["pointIndex"], b["pointIndex"]
        if not 0 <= low < high < len(coords):
            raise ProviderError("Routing service returned invalid travel progress.")
        d = [0.]
        for i in range(low+1, high+1):
            d.append(d[-1] + haversine(coords[i-1], coords[i]))
        for i, segment in enumerate(d[:-1]):
            x = segment / d[-1] if d[-1] else i/(high-low)
            result.append((*coords[low+i], *(a[k]+x*(b[k]-a[k]) for k in ("distanceInMeters", "travelTimeInSeconds"))))
    return result + [(*coords[-1], progress[-1]["distanceInMeters"], progress[-1]["travelTimeInSeconds"])]


def live_routes(origin, destination, departure):
    key = os.getenv("TOMTOM_API_KEY")
    if not key or os.getenv("ALLOW_LIVE_WEATHER") != "1":
        raise ProviderError("Live providers are not configured. Choose the labeled demo or configure provider credentials and terms.")
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(lambda q: geocode(q, key), (origin, destination)))
    if a == b:
        raise ValueError("Origin and destination resolve to the same point.")
    data = get_json(
        f"https://api.tomtom.com/routing/1/calculateRoute/{a}:{b}/json",
        {"key": key, "maxAlternatives": 2, "alternativeType": "anyRoute", "travelMode": "truck",
         "routeType": "fastest", "departAt": departure.isoformat(), "routeRepresentation": "polyline",
         "extendedRouteRepresentation": ["distance", "travelTime"]}, label="Truck routing",
    )
    routes, seen = [], set()
    for item in data.get("routes", [])[:3]:
        route = normalize_progress(item)
        key_for_geometry = tuple((round(x, 5), round(y, 5)) for x,y,_,_ in route)
        if key_for_geometry not in seen:
            seen.add(key_for_geometry)
            routes.append(route)
    if not routes:
        raise ProviderError("No truck routes were returned for this trip.")
    return [(f"Route {i}", p) for i, p in enumerate(routes, 1)]


DEMO = (
    ("Northern corridor", [(-87.63,41.88),(-86.9,41.67),(-86.30,41.85),(-85.55,42.29),(-84.55,42.27),(-83.05,42.33)], 282, 298),
    ("Central corridor", [(-87.63,41.88),(-87.30,41.55),(-86.25,41.67),(-85.42,41.45),(-84.31,41.61),(-83.05,42.33)], 298, 322),
    ("Southern corridor", [(-87.63,41.88),(-87.30,41.50),(-86.20,40.92),(-85.06,41.08),(-84.03,41.30),(-83.05,42.33)], 328, 347),
)


def demo_routes():
    result = []
    for name, coords, miles, minutes in DEMO:
        arclength = [0.]
        for a,b in zip(coords,coords[1:]):
            arclength.append(arclength[-1]+haversine(a,b))
        result.append((name, [(*coord, dist/arclength[-1]*miles*MILE_M,
                              dist/arclength[-1]*minutes*60) for coord,dist in zip(coords,arclength)]))
    return result


def demo_weather(lon, lat, hour):
    center_lon = -86.0 + .035 * (hour % 48)
    core = math.exp(-((lon-center_lon)/.72)**2 - ((lat-42.18)/.60)**2)
    south = math.exp(-((lon+84.65)/.92)**2 - ((lat-41.17)/.58)**2)
    return (round(13 + 45*core + 2*math.sin(hour/8), 2),
            round(.025 + .11*core + .70*south, 3),
            round(1.12*core, 3))


def coord_key(lon,lat):
    return round(lon, 3),round(lat, 3)


def live_weather(coords, days):
    keys = sorted({coord_key(lon,lat) for lon,lat in coords})
    if len(keys) > 240:
        raise ValueError("Trip exceeds the live weather lookup budget. Choose wider checkpoint spacing.")
    batches = [keys[i:i+30] for i in range(0,len(keys),30)]

    def fetch(batch):
        data = get_json("https://api.open-meteo.com/v1/forecast", {
            "latitude": ",".join(str(lat) for _,lat in batch),
            "longitude": ",".join(str(lon) for lon,_ in batch),
            "hourly": "wind_speed_10m,rain,showers,snowfall", "wind_speed_unit": "mph",
            "temperature_unit": "fahrenheit", "precipitation_unit": "mm",
            "timezone": "GMT", "forecast_days": days,
        }, label="Hourly weather")
        objects = data if isinstance(data,list) else [data]
        if len(objects) != len(batch):
            raise ProviderError("Weather service returned incomplete coordinates.")
        result = {}
        for k,row in zip(batch,objects):
            h = row["hourly"]
            values = {}
            entries = {
                datetime.fromisoformat(ts).replace(tzinfo=timezone.utc): (wind, rain, showers, snow)
                for ts, wind, rain, showers, snow in
                zip(h["time"], h["wind_speed_10m"], h["rain"], h["showers"], h["snowfall"])
            }
            for ts, (wind, _, _, _) in entries.items():
                # Precipitation is timestamped at the end of its accumulation hour.
                _, rain, showers, snow = entries.get(ts + timedelta(hours=1), (None, None, None, None))
                values[ts] = (
                    wind, (rain+showers)/25.4 if rain is not None and showers is not None else None,
                    snow/2.54 if snow is not None else None,
                )
            result[k]=values
        return result

    result = {}
    # The free forecast endpoint queues requests by IP; keep batches serial.
    with weather_lock:
        for batch in batches:
            try:
                result.update(fetch(batch))
            except ProviderError:
                logger.warning("Forecast unavailable for %d points; coverage remains unknown", len(batch))
    return result
