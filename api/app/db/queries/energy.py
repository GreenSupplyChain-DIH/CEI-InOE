"""Energy queries."""

from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from sqlalchemy import RowMapping, bindparam, func, text
from sqlalchemy.orm import Session

from app.db.queries.correlations import pearson_r
from shared import (
    FactEnergyHourly, IngestBatch, SiteEnergyHourRead, SiteEnergyDayRead,
    EnergyMeterComparisonRead, MeterEnergyTotalRead, EnergyConsumptionTrendsRead, EnergyTrendBucketRead, EnergyTrendInterval,
    PeakHoursByWeekdayRead, SitePeakDayRead, WeekdayPeakHourRead,
    DairyProduction, Datasource, HerdEnergyReportRead, HerdEnergyPairRead, ExcludedHerdEnergyDayRead,
)


def get_hourly(
    db: Session,
    start_date: date,
    end_date: date,
    datasource_id: int | None = None,
    page: int = 1,
    page_size: int = 100
) -> tuple[list[FactEnergyHourly], int]:
    """
    Get hourly energy records with optional filters.
    
    Returns:
        Tuple of (records, total_count)
    """
    # Convert dates to datetime for comparison
    start_dt = datetime.combine(start_date, datetime.min.time())
    end_dt = datetime.combine(end_date, datetime.max.time())
    
    query = db.query(FactEnergyHourly).filter(
        FactEnergyHourly.ts >= start_dt,
        FactEnergyHourly.ts <= end_dt
    )
    
    if datasource_id:
        query = query.join(
            IngestBatch, FactEnergyHourly.source_batch_id == IngestBatch.batch_id
        ).filter(IngestBatch.datasource_id == datasource_id)
    
    total = query.count()
    
    records = query.order_by(FactEnergyHourly.ts.desc()) \
        .offset((page - 1) * page_size) \
        .limit(page_size) \
        .all()
    
    return records, total


# Site energy reports use the same elapsed hour slots and the same winning meter reading.
_SITE_READINGS_SQL = """
    readings AS (
        SELECT DISTINCT ON (p.ts, m.id) p.ts, m.id,
               CASE WHEN h.energy_kwh > '-Infinity'::double precision AND h.energy_kwh < 'Infinity'::double precision
                    THEN h.energy_kwh END AS energy_kwh
        FROM slots AS p CROSS JOIN meters AS m
        JOIN fact_energy_hourly AS h ON h.ts = (p.ts AT TIME ZONE m.zone)
            AND (h.ts AT TIME ZONE m.zone) = p.ts
            AND (
                h.datasource_id = m.id
                OR (h.datasource_id IS NULL AND EXISTS (
                    SELECT 1 FROM ingest_batch AS b
                    WHERE b.batch_id = h.source_batch_id AND b.datasource_id = m.id
                ))
            )
        ORDER BY p.ts, m.id, h.ingested_at DESC NULLS LAST, h.energy_id DESC
    )
"""


_CALENDAR_BOUNDS_SQL = """
    days AS (
        SELECT CAST(:start_date AS date) + n AS day
        FROM generate_series(0, CAST(:end_date AS date) - CAST(:start_date AS date)) AS dates(n)
        {day_filter}
    ), day_bounds AS (
        SELECT day, day::timestamp AT TIME ZONE 'Europe/Nicosia' AS start_ts,
               (day + 1)::timestamp AT TIME ZONE 'Europe/Nicosia' AS end_ts
        FROM days
    )
"""

_SITE_DAY_BOUNDS_SQL = _CALENDAR_BOUNDS_SQL.format(day_filter="WHERE EXISTS (SELECT 1 FROM meters)")

