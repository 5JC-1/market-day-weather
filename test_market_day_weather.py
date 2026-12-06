#!/usr/bin/env python3
"""Offline unit tests for market_day_weather. No network calls."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import market_day_weather as mdw

TZ = "America/Chicago"
DAY = date(2026, 7, 11)  # a Saturday, useful as a market-day fixture


def _cfg_dict(**overrides) -> dict:
    data = {
        "location": {
            "city": "Sioux Falls",
            "region": "SD",
            "country": "US",
            "latitude": 43.5446,
            "longitude": -96.7311,
        },
        "timezone": TZ,
        "market": {"start_hour": 8, "end_hour": 13},
        "units": {"temperature": "fahrenheit", "wind": "mph"},
        "product": {
            "name": "fruit pops",
            "base_count": 80,
            "min_count": 24,
            "max_count": 200,
            "scale_using": "apparent_temperature",
            "bands": [
                {"up_to": 55, "multiplier": 0.4},
                {"up_to": 65, "multiplier": 0.7},
                {"up_to": 75, "multiplier": 1.0},
                {"up_to": 85, "multiplier": 1.3},
                {"up_to": 95, "multiplier": 1.6},
                {"up_to": None, "multiplier": 1.9},
            ],
        },
        "thresholds": {
            "go_min_temperature": 70,
            "go_max_precipitation_probability": 20,
            "caution_wind_speed": 15,
            "caution_wind_gusts": 25,
            "caution_precipitation_probability": 40,
            "nogo_max_temperature": 50,
            "nogo_precipitation_probability": 70,
            "nogo_weather_codes": [95, 96, 99],
        },
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(data.get(key), dict):
            data[key] = {**data[key], **value}
        else:
            data[key] = value
    return data


def write_config(data: dict | None = None, **overrides) -> Path:
    payload = data if data is not None else _cfg_dict(**overrides)
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(payload, handle)
    handle.close()
    return Path(handle.name)


def load_cfg(**overrides) -> mdw.Config:
    path = write_config(**overrides)
    try:
        return mdw.load_config(path)
    finally:
        path.unlink()


def hour(
    hour_of_day: int,
    temperature: float = 78,
    apparent: float | None = None,
    precip_prob: float = 5,
    precip: float = 0.0,
    wind: float = 8,
    gusts: float = 12,
    code: int = 1,
    day: date = DAY,
    rain: float | None = None,
    showers: float | None = None,
    snowfall: float | None = None,
    freezing_rain_probability: float | None = None,
) -> mdw.HourSample:
    tz = ZoneInfo(TZ)
    when = datetime(day.year, day.month, day.day, hour_of_day, 0, tzinfo=tz)
    if apparent is None:
        apparent = temperature
    return mdw.HourSample(
        time=when,
        temperature=temperature,
        apparent_temperature=apparent,
        precipitation_probability=precip_prob,
        precipitation=precip,
        wind_speed=wind,
        wind_gusts=gusts,
        weather_code=code,
        rain=rain,
        showers=showers,
        snowfall=snowfall,
        freezing_rain_probability=freezing_rain_probability,
    )


def market_day(**kwargs) -> list[mdw.HourSample]:
    """Five market hours (8, 9, 10, 11, 12) with the same conditions."""
    return [hour(h, **kwargs) for h in range(8, 13)]


def forecast_json(hours: list[mdw.HourSample], extra_hours: list[mdw.HourSample] | None = None) -> dict:
    all_hours = list(hours)
    if extra_hours:
        all_hours.extend(extra_hours)
    all_hours.sort(key=lambda h: h.time)
    payload = {
        "latitude": 43.5446,
        "longitude": -96.7311,
        "timezone": TZ,
        "hourly": {
            "time": [h.time.replace(tzinfo=None).isoformat(timespec="minutes") for h in all_hours],
            "temperature_2m": [h.temperature for h in all_hours],
            "apparent_temperature": [h.apparent_temperature for h in all_hours],
            "precipitation_probability": [h.precipitation_probability for h in all_hours],
            "precipitation": [h.precipitation for h in all_hours],
            "wind_speed_10m": [h.wind_speed for h in all_hours],
            "wind_gusts_10m": [h.wind_gusts for h in all_hours],
            "weather_code": [h.weather_code for h in all_hours],
        },
    }
    optional = {
        "rain": [h.rain for h in all_hours],
        "showers": [h.showers for h in all_hours],
        "snowfall": [h.snowfall for h in all_hours],
        "freezing_rain_probability": [h.freezing_rain_probability for h in all_hours],
    }
    for name, values in optional.items():
        if any(value is not None for value in values):
            payload["hourly"][name] = [0.0 if value is None else value for value in values]
    return payload


class TestConfig(unittest.TestCase):
    def test_default_repo_config_loads(self) -> None:
        path = Path(__file__).resolve().parent / "config.json"
        config = mdw.load_config(path)
        self.assertEqual(config.location.city, "Sioux Falls")
        self.assertAlmostEqual(config.location.latitude or 0, 43.5446)
        self.assertAlmostEqual(config.location.longitude or 0, -96.7311)
        self.assertEqual(config.timezone, "America/Chicago")
        self.assertEqual(config.market.start_hour, 8)
        self.assertEqual(config.market.end_hour, 13)
        self.assertEqual(config.product.name, "fruit pops")
        self.assertEqual(config.units.precipitation, "inch")
        self.assertEqual(config.thresholds.nogo_weather_codes, [95, 96, 99])
        self.assertAlmostEqual(config.thresholds.caution_total_precipitation, 0.10)
        self.assertAlmostEqual(config.thresholds.nogo_total_precipitation, 0.30)
        self.assertAlmostEqual(config.thresholds.caution_peak_hourly_precipitation, 0.10)
        self.assertAlmostEqual(config.thresholds.nogo_peak_hourly_precipitation, 0.25)
        self.assertEqual(config.thresholds.icy_road.lookback_hours, 12)
        self.assertAlmostEqual(config.thresholds.icy_road.freezing_temperature, 32)
        self.assertFalse(config.thresholds.icy_road.high_is_nogo)

    def test_missing_file(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            mdw.load_config(Path("/tmp/does-not-exist-market-day-weather.json"))
        self.assertIn("not found", str(ctx.exception))

    def test_invalid_json(self) -> None:
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        handle.write("{not json")
        handle.close()
        path = Path(handle.name)
        try:
            with self.assertRaises(ValueError) as ctx:
                mdw.load_config(path)
            self.assertIn("not valid JSON", str(ctx.exception))
        finally:
            path.unlink()

    def test_end_hour_must_be_later(self) -> None:
        data = _cfg_dict()
        data["market"]["end_hour"] = 8
        path = write_config(data)
        try:
            with self.assertRaises(ValueError):
                mdw.load_config(path)
        finally:
            path.unlink()

    def test_city_or_coords_required(self) -> None:
        data = _cfg_dict()
        data["location"] = {"city": None, "latitude": None, "longitude": None}
        path = write_config(data)
        try:
            with self.assertRaises(ValueError):
                mdw.load_config(path)
        finally:
            path.unlink()

    def test_unknown_timezone(self) -> None:
        data = _cfg_dict()
        data["timezone"] = "Not/AZone"
        path = write_config(data)
        try:
            with self.assertRaises(ValueError) as ctx:
                mdw.load_config(path)
            self.assertIn("timezone", str(ctx.exception).lower())
        finally:
            path.unlink()


class TestScoring(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_cfg()

    def test_go_when_warm_and_dry(self) -> None:
        hours = market_day(temperature=82, precip_prob=8, wind=6, gusts=10, code=1)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "GO")
        self.assertTrue(any("Warm and dry" in reason for reason in verdict.reasons))
        self.assertGreater(verdict.suggested_count, 0)

    def test_caution_on_high_sustained_wind(self) -> None:
        hours = market_day(temperature=82, precip_prob=5, wind=18, gusts=20)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "CAUTION")
        self.assertTrue(any("Sustained wind" in reason for reason in verdict.reasons))

    def test_caution_on_gusts(self) -> None:
        hours = market_day(temperature=82, precip_prob=5, wind=8, gusts=28)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "CAUTION")
        self.assertTrue(any("gusts" in reason for reason in verdict.reasons))

    def test_caution_on_forty_percent_rain(self) -> None:
        hours = market_day(temperature=82, precip_prob=40)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "CAUTION")
        self.assertTrue(any("Rain chance reaches 40%" in reason for reason in verdict.reasons))

    def test_caution_when_not_warm_enough(self) -> None:
        hours = market_day(temperature=62, precip_prob=5, wind=6, gusts=8)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "CAUTION")
        self.assertTrue(any("not quite warm enough" in reason for reason in verdict.reasons))

    def test_caution_when_not_quite_dry(self) -> None:
        hours = market_day(temperature=82, precip_prob=28, wind=6, gusts=8)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "CAUTION")
        self.assertTrue(any("not quite dry enough" in reason for reason in verdict.reasons))

    def test_nogo_when_cold(self) -> None:
        hours = market_day(temperature=44, apparent=40, precip_prob=5, wind=6, gusts=8)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "NO-GO")
        self.assertTrue(any("too cold" in reason for reason in verdict.reasons))
        self.assertEqual(verdict.suggested_count, 0)

    def test_nogo_on_thunderstorm_code_95(self) -> None:
        hours = market_day(temperature=82, precip_prob=30, code=1)
        hours[2] = hour(10, temperature=80, precip_prob=55, code=95)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "NO-GO")
        self.assertTrue(any("Thunderstorms" in reason for reason in verdict.reasons))
        self.assertEqual(verdict.suggested_count, 0)

    def test_nogo_on_thunderstorm_codes_96_and_99(self) -> None:
        for code in (96, 99):
            with self.subTest(code=code):
                hours = market_day(temperature=85, precip_prob=20, code=code)
                verdict = mdw.evaluate(hours, self.config)
                self.assertEqual(verdict.decision, "NO-GO")

    def test_nogo_on_high_precip_probability(self) -> None:
        hours = market_day(temperature=82, precip_prob=80)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "NO-GO")
        self.assertTrue(any("Rain chance reaches 80%" in reason for reason in verdict.reasons))
        self.assertEqual(verdict.suggested_count, 0)

    def test_nogo_beats_caution_and_go_conditions(self) -> None:
        # Warm overall, but one cold? No — cold is based on the high. Use a storm plus wind.
        hours = market_day(temperature=90, precip_prob=20, wind=20, gusts=30, code=1)
        hours[4] = hour(12, temperature=88, precip_prob=50, wind=22, gusts=32, code=95)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "NO-GO")
        self.assertTrue(any("Thunderstorms" in reason for reason in verdict.reasons))
        # Wind reasons should not appear once it is already a no-go.
        self.assertFalse(any("Sustained wind" in reason for reason in verdict.reasons))

    def test_worst_hour_drives_the_verdict(self) -> None:
        hours = [
            hour(8, temperature=80, precip_prob=5, wind=5, gusts=7),
            hour(9, temperature=82, precip_prob=10, wind=6, gusts=8),
            hour(10, temperature=84, precip_prob=45, wind=7, gusts=9),
            hour(11, temperature=83, precip_prob=15, wind=6, gusts=8),
            hour(12, temperature=81, precip_prob=8, wind=5, gusts=7),
        ]
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "CAUTION")
        self.assertEqual(verdict.max_precip_prob, 45)

    def test_multiple_caution_reasons_are_listed(self) -> None:
        hours = market_day(temperature=60, precip_prob=45, wind=16, gusts=28)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "CAUTION")
        joined = " ".join(verdict.reasons)
        self.assertIn("Sustained wind", joined)
        self.assertIn("gusts", joined)
        self.assertIn("Rain chance", joined)
        self.assertIn("not quite warm enough", joined)
        self.assertGreaterEqual(len(verdict.reasons), 4)


class TestProductScaling(unittest.TestCase):
    def setUp(self) -> None:
        self.product = load_cfg().product

    def test_mid_band_uses_base_count(self) -> None:
        # up_to 75, multiplier 1.0
        self.assertEqual(mdw.scale_product_count(72, self.product, "GO"), 80)

    def test_hot_band_increases_count(self) -> None:
        # up_to 85, multiplier 1.3 -> 104
        self.assertEqual(mdw.scale_product_count(84, self.product, "GO"), 104)

    def test_hottest_band_clamps_to_max(self) -> None:
        # multiplier 1.9 * 80 = 152, under max 200
        self.assertEqual(mdw.scale_product_count(100, self.product, "GO"), 152)

    def test_cold_band_clamps_to_min(self) -> None:
        # 0.4 * 80 = 32, above min 24
        self.assertEqual(mdw.scale_product_count(50, self.product, "CAUTION"), 32)
        tiny = mdw.Product(
            name="pops",
            base_count=80,
            min_count=40,
            max_count=200,
            scale_using="apparent_temperature",
            bands=[{"up_to": None, "multiplier": 0.2}],
        )
        self.assertEqual(mdw.scale_product_count(40, tiny, "CAUTION"), 40)

    def test_nogo_is_always_zero(self) -> None:
        self.assertEqual(mdw.scale_product_count(100, self.product, "NO-GO"), 0)

    def test_evaluate_uses_feels_like_when_configured(self) -> None:
        config = load_cfg()
        hours = market_day(temperature=70, apparent=86, precip_prob=5, wind=5, gusts=7)
        verdict = mdw.evaluate(hours, config)
        # scale temp 86 falls in the up_to 95 / 1.6 band -> 128
        self.assertEqual(verdict.scale_temp, 86)
        self.assertEqual(verdict.suggested_count, 128)

    def test_evaluate_can_scale_on_plain_temperature(self) -> None:
        data = _cfg_dict()
        data["product"]["scale_using"] = "temperature"
        path = write_config(data)
        try:
            config = mdw.load_config(path)
        finally:
            path.unlink()
        hours = market_day(temperature=70, apparent=86, precip_prob=5, wind=5, gusts=7)
        verdict = mdw.evaluate(hours, config)
        self.assertEqual(verdict.scale_temp, 70)
        self.assertEqual(verdict.suggested_count, 80)


class TestHourSelectionAndParsing(unittest.TestCase):
    def test_selects_only_market_hours_on_the_target_date(self) -> None:
        samples = (
            [hour(h, day=date(2026, 7, 10)) for h in range(0, 24)]
            + [hour(h, day=DAY) for h in range(0, 24)]
            + [hour(h, day=date(2026, 7, 12)) for h in range(0, 24)]
        )
        market = mdw.MarketWindow(8, 13)
        selected = mdw.select_market_hours(samples, DAY, market)
        self.assertEqual([h.time.hour for h in selected], [8, 9, 10, 11, 12])
        self.assertTrue(all(h.time.date() == DAY for h in selected))

    def test_end_hour_is_exclusive(self) -> None:
        samples = [hour(h) for h in range(7, 15)]
        selected = mdw.select_market_hours(samples, DAY, mdw.MarketWindow(8, 13))
        self.assertNotIn(13, [h.time.hour for h in selected])
        self.assertNotIn(7, [h.time.hour for h in selected])

    def test_parse_hourly_reads_open_meteo_shape(self) -> None:
        hours = market_day(temperature=77, precip_prob=12)
        parsed = mdw.parse_hourly(forecast_json(hours), TZ)
        self.assertEqual(len(parsed), 5)
        self.assertEqual(parsed[0].time.hour, 8)
        self.assertEqual(parsed[0].temperature, 77)
        self.assertEqual(parsed[0].precipitation_probability, 12)
        self.assertEqual(parsed[0].time.tzinfo, ZoneInfo(TZ))

    def test_build_report_rejects_date_outside_range(self) -> None:
        config = load_cfg()
        forecast = forecast_json(market_day())
        with self.assertRaises(RuntimeError) as ctx:
            mdw.build_report(config, date(2026, 8, 1), forecast)
        self.assertIn("outside the forecast range", str(ctx.exception))

    def test_build_report_happy_path(self) -> None:
        config = load_cfg()
        forecast = forecast_json(market_day(temperature=80, precip_prob=5))
        report = mdw.build_report(config, DAY, forecast)
        self.assertEqual(report.verdict.decision, "GO")
        self.assertEqual(report.target_date, DAY)
        text = mdw.format_report(report)
        self.assertIn("Verdict: GO", text)
        self.assertIn("fruit pops", text)
        self.assertIn("Sioux Falls", text)
        self.assertNotIn("don't bring", text)

    def test_format_report_nogo_says_dont_bring(self) -> None:
        config = load_cfg()
        forecast = forecast_json(market_day(temperature=40, precip_prob=5))
        report = mdw.build_report(config, DAY, forecast)
        text = mdw.format_report(report)
        self.assertIn("Verdict: NO-GO", text)
        self.assertIn("0 fruit pops — don't bring them today.", text)
        self.assertIn("decision aid, not a guarantee", text)

    def test_json_report_includes_core_fields(self) -> None:
        config = load_cfg()
        forecast = forecast_json(market_day(temperature=80, precip_prob=5))
        report = mdw.build_report(config, DAY, forecast)
        payload = mdw.report_to_json(report)
        self.assertEqual(payload["verdict"], "GO")
        self.assertEqual(payload["date"], "2026-07-11")
        self.assertEqual(len(payload["hours"]), 5)
        self.assertIn("reasons", payload)
        self.assertIn("suggested_count", payload)


class TestLocationAndCli(unittest.TestCase):
    def test_coords_are_used_without_geocoding(self) -> None:
        location = mdw.Location("Sioux Falls", "SD", "US", 43.5446, -96.7311)

        def fail_fetch(_url: str) -> dict:
            raise AssertionError("geocoding should not be called when coordinates are present")

        resolved = mdw.resolve_location(location, fetcher=fail_fetch)
        self.assertEqual(resolved.latitude, 43.5446)
        self.assertEqual(resolved.longitude, -96.7311)

    def test_city_name_is_geocoded_with_region_preference(self) -> None:
        location = mdw.Location("Austin", "TX", "US", None, None)
        calls: list[str] = []

        def fake_fetch(url: str) -> dict:
            calls.append(url)
            self.assertIn("geocoding-api.open-meteo.com", url)
            self.assertIn("Austin", url)
            return {
                "results": [
                    {
                        "name": "Austin",
                        "latitude": 39.0,
                        "longitude": -85.0,
                        "admin1": "Indiana",
                        "country": "United States",
                        "country_code": "US",
                    },
                    {
                        "name": "Austin",
                        "latitude": 30.2672,
                        "longitude": -97.7431,
                        "admin1": "Texas",
                        "admin1_code": "TX",
                        "country": "United States",
                        "country_code": "US",
                    },
                ]
            }

        resolved = mdw.resolve_location(location, fetcher=fake_fetch)
        self.assertEqual(len(calls), 1)
        self.assertAlmostEqual(resolved.latitude or 0, 30.2672)
        self.assertAlmostEqual(resolved.longitude or 0, -97.7431)
        self.assertEqual(resolved.region, "Texas")

    def test_geocode_miss_raises_runtime_error(self) -> None:
        location = mdw.Location("NotARealCityXYZ", None, None, None, None)
        with self.assertRaises(RuntimeError) as ctx:
            mdw.resolve_location(location, fetcher=lambda _url: {"results": []})
        self.assertIn("Could not find a location", str(ctx.exception))

    def test_parse_target_date_default_uses_timezone(self) -> None:
        today = mdw.parse_target_date(None, TZ)
        self.assertIsInstance(today, date)

    def test_parse_target_date_rejects_bad_value(self) -> None:
        with self.assertRaises(ValueError):
            mdw.parse_target_date("07/11/2026", TZ)

    def test_run_with_offline_fetcher_prints_text_report(self) -> None:
        path = write_config()
        hours = market_day(temperature=81, precip_prob=6, wind=5, gusts=8)
        forecast = forecast_json(hours)

        def fake_fetch(url: str) -> dict:
            if "forecast" in url:
                return forecast
            raise AssertionError(f"unexpected URL: {url}")

        try:
            from io import StringIO
            import sys

            buffer = StringIO()
            old = sys.stdout
            sys.stdout = buffer
            try:
                code = mdw.run(["--config", str(path), "--date", "2026-07-11"], fetcher=fake_fetch)
            finally:
                sys.stdout = old
            self.assertEqual(code, 0)
            output = buffer.getvalue()
            self.assertIn("Verdict: GO", output)
            self.assertIn("Suggested bring:", output)
        finally:
            path.unlink()

    def test_run_json_flag(self) -> None:
        path = write_config()
        forecast = forecast_json(market_day(temperature=81, precip_prob=6))

        def fake_fetch(url: str) -> dict:
            return forecast

        try:
            from io import StringIO
            import sys

            buffer = StringIO()
            old = sys.stdout
            sys.stdout = buffer
            try:
                code = mdw.run(
                    ["--config", str(path), "--date", "2026-07-11", "--json"],
                    fetcher=fake_fetch,
                )
            finally:
                sys.stdout = old
            self.assertEqual(code, 0)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["verdict"], "GO")
        finally:
            path.unlink()

    def test_run_reports_network_failure_gracefully(self) -> None:
        path = write_config()

        def fail_fetch(_url: str) -> dict:
            raise RuntimeError("Could not reach Open-Meteo (timed out). Check your connection and try again.")

        try:
            from io import StringIO
            import sys

            err = StringIO()
            old = sys.stderr
            sys.stderr = err
            try:
                code = mdw.run(["--config", str(path), "--date", "2026-07-11"], fetcher=fail_fetch)
            finally:
                sys.stderr = old
            self.assertEqual(code, 1)
            self.assertIn("Could not reach Open-Meteo", err.getvalue())
        finally:
            path.unlink()

    def test_wmo_labels(self) -> None:
        self.assertEqual(mdw.wmo_label(95), "thunderstorm")
        self.assertEqual(mdw.wmo_label(99), "thunderstorm with heavy hail")
        self.assertIn("123", mdw.wmo_label(123))


WINTER = date(2026, 12, 12)  # Saturday
WINTER_EVE = date(2026, 12, 11)


def winter_hour(hour_of_day: int, day: date = WINTER, **kwargs) -> mdw.HourSample:
    return hour(hour_of_day, day=day, **kwargs)


def ice_isolated_config(**icy_overrides) -> mdw.Config:
    """A config where temperature will not force a verdict, so ice/rain can be tested alone."""
    config = load_cfg()
    config.thresholds.nogo_max_temperature = -40
    config.thresholds.go_min_temperature = -40
    icy = config.thresholds.icy_road
    for key, value in icy_overrides.items():
        setattr(icy, key, value)
    return config


def overnight_drive(
    evening_temp: float,
    evening_precip: float,
    morning_temp: float,
    morning_precip: float = 0.0,
    evening_code: int = 1,
    morning_code: int = 1,
    **morning_extra,
) -> list[mdw.HourSample]:
    """12-hour lookback ending at the 8 AM market start: 8 PM previous night through 8 AM."""
    samples: list[mdw.HourSample] = []
    for h in range(20, 24):
        samples.append(
            winter_hour(
                h,
                day=WINTER_EVE,
                temperature=evening_temp,
                precip=evening_precip,
                precip_prob=10,
                code=evening_code,
            )
        )
    for h in range(0, 9):
        temp = morning_temp if h >= 4 else evening_temp
        precip = morning_precip if h >= 4 else evening_precip
        code = morning_code if h >= 4 else evening_code
        kwargs = dict(morning_extra) if h >= 4 else {}
        samples.append(
            winter_hour(
                h,
                day=WINTER,
                temperature=temp,
                precip=precip,
                precip_prob=10,
                code=code,
                **kwargs,
            )
        )
    return samples


class TestRainfallAmounts(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_cfg()

    def test_report_includes_total_and_peak_rainfall(self) -> None:
        hours = [
            hour(8, temperature=82, precip_prob=5, precip=0.02),
            hour(9, temperature=82, precip_prob=5, precip=0.04),
            hour(10, temperature=82, precip_prob=5, precip=0.01),
            hour(11, temperature=82, precip_prob=5, precip=0.00),
            hour(12, temperature=82, precip_prob=5, precip=0.00),
        ]
        verdict = mdw.evaluate(hours, self.config)
        self.assertAlmostEqual(verdict.total_precip, 0.07)
        self.assertAlmostEqual(verdict.max_precip, 0.04)
        # 0.07 total and 0.04 peak are below the default caution thresholds.
        self.assertEqual(verdict.decision, "GO")
        text = mdw.format_report(
            mdw.Report(
                target_date=DAY,
                location=self.config.location,
                timezone=self.config.timezone,
                market=self.config.market,
                units=self.config.units,
                product=self.config.product,
                verdict=verdict,
            )
        )
        self.assertIn("Expected rainfall: 0.07 in total, peak 0.04 in/hr", text)

    def test_caution_on_total_rainfall(self) -> None:
        # 0.03 in each of five hours = 0.15 in total, peak 0.03 (below peak caution).
        hours = market_day(temperature=82, precip_prob=5, precip=0.03)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "CAUTION")
        self.assertAlmostEqual(verdict.total_precip, 0.15)
        self.assertTrue(any("Expected rainfall totals 0.15 in" in reason for reason in verdict.reasons))
        self.assertTrue(any("caution at 0.10 in or more" in reason for reason in verdict.reasons))
        self.assertFalse(any("Peak hourly rainfall" in reason for reason in verdict.reasons))

    def test_nogo_on_total_rainfall(self) -> None:
        hours = market_day(temperature=82, precip_prob=5, precip=0.07)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "NO-GO")
        self.assertAlmostEqual(verdict.total_precip, 0.35)
        self.assertTrue(any("Expected rainfall totals 0.35 in" in reason for reason in verdict.reasons))
        self.assertTrue(any("no-go at 0.30 in or more" in reason for reason in verdict.reasons))
        self.assertEqual(verdict.suggested_count, 0)

    def test_caution_on_peak_hourly_rainfall(self) -> None:
        hours = market_day(temperature=82, precip_prob=5, precip=0.0)
        hours[2] = hour(10, temperature=82, precip_prob=5, precip=0.12)
        verdict = mdw.evaluate(hours, self.config)
        self.assertEqual(verdict.decision, "CAUTION")
        self.assertAlmostEqual(verdict.max_precip, 0.12)
        self.assertAlmostEqual(verdict.total_precip, 0.12)
        joined = " ".join(verdict.reasons)
        self.assertIn("Peak hourly rainfall reaches 0.12 in/hr", joined)
        self.assertIn("Expected rainfall totals 0.12 in", joined)

    def test_nogo_on_peak_hourly_rainfall_only(self) -> None:
        config = load_cfg()
        # Isolate the peak-hourly no-go from the total-rainfall no-go.
        config.thresholds.nogo_total_precipitation = 9.99
        config.thresholds.caution_total_precipitation = 9.99
        hours = market_day(temperature=82, precip_prob=5, precip=0.0)
        hours[1] = hour(9, temperature=82, precip_prob=5, precip=0.26)
        verdict = mdw.evaluate(hours, config)
        self.assertEqual(verdict.decision, "NO-GO")
        self.assertAlmostEqual(verdict.max_precip, 0.26)
        self.assertTrue(any("Peak hourly rainfall reaches 0.26 in/hr" in reason for reason in verdict.reasons))
        self.assertTrue(any("no-go at 0.25 in/hr or more" in reason for reason in verdict.reasons))
        self.assertFalse(any("Expected rainfall totals" in reason for reason in verdict.reasons))

    def test_rainfall_thresholds_use_configured_units(self) -> None:
        data = _cfg_dict()
        data["units"]["precipitation"] = "mm"
        data["thresholds"]["caution_total_precipitation"] = 2.5
        data["thresholds"]["nogo_total_precipitation"] = 7.6
        data["thresholds"]["caution_peak_hourly_precipitation"] = 2.5
        data["thresholds"]["nogo_peak_hourly_precipitation"] = 6.4
        path = write_config(data)
        try:
            config = mdw.load_config(path)
        finally:
            path.unlink()
        hours = market_day(temperature=82, precip_prob=5, precip=3.0)
        verdict = mdw.evaluate(hours, config)
        self.assertEqual(verdict.decision, "NO-GO")
        self.assertTrue(any("15.0 mm" in reason for reason in verdict.reasons))


class TestIcyRoadRisk(unittest.TestCase):
    def test_low_when_warm_and_dry(self) -> None:
        hours = market_day(temperature=82, precip_prob=5, precip=0.0)
        verdict = mdw.evaluate(hours, load_cfg())
        self.assertEqual(verdict.icy_road.level, "Low")
        self.assertIn("above freezing", verdict.icy_road.reason)
        self.assertEqual(verdict.decision, "GO")

    def test_low_when_cold_and_dry(self) -> None:
        config = ice_isolated_config()
        drive = overnight_drive(evening_temp=20, evening_precip=0.0, morning_temp=18, morning_precip=0.0)
        market = [winter_hour(h, temperature=25, precip=0.0, precip_prob=5) for h in range(8, 13)]
        verdict = mdw.evaluate(market, config, samples=drive + market)
        self.assertEqual(verdict.icy_road.level, "Low")
        self.assertIn("no meaningful precipitation", verdict.icy_road.reason)
        self.assertEqual(verdict.decision, "GO")
        self.assertFalse(any("Icy-road risk" in reason for reason in verdict.reasons))

    def test_high_on_freezing_rain_code(self) -> None:
        config = ice_isolated_config()
        drive = overnight_drive(
            evening_temp=30,
            evening_precip=0.04,
            morning_temp=28,
            morning_precip=0.04,
            evening_code=66,
            morning_code=66,
        )
        market = [winter_hour(h, temperature=34, precip=0.0, precip_prob=5) for h in range(8, 13)]
        # Include 8 AM from drive (already in drive). Market hours 8-12: replace 8 AM with market copy.
        samples = drive + [h for h in market if h.time.hour != 8]
        verdict = mdw.evaluate(market, config, samples=samples)
        self.assertEqual(verdict.icy_road.level, "High")
        self.assertIn("Freezing rain", verdict.icy_road.reason)
        self.assertEqual(verdict.decision, "CAUTION")
        self.assertTrue(any("Icy-road risk is High" in reason for reason in verdict.reasons))
        self.assertTrue(any("not an official road report" in reason for reason in verdict.reasons))

    def test_high_on_wet_freeze_amount(self) -> None:
        config = ice_isolated_config()
        # 0.02 in for many sub-freezing hours exceeds the 0.05 in high threshold.
        drive = overnight_drive(evening_temp=25, evening_precip=0.02, morning_temp=22, morning_precip=0.02)
        market = [winter_hour(h, temperature=30, precip=0.0, precip_prob=5) for h in range(8, 13)]
        samples = drive + [h for h in market if h.time.hour != 8]
        verdict = mdw.evaluate(market, config, samples=samples)
        self.assertEqual(verdict.icy_road.level, "High")
        self.assertIn("at or below 32°F", verdict.icy_road.reason)
        self.assertEqual(verdict.decision, "CAUTION")

    def test_high_on_refreeze(self) -> None:
        config = ice_isolated_config()
        samples = []
        # Evening rain above freezing (8 PM–1 AM), then a drop to 25°F after 2 AM.
        for h in range(20, 24):
            samples.append(winter_hour(h, day=WINTER_EVE, temperature=36, precip=0.03, precip_prob=40, rain=0.03))
        for h in range(0, 2):
            samples.append(winter_hour(h, temperature=35, precip=0.03, precip_prob=40, rain=0.03))
        for h in range(2, 9):
            samples.append(winter_hour(h, temperature=25, precip=0.0, precip_prob=5))
        market = [winter_hour(h, temperature=30, precip=0.0, precip_prob=5) for h in range(8, 13)]
        samples.extend(h for h in market if h.time.hour != 8)
        verdict = mdw.evaluate(market, config, samples=samples)
        self.assertEqual(verdict.icy_road.level, "High")
        self.assertIn("refreeze", verdict.icy_road.reason)
        self.assertEqual(verdict.decision, "CAUTION")

    def test_moderate_on_trace_wet_freeze(self) -> None:
        config = ice_isolated_config()
        samples = []
        for h in range(20, 24):
            samples.append(winter_hour(h, day=WINTER_EVE, temperature=40, precip=0.0, precip_prob=5))
        for h in range(0, 7):
            samples.append(winter_hour(h, temperature=28, precip=0.0, precip_prob=5))
        # A single 0.02 in hour at 27°F: above moderate (0.01), below high (0.05).
        samples.append(winter_hour(7, temperature=27, precip=0.02, precip_prob=20))
        samples.append(winter_hour(8, temperature=28, precip=0.0, precip_prob=5))
        market = [winter_hour(h, temperature=32, precip=0.0, precip_prob=5) for h in range(8, 13)]
        samples.extend(h for h in market if h.time.hour != 8)
        verdict = mdw.evaluate(market, config, samples=samples)
        self.assertEqual(verdict.icy_road.level, "Moderate")
        self.assertIn("Light precipitation", verdict.icy_road.reason)
        self.assertEqual(verdict.decision, "CAUTION")
        self.assertTrue(any("Icy-road risk is Moderate" in reason for reason in verdict.reasons))

    def test_high_is_caution_by_default(self) -> None:
        config = ice_isolated_config()
        self.assertFalse(config.thresholds.icy_road.high_is_nogo)
        drive = overnight_drive(
            evening_temp=30, evening_precip=0.0, morning_temp=28, morning_precip=0.0, morning_code=67
        )
        market = [winter_hour(h, temperature=34, precip=0.0, precip_prob=5) for h in range(8, 13)]
        samples = drive + [h for h in market if h.time.hour != 8]
        verdict = mdw.evaluate(market, config, samples=samples)
        self.assertEqual(verdict.icy_road.level, "High")
        self.assertEqual(verdict.decision, "CAUTION")
        self.assertGreater(verdict.suggested_count, 0)

    def test_high_can_be_nogo_when_configured(self) -> None:
        config = ice_isolated_config(high_is_nogo=True)
        drive = overnight_drive(
            evening_temp=30, evening_precip=0.0, morning_temp=28, morning_precip=0.0, morning_code=67
        )
        market = [winter_hour(h, temperature=34, precip=0.0, precip_prob=5) for h in range(8, 13)]
        samples = drive + [h for h in market if h.time.hour != 8]
        verdict = mdw.evaluate(market, config, samples=samples)
        self.assertEqual(verdict.icy_road.level, "High")
        self.assertEqual(verdict.decision, "NO-GO")
        self.assertEqual(verdict.suggested_count, 0)
        self.assertTrue(any("Icy-road risk is High" in reason for reason in verdict.reasons))

    def test_missing_lookback_hours_is_low(self) -> None:
        assessment = mdw.assess_icy_road_risk([], load_cfg().thresholds, load_cfg().units)
        self.assertEqual(assessment.level, "Low")
        self.assertIn("Not enough overnight forecast hours", assessment.reason)

    def test_select_drive_hours_includes_overnight(self) -> None:
        samples = overnight_drive(evening_temp=30, evening_precip=0.0, morning_temp=22)
        samples.extend(winter_hour(h, temperature=25) for h in range(9, 13))
        selected = mdw.select_drive_hours(samples, WINTER, mdw.MarketWindow(8, 13), 12)
        hours = [(h.time.date(), h.time.hour) for h in selected]
        self.assertIn((WINTER_EVE, 20), hours)
        self.assertIn((WINTER, 8), hours)
        self.assertNotIn((WINTER_EVE, 19), hours)
        self.assertNotIn((WINTER, 9), hours)
        self.assertEqual(len(selected), 13)  # 8 PM through 8 AM inclusive

    def test_format_and_json_include_rainfall_and_ice_disclaimer(self) -> None:
        config = load_cfg()
        forecast = forecast_json(market_day(temperature=80, precip_prob=5, precip=0.0))
        report = mdw.build_report(config, DAY, forecast)
        text = mdw.format_report(report)
        self.assertIn("Expected rainfall: 0.00 in total, peak 0.00 in/hr", text)
        self.assertIn("Icy-road risk (estimate, not an official road report): Low", text)
        payload = mdw.report_to_json(report)
        self.assertEqual(payload["conditions"]["total_precipitation"], 0.0)
        self.assertEqual(payload["conditions"]["icy_road_risk"], "Low")
        self.assertTrue(payload["conditions"]["icy_road_is_estimate"])
        self.assertIn("icy_road_reason", payload["conditions"])

    def test_parse_hourly_reads_optional_rain_fields(self) -> None:
        hours = market_day(temperature=77, precip_prob=12, precip=0.05, rain=0.04, showers=0.01, snowfall=0.0)
        parsed = mdw.parse_hourly(forecast_json(hours), TZ)
        self.assertEqual(parsed[0].rain, 0.04)
        self.assertEqual(parsed[0].showers, 0.01)
        self.assertEqual(parsed[0].snowfall, 0.0)

    def test_parse_hourly_allows_missing_optional_fields(self) -> None:
        hours = market_day(temperature=77, precip_prob=12)
        parsed = mdw.parse_hourly(forecast_json(hours), TZ)
        self.assertIsNone(parsed[0].rain)
        self.assertIsNone(parsed[0].snowfall)

    def test_fetch_forecast_requests_rain_fields_and_past_day(self) -> None:
        captured: list[str] = []

        def fake(url: str) -> dict:
            captured.append(url)
            return {"ok": True}

        location = mdw.Location("Sioux Falls", "SD", "US", 43.5446, -96.7311)
        units = mdw.Units("fahrenheit", "mph", "inch")
        mdw.fetch_forecast(location, units, TZ, fetcher=fake)
        self.assertEqual(len(captured), 1)
        url = captured[0]
        self.assertIn("rain", url)
        self.assertIn("showers", url)
        self.assertIn("snowfall", url)
        self.assertIn("precipitation_unit=inch", url)
        self.assertIn("past_days=1", url)

    def test_missing_precip_keys_use_unit_defaults(self) -> None:
        data = _cfg_dict()
        # No precipitation unit or new threshold keys, as in the original config shape.
        path = write_config(data)
        try:
            config = mdw.load_config(path)
        finally:
            path.unlink()
        self.assertEqual(config.units.precipitation, "inch")
        self.assertAlmostEqual(config.thresholds.caution_total_precipitation, 0.10)
        self.assertEqual(config.thresholds.icy_road.lookback_hours, 12)
        self.assertFalse(config.thresholds.icy_road.high_is_nogo)




if __name__ == "__main__":
    unittest.main()
