# CEI-InOE

> **Data ingestion and analytics edge platform** — part of the [O-CEI](https://o-cei.eu/) project.

CEI-InOE collects energy consumption, environmental sensor data, weather forecasts, solar PV generation, and dairy production data from multiple external sources, runs ETL pipelines to validate and load data into a PostgreSQL data warehouse, and exposes the results through a REST API.

---

## Architecture

| Service | Description |
|---------|-------------|
| **`ingestor/`** | Pulls from external APIs (Tago.io, Airbeld, FusionSolar, Open-Meteo) and watches `/data/incoming` for CSV/XLSX files, including Delaval dairy exports; runs concurrent ETL pipelines via a thread worker pool |
| **`api/`** | Read-only FastAPI service; all endpoints protected with `X-API-Key` |
| **`shared/`** | Editable Python package with SQLAlchemy models and Pydantic v2 schemas shared by both services |
| **`alembic/`** | Database migrations |

---

## Getting Started

### Prerequisites

- Docker & Docker Compose
- Python 3.11+ (local dev only)
- PostgreSQL 16 (provided via Docker)

### Run with Docker (recommended)

```bash
# Copy and configure environment
cp .env.example .env
# Edit .env with your API credentials

# Start all services
docker-compose -f docker-compose.new.yaml up -d
```

Services started:
| Service | Port |
|---------|------|
| PostgreSQL | 5432 |
| API | 8000 |
| Grafana | 3000 |

### Local Development

```bash
# 1. Install the shared package (required by both services)
pip install -e ./shared

# 2. Run the API
cd api
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 3. Run the Ingestor (separate terminal)
cd ingestor
pip install -r requirements.txt
python app/main.py
```

### Database Migrations

```bash
# Apply all pending migrations
alembic upgrade head

# Generate a migration after changing shared/src/shared/models.py
alembic revision --autogenerate -m "short_description"

# Roll back one step
alembic downgrade -1
```

---

## API

Base URL: `http://localhost:8000`

Authentication: `X-API-Key: <API_KEY>` header on all `/api/v1/*` routes.

| Endpoint | Description |
|----------|-------------|
| `GET /health` | Service health (public) |
| `GET /ready` | Readiness probe (public) |
| `GET /api/v1/energy/hourly` | Hourly energy consumption |
| `GET /api/v1/energy/site-hourly` | Hourly consumption and meter coverage for one site |
| `GET /api/v1/energy/site-daily` | Daily consumption and meter-hour coverage for one site |
| `GET /api/v1/energy/meter-comparison` | Consumption by meter over shared hours in a site and date range |
| `GET /api/v1/energy/peak-hours-by-weekday` | Most frequent daily peak hours by weekday across the selected meters |
| `GET /api/v1/energy/consumption-trends` | Monthly or seasonal consumption totals and daily averages for complete site days |
| `GET /api/v1/energy/herd-production` | Daily pairs of site energy consumption and estimated herd milk production |
| `GET /api/v1/energy/daily` | Daily energy consumption aggregated from hourly readings for online datasources |
| `GET /api/v1/energy/daily.csv` | CSV of the same Cyprus hourly-slot daily rows, including missing days. Supply `site_id`, inclusive `start_date` and `end_date` (up to 366 days), and optionally repeat `datasource_id` to select meters. Restricted callers receive only their permitted meters at that site. Null values are empty CSV cells. |
| `GET /api/v1/energy/latest` | Latest energy reading |
| `GET /api/v1/energy/stats` | Energy data statistics |
| `GET /api/v1/environmental/hourly` | Environmental sensor readings |
| `GET /api/v1/environmental/daily` | Daily temperature, humidity and THI for one sensor |
| `GET /api/v1/environmental/latest` | Latest environmental reading |
| `GET /api/v1/environmental/stats` | Environmental statistics |
| `GET /api/v1/forecast/latest` | Latest forecast run as hourly forecast slots |
| `GET /api/v1/forecast/history` | Forecast records filtered by valid-time window |
| `GET /api/v1/solar/daily` | Daily PV readings including `net_grid_exchange_kwh` (import minus export). Either missing reading leaves the exchange null. |
| `GET /api/v1/solar/period-summary` | Five independent kWh totals with day counts for one permitted PV source. Overview shares use paired readings; the Solar breakdowns require complete, balanced components. |
| `GET /api/v1/dairy/daily` | Daily dairy production records with estimated herd output. `estimated_herd_kg` multiplies daily kg per cow by the animal count for that record. Missing or invalid inputs yield null. A valid zero yields 0. |
| `GET /api/v1/dairy/latest` | Latest dairy production record |
| `GET /api/v1/dairy/yield-vs-thi` | Milk yield per cow paired with daily mean THI, including THI coverage and Pearson r |
| `GET /api/v1/dairy/monthly-yield` | Twelve monthly averages per cow, estimated herd totals and day counts for one dairy source |
| `GET /api/v1/dairy/period-summary` | Mean daily yield per cow, estimated herd total and day counts for one dairy source and the selected period |
| `GET /api/v1/dairy/stats` | Dairy statistics |
| `GET /api/v1/datasources` | List datasources (devices, files, APIs) |
| `GET /api/v1/datasources/{id}` | Datasource by ID |
| `GET /api/v1/batches` | List ingestion batches |
| `GET /api/v1/batches/{batch_id}` | Batch by UUID |

Interactive docs: **http://localhost:8000/docs** (Swagger UI)

For site-hourly energy, supply `site_id`, `start_date` and `end_date` (inclusive
Cyprus dates, up to 366 days). The response contains elapsed hour slots newest
first, with offset-aware timestamps that distinguish the repeated autumn hour.
All energy meters visible to the caller at this site count toward `expected_meters`,
including offline meters. Site reports use the hourly fact's `datasource_id`.
Only legacy readings with a null `datasource_id` use the meter from the ingest
batch. Duplicate readings for one meter and hour count once, using the latest
ingestion. Repeat the optional `datasource_id` parameter to narrow
the selection, for example to the meters authorized for a dashboard user.
`energy_kwh` sums the available on-the-hour readings, including measured zeroes.
It is null when `observed_meters` is zero. Use hours with
`observed_meters == expected_meters` for full-site comparisons and peak hourly consumption.
A site with no accessible energy meters returns an empty page.

For `energy/site-daily`, use the same site, date range and optional meter IDs.
Each row represents one Cyprus calendar day. `energy_kwh` is the sum of recorded
meter-hours, or null if none were recorded. `expected_meter_hours` is the number
of accessible meters times the length of that day (23, 24 or 25 hours), including
for the current day. For complete-day trends, include only rows where
`observed_meter_hours == expected_meter_hours`. A fully measured zero counts.

For `energy/meter-comparison`, use the same site, dates and optional meter IDs.
An hour counts toward `shared_hours` only when every selected energy meter has
a finite, non-negative reading for it. `expected_hours` counts all hours between
the two Cyprus day boundaries. Each entry in `meters` gives its `datasource_id`
and `energy_kwh` summed over the shared hours. If none are shared, the totals
are null. A measured zero is retained. An empty meter selection returns an empty list.

`energy/peak-hours-by-weekday` accepts the same site, dates and optional meter IDs.
`daily` gives complete and expected hours for each Cyprus date. A complete hour
requires a finite reading from every selected meter. Only complete days have a
`peak_kwh`. Constant days retain their measured maximum and have no distinct
`peak_hours`. Each tied local hour counts once per day, including the repeated
autumn hour. `points` lists all most frequent hours per ISO weekday (Monday = 1),
with their occurrence `count` and the number of non-constant complete `days`
on that weekday. `complete_days` includes the days counted in `flat_days`.

`energy/consumption-trends` accepts the same site, dates and optional meter IDs.
Use `interval=monthly` (default) or `seasonal` (seasons start in March, June,
September and December). Each bucket gives its calendar `bucket_start` and the
first and last dates within the selection. `expected_days` counts all selected
dates in the bucket. `complete_days` counts dates with finite consumption and
full meter-hour coverage. `total_kwh` and `average_daily_kwh` cover only these
complete days. Both are null when there are none. A fully measured zero counts
towards the average. A site with no accessible energy meters returns no buckets.

`energy/herd-production` accepts the same site, dates and optional meter IDs, plus
`dairy_datasource_id` for one accessible dairy source at that site. Each point
pairs a fully measured Cyprus energy day with its `estimated_herd_kg`, including
measured zeroes. Excluded days report complete and expected hours and whether a
herd estimate exists. `paired_days` counts points over the `expected_days` in the
selected period. Pearson `r` is null for fewer than three pairs or a constant series.

`dairy/period-summary` takes `site_id`, `datasource_id`, `start_date` and `end_date`
(1–366 Cyprus calendar days, inclusive). `average_kg_per_cow` averages the recorded
daily yields across `observed_days`. `estimated_herd_kg` sums daily herd estimates
across `herd_days`. Both counts use the same `expected_days` denominator.
A measure with no valid days returns null. A recorded zero counts as a reading.

`dairy/monthly-yield` accepts `site_id`, `datasource_id` and an inclusive
`end_date` in Cyprus. It returns twelve calendar months in chronological order.
Each month gives the average recorded daily kg per cow (`observed_days`) and
the sum of daily herd estimates (`herd_days`). A measured zero counts towards
coverage. Empty months return null values and zero counts. `expected_days`
counts calendar days through the requested end date.

`dairy/yield-vs-thi` accepts `site_id`, `dairy_datasource_id`,
`environmental_datasource_id`, `start_date` and `end_date` (1–366 Cyprus calendar
days, inclusive). Each point pairs the recorded kg per cow with the same day's
mean THI from `environmental/daily`. Both values must be present. Days with
partial THI coverage count towards `paired_days` and are counted separately in
`partial_thi_days`. Pearson `r` uses the unrounded pairs and the same three-pair rule.

The daily energy endpoint returns datasource/day aggregates, including missing
days, rather than stored daily records. It accepts inclusive date ranges of at
most 366 days and an optional `datasource_id`. The reporting timezone defaults
to `UTC`. Pass `timezone=Europe/Nicosia` for Cyprus calendar days.
`observed_hours` counts distinct hours with readings and `expected_hours` is
the length of the reporting day (23, 24 or 25 hours in Cyprus). These counts
determine `quality` and `coverage_percent`.

The PostgreSQL view `reporting.v_energy_daily` groups elapsed, on-the-hour UTC
facts by `site_id`, `datasource_id` and Cyprus `local_date`. It follows the
daily endpoint's online energy meter selection. Each row gives `energy_kwh`,
`observed_hours`, `expected_hours`, peak kWh with the first peak time and tie
count, and the latest kWh and timestamp. Only finite readings contribute,
including measured zeroes. A meter-day with no qualifying reading has no row.
`energy/daily` reads this view when `timezone=Europe/Nicosia`,
`hourly_slots_only=true` and the selected meters belong to a site. It joins
the permitted meters and calendar dates to include missing days with null kWh,
zero observed hours and the full local day's expected hours. Apply the Alembic
migrations before starting this version of the API.

Energy ingestion accepts hourly readings only. Stop legacy daily imports before
upgrading. The migration refuses to drop a nonempty `fact_energy_daily` table.
If it stops, back up and reconcile those rows against hourly readings first.
The superuser `energy/stats` daily counts cover distinct UTC meter-days with
finite readings across all meters, including offline meters.

Each day also reports the highest hourly reading (`peak_hourly_kwh`), its
first occurrence (`first_peak_ts`), and the number of hours tied at that value
(`peak_hour_count`). The latest hourly reading is returned as `latest_hourly_kwh`
and `latest_hour_ts`. These fields use readings on the hour up to the time of
the request. Without a qualifying reading, values and timestamps are null and
the tie count is zero. Daily totals and coverage include off-hour records by
default. Pass `hourly_slots_only=true` to apply the same elapsed-hour rule to
totals and coverage.

The daily environmental endpoint takes a required `datasource_id` and an inclusive
`start_date` and `end_date` of up to 366 days. It returns Cyprus calendar days
newest first. Each metric (temperature in °C, relative humidity in %) has its own
mean, sample count, minimum, maximum, and latest non-null value and timestamp.
Across days, weight each daily mean by its metric's sample count. A day without
readings contributes zero samples and has null statistics for that metric.
For each reading with both values and humidity in [0, 100], Pericoli THI is
`0.8 × T + (RH / 100) × (T − 14.4) + 46.4`. The daily THI is the mean of those
results. Each mean has its own sample count. Missing values have a null mean and
zero samples. `temperature_observed_hours` counts distinct hours with a temperature
reading. `thi_observed_hours` counts distinct hours with at least one valid
pair. `expected_hours` is the length of the local day (23, 24 or 25 hours).

`reporting.v_env_thi_hourly` exposes one row per timestamp and environmental
datasource, including historical readings from sensors currently offline.
It retains the recorded temperature and humidity. `thi` is null when the
temperature is missing or non-finite, or humidity is missing or outside
[0, 100]. `local_date` is the Cyprus calendar date. `hour_start` is the
absolute start of the UTC hour. Use `avg(thi)` across readings for the daily
mean and count distinct `hour_start` values with a THI for hourly coverage.

`environmental/daily` reads `reporting.v_env_daily`, grouped by site, sensor
and Cyprus date. Use `SUM(temperature_sum) / NULLIF(SUM(temperature_count), 0)`
for a period mean and the corresponding fields for humidity or THI.
Each metric has its own sample count and observed hours. Multiple humidity
readings in one elapsed hour all contribute to the mean, while
`humidity_observed_hours` counts that hour once. The API fills missing calendar dates with null
sums and means, zero counts and the expected length of that Cyprus day.

---

## Configuration

Copy `.env.example` to `.env` and fill in values. Key variables:

| Variable | Service | Description |
|----------|---------|-------------|
| `DATABASE_URL` | API | PostgreSQL DSN (`postgresql://user:pass@host:5432/db`) |
| `DB_DSN` | Ingestor | PostgreSQL DSN |
| `API_KEY` | API | `X-API-Key` value for all data endpoints |
| `TAGO_ENABLED` | Ingestor | Enable/disable Tago.io connector (`true`/`false`) |
| `AIRBELD_EMAIL` | Ingestor | Airbeld account email |
| `AIRBELD_PASSWORD` | Ingestor | Airbeld account password |
| `AIRBELD_API_URL` | Ingestor | Airbeld base URL |
| `FUSIONSOLAR_ENABLED` | Ingestor | Enable/disable FusionSolar connector |
| `FUSIONSOLAR_USER` | Ingestor | FusionSolar username |
| `FUSIONSOLAR_SYSTEM_CODE` | Ingestor | FusionSolar system code |
| `OPEN_METEO_ENABLED` | Ingestor | Enable/disable Open-Meteo weather forecast connector |
| `NUM_WORKERS` | Ingestor | Worker thread count (default: `2`) |
| `CORS_ORIGINS` | API | Comma-separated allowed CORS origins |

> ⚠️ Never commit `.env` to version control. Use `.env.example` as the template.

---

## Documentation

You can find more details documentation on the project [wiki](https://github.com/fedjo/CEI-InOE/wiki).

---

## License

This project is developed as part of the [O-CEI](https://o-cei.eu/) project and is licences under [EUPL](https://eupl.eu/).