_COMPLETE_SITE_HOURS_SQL = f"""
    slots AS (
        SELECT ts FROM day_bounds CROSS JOIN LATERAL generate_series(
            start_ts, least(end_ts - interval '1 hour', CURRENT_TIMESTAMP), interval '1 hour'
        ) AS hours(ts)
    ), {_SITE_READINGS_SQL}, hourly AS (
        SELECT ts AT TIME ZONE 'Europe/Nicosia' AS local_ts, sum(energy_kwh) AS kwh
        FROM readings GROUP BY ts
        HAVING count(energy_kwh) = (SELECT count(*) FROM meters)
    )
"""


_SITE_DAILY_TOTALS_SQL = f"""
    slots AS (
        SELECT ts FROM bounds CROSS JOIN LATERAL generate_series(
            start_ts, least(end_ts - interval '1 hour', CURRENT_TIMESTAMP), interval '1 hour'
        ) AS hours(ts)
    ), {_SITE_READINGS_SQL}, daily AS (
        SELECT (ts AT TIME ZONE 'Europe/Nicosia')::date AS day, sum(energy_kwh) AS energy_kwh,
               count(energy_kwh) AS observed_meter_hours
        FROM readings GROUP BY 1
    ), day_totals AS (
        SELECT b.day, d.energy_kwh, coalesce(d.observed_meter_hours, 0) AS observed_meter_hours,
               (SELECT count(*) FROM meters) * CAST(extract(epoch FROM b.end_ts - b.start_ts) / 3600 AS int)
                   AS expected_meter_hours
        FROM bounds AS b LEFT JOIN daily AS d USING (day)
    )
"""


def _site_energy_rows(
    db: Session,
    site_id: int,
    start_date: date,
    end_date: date,
    datasource_ids: list[int] | None,
    report_sql: str,
    **pagination: int,
) -> Sequence[RowMapping]:
    meter_filter = "AND id IN :datasource_ids" if datasource_ids is not None else ""
    query = text(f"""
        WITH meters AS (
            SELECT id, coalesce(timezone, 'UTC') AS zone
            FROM datasource
            WHERE site_id = :site_id AND data_type = 'energy' {meter_filter}
        ), {report_sql}
    """)
    params = {"site_id": site_id, "start_date": start_date, "end_date": end_date, **pagination}
    if datasource_ids is not None:
        query = query.bindparams(bindparam("datasource_ids", expanding=True))
        params["datasource_ids"] = datasource_ids
    return db.execute(query, params).mappings().all()


def _site_energy_page(
    db: Session,
    site_id: int,
    start_date: date,
    end_date: date,
    datasource_ids: list[int] | None,
    page: int,
    page_size: int,
    report_sql: str,
) -> tuple[list[RowMapping], int]:
    if datasource_ids == []:
        return [], 0
    rows = _site_energy_rows(db, site_id, start_date, end_date, datasource_ids, report_sql,
                             page_size=page_size, offset=(page - 1) * page_size)
    return [row for row in rows if row["ts"] is not None], rows[0]["total"]


def get_site_hourly(
    db: Session,
    site_id: int,
    start_date: date,
    end_date: date,
    datasource_ids: list[int] | None = None,
    page: int = 1,
    page_size: int = 100,
) -> tuple[list[SiteEnergyHourRead], int]:
    """Sum the accessible meters on each elapsed Cyprus clock hour."""
    report_sql = f"""
        hours AS (
            SELECT ts FROM generate_series(
                CAST(:start_date AS timestamp) AT TIME ZONE 'Europe/Nicosia',
                least(((CAST(:end_date AS date) + 1)::timestamp AT TIME ZONE 'Europe/Nicosia')
                      - interval '1 hour', CURRENT_TIMESTAMP),
                interval '1 hour'
            ) AS hours(ts)
            WHERE EXISTS (SELECT 1 FROM meters)
        ), slots AS (
            SELECT ts FROM hours ORDER BY ts DESC LIMIT :page_size OFFSET :offset
        ), {_SITE_READINGS_SQL}
        SELECT p.ts, sum(r.energy_kwh) AS energy_kwh, count(r.energy_kwh) AS observed_meters,
               (SELECT count(*) FROM meters) AS expected_meters, totals.total
        FROM (SELECT count(*) AS total FROM hours) AS totals
        LEFT JOIN slots AS p ON true
        LEFT JOIN readings AS r ON r.ts = p.ts
        GROUP BY totals.total, p.ts
        ORDER BY p.ts DESC
    """
    rows, total = _site_energy_page(db, site_id, start_date, end_date, datasource_ids, page, page_size, report_sql)
    return [SiteEnergyHourRead.model_validate(row) for row in rows], total


