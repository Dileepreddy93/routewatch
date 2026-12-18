import json
import math
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.http import FileResponse, JsonResponse

from .domain import LABELS, choose, classify, samples, summarize
from .nws import nws_weather
from .providers import ProviderError, coord_key, demo_routes, demo_weather, live_routes, live_weather

HOUR = timedelta(hours=1)


def health(request):
    return JsonResponse({"status": "ok"})


def index(request):
    page = settings.UI_DIST / "index.html"
    if not page.is_file():
        return JsonResponse({"error": "Frontend build not found. Build frontend/dist or run the Vite dev server."}, status=503)
    response = FileResponse(page.open("rb"), content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    return response


def validate(body):
    if not isinstance(body, dict):
        raise ValueError("Expected a JSON object.")
    origin, destination = body.get("origin"), body.get("destination")
    if any(not isinstance(x, str) or not 2 <= len(x.strip()) <= 100 for x in (origin,destination)):
        raise ValueError("Enter an origin and destination, each between 2 and 100 characters.")
    if origin.strip().casefold() == destination.strip().casefold():
        raise ValueError("Origin and destination must differ.")
    try:
        departure = datetime.fromisoformat(body.get("departure"))
    except (TypeError,ValueError):
        raise ValueError("Select a departure date and time with a timezone.") from None
    if departure.tzinfo is None:
        raise ValueError("Departure timezone is required.")
    departure = departure.astimezone(timezone.utc)
    weight, interval, mode = body.get("loadLb"),body.get("interval"),body.get("mode")
    if type(weight) not in (int,float) or not math.isfinite(weight) or not 0 <= weight <= 100_000:
        raise ValueError("Enter a load weight between 0 and 100,000 lb.")
    if type(interval) is not int or interval not in (10,25,50):
        raise ValueError("Checkpoint spacing must be 10, 25, or 50 miles.")
    if mode not in ("demo","live"):
        raise ValueError("Select demo or live mode.")
    return origin.strip(),destination.strip(),departure,weight,interval,mode


def plan(request):
    if request.method != "POST":
        response = JsonResponse({"error": "Use POST."}, status=405)
        response["Allow"] = "POST"
        return response
    if request.content_type != "application/json":
        return JsonResponse({"error": "Send application/json."}, status=415)
    try:
        origin,destination,departure,load,interval,mode = validate(json.loads(request.body))
        now = datetime.now(timezone.utc)
        if mode == "live" and not now <= departure <= now + timedelta(hours=48):
            raise ValueError("Choose a live departure in the next 48 hours.")
        forecast_start = (departure if mode == "demo" else now).replace(minute=0,second=0,microsecond=0)
        source = demo_routes() if mode == "demo" else live_routes(origin,destination,departure)
        prepared = [(name, points, list(samples(points,interval))) for name,points in source]
        coordinates = [(lon, lat) for _, _, checkpoints in prepared for lon, lat, _, _ in checkpoints]
        weather = live_weather(coordinates, 5) if mode == "live" else {}
        weather_source = "Open-Meteo" if weather else None
        if mode == "live" and not weather:
            try:
                weather = nws_weather(coordinates, 5)
                weather_source = "US National Weather Service"
            except ProviderError:
                weather = {}

        def observation(lon,lat,instant):
            hour = instant.replace(minute=0,second=0,microsecond=0)
            if mode == "demo":
                return demo_weather(lon,lat,int((hour-forecast_start)//HOUR))
            return weather.get(coord_key(lon,lat),{}).get(hour,(None,None,None))

        routes = []
        for idx,(name,points,raw) in enumerate(prepared,1):
            annotated, parts = [], []
            for lon,lat,mile,seconds in raw:
                eta = departure + timedelta(seconds=seconds)
                wind,rain,snow = observation(lon,lat,eta)
                level,reason = classify(wind,rain,snow,load)
                forecast = [classify(*observation(lon,lat,forecast_start + n*HOUR),load)[0] for n in range(49)]
                annotated.append(dict(lon=lon,lat=lat,mile=round(mile,2),eta=eta.isoformat(),
                    risk=LABELS[level] if level is not None else "unknown",
                    wind=wind,rain=rain,snow=snow,reason=reason,forecast=forecast))
                parts.append((mile,level))
            total_seconds = points[-1][3]
            routes.append(dict(id=f"route-{idx}",name=name,geometry=[[p[0],p[1]] for p in points],
                miles=round(parts[-1][0],2),minutes=total_seconds/60,
                arrival=(departure+timedelta(seconds=total_seconds)).isoformat(),
                checkpoints=annotated,**summarize(parts)))
        warning = (
            "Simulated weather and illustrative Chicago to Detroit routes, regardless of typed locations. Not for navigation."
            if mode == "demo" else
            "Forecast-based comparison, not a safety guarantee. Truck dimensions and gross vehicle weight were not provided."
        )
        if len(routes) < 3:
            warning += f" The routing provider returned {len(routes)} distinct option(s), not three."
        if weather_source:
            warning += f" Forecast source: {weather_source}."
        if weather_source == "US National Weather Service":
            warning += " NWS hourly precipitation is estimated from its forecast windows; liquid equivalent is a conservative upper bound on rain."
        if mode == "live" and any(route["unknownMiles"] for route in routes):
            warning += " Some checkpoints have no usable forecast. Unrated routes are not recommended."
        return JsonResponse(dict(mode=mode,forecastStart=forecast_start.isoformat(),warning=warning,
            recommendedId=choose(routes),weatherSource=weather_source,routes=routes),json_dumps_params={"allow_nan":False})
    except RequestDataTooBig:
        return JsonResponse({"error":"Request too large."},status=413)
    except (ValueError, UnicodeError, OverflowError) as error:
        reason = "Invalid JSON." if isinstance(error,(json.JSONDecodeError,UnicodeError)) else str(error)
        return JsonResponse({"error":reason},status=400)
    except (ProviderError, KeyError, IndexError, TypeError) as error:
        return JsonResponse({"error": str(error) if isinstance(error, ProviderError) else "Unexpected provider data format."},status=502)
