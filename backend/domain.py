"""Independent policy rules and distance/time linear referencing."""
from bisect import bisect_left


MILE_M = 1609.344
LABELS = ("low", "moderate", "high", "severe", "no-travel")


def classify(wind, rain, snow, load_lb):
    observed = []
    if wind is not None:
        wind_level = sum(wind >= x for x in (25, 35, 45, 55))
        if wind_level == 3 and load_lb > 30_000:
            observed.append((4, "Wind and load exceed the no-travel rule"))
        elif wind_level == 2 and load_lb > 40_000:
            observed.append((3, "High wind escalated to severe by load"))
        else:
            observed.append((wind_level, "Wind"))
    if rain is not None:
        observed.append((sum(rain >= x for x in (.10, .25, .50)) + (rain > 1.0), "Rain"))
    if snow is not None:
        observed.append((sum(snow >= x for x in (.5, 1., 2.)) + (snow > 3.), "Snow"))
    level, reason = max(observed, default=(0, ""))
    if level == 4:
        return level, reason
    if None in (wind, rain, snow):
        return None, "Forecast incomplete"
    return level, ("No elevated weather thresholds" if level == 0 else reason)


def samples(points, step_miles):
    """points: (lon,lat,cumulativeMeters,cumulativeSeconds)."""
    distances = [p[2] for p in points]
    if not points or len(points) < 2 or distances[0] != 0 or distances[-1] <= 0:
        raise ValueError("Invalid route progress")
    total = distances[-1]
    step = step_miles * MILE_M
    if total / step > 300:
        raise ValueError("Trip too long for this spacing. Choose a wider spacing.")
    requested = [0.]
    while requested[-1] + step < total - .001:
        requested.append(requested[-1] + step)
    requested.append(total)
    for target in requested:
        right = bisect_left(distances, target)
        if target == 0 or target == total:
            row = points[0 if target == 0 else -1]
            yield row[0], row[1], target / MILE_M, row[3]
        else:
            a, b = points[right - 1], points[right]
            ratio = (target - a[2]) / (b[2] - a[2])
            yield tuple(a[i] + ratio * (b[i] - a[i]) for i in (0, 1)) + (
                target / MILE_M, a[3] + ratio * (b[3] - a[3]),
            )


def summarize(parts):
    """Assign a segment the worse of its two endpoints; use miles as weights."""
    counts = {i: 0. for i in (0, 1, 2, 3, 4, None)}
    levels = []
    for (mile0, level0), (mile1, level1) in zip(parts, parts[1:]):
        level = 4 if 4 in (level0, level1) else None if None in (level0, level1) else max(level0, level1)
        counts[level] += mile1 - mile0
        levels.append(level)
    known = sum(counts[i] for i in range(5))
    average = sum(i * counts[i] for i in range(5)) / known if known else None
    worst = 4 if 4 in levels else None if None in levels else max(levels, default=0)
    return {
        "averageRisk": average,
        "highMiles": counts[2], "severeMiles": counts[3],
        "noTravelMiles": counts[4], "unknownMiles": counts[None],
        "status": "unknown" if worst is None else LABELS[worst],
    }


def choose(routes):
    eligible = [
        route for route in routes
        if route["noTravelMiles"] == 0 and route["unknownMiles"] == 0
    ]
    if not eligible:
        return None

    def rank(route):
        return (
            route["severeMiles"], route["highMiles"],
            route["averageRisk"], route["minutes"], route["id"],
        )

    return min(eligible, key=rank)["id"]
