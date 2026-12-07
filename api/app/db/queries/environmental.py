"""Environmental metrics queries."""

from datetime import date, datetime, timedelta
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from shared import Datasource, EnvironmentalDailyAggregateRead, EnvironmentalMetrics


def get_metrics(
    db: Session,
    start_date: date,
    end_date: date,
    source_device_id: str | None = None,
    datasource_id: int | None = None,
    page: int = 1,
    page_size: int = 100
) -> tuple[list[EnvironmentalMetrics], int]:
    """
    Get environmental metrics with optional filters.
    
    Returns:
        Tuple of (records, total_count)
    """
    # Convert dates to datetime for comparison
    start_dt = datetime.combine(start_date, datetime.min.time())
    end_dt = datetime.combine(end_date, datetime.max.time())
    
    query = db.query(EnvironmentalMetrics).filter(
        EnvironmentalMetrics.timestamp >= start_dt,
        EnvironmentalMetrics.timestamp <= end_dt
    )
    
    if source_device_id:
        query = query.filter(EnvironmentalMetrics.source_device_id == source_device_id)

    if datasource_id is not None:
        query = query.filter(EnvironmentalMetrics.datasource_id == datasource_id)
    
    total = query.count()
    
    records = query.order_by(EnvironmentalMetrics.timestamp.desc()) \
        .offset((page - 1) * page_size) \
        .limit(page_size) \
        .all()
    
    return records, total


def get_daily(
    db: Session,
    start_date: date,
    end_date: date,
    datasource_id: int,
    page: int = 1,
    page_size: int = 100,
    *,
    site_id: int | None = None,
) -> tuple[list[EnvironmentalDailyAggregateRead], int]:
    """Summarize readings from one sensor, including days with no readings."""
    source = db.query(Datasource.site_id).filter(
        Datasource.id == datasource_id,
        Datasource.data_type.in_(("weather", "environmental")),
    )
    if site_id is not None:
        source = source.filter(Datasource.site_id == site_id)
    sensor = source.first()
    if sensor is None:
        return [], 0

    total = (end_date - start_date).days + 1
    offset = (page - 1) * page_size
    if offset >= total:
        return [], total

    last_day = end_date - timedelta(days=offset)
    page_days = min(page_size, total - offset)
    query = text("""
        WITH days AS (
            SELECT CAST(:last_day AS date) - n AS day
            FROM generate_series(0, :page_days - 1) AS n
        ), report AS (
            SELECT * FROM reporting.v_env_daily
            WHERE datasource_id = :datasource_id AND site_id IS NOT DISTINCT FROM :sensor_site
              AND local_date BETWEEN :first_day AND :last_day
        )
        SELECT :datasource_id AS datasource_id, d.day AS ts,
               r.temperature_sum, r.avg_temperature, r.min_temperature, r.max_temperature,
               r.latest_temperature, r.latest_temperature_ts,
               coalesce(r.temperature_count, 0) AS temperature_count,
               coalesce(r.temperature_observed_hours, 0) AS temperature_observed_hours,
               r.humidity_sum, r.avg_humidity, r.min_humidity, r.max_humidity,
               r.latest_humidity, r.latest_humidity_ts,
               coalesce(r.humidity_count, 0) AS humidity_count,
               coalesce(r.humidity_observed_hours, 0) AS humidity_observed_hours,
               r.thi_sum, r.avg_thi, coalesce(r.thi_count, 0) AS thi_count,
               coalesce(r.thi_observed_hours, 0) AS thi_observed_hours,
               coalesce(r.expected_hours, (extract(epoch FROM (
                   ((d.day + 1)::timestamp AT TIME ZONE 'Europe/Nicosia') -
                   (d.day::timestamp AT TIME ZONE 'Europe/Nicosia')
               )) / 3600)::integer) AS expected_hours
        FROM days AS d LEFT JOIN report AS r ON r.local_date = d.day
        ORDER BY d.day DESC
    """)
    rows = db.execute(query, {
        "datasource_id": datasource_id,
        "sensor_site": sensor.site_id,
        "first_day": last_day - timedelta(days=page_days - 1),
        "last_day": last_day,
        "page_days": page_days,
    }).mappings()
    return [EnvironmentalDailyAggregateRead.model_validate(row) for row in rows], total


def get_latest(db: Session, datasource_id: int | None = None) -> EnvironmentalMetrics | None:
    """Get the most recent environmental reading."""
    query = db.query(EnvironmentalMetrics)

    if datasource_id is not None:
        query = query.filter(EnvironmentalMetrics.datasource_id == datasource_id)

    return query \
        .order_by(EnvironmentalMetrics.timestamp.desc()) \
        .first()


def get_stats(db: Session) -> dict:
    """Get environmental data statistics."""
    stats = db.query(
        func.count(EnvironmentalMetrics.id).label('count'),
        func.min(EnvironmentalMetrics.timestamp).label('first'),
        func.max(EnvironmentalMetrics.timestamp).label('last'),
        func.avg(EnvironmentalMetrics.temperature).label('avg_temp'),
        func.avg(EnvironmentalMetrics.humidity).label('avg_humidity'),
        func.avg(EnvironmentalMetrics.pm10).label('avg_pm10'),
        func.avg(EnvironmentalMetrics.pm2p5).label('avg_pm2p5'),
        func.count(func.distinct(func.date(EnvironmentalMetrics.timestamp))).label('days')
    ).first()
    
    return {
        "total_count": stats.count or 0,
        "first_record": stats.first,
        "last_record": stats.last,
        "avg_temperature": float(stats.avg_temp) if stats.avg_temp else None,
        "avg_humidity": float(stats.avg_humidity) if stats.avg_humidity else None,
        "avg_pm10": float(stats.avg_pm10) if stats.avg_pm10 else None,
        "avg_pm2p5": float(stats.avg_pm2p5) if stats.avg_pm2p5 else None,
        "days_with_data": stats.days or 0,
    }
