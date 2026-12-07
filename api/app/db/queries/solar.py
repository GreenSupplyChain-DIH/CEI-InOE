"""Solar/PV queries."""

from datetime import date, datetime
from sqlalchemy import case, func
from sqlalchemy.orm import Session, undefer

from shared import Datasource, FactSolarHourly, FactSolarDaily, FactSolarMonthly, SolarPeriodSummaryRead


def get_hourly(
    db: Session,
    start_date: date,
    end_date: date,
    datasource_id: int | None = None,
    page: int = 1,
    page_size: int = 100
) -> tuple[list[FactSolarHourly], int]:
    """
    Get hourly solar records with optional filters.
    
    Returns:
        Tuple of (records, total_count)
    """
    # Convert dates to datetime for comparison
    start_dt = datetime.combine(start_date, datetime.min.time())
    end_dt = datetime.combine(end_date, datetime.max.time())
    
    query = db.query(FactSolarHourly).filter(
        FactSolarHourly.ts >= start_dt,
        FactSolarHourly.ts <= end_dt
    )
    
    if datasource_id:
        query = query.filter(FactSolarHourly.datasource_id == datasource_id)
    
    total = query.count()
    
    records = query.order_by(FactSolarHourly.ts.desc()) \
        .offset((page - 1) * page_size) \
        .limit(page_size) \
        .all()
    
    return records, total


def get_daily(
    db: Session,
    start_date: date,
    end_date: date,
    datasource_id: int | None = None,
    page: int = 1,
    page_size: int = 100
) -> tuple[list[FactSolarDaily], int]:
    """
    Get daily solar records with optional filters.
    
    Returns:
        Tuple of (records, total_count)
    """
    query = db.query(FactSolarDaily).filter(
        FactSolarDaily.ts >= start_date,
        FactSolarDaily.ts <= end_date
    )
    
    if datasource_id:
        query = query.filter(FactSolarDaily.datasource_id == datasource_id)
    
    total = query.count()
    
    records = query.options(undefer(FactSolarDaily.net_grid_exchange_kwh)).order_by(FactSolarDaily.ts.desc()) \
        .offset((page - 1) * page_size) \
        .limit(page_size) \
        .all()
    
    return records, total


def _share_aggregates(onsite, basis, grid, label):
    pair = (onsite >= 0) & (onsite <= basis)
    partial = func.num_nonnulls(onsite, basis, grid).in_((1, 2))
    negative = func.least(onsite, basis, grid) < 0
    return [
        func.sum(onsite).filter(pair).label(f"{label}_onsite"),
        func.sum(basis).filter(pair).label(f"{label}_basis"),
        func.count().filter(pair).label(f"{label}_days"),
        func.count().filter(partial | negative).label(f"{label}_invalid"),
    ]


def _paired_share(row, label):
    onsite = row[f"{label}_onsite"]
    basis = row[f"{label}_basis"]
    return {
        "onsite_kwh": onsite, "basis_kwh": basis, "paired_days": row[f"{label}_days"],
        "percent": 100 * onsite / basis if basis is not None and basis > 0 else None,
    }


def _balanced_share(row, label, basis, grid):
    total = row[basis]
    if row[f"{label}_invalid"] or total is None or total <= 0:
        return None
    parts = row["self_use_power_kwh"] + row[grid]
    # The provider rounds each daily component independently of the reported total.
    if parts <= 0 or abs(total - parts) > 0.02 * row[f"{basis}_days"]:
        return None
    return 100 * row["self_use_power_kwh"] / parts