def get_site_daily(
    db: Session,
    site_id: int,
    start_date: date,
    end_date: date,
    datasource_ids: list[int] | None = None,
    page: int = 1,
    page_size: int = 100,
) -> tuple[list[SiteEnergyDayRead], int]:
    """Sum observed meter-hours within each Cyprus day, including partially measured days."""
    report_sql = f"""
        {_SITE_DAY_BOUNDS_SQL}, bounds AS (
            SELECT * FROM day_bounds ORDER BY day DESC LIMIT :page_size OFFSET :offset
        ), {_SITE_DAILY_TOTALS_SQL}
        SELECT d.day AS ts, d.energy_kwh, d.observed_meter_hours, d.expected_meter_hours, totals.total
        FROM (SELECT count(*) AS total FROM days) AS totals
        LEFT JOIN day_totals AS d ON true
        ORDER BY d.day DESC
    """
    rows, total = _site_energy_page(db, site_id, start_date, end_date, datasource_ids, page, page_size, report_sql)
    return [SiteEnergyDayRead.model_validate(row) for row in rows], total


def get_consumption_trends(
    db: Session,
    site_id: int,
    start_date: date,
    end_date: date,
    interval: EnergyTrendInterval,
    datasource_ids: list[int] | None = None,
) -> EnergyConsumptionTrendsRead:
    """Group complete site days by calendar month or meteorological season."""
    bucket_start = "date_trunc('month', day::timestamp)::date"
    if interval == "seasonal":
        # Shift December into Q1 so winter spans the year boundary.
        bucket_start = "(date_trunc('quarter', day::timestamp + interval '1 month') - interval '1 month')::date"
    report_sql = f"""
        {_SITE_DAY_BOUNDS_SQL}, bounds AS (SELECT * FROM day_bounds), {_SITE_DAILY_TOTALS_SQL}, trend_days AS (
            SELECT day, {bucket_start} AS bucket_start,
                   CASE WHEN observed_meter_hours = expected_meter_hours
                          AND energy_kwh > '-Infinity'::double precision AND energy_kwh < 'Infinity'::double precision
                        THEN energy_kwh END AS complete_kwh
            FROM day_totals
        )
        SELECT bucket_start, min(day) AS first_date, max(day) AS last_date, count(*) AS expected_days,
               count(complete_kwh) AS complete_days, sum(complete_kwh) AS total_kwh, avg(complete_kwh) AS average_daily_kwh
        FROM trend_days GROUP BY bucket_start ORDER BY bucket_start
    """
    rows = _site_energy_rows(db, site_id, start_date, end_date, datasource_ids, report_sql)
    buckets = [EnergyTrendBucketRead.model_validate(row) for row in rows]
    return EnergyConsumptionTrendsRead(
        interval=interval, buckets=buckets,
        complete_days=sum(bucket.complete_days for bucket in buckets),
        expected_days=sum(bucket.expected_days for bucket in buckets),
    )


