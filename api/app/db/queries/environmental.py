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
    source = db.query(Datasource.id).filter(
        Datasource.id == datasource_id,
        Datasource.data_type.in_(("weather", "environmental")),
    )
    if site_id is not None:
        source = source.filter(Datasource.site_id == site_id)
    if source.first() is None:
        return [], 0

    total = (end_date - start_date).days + 1
    offset = (page - 1) * page_size
    if offset >= total:
        return [], total

    query = text("""
        WITH days AS (
            SELECT CAST(:last_day AS date) - n AS day
            FROM generate_series(0, :page_days - 1) AS n
        ), bounds AS (
            SELECT day,
                   day::timestamp AT TIME ZONE 'Europe/Nicosia' AS starts_at,
                   (day + 1)::timestamp AT TIME ZONE 'Europe/Nicosia' AS ends_at
            FROM days
        )
        SELECT :datasource_id AS datasource_id, b.day AS ts,
               avg(e.temperature) AS avg_temperature,
               min(e.temperature) AS min_temperature, max(e.temperature) AS max_temperature,
               (array_agg(e.temperature ORDER BY e.timestamp DESC)
                   FILTER (WHERE e.temperature IS NOT NULL))[1] AS latest_temperature,
               max(e.timestamp) FILTER (WHERE e.temperature IS NOT NULL) AS latest_temperature_ts,
               avg(e.humidity) AS avg_humidity,
               min(e.humidity) AS min_humidity, max(e.humidity) AS max_humidity,
               (array_agg(e.humidity ORDER BY e.timestamp DESC)
                   FILTER (WHERE e.humidity IS NOT NULL))[1] AS latest_humidity,
               max(e.timestamp) FILTER (WHERE e.humidity IS NOT NULL) AS latest_humidity_ts,
               avg(0.8 * e.temperature + (e.humidity / 100.0)
                   * (e.temperature - 14.4) + 46.4)
                   FILTER (WHERE e.humidity BETWEEN 0 AND 100) AS avg_thi,
               count(e.temperature) AS temperature_count,
               count(DISTINCT date_trunc('hour', e.timestamp AT TIME ZONE 'UTC'))
                   FILTER (WHERE e.temperature IS NOT NULL) AS temperature_observed_hours,
               count(e.humidity) AS humidity_count,
               count(e.temperature) FILTER (WHERE e.humidity BETWEEN 0 AND 100) AS thi_count,
               count(DISTINCT date_trunc('hour', e.timestamp AT TIME ZONE 'UTC'))
                   FILTER (WHERE e.temperature IS NOT NULL AND e.humidity BETWEEN 0 AND 100) AS thi_observed_hours,
               CAST(extract(epoch FROM b.ends_at - b.starts_at) / 3600 AS int) AS expected_hours
        FROM bounds AS b
        LEFT JOIN environmental_metrics AS e
          ON e.datasource_id = :datasource_id
         AND e.timestamp >= b.starts_at AND e.timestamp < b.ends_at
         AND e.timestamp <= CURRENT_TIMESTAMP
        GROUP BY b.day, b.starts_at, b.ends_at
        ORDER BY b.day DESC
    """)
    rows = db.execute(query, {
        "datasource_id": datasource_id,
        "last_day": end_date - timedelta(days=offset),
        "page_days": min(page_size, total - offset),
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