def get_period_summary(
    db: Session, site_id: int, datasource_id: int, start_date: date, end_date: date,
) -> SolarPeriodSummaryRead | None:
    fields = (FactSolarDaily.pv_yield_kwh, FactSolarDaily.self_use_power_kwh, FactSolarDaily.ongrid_power_kwh,
              FactSolarDaily.buy_power_kwh, FactSolarDaily.use_power_kwh)
    # PostgreSQL permits NaN and infinities in float columns. They are missing readings in JSON.
    readings = (
        db.query(*(case(((f > float("-inf")) & (f < float("inf")), f)).label(f.key) for f in fields))
        .select_from(Datasource)
        .outerjoin(FactSolarDaily, (FactSolarDaily.datasource_id == Datasource.id)
                   & FactSolarDaily.ts.between(start_date, end_date))
        .filter(Datasource.site_id == site_id, Datasource.id == datasource_id,
                Datasource.data_type.in_(("pv", "solar")))
        .subquery()
    )
    c = readings.c
    aggregates = []
    for field in c:
        aggregates.extend((func.sum(field).label(field.key), func.count(field).label(f"{field.key}_days")))
    row = db.query(
        func.count().label("source_rows"),
        func.count().filter(func.num_nonnulls(*c).between(1, 4)).label("unequal_days"),
        *aggregates,
        *_share_aggregates(c.self_use_power_kwh, c.pv_yield_kwh, c.ongrid_power_kwh, "generation"),
        *_share_aggregates(c.self_use_power_kwh, c.use_power_kwh, c.buy_power_kwh, "demand"),
    ).select_from(readings).one()._mapping
    if row["source_rows"] == 0:
        return None
    return SolarPeriodSummaryRead(
        site_id=site_id, datasource_id=datasource_id, start_date=start_date, end_date=end_date,
        expected_days=(end_date - start_date).days + 1,
        totals={f.key: {"total_kwh": row[f.key], "observed_days": row[f"{f.key}_days"]} for f in fields},
        same_reading_days=row["unequal_days"] == 0,
        pv_self_consumption=_paired_share(row, "generation"),
        solar_share_of_demand=_paired_share(row, "demand"),
        balanced_generation_onsite_pct=_balanced_share(row, "generation", "pv_yield_kwh", "ongrid_power_kwh"),
        balanced_demand_onsite_pct=_balanced_share(row, "demand", "use_power_kwh", "buy_power_kwh"),
    )


def get_monthly(
    db: Session,
    start_date: date,
    end_date: date,
    datasource_id: int | None = None,
    page: int = 1,
    page_size: int = 100
) -> tuple[list[FactSolarMonthly], int]:
    """
    Get monthly solar records with optional filters.
    
    Returns:
        Tuple of (records, total_count)
    """
    query = db.query(FactSolarMonthly).filter(
        FactSolarMonthly.ts >= start_date,
        FactSolarMonthly.ts <= end_date
    )
    
    if datasource_id:
        query = query.filter(FactSolarMonthly.datasource_id == datasource_id)
    
    total = query.count()
    
    records = query.order_by(FactSolarMonthly.ts.desc()) \
        .offset((page - 1) * page_size) \
        .limit(page_size) \
        .all()
    
    return records, total


def get_latest_hourly(db: Session, datasource_id: int | None = None) -> FactSolarHourly | None:
    """Get the most recent hourly solar reading."""
    query = db.query(FactSolarHourly)
    
    if datasource_id:
        query = query.filter(FactSolarHourly.datasource_id == datasource_id)
    
    return query.order_by(FactSolarHourly.ts.desc()).first()


def get_stats(db: Session) -> dict:
    """Get solar data statistics."""
    # Hourly stats
    hourly_stats = db.query(
        func.count(FactSolarHourly.id).label('count'),
        func.min(FactSolarHourly.ts).label('first'),
        func.max(FactSolarHourly.ts).label('last'),
        func.count(func.distinct(FactSolarHourly.datasource_id)).label('datasources')
    ).first()
    
    # Daily stats
    daily_stats = db.query(
        func.count(FactSolarDaily.id).label('count'),
        func.min(FactSolarDaily.ts).label('first'),
        func.max(FactSolarDaily.ts).label('last'),
        func.count(func.distinct(FactSolarDaily.datasource_id)).label('datasources')
    ).first()
    
    # Monthly stats
    monthly_stats = db.query(
        func.count(FactSolarMonthly.id).label('count'),
        func.min(FactSolarMonthly.ts).label('first'),
        func.max(FactSolarMonthly.ts).label('last'),
        func.count(func.distinct(FactSolarMonthly.datasource_id)).label('datasources')
    ).first()
    
    return {
        "hourly_count": hourly_stats.count or 0,
        "daily_count": daily_stats.count or 0,
        "monthly_count": monthly_stats.count or 0,
        "hourly_first": hourly_stats.first,
        "hourly_last": hourly_stats.last,
        "daily_first": daily_stats.first,
        "daily_last": daily_stats.last,
        "monthly_first": monthly_stats.first,
        "monthly_last": monthly_stats.last,
        "hourly_datasources": hourly_stats.datasources or 0,
        "daily_datasources": daily_stats.datasources or 0,
        "monthly_datasources": monthly_stats.datasources or 0,
    }