def get_meter_comparison(
    db: Session,
    site_id: int,
    start_date: date,
    end_date: date,
    datasource_ids: list[int] | None = None,
) -> EnergyMeterComparisonRead:
    """Compare permitted meters using only hours with a valid reading from every meter."""
    report_sql = f"""
        bounds AS (
            SELECT CAST(:start_date AS timestamp) AT TIME ZONE 'Europe/Nicosia' AS start_ts,
                   (CAST(:end_date AS date) + 1)::timestamp AT TIME ZONE 'Europe/Nicosia' AS end_ts
        ), slots AS (
            SELECT ts FROM bounds CROSS JOIN LATERAL generate_series(
                start_ts, least(end_ts - interval '1 hour', CURRENT_TIMESTAMP), interval '1 hour'
            ) AS hours(ts)
        ), {_SITE_READINGS_SQL}, shared_hours AS (
            SELECT ts FROM readings
            WHERE energy_kwh >= 0
            GROUP BY ts HAVING count(*) = (SELECT count(*) FROM meters)
        ), meter_totals AS (
            SELECT id, sum(energy_kwh) AS energy_kwh
            FROM readings JOIN shared_hours USING (ts) GROUP BY id
        )
        SELECT m.id AS datasource_id, t.energy_kwh, (SELECT count(*) FROM shared_hours) AS shared_hours,
               CAST(extract(epoch FROM b.end_ts - b.start_ts) / 3600 AS int) AS expected_hours
        FROM bounds AS b LEFT JOIN meters AS m ON true
        LEFT JOIN meter_totals AS t ON t.id = m.id
        ORDER BY m.id
    """
    rows = _site_energy_rows(db, site_id, start_date, end_date, datasource_ids, report_sql)
    return EnergyMeterComparisonRead(
        shared_hours=rows[0]["shared_hours"],
        expected_hours=rows[0]["expected_hours"],
        meters=[MeterEnergyTotalRead.model_validate(row) for row in rows if row["datasource_id"] is not None],
    )


def get_peak_hours_by_weekday(
    db: Session,
    site_id: int,
    start_date: date,
    end_date: date,
    datasource_ids: list[int] | None = None,
) -> PeakHoursByWeekdayRead:
    """Find the most frequent daily peak times among fully measured Cyprus days."""
    report_sql = f"""
        {_SITE_DAY_BOUNDS_SQL}, {_COMPLETE_SITE_HOURS_SQL}, ranked AS (
            SELECT local_ts::date AS day, extract(hour FROM local_ts)::int AS hour, kwh,
                   max(kwh) OVER (PARTITION BY local_ts::date) AS peak_kwh
            FROM hourly
        )
        SELECT b.day, (extract(epoch FROM b.end_ts - b.start_ts) / 3600)::int AS expected_hours,
               count(r.kwh) AS complete_hours, max(r.kwh) AS high, min(r.kwh) AS low,
               array_agg(DISTINCT r.hour ORDER BY r.hour) FILTER (WHERE r.kwh = r.peak_kwh) AS peak_hours
        FROM day_bounds AS b LEFT JOIN ranked AS r USING (day)
        GROUP BY b.day, b.start_ts, b.end_ts ORDER BY b.day
    """
    rows = _site_energy_rows(db, site_id, start_date, end_date, datasource_ids, report_sql)
    daily = []
    counts_by_weekday: dict[int, Counter[int]] = defaultdict(Counter)
    days_by_weekday: Counter[int] = Counter()
    complete_days = flat_days = 0
    for row in rows:
        complete = row["complete_hours"] == row["expected_hours"]
        hours = row["peak_hours"] if complete and row["low"] != row["high"] else []
        daily.append(SitePeakDayRead(
            ts=row["day"], complete_hours=row["complete_hours"], expected_hours=row["expected_hours"],
            peak_kwh=row["high"] if complete else None, peak_hours=hours,
        ))
        if not complete:
            continue
        complete_days += 1
        if not hours:
            flat_days += 1
            continue
        weekday = row["day"].isoweekday()
        days_by_weekday[weekday] += 1
        counts_by_weekday[weekday].update(hours)

    points = []
    for weekday, counts in sorted(counts_by_weekday.items()):
        most_frequent = max(counts.values())
        for hour, count in sorted(counts.items()):
            if count == most_frequent:
                points.append(WeekdayPeakHourRead(weekday=weekday, hour=hour, count=count, days=days_by_weekday[weekday]))
    return PeakHoursByWeekdayRead(complete_days=complete_days, flat_days=flat_days, points=points, daily=daily)


