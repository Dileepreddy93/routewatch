import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.test import SimpleTestCase

from .domain import MILE_M, choose, classify, samples, summarize
from .providers import ProviderError, live_routes, live_weather, normalize_progress


class PolicyTests(SimpleTestCase):
    def test_wind_and_load_boundaries(self):
        for wind, load, expected in [
            (24.9, 0, 0), (25, 0, 1), (34.9, 0, 1), (35, 40_000, 2),
            (35, 40_001, 3), (44.9, 40_001, 3), (45, 30_000, 3),
            (45, 30_001, 4), (54.9, 30_001, 4), (55, 0, 4),
        ]:
            self.assertEqual(classify(wind,0,0,load)[0], expected)

    def test_precipitation_uses_more_conservative_shared_threshold(self):
        for arr, is_snow in [([.09,.10,.25,.50,1.,1.001],False),
                             ([.49,.5,1.,2.,3.,3.001],True)]:
            for value,expected in zip(arr,(0,1,2,3,3,4)):
                self.assertEqual(classify(0,0 if is_snow else value,value if is_snow else 0,0)[0],expected)

    def test_missing_is_unknown_unless_no_travel_is_known(self):
        self.assertIsNone(classify(5,None,0,0)[0])
        self.assertEqual(classify(55,None,None,0)[0],4)

    def test_distance_weighted_and_endpoint_conservative(self):
        result = summarize([(0,0),(10,2),(15,3),(17,None),(20,4)])
        self.assertEqual([result[k] for k in ("highMiles","severeMiles","unknownMiles","noTravelMiles")],
                         [10,5,2,3])
        self.assertAlmostEqual(result["averageRisk"],47/18)
        self.assertEqual(result["status"],"no-travel")

    def test_rank_order_and_disqualification(self):
        def row(id, severe=0,high=0,avg=0,minutes=1,unknown=0,no=0):
            return dict(id=id,severeMiles=severe,highMiles=high,averageRisk=avg,minutes=minutes,
                        unknownMiles=unknown,noTravelMiles=no)
        self.assertEqual(choose([row("x",no=1),row("y",unknown=1),row("z",severe=1),row("best",high=20)]),"best")
        self.assertEqual(choose([row("x",high=1),row("y",avg=1)]),"y")
        self.assertEqual(choose([row("x",avg=.5),row("y",avg=.4,minutes=20),row("z",avg=.4,minutes=30)]),"y")
        self.assertIsNone(choose([row("x",no=1),row("y",unknown=1)]))

    def test_sampling_interpolates_progress_and_destination_once(self):
        pts=[(0,0,0,0),(1,0,20*MILE_M,1800),(2,0,30*MILE_M,2000)]
        self.assertEqual([(m,t) for _,_,m,t in samples(pts,10)],[(0,0),(10,900),(20,1800),(30,2000)])
        self.assertEqual([(m,t) for _,_,m,t in samples(pts,25)],[(0,0),(25,1900),(30,2000)])

    def test_route_progress_uses_extents(self):
        route={
            "legs":[{"points":[{"longitude":i,"latitude":0} for i in (0,1,2)]}],
            "progress":[dict(pointIndex=0,distanceInMeters=0,travelTimeInSeconds=0),
                        dict(pointIndex=2,distanceInMeters=200,travelTimeInSeconds=100)],
        }
        self.assertEqual(normalize_progress(route),[(0,0,0,0),(1,0,100,50),(2,0,200,100)])


