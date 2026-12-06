#!/usr/bin/env python3
"""Market Day Weather — a morning go / caution / no-go report for market vendors.

Pulls the free Open-Meteo hourly forecast (no API key) for a configured
location and market window, scores it against adjustable thresholds, and
prints a plain-text report with a suggested product count, expected rainfall,
and an icy-road risk estimate for the morning drive.

Usage:
    python3 market_day_weather.py
    python3 market_day_weather.py --date 2026-12-06
    python3 market_day_weather.py --config config.json --json
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
USER_AGENT = "market-day-weather/1.1 (+https://github.com/5JC-1/market-day-weather)"
REQUEST_TIMEOUT_SEC = 20
FORECAST_DAYS = 16

# Compact WMO weather interpretation codes (WW) used in the report.
WMO_LABELS = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "rime fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "dense drizzle",
    56: "light freezing drizzle",
    57: "dense freezing drizzle",
    61: "slight rain",
    63: "moderate rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "heavy freezing rain",
    71: "slight snow",
    73: "moderate snow",
    75: "heavy snow",
    77: "snow grains",
    80: "slight rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    85: "slight snow showers",
    86: "heavy snow showers",
    95: "thunderstorm",
    96: "thunderstorm with slight hail",
    99: "thunderstorm with heavy hail",
}


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------

@dataclass
class Location:
    city: str | None
    region: str | None
    country: str | None
    latitude: float | None
    longitude: float | None

    def has_coordinates(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    def label(self) -> str:
        parts = [p for p in (self.city, self.region, self.country) if p]
        return ", ".join(parts) if parts else "configured coordinates"


@dataclass
class MarketWindow:
    start_hour: int
    end_hour: int


@dataclass
class Units:
    temperature: str  # fahrenheit | celsius
    wind: str  # mph | kmh
    precipitation: str  # inch | mm

    @property
    def temp_suffix(self) -> str:
        return "°F" if self.temperature == "fahrenheit" else "°C"

    @property
    def wind_suffix(self) -> str:
        return "mph" if self.wind == "mph" else "km/h"

    @property
    def precip_suffix(self) -> str:
        return "in" if self.precipitation == "inch" else "mm"


@dataclass
class Product:
    name: str
    base_count: int
    min_count: int
    max_count: int
    scale_using: str  # apparent_temperature | temperature
    bands: list[dict[str, Any]]


@dataclass
class IcyRoadThresholds:
    lookback_hours: int
    freezing_temperature: float
    near_freezing_offset: float
    moderate_wet_freeze_precip: float
    high_wet_freeze_precip: float
    high_is_nogo: bool


@dataclass
class Thresholds:
    go_min_temperature: float
    go_max_precipitation_probability: float
    caution_wind_speed: float
    caution_wind_gusts: float
    caution_precipitation_probability: float
    nogo_max_temperature: float
    nogo_precipitation_probability: float
    nogo_weather_codes: list[int]
    caution_total_precipitation: float
    nogo_total_precipitation: float
    caution_peak_hourly_precipitation: float
    nogo_peak_hourly_precipitation: float
    icy_road: IcyRoadThresholds


@dataclass
class Config:
    location: Location
    timezone: str
    market: MarketWindow
    units: Units
    product: Product
    thresholds: Thresholds
    source_path: Path


@dataclass
class HourSample:
    time: datetime
    temperature: float
    apparent_temperature: float
    precipitation_probability: float
    precipitation: float
    wind_speed: float
    wind_gusts: float
    weather_code: int
    rain: float | None = None
    showers: float | None = None
    snowfall: float | None = None
    freezing_rain_probability: float | None = None


@dataclass
class IcyRoadAssessment:
    level: str  # Low | Moderate | High
    reason: str


@dataclass
class Verdict:
    decision: str  # GO | CAUTION | NO-GO
    reasons: list[str]
    hours: list[HourSample]
    high_temp: float
    low_temp: float
    high_apparent: float
    max_precip_prob: float
    max_precip: float
    total_precip: float
    max_wind: float
    max_gusts: float
    peak_weather_code: int
    suggested_count: int
    scale_temp: float
    icy_road: IcyRoadAssessment


@dataclass
class Report:
    target_date: date
    location: Location
    timezone: str
    market: MarketWindow
    units: Units
    product: Product
    verdict: Verdict


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def _require(mapping: dict[str, Any], key: str, path: str) -> Any:
    if key not in mapping:
        raise ValueError(f"config is missing required field '{path}.{key}'" if path else f"config is missing required field '{key}'")
    return mapping[key]



def _optional_float(mapping: dict[str, Any], key: str, default: float) -> float:
    if key not in mapping or mapping[key] is None:
        return default
    return float(mapping[key])


def _load_icy_road_thresholds(raw: Any, precip_unit: str, temp_unit: str) -> IcyRoadThresholds:
    data = raw if isinstance(raw, dict) else {}
    inch = precip_unit == "inch"
    fahrenheit = temp_unit == "fahrenheit"
    lookback = int(data["lookback_hours"]) if data.get("lookback_hours") is not None else 12
    if lookback < 1:
        raise ValueError("thresholds.icy_road.lookback_hours must be at least 1")
    high_is_nogo = data.get("high_is_nogo", False)
    if not isinstance(high_is_nogo, bool):
        raise ValueError("thresholds.icy_road.high_is_nogo must be true or false")
    return IcyRoadThresholds(
        lookback_hours=lookback,
        freezing_temperature=_optional_float(data, "freezing_temperature", 32.0 if fahrenheit else 0.0),
        near_freezing_offset=_optional_float(data, "near_freezing_offset", 3.0 if fahrenheit else 2.0),
        moderate_wet_freeze_precip=_optional_float(
            data, "moderate_wet_freeze_precip", 0.01 if inch else 0.3
        ),
        high_wet_freeze_precip=_optional_float(data, "high_wet_freeze_precip", 0.05 if inch else 1.3),
        high_is_nogo=high_is_nogo,
    )


def load_config(path: Path) -> Config:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"config file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"config file is not valid JSON: {path} ({exc})") from exc
    if not isinstance(raw, dict):
        raise ValueError("config must be a JSON object")

    loc = _require(raw, "location", "")
    market = _require(raw, "market", "")
    units = _require(raw, "units", "")
    product = _require(raw, "product", "")
    thresholds = _require(raw, "thresholds", "")
    timezone = _require(raw, "timezone", "")
    if not isinstance(timezone, str) or not timezone.strip():
        raise ValueError("config field 'timezone' must be a non-empty IANA timezone name")
    try:
        ZoneInfo(timezone)
    except Exception as exc:
        raise ValueError(f"unknown timezone '{timezone}'") from exc

    start_hour = int(_require(market, "start_hour", "market"))
    end_hour = int(_require(market, "end_hour", "market"))
    if not (0 <= start_hour <= 23 and 0 <= end_hour <= 24):
        raise ValueError("market start_hour must be 0-23 and end_hour must be 0-24")
    if end_hour <= start_hour:
        raise ValueError("market end_hour must be later than start_hour (end is exclusive, e.g. 8 and 13 covers 8:00 AM through 12:59 PM)")

    temp_unit = str(_require(units, "temperature", "units")).lower()
    wind_unit = str(_require(units, "wind", "units")).lower()
    if temp_unit not in {"fahrenheit", "celsius"}:
        raise ValueError("units.temperature must be 'fahrenheit' or 'celsius'")
    if wind_unit not in {"mph", "kmh"}:
        raise ValueError("units.wind must be 'mph' or 'kmh'")
    if "precipitation" in units:
        precip_unit = str(units["precipitation"]).lower()
    else:
        precip_unit = "inch" if temp_unit == "fahrenheit" else "mm"
    if precip_unit not in {"inch", "mm"}:
        raise ValueError("units.precipitation must be 'inch' or 'mm'")

    scale_using = str(_require(product, "scale_using", "product"))
    if scale_using not in {"apparent_temperature", "temperature"}:
        raise ValueError("product.scale_using must be 'apparent_temperature' or 'temperature'")
    bands = _require(product, "bands", "product")
    if not isinstance(bands, list) or not bands:
        raise ValueError("product.bands must be a non-empty list")
    for i, band in enumerate(bands):
        if "multiplier" not in band:
            raise ValueError(f"product.bands[{i}] is missing 'multiplier'")

    codes = _require(thresholds, "nogo_weather_codes", "thresholds")
    if not isinstance(codes, list) or not all(isinstance(c, int) for c in codes):
        raise ValueError("thresholds.nogo_weather_codes must be a list of integers")

    lat = loc.get("latitude")
    lon = loc.get("longitude")
    if lat is not None:
        lat = float(lat)
    if lon is not None:
        lon = float(lon)
    if (lat is None) ^ (lon is None):
        raise ValueError("location.latitude and location.longitude must be provided together")

    city = loc.get("city")
    if not city and lat is None:
        raise ValueError("location needs either a city name or both latitude and longitude")

    return Config(
        location=Location(
            city=city,
            region=loc.get("region"),
            country=loc.get("country"),
            latitude=lat,
            longitude=lon,
        ),
        timezone=timezone,
        market=MarketWindow(start_hour=start_hour, end_hour=end_hour),
        units=Units(temperature=temp_unit, wind=wind_unit, precipitation=precip_unit),
        product=Product(
            name=str(_require(product, "name", "product")),
            base_count=int(_require(product, "base_count", "product")),
            min_count=int(_require(product, "min_count", "product")),
            max_count=int(_require(product, "max_count", "product")),
            scale_using=scale_using,
            bands=bands,
        ),
        thresholds=Thresholds(
            go_min_temperature=float(_require(thresholds, "go_min_temperature", "thresholds")),
            go_max_precipitation_probability=float(
                _require(thresholds, "go_max_precipitation_probability", "thresholds")
            ),
            caution_wind_speed=float(_require(thresholds, "caution_wind_speed", "thresholds")),
            caution_wind_gusts=float(_require(thresholds, "caution_wind_gusts", "thresholds")),
            caution_precipitation_probability=float(
                _require(thresholds, "caution_precipitation_probability", "thresholds")
            ),
            nogo_max_temperature=float(_require(thresholds, "nogo_max_temperature", "thresholds")),
            nogo_precipitation_probability=float(
                _require(thresholds, "nogo_precipitation_probability", "thresholds")
            ),
            nogo_weather_codes=list(codes),
            caution_total_precipitation=_optional_float(
                thresholds, "caution_total_precipitation", 0.10 if precip_unit == "inch" else 2.5
            ),
            nogo_total_precipitation=_optional_float(
                thresholds, "nogo_total_precipitation", 0.30 if precip_unit == "inch" else 7.6
            ),
            caution_peak_hourly_precipitation=_optional_float(
                thresholds, "caution_peak_hourly_precipitation", 0.10 if precip_unit == "inch" else 2.5
            ),
            nogo_peak_hourly_precipitation=_optional_float(
                thresholds, "nogo_peak_hourly_precipitation", 0.25 if precip_unit == "inch" else 6.4
            ),
            icy_road=_load_icy_road_thresholds(thresholds.get("icy_road"), precip_unit, temp_unit),
        ),
        source_path=path,
    )


# ---------------------------------------------------------------------------
# HTTP / APIs
# ---------------------------------------------------------------------------

def http_get_json(url: str, timeout: int = REQUEST_TIMEOUT_SEC) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Open-Meteo returned HTTP {exc.code} for {url.split('?', 1)[0]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Could not reach Open-Meteo ({exc.reason}). Check your connection and try again."
        ) from exc
    except TimeoutError as exc:
        raise RuntimeError("Timed out waiting for Open-Meteo. Check your connection and try again.") from exc
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Open-Meteo returned a response that was not valid JSON.") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Open-Meteo returned an unexpected response.")
    return data


def resolve_location(location: Location, fetcher=http_get_json) -> Location:
    """Return a location with coordinates, geocoding the city when lat/lon are absent."""
    if location.has_coordinates():
        return location

    query = {
        "name": location.city,
        "count": 5,
        "language": "en",
        "format": "json",
    }
    url = f"{GEOCODE_URL}?{urllib.parse.urlencode(query)}"
    data = fetcher(url)
    results = data.get("results") or []
    if not results:
        raise RuntimeError(f"Could not find a location named '{location.city}'. Try coordinates in config.json.")

    match = _pick_geocode_result(results, location)
    return Location(
        city=match.get("name") or location.city,
        region=match.get("admin1") or location.region,
        country=match.get("country") or location.country,
        latitude=float(match["latitude"]),
        longitude=float(match["longitude"]),
    )


def _pick_geocode_result(results: list[dict[str, Any]], location: Location) -> dict[str, Any]:
    def _norm(value: Any) -> str:
        return str(value or "").strip().lower()

    wanted_region = _norm(location.region)
    wanted_country = _norm(location.country)
    country_aliases = {
        "us": {"us", "usa", "united states", "united states of america"},
        "usa": {"us", "usa", "united states", "united states of america"},
        "united states": {"us", "usa", "united states", "united states of america"},
    }

    def country_ok(item: dict[str, Any]) -> bool:
        if not wanted_country:
            return True
        got = {_norm(item.get("country")), _norm(item.get("country_code"))}
        aliases = country_aliases.get(wanted_country, {wanted_country})
        return any(value in aliases or value == wanted_country for value in got if value)

    def region_ok(item: dict[str, Any]) -> bool:
        if not wanted_region:
            return True
        got = {_norm(item.get("admin1")), _norm(item.get("admin1_code"))}
        # Allow "SD" to match "South Dakota" or admin1_code "US-SD" / "SD".
        return any(
            wanted_region == value
            or wanted_region in value.split("-")
            or value.startswith(wanted_region)
            or wanted_region.startswith(value)
            for value in got
            if value
        )

    for item in results:
        if country_ok(item) and region_ok(item):
            return item
    for item in results:
        if country_ok(item):
            return item
    return results[0]


def fetch_forecast(location: Location, units: Units, timezone: str, fetcher=http_get_json) -> dict[str, Any]:
    if not location.has_coordinates():
        raise RuntimeError("Cannot fetch a forecast without coordinates.")
    params = {
        "latitude": f"{location.latitude:.4f}",
        "longitude": f"{location.longitude:.4f}",
        "hourly": ",".join(
            [
                "temperature_2m",
                "apparent_temperature",
                "precipitation_probability",
                "precipitation",
                "rain",
                "showers",
                "snowfall",
                "wind_speed_10m",
                "wind_gusts_10m",
                "weather_code",
            ]
        ),
        "temperature_unit": units.temperature,
        "wind_speed_unit": units.wind,
        "precipitation_unit": units.precipitation,
        "timezone": timezone,
        "forecast_days": FORECAST_DAYS,
        "past_days": 1,
    }
    url = f"{FORECAST_URL}?{urllib.parse.urlencode(params)}"
    return fetcher(url)


# ---------------------------------------------------------------------------
# Forecast parsing and scoring
# ---------------------------------------------------------------------------

HOURLY_FIELDS = (
    "time",
    "temperature_2m",
    "apparent_temperature",
    "precipitation_probability",
    "precipitation",
    "wind_speed_10m",
    "wind_gusts_10m",
    "weather_code",
)

# Used for rainfall totals and icy-road estimates when the API provides them.
OPTIONAL_HOURLY_FIELDS = (
    "rain",
    "showers",
    "snowfall",
    "freezing_rain_probability",
)

# WMO codes for freezing drizzle / freezing rain.
FREEZING_PRECIP_CODES = {56, 57, 66, 67}


def parse_hourly(forecast: dict[str, Any], timezone: str) -> list[HourSample]:
    hourly = forecast.get("hourly")
    if not isinstance(hourly, dict):
        raise RuntimeError("Forecast is missing hourly data.")
    missing = [name for name in HOURLY_FIELDS if name not in hourly]
    if missing:
        raise RuntimeError(f"Forecast is missing hourly fields: {', '.join(missing)}")

    tz = ZoneInfo(timezone)
    times = hourly["time"]
    length = len(times)
    for name in HOURLY_FIELDS:
        if len(hourly[name]) != length:
            raise RuntimeError(f"Forecast hourly field '{name}' does not match the time array length.")
    optional_present = []
    for name in OPTIONAL_HOURLY_FIELDS:
        if name in hourly:
            if len(hourly[name]) != length:
                raise RuntimeError(f"Forecast hourly field '{name}' does not match the time array length.")
            optional_present.append(name)

    samples: list[HourSample] = []
    for i, stamp in enumerate(times):
        # Open-Meteo returns local times like "2026-12-04T08:00" (no offset).
        local = datetime.fromisoformat(stamp)
        if local.tzinfo is None:
            local = local.replace(tzinfo=tz)
        else:
            local = local.astimezone(tz)
        samples.append(
            HourSample(
                time=local,
                temperature=_num(hourly["temperature_2m"][i]),
                apparent_temperature=_num(hourly["apparent_temperature"][i]),
                precipitation_probability=_num(hourly["precipitation_probability"][i]),
                precipitation=_num(hourly["precipitation"][i]),
                wind_speed=_num(hourly["wind_speed_10m"][i]),
                wind_gusts=_num(hourly["wind_gusts_10m"][i]),
                weather_code=int(hourly["weather_code"][i] or 0),
                rain=_optional_series(hourly, "rain", i, optional_present),
                showers=_optional_series(hourly, "showers", i, optional_present),
                snowfall=_optional_series(hourly, "snowfall", i, optional_present),
                freezing_rain_probability=_optional_series(
                    hourly, "freezing_rain_probability", i, optional_present
                ),
            )
        )
    return samples


def _num(value: Any) -> float:
    if value is None:
        return 0.0
    return float(value)


def _optional_series(hourly: dict[str, Any], name: str, index: int, present: list[str]) -> float | None:
    if name not in present:
        return None
    value = hourly[name][index]
    if value is None:
        return None
    return float(value)


def select_drive_hours(
    samples: list[HourSample],
    target: date,
    market: MarketWindow,
    lookback_hours: int,
) -> list[HourSample]:
    """Hours from lookback before market start through the market start hour (the morning drive)."""
    if not samples:
        return []
    tz = samples[0].time.tzinfo
    end = datetime(target.year, target.month, target.day, market.start_hour, tzinfo=tz)
    start = end - timedelta(hours=lookback_hours)
    return [hour for hour in samples if start <= hour.time <= end]


def select_market_hours(samples: list[HourSample], target: date, market: MarketWindow) -> list[HourSample]:
    selected = [
        hour
        for hour in samples
        if hour.time.date() == target and market.start_hour <= hour.time.hour < market.end_hour
    ]
    return selected


def wmo_label(code: int) -> str:
    return WMO_LABELS.get(code, f"weather code {code}")


def _fmt_temp(value: float, units: Units) -> str:
    return f"{_round_temp(value)}{units.temp_suffix}"


def _fmt_wind(value: float, units: Units) -> str:
    return f"{_round_wind(value)} {units.wind_suffix}"


def _round_temp(value: float) -> int:
    return int(round(value))


def _round_wind(value: float) -> int:
    return int(round(value))


def _round_prob(value: float) -> int:
    return int(round(value))


def _fmt_precip(value: float, units: Units) -> str:
    if units.precipitation == "inch":
        return f"{value:.2f} {units.precip_suffix}"
    return f"{value:.1f} {units.precip_suffix}"


def _hour_liquid_precip(hour: HourSample) -> float:
    parts = [value for value in (hour.rain, hour.showers) if value is not None]
    if parts:
        return sum(parts)
    return hour.precipitation


def _hour_has_moisture(hour: HourSample) -> bool:
    if hour.precipitation > 0:
        return True
    if hour.rain is not None and hour.rain > 0:
        return True
    if hour.showers is not None and hour.showers > 0:
        return True
    if hour.snowfall is not None and hour.snowfall > 0:
        return True
    return False


def _is_freezing_precip(hour: HourSample) -> bool:
    if hour.weather_code in FREEZING_PRECIP_CODES:
        return True
    if hour.freezing_rain_probability is not None and hour.freezing_rain_probability >= 50:
        return True
    return False


def assess_icy_road_risk(hours: list[HourSample], thresholds: Thresholds, units: Units) -> IcyRoadAssessment:
    """Estimate morning-drive ice risk from overnight and start-hour forecast conditions.

    This is an estimate from the hourly forecast, not an official road report.
    """
    icy = thresholds.icy_road
    if not hours:
        return IcyRoadAssessment(
            "Low",
            "Not enough overnight forecast hours to estimate icy-road risk.",
        )

    hours = sorted(hours, key=lambda item: item.time)
    freeze = icy.freezing_temperature
    near = freeze + icy.near_freezing_offset
    min_temp = min(hour.temperature for hour in hours)
    total_precip = sum(hour.precipitation for hour in hours)
    wet_freeze_precip = 0.0
    liquid_before_freeze = 0.0
    saw_liquid_above_freeze = False
    refreeze = False

    for hour in hours:
        liquid = _hour_liquid_precip(hour)
        moist = _hour_has_moisture(hour)
        if moist and hour.temperature <= freeze:
            # Prefer liquid/total precipitation in the configured unit; count
            # snowfall-only hours as at least the moderate threshold so snow
            # at or below freezing is not ignored when precipitation is 0.
            if hour.precipitation > 0:
                wet_freeze_precip += hour.precipitation
            elif liquid > 0:
                wet_freeze_precip += liquid
            else:
                wet_freeze_precip += icy.moderate_wet_freeze_precip
        if (liquid > 0 or (hour.precipitation > 0 and hour.temperature > freeze)) and hour.temperature > freeze:
            saw_liquid_above_freeze = True
            liquid_before_freeze += liquid if liquid > 0 else hour.precipitation
        if saw_liquid_above_freeze and hour.temperature <= freeze:
            refreeze = True

    freezing_precip_hours = [hour for hour in hours if _is_freezing_precip(hour)]

    if freezing_precip_hours:
        codes = sorted({hour.weather_code for hour in freezing_precip_hours if hour.weather_code in FREEZING_PRECIP_CODES})
        if codes:
            labels = ", ".join(wmo_label(code) for code in codes)
            reason = (
                f"Freezing rain or freezing drizzle is in the overnight or morning-drive forecast ({labels})."
            )
        else:
            peak = max(hour.freezing_rain_probability or 0 for hour in freezing_precip_hours)
            reason = (
                f"Freezing-rain chance reaches {_round_prob(peak)}% overnight or during the morning drive."
            )
        return IcyRoadAssessment("High", reason)

    if wet_freeze_precip >= icy.high_wet_freeze_precip:
        return IcyRoadAssessment(
            "High",
            (
                f"About {_fmt_precip(wet_freeze_precip, units)} of precipitation falls at or below "
                f"{_fmt_temp(freeze, units)} overnight or during the morning drive."
            ),
        )

    if refreeze and liquid_before_freeze >= icy.high_wet_freeze_precip:
        return IcyRoadAssessment(
            "High",
            (
                f"About {_fmt_precip(liquid_before_freeze, units)} of rain falls, then the temperature "
                f"drops to {_fmt_temp(min_temp, units)}, a refreeze pattern for the morning drive."
            ),
        )

    if wet_freeze_precip >= icy.moderate_wet_freeze_precip:
        return IcyRoadAssessment(
            "Moderate",
            (
                f"Light precipitation ({_fmt_precip(wet_freeze_precip, units)}) falls at or below "
                f"{_fmt_temp(freeze, units)} overnight or during the morning drive."
            ),
        )

    if refreeze and liquid_before_freeze >= icy.moderate_wet_freeze_precip:
        return IcyRoadAssessment(
            "Moderate",
            (
                f"Light rain ({_fmt_precip(liquid_before_freeze, units)}) is followed by a drop to "
                f"{_fmt_temp(min_temp, units)}, so leftover moisture could refreeze."
            ),
        )

    if min_temp <= near and total_precip >= icy.moderate_wet_freeze_precip:
        return IcyRoadAssessment(
            "Moderate",
            (
                f"The overnight low is {_fmt_temp(min_temp, units)} with "
                f"{_fmt_precip(total_precip, units)} of precipitation in the lookback window."
            ),
        )

    if min_temp <= freeze:
        return IcyRoadAssessment(
            "Low",
            (
                f"The overnight low is {_fmt_temp(min_temp, units)}, but no meaningful precipitation "
                f"is forecast, so icy-road risk looks low."
            ),
        )

    return IcyRoadAssessment(
        "Low",
        (
            f"Temps stay above freezing (low {_fmt_temp(min_temp, units)}) and no ice pattern "
            f"shows up in the overnight forecast."
        ),
    )


def _icy_reason_line(icy: IcyRoadAssessment) -> str:
    return (
        f"Icy-road risk is {icy.level} (estimate, not an official road report): {icy.reason}"
    )


def score_hours(
    hours: list[HourSample],
    thresholds: Thresholds,
    units: Units,
    icy: IcyRoadAssessment | None = None,
) -> tuple[str, list[str]]:
    """Apply worst-hour logic. NO-GO beats CAUTION beats GO."""
    if not hours:
        raise RuntimeError("No forecast hours fall inside the configured market window for that date.")

    high_temp = max(h.temperature for h in hours)
    max_precip_prob = max(h.precipitation_probability for h in hours)
    total_precip = sum(h.precipitation for h in hours)
    max_precip = max(h.precipitation for h in hours)
    max_wind = max(h.wind_speed for h in hours)
    max_gusts = max(h.wind_gusts for h in hours)
    storm_hours = [h for h in hours if h.weather_code in set(thresholds.nogo_weather_codes)]

    nogo_reasons: list[str] = []
    if high_temp < thresholds.nogo_max_temperature:
        nogo_reasons.append(
            f"It stays too cold: the high is only {_fmt_temp(high_temp, units)} "
            f"(no-go when the high is below {_fmt_temp(thresholds.nogo_max_temperature, units)})."
        )
    if storm_hours:
        codes = sorted({h.weather_code for h in storm_hours})
        labels = ", ".join(wmo_label(code) for code in codes)
        nogo_reasons.append(f"Thunderstorms are in the forecast during market hours ({labels}).")
    if max_precip_prob >= thresholds.nogo_precipitation_probability:
        nogo_reasons.append(
            f"Rain chance reaches {_round_prob(max_precip_prob)}% "
            f"(no-go at {_round_prob(thresholds.nogo_precipitation_probability)}% or higher)."
        )
    if total_precip >= thresholds.nogo_total_precipitation:
        nogo_reasons.append(
            f"Expected rainfall totals {_fmt_precip(total_precip, units)} during market hours "
            f"(no-go at {_fmt_precip(thresholds.nogo_total_precipitation, units)} or more)."
        )
    if max_precip >= thresholds.nogo_peak_hourly_precipitation:
        nogo_reasons.append(
            f"Peak hourly rainfall reaches {_fmt_precip(max_precip, units)}/hr "
            f"(no-go at {_fmt_precip(thresholds.nogo_peak_hourly_precipitation, units)}/hr or more)."
        )
    if icy is not None and icy.level == "High" and thresholds.icy_road.high_is_nogo:
        nogo_reasons.append(_icy_reason_line(icy))
    if nogo_reasons:
        return "NO-GO", nogo_reasons

    caution_reasons: list[str] = []
    if max_wind >= thresholds.caution_wind_speed:
        caution_reasons.append(
            f"Sustained wind reaches {_fmt_wind(max_wind, units)} "
            f"(caution at {_fmt_wind(thresholds.caution_wind_speed, units)} or higher)."
        )
    if max_gusts >= thresholds.caution_wind_gusts:
        caution_reasons.append(
            f"Wind gusts reach {_fmt_wind(max_gusts, units)} "
            f"(caution at {_fmt_wind(thresholds.caution_wind_gusts, units)} or higher)."
        )
    if max_precip_prob >= thresholds.caution_precipitation_probability:
        caution_reasons.append(
            f"Rain chance reaches {_round_prob(max_precip_prob)}% "
            f"(caution at {_round_prob(thresholds.caution_precipitation_probability)}% or higher)."
        )
    if total_precip >= thresholds.caution_total_precipitation:
        caution_reasons.append(
            f"Expected rainfall totals {_fmt_precip(total_precip, units)} during market hours "
            f"(caution at {_fmt_precip(thresholds.caution_total_precipitation, units)} or more)."
        )
    if max_precip >= thresholds.caution_peak_hourly_precipitation:
        caution_reasons.append(
            f"Peak hourly rainfall reaches {_fmt_precip(max_precip, units)}/hr "
            f"(caution at {_fmt_precip(thresholds.caution_peak_hourly_precipitation, units)}/hr or more)."
        )
    if icy is not None and icy.level in {"High", "Moderate"}:
        caution_reasons.append(_icy_reason_line(icy))
    if high_temp < thresholds.go_min_temperature:
        caution_reasons.append(
            f"It is not quite warm enough for a clear go: the high is {_fmt_temp(high_temp, units)} "
            f"(go when the high is {_fmt_temp(thresholds.go_min_temperature, units)} or above)."
        )
    elif max_precip_prob > thresholds.go_max_precipitation_probability:
        # Between "dry enough for GO" and "wet enough for the rain-chance caution band".
        caution_reasons.append(
            f"It is not quite dry enough for a clear go: rain chance reaches {_round_prob(max_precip_prob)}% "
            f"(go when rain chance stays at {_round_prob(thresholds.go_max_precipitation_probability)}% or below)."
        )
    if caution_reasons:
        return "CAUTION", caution_reasons

    go_reasons = [
        f"Warm and dry across market hours: high {_fmt_temp(high_temp, units)}, "
        f"rain chance {_round_prob(max_precip_prob)}%."
    ]
    return "GO", go_reasons


def scale_product_count(scale_temp: float, product: Product, decision: str) -> int:
    if decision == "NO-GO":
        return 0
    multiplier = _band_multiplier(scale_temp, product.bands)
    raw = int(round(product.base_count * multiplier))
    return max(product.min_count, min(product.max_count, raw))


def _band_multiplier(scale_temp: float, bands: list[dict[str, Any]]) -> float:
    # Bands are applied in order: first band whose up_to is >= temp (or up_to is null) wins.
    for band in bands:
        up_to = band.get("up_to")
        if up_to is None or scale_temp <= float(up_to):
            return float(band["multiplier"])
    return float(bands[-1]["multiplier"])


def evaluate(
    hours: list[HourSample],
    config: Config,
    samples: list[HourSample] | None = None,
) -> Verdict:
    target = hours[0].time.date() if hours else None
    if samples is not None and target is not None:
        drive_hours = select_drive_hours(
            samples, target, config.market, config.thresholds.icy_road.lookback_hours
        )
    else:
        drive_hours = hours
    icy = assess_icy_road_risk(drive_hours, config.thresholds, config.units)
    decision, reasons = score_hours(hours, config.thresholds, config.units, icy=icy)
    high_temp = max(h.temperature for h in hours)
    low_temp = min(h.temperature for h in hours)
    high_apparent = max(h.apparent_temperature for h in hours)
    if config.product.scale_using == "apparent_temperature":
        scale_temp = high_apparent
    else:
        scale_temp = high_temp
    # The "peak" weather code is the most severe hour by a simple rank: storm codes
    # first, then higher precipitation probability, then the numeric code.
    peak = max(
        hours,
        key=lambda h: (
            1 if h.weather_code in set(config.thresholds.nogo_weather_codes) else 0,
            h.precipitation_probability,
            h.weather_code,
        ),
    )
    return Verdict(
        decision=decision,
        reasons=reasons,
        hours=hours,
        high_temp=high_temp,
        low_temp=low_temp,
        high_apparent=high_apparent,
        max_precip_prob=max(h.precipitation_probability for h in hours),
        max_precip=max(h.precipitation for h in hours),
        total_precip=sum(h.precipitation for h in hours),
        max_wind=max(h.wind_speed for h in hours),
        max_gusts=max(h.wind_gusts for h in hours),
        peak_weather_code=peak.weather_code,
        suggested_count=scale_product_count(scale_temp, config.product, decision),
        scale_temp=scale_temp,
        icy_road=icy,
    )


# ---------------------------------------------------------------------------
# Report formatting
# ---------------------------------------------------------------------------

def _format_clock(hour: int) -> str:
    suffix = "AM" if hour < 12 or hour == 24 else "PM"
    display = hour % 12
    if display == 0:
        display = 12
    return f"{display}:00 {suffix}"


def format_report(report: Report) -> str:
    v = report.verdict
    loc = report.location
    units = report.units
    tz_name = report.timezone
    day = report.target_date.strftime(f"%A, %B {report.target_date.day}, %Y")
    coords = ""
    if loc.has_coordinates():
        lat = loc.latitude or 0.0
        lon = loc.longitude or 0.0
        lat_h = "N" if lat >= 0 else "S"
        lon_h = "E" if lon >= 0 else "W"
        coords = f" ({abs(lat):.2f}°{lat_h}, {abs(lon):.2f}°{lon_h})"

    start_label = _format_clock(report.market.start_hour)
    end_label = _format_clock(report.market.end_hour)

    lines = [
        f"Market Day Weather — {day}",
        f"Location: {loc.label()}{coords}",
        f"Market hours: {start_label} – {end_label} {tz_name}",
        f"Product: {report.product.name}",
        "",
        f"Verdict: {v.decision}",
        "",
        "Reasons:",
    ]
    for reason in v.reasons:
        lines.append(f"- {reason}")

    lines.extend(
        [
            "",
            "During market hours:",
            f"  High: {_fmt_temp(v.high_temp, units)} (feels like {_fmt_temp(v.high_apparent, units)})",
            f"  Low:  {_fmt_temp(v.low_temp, units)}",
            f"  Max rain chance: {_round_prob(v.max_precip_prob)}%",
            f"  Expected rainfall: {_fmt_precip(v.total_precip, units)} total, peak {_fmt_precip(v.max_precip, units)}/hr",
            f"  Peak wind: {_fmt_wind(v.max_wind, units)}, gusts {_fmt_wind(v.max_gusts, units)}",
            f"  Conditions: {wmo_label(v.peak_weather_code)}",
            f"  Icy-road risk (estimate, not an official road report): {v.icy_road.level} — {v.icy_road.reason}",
            "",
        ]
    )
    if v.decision == "NO-GO":
        lines.append(f"Suggested bring: 0 {report.product.name} — don't bring them today.")
    else:
        scale_name = "feels like" if report.product.scale_using == "apparent_temperature" else "high"
        lines.append(
            f"Suggested bring: {v.suggested_count} {report.product.name} "
            f"(scaled from {scale_name} {_fmt_temp(v.scale_temp, units)})."
        )
    lines.append("")
    lines.append("This is a decision aid, not a guarantee. Check the sky before you load the truck.")
    return "\n".join(lines) + "\n"


def report_to_json(report: Report) -> dict[str, Any]:
    v = report.verdict
    loc = report.location
    return {
        "date": report.target_date.isoformat(),
        "location": {
            "city": loc.city,
            "region": loc.region,
            "country": loc.country,
            "latitude": loc.latitude,
            "longitude": loc.longitude,
        },
        "timezone": report.timezone,
        "market_hours": {
            "start_hour": report.market.start_hour,
            "end_hour": report.market.end_hour,
        },
        "product": report.product.name,
        "verdict": v.decision,
        "reasons": v.reasons,
        "conditions": {
            "high_temperature": v.high_temp,
            "low_temperature": v.low_temp,
            "high_apparent_temperature": v.high_apparent,
            "max_precipitation_probability": v.max_precip_prob,
            "total_precipitation": v.total_precip,
            "max_precipitation": v.max_precip,
            "max_wind_speed": v.max_wind,
            "max_wind_gusts": v.max_gusts,
            "peak_weather_code": v.peak_weather_code,
            "peak_weather": wmo_label(v.peak_weather_code),
            "icy_road_risk": v.icy_road.level,
            "icy_road_reason": v.icy_road.reason,
            "icy_road_is_estimate": True,
        },
        "suggested_count": v.suggested_count,
        "hours": [
            {
                "time": hour.time.isoformat(),
                "temperature": hour.temperature,
                "apparent_temperature": hour.apparent_temperature,
                "precipitation_probability": hour.precipitation_probability,
                "precipitation": hour.precipitation,
                "rain": hour.rain,
                "showers": hour.showers,
                "snowfall": hour.snowfall,
                "freezing_rain_probability": hour.freezing_rain_probability,
                "wind_speed": hour.wind_speed,
                "wind_gusts": hour.wind_gusts,
                "weather_code": hour.weather_code,
            }
            for hour in v.hours
        ],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Print a go / caution / no-go morning report for a market vendor from the free Open-Meteo forecast."
    )
    parser.add_argument(
        "--config",
        default=str(Path(__file__).resolve().parent / "config.json"),
        help="Path to config.json (default: config.json next to this script).",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Market date as YYYY-MM-DD (default: today in the config timezone). Must fall within the forecast range.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print the report as JSON instead of plain text.",
    )
    return parser.parse_args(argv)


def parse_target_date(value: str | None, timezone: str) -> date:
    tz = ZoneInfo(timezone)
    if value is None:
        return datetime.now(tz).date()
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"date must be YYYY-MM-DD, got '{value}'") from exc
    return parsed


def build_report(config: Config, target: date, forecast: dict[str, Any]) -> Report:
    samples = parse_hourly(forecast, config.timezone)
    if samples:
        first = samples[0].time.date()
        last = samples[-1].time.date()
        if target < first or target > last:
            raise RuntimeError(
                f"Date {target.isoformat()} is outside the forecast range "
                f"({first.isoformat()} to {last.isoformat()})."
            )
    hours = select_market_hours(samples, target, config.market)
    if not hours:
        raise RuntimeError(
            f"No hourly forecast data for {target.isoformat()} between "
            f"{config.market.start_hour}:00 and {config.market.end_hour}:00. "
            "Pick a date inside the forecast range."
        )
    verdict = evaluate(hours, config, samples=samples)
    return Report(
        target_date=target,
        location=config.location,
        timezone=config.timezone,
        market=config.market,
        units=config.units,
        product=config.product,
        verdict=verdict,
    )


def run(argv: list[str] | None = None, fetcher=http_get_json) -> int:
    args = parse_args(argv)
    try:
        config = load_config(Path(args.config))
        target = parse_target_date(args.date, config.timezone)
        config.location = resolve_location(config.location, fetcher=fetcher)
        forecast = fetch_forecast(config.location, config.units, config.timezone, fetcher=fetcher)
        report = build_report(config, target, forecast)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        sys.stdout.write(json.dumps(report_to_json(report), indent=2) + "\n")
    else:
        sys.stdout.write(format_report(report))
    return 0


def main() -> None:
    sys.exit(run())


if __name__ == "__main__":
    main()