def get_energy_vs_herd_production(
    db: Session, site_id: int, start_date: date, end_date: date, dairy_datasource_id: int,
    datasource_ids: list[int] | None = None,
) -> HerdEnergyReportRead | None:
    """Pair complete Cyprus energy days with the selected dairy source's daily herd estimates."""
    # Keep a permitted dairy source with no records distinct from a source outside this site.
    dairy_rows = (
        db.query(DairyProduction.production_date, DairyProduction.estimated_herd_kg)
        .select_from(Datasource)
        .outerjoin(DairyProduction, (DairyProduction.datasource_id == Datasource.id)
                   & DairyProduction.production_date.between(start_date, end_date))
        .filter(Datasource.id == dairy_datasource_id, Datasource.site_id == site_id,
                Datasource.data_type.in_(("milk", "dairy")))
        .all()
    )
    if not dairy_rows:
        return None
    estimates = dict(dairy_rows)

    report_sql = f"""
        {_CALENDAR_BOUNDS_SQL.format(day_filter="")}, {_COMPLETE_SITE_HOURS_SQL}
        SELECT b.day, (extract(epoch FROM b.end_ts - b.start_ts) / 3600)::int AS expected_hours,
               count(h.kwh) AS complete_hours, sum(h.kwh) AS energy_kwh
        FROM day_bounds AS b LEFT JOIN hourly AS h ON h.local_ts::date = b.day
        GROUP BY b.day, b.start_ts, b.end_ts ORDER BY b.day
    """
    rows = _site_energy_rows(db, site_id, start_date, end_date, datasource_ids, report_sql)
    points, excluded = [], []
    for row in rows:
        day = row["day"]
        estimate = estimates.get(day)
        if row["complete_hours"] == row["expected_hours"] and estimate is not None:
            points.append(HerdEnergyPairRead(ts=day, energy_kwh=row["energy_kwh"], estimated_herd_kg=estimate))
        else:
            excluded.append(ExcludedHerdEnergyDayRead(
                ts=day, complete_hours=row["complete_hours"], expected_hours=row["expected_hours"],
                has_herd_estimate=estimate is not None,
            ))

    return HerdEnergyReportRead(
        points=points, excluded_days=excluded, paired_days=len(points), expected_days=len(rows),
        r=pearson_r([point.energy_kwh for point in points], [point.estimated_herd_kg for point in points]),
    )


@dataclass(frozen=True)
class DailyEnergyAggregate:
    datasource_id: int
    ts: date
    energy_kwh: float | None
    observed_hours: int
    expected_hours: int
    peak_hourly_kwh: float | None
    first_peak_ts: datetime | None
    peak_hour_count: int
    latest_hourly_kwh: float | None
    latest_hour_ts: datetime | None


def get_daily(
    db: Session,
    start_date: date,
    end_date: date,
    datasource_id: int | None = None,
    datasource_ids: list[int] | None = None,
    page: int = 1,
    page_size: int = 100,
    timezone: str = "UTC",
    hourly_slots_only: bool = False,
) -> tuple[list[DailyEnergyAggregate], int]:
    """Aggregate hourly facts for each eligible datasource and requested day."""
    rows, total = _daily_rows(db, start_date, end_date, datasource_id, datasource_ids,
                              page, page_size, timezone, hourly_slots_only)
    return list(rows), total


def daily_export_rows(
    db: Session, site_id: int, start_date: date, end_date: date, datasource_ids: list[int] | None,
) -> Iterator[DailyEnergyAggregate]:
    rows, _ = _daily_rows(db, start_date, end_date, None, datasource_ids,
                          1, None, "Europe/Nicosia", True, site_id=site_id)
    return rows