class APITests(SimpleTestCase):
    def body(self,**extra):
        return dict(dict(origin="Chicago",destination="Detroit",
                         departure="2026-12-19T13:30:00+00:00",loadLb=38_000,interval=25,mode="demo"),**extra)

    def post(self,**body):
        return self.client.post("/api/plan",self.body(**body),content_type="application/json")

    def test_demo_contract(self):
        for interval in (10,25,50):
            response=self.post(interval=interval)
            self.assertEqual(response.status_code,200)
            data=response.json()
            self.assertEqual(data["mode"],"demo")
            self.assertEqual(len(data["routes"]),3)
            self.assertIn("Simulated",data["warning"])
            checkpoints=data["routes"][0]["checkpoints"]
            self.assertEqual(checkpoints[1]["mile"],interval)
            self.assertTrue(all(len(cp["forecast"])==49 for cp in checkpoints))
            self.assertEqual(data["routes"][0]["arrival"],checkpoints[-1]["eta"])

    def test_bad_inputs_are_json(self):
        for bad in (dict(interval=15),dict(loadLb=True),dict(departure="2026-12-19T13:30"),
                    dict(loadLb=-1),dict(origin="Detroit"),dict(mode="foobar")):
            self.assertEqual(self.post(**bad).status_code,400)
        self.assertEqual(self.client.get("/api/plan").status_code,405)
        self.assertEqual(self.client.post("/api/plan", "bad", content_type="application/json").status_code,400)

    @patch("backend.views.live_routes", side_effect=ProviderError("Routing unavailable."))
    def test_live_error_no_simulated_fallback(self,provider):
        response=self.post(mode="live",departure=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat())
        self.assertEqual(response.status_code,502)
        self.assertEqual(response.json(),{"error":"Routing unavailable."})
        provider.assert_called_once()

    @patch("backend.views.nws_weather", side_effect=ProviderError("Test failure"))
    @patch("backend.views.live_weather", return_value={})
    @patch("backend.views.live_routes", return_value=[("Only",[(0,0,0,0),(1,0,20*MILE_M,1800)])])
    def test_live_shortfall_and_unknown(self,_routes,_weather,_fallback):
        response=self.post(mode="live",departure=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat())
        self.assertEqual(response.status_code,200)
        data=response.json()
        self.assertIsNone(data["recommendedId"])
        self.assertEqual(data["routes"][0]["unknownMiles"],20)
        self.assertIn("returned 1",data["warning"])
        self.assertIn("unknown",[x["risk"] for x in data["routes"][0]["checkpoints"]])

    def test_health(self):
        self.assertEqual(self.client.get("/api/health").json(),{"status":"ok"})


class AdapterTests(SimpleTestCase):
    @patch("backend.providers.get_json")
    def test_failed_forecast_batch_does_not_discard_other_points(self, request):
        request.side_effect = [
            ProviderError("Test interruption"),
            {"hourly": {"time": ["2026-12-19T13:00", "2026-12-19T14:00"],
                        "wind_speed_10m": [10, 12], "rain": [0, 0],
                        "showers": [0, 0], "snowfall": [0, 0]}},
        ]
        locations = [(-88 + i/100, 42) for i in range(31)]
        series = live_weather(locations, 5)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(len(series), 1)
        self.assertEqual(next(iter(series[(-87.7, 42)].values())), (10, 0, 0))

    @patch("backend.providers.get_json")
    def test_weather_units_and_multiple_coordinates(self, get_json):
        get_json.return_value = [
            {"hourly": {"time": ["2026-12-19T13:00", "2026-12-19T14:00"], "wind_speed_10m": [31, 12],
                        "rain": [0, 2.54], "showers": [0, 3.81], "snowfall": [0, 2.54]}},
            {"hourly": {"time": ["2026-12-19T13:00", "2026-12-19T14:00"], "wind_speed_10m": [None, None],
                        "rain": [0, 0], "showers": [0, None], "snowfall": [0, 0]}}
        ]
        series = live_weather([(-88,42),(-86,42)], 5)
        first = next(iter(series[(-88,42)].values()))
        self.assertEqual(first[0], 31)
        self.assertAlmostEqual(first[1], .25)
        self.assertEqual(first[2], 1.)
        self.assertEqual(list(series[(-88,42)].values())[-1], (12,None,None))
        self.assertEqual(next(iter(series[(-86,42)].values())), (None,None,0))

    @patch.dict(os.environ, {"TOMTOM_API_KEY": "synthetic", "ALLOW_LIVE_WEATHER": "1"})
    @patch("backend.providers.get_json")
    @patch("backend.providers.geocode", side_effect=lambda q,key: {"a":"40,-86","b":"44,-83"}[q])
    def test_route_requests_two_alternatives_truck_and_dedupes(self, _geocode, get_json):
        route={
            "legs":[{"points":[{"longitude":i,"latitude":0} for i in (0,1,2)]}],
            "progress":[dict(pointIndex=0,distanceInMeters=0,travelTimeInSeconds=0),
                        dict(pointIndex=2,distanceInMeters=200,travelTimeInSeconds=100)],
        }
        get_json.return_value = {"routes":[route, route]}
        opts = live_routes("a","b",datetime(2026,12,19,tzinfo=timezone.utc))
        self.assertEqual(len(opts), 1)
        params = get_json.call_args.args[1]
        self.assertEqual(params["maxAlternatives"], 2)
        self.assertEqual(params["travelMode"], "truck")
        self.assertEqual(params["extendedRouteRepresentation"], ["distance","travelTime"])
        self.assertNotIn("vehicleWeight", params)
