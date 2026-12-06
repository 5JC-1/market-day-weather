# market-day-weather

A small morning report for farmers-market vendors. It pulls the free [Open-Meteo](https://open-meteo.com/) hourly forecast (no API key) for your market hours and prints a plain-text **GO**, **CAUTION**, or **NO-GO**, the reasons, expected rainfall during market hours, an icy-road risk estimate for the morning drive, and a suggested product count.

The default setup is frozen fruit pops at a market in Sioux Falls, South Dakota. Every rule, hour, location, and product setting lives in one `config.json`, so another vendor can reuse the same script as a template — a coffee cart, a food truck, a garden stand — by editing that file.

This is a decision aid, not a guarantee. Check the sky before you load the truck.

## Quick start

Python 3.9+ is enough. There is nothing to install: the script uses only the standard library.

```bash
python3 market_day_weather.py
```

Useful flags:

```bash
python3 market_day_weather.py --date 2026-12-06
python3 market_day_weather.py --config config.json
python3 market_day_weather.py --json
```

`--date` must be `YYYY-MM-DD` and fall within Open-Meteo's forecast range (up to 16 days). If you omit it, the script uses today in the timezone from `config.json`.

Run the tests (they use fixture data only and never touch the network):

```bash
python3 test_market_day_weather.py
```

## Sample output

```
Market Day Weather — Saturday, July 11, 2026
Location: Sioux Falls, SD, US (43.54°N, 96.73°W)
Market hours: 8:00 AM – 1:00 PM America/Chicago
Product: fruit pops

Verdict: CAUTION

Reasons:
- Rain chance reaches 45% (caution at 40% or higher).

During market hours:
  High: 82°F (feels like 84°F)
  Low:  74°F
  Max rain chance: 45%
  Expected rainfall: 0.12 in total, peak 0.06 in/hr
  Peak wind: 9 mph, gusts 14 mph
  Conditions: partly cloudy
  Icy-road risk (estimate, not an official road report): Low — Temps stay above freezing (low 74°F) and no ice pattern shows up in the overnight forecast.

Suggested bring: 104 fruit pops (scaled from feels like 84°F).

This is a decision aid, not a guarantee. Check the sky before you load the truck.
```

On a no-go day the last line is `Suggested bring: 0 fruit pops — don't bring them today.`

## How the verdict works

The script looks at every hourly forecast slot in the market window and uses the **worst hour** (highest rain chance, strongest wind, a storm code, the day's high for the cold check).

| Verdict | When it fires (all thresholds are in `config.json`) |
| --- | --- |
| **NO-GO** | The high stays below `nogo_max_temperature`, or a thunderstorm weather code (`95`, `96`, or `99` by default) appears, or rain chance reaches `nogo_precipitation_probability` (default 70%), or total or peak hourly rainfall reaches its no-go amount, or icy-road risk is High *and* `icy_road.high_is_nogo` is true. |
| **CAUTION** | Sustained wind or gusts reach their caution thresholds, rain chance reaches `caution_precipitation_probability` (default 40%), total or peak hourly rainfall reaches its caution amount, icy-road risk is Moderate or High (High is caution by default), the high is below the go temperature, or it is warm but not quite dry enough for a clear go. |
| **GO** | The high is at or above `go_min_temperature` and rain chance stays at or below `go_max_precipitation_probability`, with no wind, storm, rain-amount, or icy-road flags. |

Every triggered reason is listed in plain words. NO-GO always wins over CAUTION, and CAUTION wins over GO.

Product count is scaled from the peak feels-like temperature (or the plain high, if you change `scale_using`) using the temperature bands in the config. On a NO-GO the count is always **0** and the report says not to bring the product.

Market hours use a half-open window: `start_hour` 8 and `end_hour` 13 means 8:00 AM through 12:59 PM, i.e. a market that runs 8:00 AM to 1:00 PM.

## Customize `config.json`

Everything lives in this one file.

### Location

You can set coordinates, a city name, or both.

- If `latitude` and `longitude` are present, they are used as-is. The default is Sioux Falls, SD (`43.5446`, `-96.7311`).
- If you leave the coordinates out and set `city`, the script looks the place up with Open-Meteo's free geocoding API. `region` (state or province) and `country` are optional and help pick the right match — for example `Austin` plus `region` `TX` prefers Austin, Texas over Austin, Indiana.

When you change cities, also change `timezone` to the local IANA name (`America/Chicago`, `America/New_York`, `Europe/London`, and so on). Units stay whatever you set.

### Market hours, date, and units

- `market.start_hour` / `market.end_hour` — local hours, 24-hour clock, end exclusive.
- `units.temperature` — `fahrenheit` or `celsius`.
- `units.wind` — `mph` or `kmh`.
- `units.precipitation` — `inch` or `mm`. If omitted, the script uses `inch` with Fahrenheit and `mm` with Celsius. Rainfall thresholds are in this same unit; change the numbers when you change the unit. The script does not convert them for you.
- `timezone` — used for "today" and for asking Open-Meteo for local hours.

### Product and quantity bands

- `product.name` — what the report calls your goods (`fruit pops`, `coffee drinks`, `plant starts`, …).
- `base_count`, `min_count`, `max_count` — the count is `round(base_count * multiplier)`, then clamped to min/max, except on NO-GO (always 0).
- `scale_using` — `apparent_temperature` (feels like) or `temperature`.
- `bands` — first matching band wins. `up_to` is inclusive; use `null` for the catch-all hottest band.

```json
"bands": [
  {"up_to": 55, "multiplier": 0.4},
  {"up_to": 65, "multiplier": 0.7},
  {"up_to": 75, "multiplier": 1.0},
  {"up_to": 85, "multiplier": 1.3},
  {"up_to": 95, "multiplier": 1.6},
  {"up_to": null, "multiplier": 1.9}
]
```

### Thresholds

```json
"thresholds": {
  "go_min_temperature": 70,
  "go_max_precipitation_probability": 20,
  "caution_wind_speed": 15,
  "caution_wind_gusts": 25,
  "caution_precipitation_probability": 40,
  "nogo_max_temperature": 50,
  "nogo_precipitation_probability": 70,
  "nogo_weather_codes": [95, 96, 99],
  "caution_total_precipitation": 0.10,
  "nogo_total_precipitation": 0.30,
  "caution_peak_hourly_precipitation": 0.10,
  "nogo_peak_hourly_precipitation": 0.25,
  "icy_road": {
    "lookback_hours": 12,
    "freezing_temperature": 32,
    "near_freezing_offset": 3,
    "moderate_wet_freeze_precip": 0.01,
    "high_wet_freeze_precip": 0.05,
    "high_is_nogo": false
  }
}
```

Temperatures are in your configured unit. Wind thresholds use your configured wind unit. Precipitation probability is a percent. Rainfall amounts (`caution_total_precipitation`, `nogo_total_precipitation`, `caution_peak_hourly_precipitation`, `nogo_peak_hourly_precipitation`, and the icy-road precip cutoffs) use `units.precipitation`. Weather codes are WMO codes from Open-Meteo; 95 / 96 / 99 are thunderstorms (plain, slight hail, heavy hail).

### Rain amounts

The report always shows **expected total rainfall** over the market window and the **peak hourly amount**, in inches or millimeters as configured. Those same totals and peaks feed the go / caution / no-go rules:

- Default caution: 0.10 in total, or a 0.10 in/hr peak (about 2.5 mm).
- Default no-go: 0.30 in total, or a 0.25 in/hr peak (about 7.6 mm / 6.4 mm).

The totals come from Open-Meteo's hourly `precipitation` field (rain + showers + snow water equivalent). If you switch `units.precipitation` to `mm`, set the four amount thresholds in millimeters too.

### Icy-road risk

The script also estimates **Low / Moderate / High** icy-road risk for the morning drive. It looks at the `lookback_hours` before market start through the start hour itself (12 hours by default, so 8:00 PM through 8:00 AM for an 8:00 AM market). It uses temperature, precipitation, rain, showers, snowfall, and freezing-rain or freezing-drizzle weather codes (56, 57, 66, 67). A High or Moderate result is listed as a reason and becomes a **CAUTION** by default. Set `icy_road.high_is_nogo` to `true` if a High estimate should cancel the day.

This is an estimate from the hourly forecast, **not an official road report**. Check local road conditions and treated-road status before you drive.

Default cutoffs (Fahrenheit and inches, matching the Sioux Falls config):

- `freezing_temperature`: 32 (°F; use 0 if you switch to Celsius).
- `near_freezing_offset`: 3 (°F; use 2 with Celsius).
- `moderate_wet_freeze_precip`: 0.01 in of precipitation at or below freezing, or a light rain-then-refreeze pattern.
- `high_wet_freeze_precip`: 0.05 in at or below freezing, a stronger refreeze, or any freezing rain / freezing drizzle in the lookback window.

If the forecast does not include enough overnight hours, the estimate is Low and the reason says so. The fetch asks Open-Meteo for the previous day (`past_days=1`) so a morning run can still see last night's hours.

## Reuse it as a template

Copy the repo, edit `config.json`, and run the same command. Some starting points:

- **Coffee cart.** Keep the same hours. Lower `go_min_temperature` (cool mornings still sell coffee). Raise the cold no-go only if you truly will not set up. Scale bands can be flatter, or even inverted if you sell more on cold days — put a higher multiplier on the lower `up_to` bands.
- **Food truck.** Longer `start_hour` / `end_hour`. Tighter wind and rain thresholds if you have a canopy or a line outside. Change `product.name` and the counts to match a typical prep batch.
- **Garden stand.** Plants care about wind, heat, and storms more than a mid-70s "go" for frozen pops. Drop `go_min_temperature`, keep the storm no-go, and tighten `caution_wind_gusts`.

No API keys, no accounts, and no personal data belong in this project. Do not put secrets in `config.json`.

## Optional morning cron

To print a report at 6:30 AM on market days (example: Saturdays) in the account's local time:

```cron
30 6 * * 6  /usr/bin/python3 /path/to/market-day-weather/market_day_weather.py >> /path/to/market-day-weather/report.log 2>&1
```

Redirect or pipe the output however you like (mail, a text file, a printer). This project does not send alerts and has no dashboard.

## Data and credit

Hourly forecast and geocoding come from [Open-Meteo](https://open-meteo.com/), used here under the [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/) license. Please keep this attribution if you share or build on the project.

Variables requested: `temperature_2m`, `apparent_temperature`, `precipitation_probability`, `precipitation`, `rain`, `showers`, `snowfall`, `wind_speed_10m`, `wind_gusts_10m`, and `weather_code`. The request also sets `precipitation_unit` and `past_days=1` so rainfall is in the configured unit and last night's hours are available for the icy-road estimate.

If the network is down, the script prints a short error and exits; it does not crash with a stack trace for ordinary connection failures.

## License

MIT. Copyright (c) 2026 5JC-1. See [LICENSE](LICENSE).