def _daily_rows(
    db: Session, start_date: date, end_date: date, datasource_id: int | None,
    datasource_ids: list[int] | None, page: int, page_size: int | None,
    timezone: str, hourly_slots_only: bool, *, site_id: int | None = None,
) -> tuple[Iterator[DailyEnergyAggregate], int]:
    conditions = ["data_type = 'energy'", "status = 'online'"]
    days = (end_date - start_date).days + 1
    offset = (page - 1) * (page_size or 0)
    params: dict[str, date | int | str | list[int] | None] = {
        "start_date": start_date,
        "timezone": timezone,
        "hourly_slots_only": hourly_slots_only,
        "days": days,
        "offset": offset,
        "page_size": page_size,
    }
    if site_id is not None:
        conditions.append("site_id = :site_id")
        params["site_id"] = site_id
    if datasource_id is not None:
        conditions.append("id = :datasource_id")
        params["datasource_id"] = datasource_id
    if datasource_ids is not None:
        conditions.append("id IN :datasource_ids")
        params["datasource_ids"] = datasource_ids

    eligible = " AND ".join(conditions)
    count_sql = text(f"SELECT count(*), count(site_id) FROM datasource WHERE {eligible}")
    if datasource_ids is not None:
        count_sql = count_sql.bindparams(bindparam("datasource_ids", expanding=True))
    meter_count, sited_count = db.execute(count_sql, params).one()
    total = meter_count * days
    if offset >= total:
        return iter(()), total

    calendar_sql = f"""
        WITH page AS (
            SELECT d.id AS datasource_id, d.site_id, CAST(:start_date AS date) + n.day_offset AS day
            FROM datasource AS d
            CROSS JOIN generate_series(0, :days - 1) AS n(day_offset)
            WHERE {eligible}
            ORDER BY day DESC, d.id ASC
            OFFSET :offset LIMIT :page_size
        ), bounds AS (
            -- Stored timestamps are UTC. Convert each midnight separately across DST changes.
            SELECT datasource_id, site_id, day,
                   (CAST(day AS timestamp) AT TIME ZONE :timezone) AT TIME ZONE 'UTC' AS utc_start,
                   (CAST(day + 1 AS timestamp) AT TIME ZONE :timezone) AT TIME ZONE 'UTC' AS utc_end
            FROM page
        )
    """
    # Older meters without a site are outside the reporting view but still have a daily history.
    if timezone == "Europe/Nicosia" and hourly_slots_only and sited_count == meter_count:
        daily_sql = text(calendar_sql + """
            SELECT b.datasource_id, b.day AS ts, v.energy_kwh, coalesce(v.observed_hours, 0) AS observed_hours,
                   coalesce(v.expected_hours, CAST(extract(epoch FROM b.utc_end - b.utc_start) / 3600 AS int))
                       AS expected_hours,
                   v.peak_hourly_kwh, v.first_peak_ts, coalesce(v.peak_hour_count, 0) AS peak_hour_count,
                   v.latest_hourly_kwh, v.latest_hour_ts
            FROM bounds AS b
            LEFT JOIN reporting.v_energy_daily AS v
              ON v.site_id = b.site_id AND v.datasource_id = b.datasource_id AND v.local_date = b.day
             AND v.datasource_id IN (SELECT datasource_id FROM page)
             AND v.local_date BETWEEN (SELECT min(day) FROM page) AND (SELECT max(day) FROM page)
            ORDER BY b.day DESC, b.datasource_id
        """)
    else:
        daily_sql = text(calendar_sql + """, readings AS (
            SELECT b.*, h.ts, h.energy_kwh,
                   CASE WHEN h.ts = date_trunc('hour', h.ts)
                         AND h.ts <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
                        THEN h.energy_kwh END AS hourly_kwh
            FROM bounds AS b
            LEFT JOIN fact_energy_hourly AS h
              ON h.datasource_id = b.datasource_id
             AND h.ts >= b.utc_start AND h.ts < b.utc_end
        ), ranked AS (
            SELECT *, max(hourly_kwh) OVER meter_day AS peak_kwh,
                   max(ts) FILTER (WHERE hourly_kwh IS NOT NULL) OVER meter_day AS latest_ts
            FROM readings
            WINDOW meter_day AS (PARTITION BY datasource_id, day)
        )
        SELECT datasource_id, day AS ts,
               sum(CASE WHEN :hourly_slots_only THEN hourly_kwh ELSE energy_kwh END) AS energy_kwh,
               CASE WHEN :hourly_slots_only THEN count(hourly_kwh)
                    ELSE count(DISTINCT date_trunc('hour', r.ts)) END AS observed_hours,
               CAST(extract(epoch FROM utc_end - utc_start) / 3600 AS integer) AS expected_hours,
               peak_kwh AS peak_hourly_kwh,
               (min(r.ts) FILTER (WHERE hourly_kwh = peak_kwh)) AT TIME ZONE 'UTC' AS first_peak_ts,
               count(*) FILTER (WHERE hourly_kwh = peak_kwh) AS peak_hour_count,
               max(hourly_kwh) FILTER (WHERE r.ts = latest_ts) AS latest_hourly_kwh,
               latest_ts AT TIME ZONE 'UTC' AS latest_hour_ts
        FROM ranked AS r
        GROUP BY datasource_id, day, utc_start, utc_end, peak_kwh, latest_ts
        ORDER BY day DESC, datasource_id ASC
        """)
    if datasource_ids is not None:
        daily_sql = daily_sql.bindparams(bindparam("datasource_ids", expanding=True))

    if page_size is None:
        # A server-side cursor reads the complete export from one report query in batches.
        daily_sql = daily_sql.execution_options(yield_per=1000)
    rows = db.execute(daily_sql, params).mappings()
    return (DailyEnergyAggregate(**row) for row in rows), total


