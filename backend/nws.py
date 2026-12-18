"""US NWS grid forecast adapter for the Routewatch weather contract."""
import json
import logging
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .providers import ProviderError, coord_key

_LOG = logging.getLogger(__name__)
_HOST = "https://api.weather.gov"
_GRID = re.compile(r"/gridpoints/[A-Z]{3}/\d{1,4},\d{1,4}")
_DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?")
_HOUR = timedelta(hours=1)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = build_opener(_NoRedirect)
_SCALE = {
    "wind": {"km_h-1": .6213711922, "m_s-1": 2.2369362921, "mi_h-1": 1., "kn": 1.150779448},
    "depth": {"mm": 1/25.4, "cm": 1/2.54, "m": 1/.0254, "in": 1.},
}


def _get(path, timeout):
    """Paths are constructed/validated by callers; don't accept arbitrary URLs."""
    headers = {
        "Accept": "application/geo+json",
        "User-Agent": os.getenv("NWS_USER_AGENT", "Routewatch/1.0 (US truck-route forecast review)"),
    }
    with _OPENER.open(Request(_HOST + path, headers=headers), timeout=timeout) as r:
        if urlsplit(r.geturl()).netloc != "api.weather.gov":
            raise ValueError("Unexpected NWS response host")
        raw = r.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("Oversize NWS response")
    return json.loads(raw)["properties"]


def _grid_path(url):
    u = urlsplit(url)
    if (u.scheme != "https" or u.netloc != "api.weather.gov"
            or u.query or u.fragment or not _GRID.fullmatch(u.path)):
        raise ValueError("Unexpected NWS grid identifier")
    return u.path


@lru_cache(maxsize=1000)
def _lookup(lon, lat, day_bucket):
    return _grid_path(_get(f"/points/{lat:.4f},{lon:.4f}", 4)["forecastGridData"])


@lru_cache(maxsize=250)
def _grid(path, quarter_hour_bucket):
    if not _GRID.fullmatch(path):
        raise ValueError("Unexpected grid path")
    return _get(path, 5)


def _window(valid):
    start, interval = valid.split("/", 1)
    start = datetime.fromisoformat(start)
    if start.tzinfo is None:
        raise ValueError("Naive NWS validTime")
    parts = _DURATION.fullmatch(interval)
    if not parts or not any(parts.groups()):
        raise ValueError("Unsupported NWS validTime duration")
    d, h, m, s = (float(i or 0) for i in parts.groups())
    span = timedelta(days=d,hours=h,minutes=m,seconds=s)
    if not timedelta(0) < span <= timedelta(days=10):
        raise ValueError("Invalid NWS duration")
    return start.astimezone(timezone.utc), span


def _segments(properties, field, kind, *, rate=False):
    p = properties.get(field) or {}
    code = (p.get("uom") or "").rsplit(":",1)[-1].rsplit("/",1)[-1]
    scale = _SCALE[kind].get(code)
    if scale is None:
        return []
    ret = []
    for v in p.get("values") or []:
        number = v.get("value")
        if type(number) not in (int,float) or not math.isfinite(number) or number < 0:
            continue
        try:
            start, span = _window(v.get("validTime", ""))
        except (ValueError, TypeError, AttributeError, OverflowError):
            continue
        ret.append((start,start+span,number*scale/(span/_HOUR if rate else 1)))
    return sorted(ret)


def _avg_hour(intervals, start):
    """Integrate only full coverage; never turn missing or overlapping data to zero."""
    end = start + _HOUR
    cursor = start
    acc = 0.
    for a,b,v in intervals:
        if b <= start or a >= end:
            continue
        left, right = max(a,start),min(b,end)
        if left != cursor:
            return None
        acc += v * ((right-left)/_HOUR)
        cursor = right
    return acc if cursor == end else None


def _at(intervals, instant):
    active = [value for a,b,value in intervals if a <= instant < b]
    return active[0] if len(active) == 1 else None


def to_hourly(properties, start, hours):
    wind = _segments(properties,"windSpeed","wind")
    qpf = _segments(properties,"quantitativePrecipitation","depth",rate=True)
    snowfall = _segments(properties,"snowfallAmount","depth",rate=True)
    result = {}
    for n in range(hours):
        ts = start+n*_HOUR
        speed, wet, snow = _at(wind,ts),_avg_hour(qpf,ts),_avg_hour(snowfall,ts)
        # QPF is total liquid-equivalent precipitation, not a rain-only observation.
        # Treat its hourly rate as a conservative upper bound on rainfall and carry
        # solid snow separately rather than inferring rain/snow fraction.
        result[ts]=(speed,wet,snow)
    return result


def nws_weather(coords, days=5, *, budget_seconds=22):
    """Same return type as live_weather. Failed points are absent, not dry."""
    keys = sorted({coord_key(lon,lat) for lon,lat in coords})
    if any(not (-180 <= x <= 180 and -90 <= y <= 90) for x,y in keys):
        raise ProviderError("Invalid route coordinates for NWS weather.")
    now = datetime.now(timezone.utc)
    base = now.replace(hour=0,minute=0,second=0,microsecond=0)
    day = int(now.timestamp())//86400
    refresh = int(now.timestamp())//900
    end = monotonic()+budget_seconds

    def fetch(k):
        try:
            if monotonic() >= end-4:
                return k,None
            path = _lookup(k[0],k[1],day)
            if monotonic() >= end-5:
                return k,None
            return k,to_hourly(_grid(path,refresh),base,24*days)
        except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
            _LOG.debug("NWS grid weather request failed (%s, HTTP %s)",type(error).__name__,getattr(error,"code",""))
            return k,None

    with ThreadPoolExecutor(max_workers=6) as pool:
        result = {k: hours for k,hours in pool.map(fetch,keys) if hours is not None}
    if not result:
        raise ProviderError("US National Weather Service forecast is temporarily unavailable for this route.")
    return result
