from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.test import SimpleTestCase

from .nws import _grid_path, _window, nws_weather, to_hourly
from .providers import ProviderError

T = datetime(2026,12,19,tzinfo=timezone.utc)


def field(unit,*entries):
    return {"uom":f"wmoUnit:{unit}","values":[{"validTime":ts,"value":v} for ts,v in entries]}


def values():
    return {
        "windSpeed":field("km_h-1",("2026-12-19T00:00:00+00:00/PT4H", 80.4672)),
        "quantitativePrecipitation":field("mm",("2026-12-19T00:00:00+00:00/PT2H",12.7),
                                         ("2026-12-19T02:00:00+00:00/PT1H",0)),
        "snowfallAmount":field("mm",("2026-12-19T00:00:00+00:00/PT1H",25.4),
                                ("2026-12-19T01:00:00+00:00/PT30M",0)),
    }


class NWSTests(SimpleTestCase):
    def test_rate_and_noninterchangeable_units(self):
        hours=to_hourly(values(),T,5)
        w,r,s=hours[T]
        self.assertAlmostEqual(w,50,places=5)
        self.assertAlmostEqual(r,.25)
        self.assertAlmostEqual(s,1.)
        self.assertEqual(hours[T+timedelta(hours=2)][1],0)
        self.assertIsNone(hours[T+timedelta(hours=1)][2])
        self.assertEqual(hours[T+timedelta(hours=4)],(None,None,None))

    def test_unknown_units_are_not_treated_as_dry(self):
        src={"windSpeed":field("m_s-1",("2026-12-19T00:00Z/PT1H",10)),
             "quantitativePrecipitation":field("kelvin",("2026-12-19T00:00Z/PT1H",0)),
             "snowfallAmount":field("mm",("2026-12-19T00:00Z/PT1H",None))}
        wind,rain,snow=to_hourly(src,T,1)[T]
        self.assertAlmostEqual(wind,22.3693629)
        self.assertIsNone(rain)
        self.assertIsNone(snow)

    def test_valid_time_offset_and_days(self):
        start,span=_window("2026-12-18T18:00-06:00/P1DT30M")
        self.assertEqual(start,T)
        self.assertEqual(span,timedelta(days=1,minutes=30))

    def test_grid_discovery_has_fixed_destination(self):
        self.assertEqual(_grid_path("https://api.weather.gov/gridpoints/LOT/1,1"),"/gridpoints/LOT/1,1")
        for bad in ["http://api.weather.gov/gridpoints/LOT/1,1",
                    "https://api.weather.gov@elsewhere.example/gridpoints/LOT/1,1",
                    "https://api.weather.gov/gridpoints/LOT/1,1?secret=1",
                    "https://api.weather.gov/gridpoints/LOT/1,1/forecast"]:
            with self.assertRaises(ValueError):
                _grid_path(bad)

    @patch("backend.nws._grid",return_value={"windSpeed":{}})
    @patch("backend.nws._lookup",side_effect=["/gridpoints/LOT/1,1",TimeoutError()])
    def test_partial_outage_does_not_fabricate_observations(self,lookup,grid):
        r=nws_weather([(-88,42),(-87,42)],1)
        self.assertEqual(len(r),1)
        self.assertEqual(set(next(iter(r.values())).values()),{(None,None,None)})

    @patch("backend.nws._lookup",side_effect=TimeoutError())
    def test_outage_fails_clearly(self,lookup):
        with self.assertRaises(ProviderError):
            nws_weather([(-88,42)],1)
