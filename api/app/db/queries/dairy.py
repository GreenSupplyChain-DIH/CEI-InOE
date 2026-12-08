"""Dairy production queries."""

from calendar import monthrange
from datetime import date, timedelta
from math import isfinite
from sqlalchemy import Date, Numeric, case, cast, func
from sqlalchemy.orm import Session, undefer

from app.db.queries import environmental
from app.db.queries.correlations import pearson_r
from shared import DairyPeriodSummaryRead, DairyProduction, Datasource, MilkYieldThiPairRead, MilkYieldThiReportRead, MonthlyMilkYieldRead


def get_production(
    db: Session,
    start_date: date | None = None,
    end_date: date | None = None,
    datasource_id: int | None = None,
    page: int = 1,
    page_size: int = 100
) -> tuple[list[DairyProduction], int]:
    """
    Get dairy production records with optional filters.
    
    Returns:
        Tuple of (records, total_count)
    """
    query = db.query(DairyProduction)
    
    if start_date:
        query = query.filter(DairyProduction.production_date >= start_date)
    
    if end_date:
        query = query.filter(DairyProduction.production_date <= end_date)

    if datasource_id is not None:
        query = query.filter(DairyProduction.datasource_id == datasource_id)
    
    total = query.count()
    
    records = query.options(undefer(DairyProduction.estimated_herd_kg)) \
        .order_by(DairyProduction.production_date.desc()) \
        .offset((page - 1) * page_size) \
        .limit(page_size) \
        .all()
    
    return records, total


def _milk_yield_query(db: Session, site_id: int, datasource_id: int, start_date: date, end_date: date):
    milk = DairyProduction.day_production_per_cow_kg
    finite_milk = case(((milk > cast("-Infinity", Numeric)) & (milk < cast("Infinity", Numeric)), milk))
    herd = DairyProduction.estimated_herd_kg
    return (
        db.query(
            func.avg(finite_milk).label("average_kg_per_cow"),
            func.count(finite_milk).label("observed_days"),
            func.sum(herd).label("estimated_herd_kg"),
            func.count(herd).label("herd_days"),
        )
        .select_from(Datasource)
        .outerjoin(DairyProduction, (DairyProduction.datasource_id == Datasource.id)
                   & DairyProduction.production_date.between(start_date, end_date))
        .filter(Datasource.site_id == site_id, Datasource.id == datasource_id,
                Datasource.data_type.in_(("milk", "dairy")))
        .group_by(Datasource.id)
    )


def get_period_summary(
    db: Session, site_id: int, datasource_id: int, start_date: date, end_date: date,
) -> DairyPeriodSummaryRead | None:
    """Return one summary even when the selected dairy source has no readings in the period."""
    row = _milk_yield_query(db, site_id, datasource_id, start_date, end_date).one_or_none()
    if row is None:
        return None
    return DairyPeriodSummaryRead(
        site_id=site_id, datasource_id=datasource_id, start_date=start_date, end_date=end_date,
        expected_days=(end_date - start_date).days + 1,
        average_kg_per_cow=row.average_kg_per_cow, observed_days=row.observed_days,
        estimated_herd_kg=row.estimated_herd_kg, herd_days=row.herd_days,
    )


def get_monthly_yield(
    db: Session, site_id: int, datasource_id: int, end_date: date,
) -> list[MonthlyMilkYieldRead] | None:
    """Summarize twelve calendar months for one dairy source through the selected day."""
    months = [end_date.replace(day=1)]
    for _ in range(11):
        months.append((months[-1] - timedelta(days=1)).replace(day=1))
    months.reverse()

    month = func.date_trunc("month", DairyProduction.production_date).cast(Date)
    query = _milk_yield_query(db, site_id, datasource_id, months[0], end_date)
    rows = query.add_columns(month.label("month")).group_by(month).all()
    if not rows:
        return None

    by_month = {row.month: row for row in rows}
    report = []
    for start in months:
        row = by_month.get(start)
        report.append(MonthlyMilkYieldRead(
            month=start,
            expected_days=end_date.day if start == months[-1] else monthrange(start.year, start.month)[1],
            average_kg_per_cow=row.average_kg_per_cow if row else None,
            observed_days=row.observed_days if row else 0,
            estimated_herd_kg=row.estimated_herd_kg if row else None,
            herd_days=row.herd_days if row else 0,
        ))
    return report


def get_milk_yield_vs_thi(
    db: Session, site_id: int, start_date: date, end_date: date,
    dairy_datasource_id: int, environmental_datasource_id: int,
) -> MilkYieldThiReportRead | None:
    """Pair recorded yield per cow with the sensor's mean THI for the same Cyprus day."""
    dairy_rows = (
        db.query(DairyProduction.production_date, DairyProduction.day_production_per_cow_kg)
        .select_from(Datasource)
        .outerjoin(DairyProduction, (DairyProduction.datasource_id == Datasource.id)
                   & DairyProduction.production_date.between(start_date, end_date))
        .filter(Datasource.id == dairy_datasource_id, Datasource.site_id == site_id,
                Datasource.data_type.in_(("milk", "dairy")))
        .all()
    )
    if not dairy_rows:
        return None
    milk_by_day = dict(dairy_rows)

    daily, expected_days = environmental.get_daily(
        db, start_date, end_date, environmental_datasource_id,
        page_size=(end_date - start_date).days + 1, site_id=site_id,
    )
    if not expected_days:
        return None

    points = []
    for day in reversed(daily):
        milk = milk_by_day.get(day.ts)
        if milk is None or not isfinite(milk) or day.avg_thi is None or not isfinite(day.avg_thi):
            continue
        points.append(MilkYieldThiPairRead(
            ts=day.ts, day_production_per_cow_kg=milk, avg_thi=day.avg_thi,
            thi_observed_hours=day.thi_observed_hours, expected_hours=day.expected_hours,
        ))
    return MilkYieldThiReportRead(
        points=points, paired_days=len(points), expected_days=expected_days,
        partial_thi_days=sum(p.thi_observed_hours < p.expected_hours for p in points),
        r=pearson_r([p.avg_thi for p in points], [p.day_production_per_cow_kg for p in points]),
    )


def get_latest(db: Session, datasource_id: int | None = None) -> DairyProduction | None:
    """Get the most recent dairy production record."""
    query = db.query(DairyProduction)

    if datasource_id is not None:
        query = query.filter(DairyProduction.datasource_id == datasource_id)

    return query \
        .order_by(DairyProduction.production_date.desc()) \
        .first()


def get_stats(db: Session) -> dict:
    """Get dairy production statistics."""
    stats = db.query(
        func.count(DairyProduction.id).label('count'),
        func.min(DairyProduction.production_date).label('first'),
        func.max(DairyProduction.production_date).label('last'),
        func.avg(DairyProduction.day_production_per_cow_kg).label('avg_production'),
        func.avg(DairyProduction.number_of_animals).label('avg_animals'),
        func.avg(DairyProduction.feed_efficiency).label('avg_efficiency'),
    ).first()
    
    return {
        "total_count": stats.count or 0,
        "first_record": stats.first,
        "last_record": stats.last,
        "avg_production_per_cow": float(stats.avg_production) if stats.avg_production else None,
        "avg_animals": int(stats.avg_animals) if stats.avg_animals else None,
        "avg_feed_efficiency": float(stats.avg_efficiency) if stats.avg_efficiency else None,
    }