def get_latest_hourly(db: Session, datasource_id: int | None = None) -> FactEnergyHourly | None:
    """Get the most recent hourly energy reading."""
    query = db.query(FactEnergyHourly)
    
    if datasource_id:
        query = query.join(
            IngestBatch, FactEnergyHourly.source_batch_id == IngestBatch.batch_id
        ).filter(IngestBatch.datasource_id == datasource_id)
    
    return query.order_by(FactEnergyHourly.ts.desc()).first()


def get_stats(db: Session) -> dict:
    """Get energy data statistics."""
    # Hourly stats
    hourly_stats = db.query(
        func.count(FactEnergyHourly.energy_id).label('count'),
        func.min(FactEnergyHourly.ts).label('first'),
        func.max(FactEnergyHourly.ts).label('last'),
        func.count(func.distinct(FactEnergyHourly.source_device_id)).label('devices')
    ).first()
    
    # Count UTC meter-days across all sources, including offline meters.
    daily_stats = db.execute(text("""
        WITH meter_days AS (
            SELECT DISTINCT d.id AS meter_id, h.ts::date AS day
            FROM fact_energy_hourly AS h
            LEFT JOIN ingest_batch AS b ON h.datasource_id IS NULL AND b.batch_id = h.source_batch_id
            JOIN datasource AS d ON d.id = COALESCE(h.datasource_id, b.datasource_id)
            WHERE d.data_type = 'energy'
              AND h.energy_kwh > '-Infinity'::double precision AND h.energy_kwh < 'Infinity'::double precision
        )
        SELECT count(*) AS count, min(day) AS first, max(day) AS last, count(DISTINCT meter_id) AS devices
        FROM meter_days
    """)).one()

    return {
        "hourly_count": hourly_stats.count or 0,
        "daily_count": daily_stats.count or 0,
        "hourly_first": hourly_stats.first,
        "hourly_last": hourly_stats.last,
        "daily_first": daily_stats.first,
        "daily_last": daily_stats.last,
        "hourly_devices": hourly_stats.devices or 0,
        "daily_devices": daily_stats.devices or 0,
    }
