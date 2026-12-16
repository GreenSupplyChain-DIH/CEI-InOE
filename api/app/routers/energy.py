"""Energy data endpoints."""

import csv
from tempfile import SpooledTemporaryFile
from fastapi import APIRouter, Query, HTTPException, Depends
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from datetime import date
from typing import Literal
from pydantic import PositiveInt
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.db.queries import energy as energy_queries
from app.config import settings
from app.auth import AuthenticatedPrincipal, ensure_datasource_access, verify_api_key

from shared import (
    EnergyHourlyRead, EnergyDailyAggregateRead, EnergyMeterComparisonRead, PaginatedResponse,
    PeakHoursByWeekdayRead, EnergyConsumptionTrendsRead, EnergyTrendInterval, HerdEnergyReportRead,
    PaginatedEnergyDailyAggregateResponse, PaginatedSiteEnergyHourlyResponse, PaginatedSiteEnergyDailyResponse,
)

router = APIRouter()


@router.get("/hourly", response_model=PaginatedResponse)
async def get_hourly_energy(
    start_date: date = Query(..., description="Start date (inclusive)"),
    end_date: date = Query(..., description="End date (inclusive)"),
    datasource_id: int = Query(..., description="Filter by datasource ID"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(
        settings.default_page_size, 
        ge=1, 
        le=settings.max_page_size,
        description="Records per page"
    ),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """
    Get hourly energy consumption records.
    
    Returns paginated hourly energy data.
    """
    ensure_datasource_access(principal, datasource_id)

    if start_date > end_date:
        raise HTTPException(
            status_code=400, 
            detail="start_date must be before or equal to end_date"
        )
    
    records, total = energy_queries.get_hourly(
        db=db,
        start_date=start_date,
        end_date=end_date,
        datasource_id=datasource_id,
        page=page,
        page_size=page_size
    )
    
    return PaginatedResponse(
        data=[EnergyHourlyRead.model_validate(r) for r in records],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size
    )


def _site_report_meter_ids(
    start_date: date, end_date: date, datasource_id: list[int] | None, principal: AuthenticatedPrincipal,
) -> list[int] | None:
    if start_date > end_date or (end_date - start_date).days >= 366:
        raise HTTPException(status_code=400, detail="Select an inclusive date range of 1 to 366 days")
    if datasource_id is None:
        return None if principal.is_superuser else list(principal.allowed_datasource_ids)
    for meter_id in datasource_id:
        ensure_datasource_access(principal, meter_id)
    return datasource_id


@router.get("/site-hourly", response_model=PaginatedSiteEnergyHourlyResponse)
async def get_site_hourly_energy(
    site_id: int = Query(..., ge=1),
    start_date: date = Query(..., description="First Cyprus calendar day (inclusive)"),
    end_date: date = Query(..., description="Last Cyprus calendar day (inclusive)"),
    datasource_id: list[PositiveInt] | None = Query(None, description="Optional meter IDs; repeat to narrow the selection"),
    page: int = Query(1, ge=1),
    page_size: int = Query(settings.default_page_size, ge=1, le=settings.max_page_size),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """Return one row per elapsed hour for the caller's energy meters at this site."""
    meter_ids = _site_report_meter_ids(start_date, end_date, datasource_id, principal)
    records, total = energy_queries.get_site_hourly(
        db, site_id, start_date, end_date, datasource_ids=meter_ids, page=page, page_size=page_size
    )
    return PaginatedSiteEnergyHourlyResponse(
        data=records, total=total, page=page, page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
    )


@router.get("/site-daily", response_model=PaginatedSiteEnergyDailyResponse)
async def get_site_daily_energy(
    site_id: int = Query(..., ge=1),
    start_date: date = Query(..., description="First Cyprus calendar day (inclusive)"),
    end_date: date = Query(..., description="Last Cyprus calendar day (inclusive)"),
    datasource_id: list[PositiveInt] | None = Query(None, description="Optional meter IDs; repeat to narrow the selection"),
    page: int = Query(1, ge=1),
    page_size: int = Query(settings.default_page_size, ge=1, le=settings.max_page_size),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """Return daily consumption and observed versus expected meter-hours for the caller's meters."""
    meter_ids = _site_report_meter_ids(start_date, end_date, datasource_id, principal)
    records, total = energy_queries.get_site_daily(
        db, site_id, start_date, end_date, datasource_ids=meter_ids, page=page, page_size=page_size
    )
    return PaginatedSiteEnergyDailyResponse(
        data=records, total=total, page=page, page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
    )


@router.get("/meter-comparison", response_model=EnergyMeterComparisonRead)
async def get_meter_comparison(
    site_id: int = Query(..., ge=1),
    start_date: date = Query(..., description="First Cyprus calendar day (inclusive)"),
    end_date: date = Query(..., description="Last Cyprus calendar day (inclusive)"),
    datasource_id: list[PositiveInt] | None = Query(None, description="Optional meter IDs; repeat to narrow the selection"),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """Return each permitted meter's consumption over the shared hours in the selected period."""
    meter_ids = _site_report_meter_ids(start_date, end_date, datasource_id, principal)
    return energy_queries.get_meter_comparison(db, site_id, start_date, end_date, datasource_ids=meter_ids)


@router.get("/peak-hours-by-weekday", response_model=PeakHoursByWeekdayRead)
async def get_peak_hours_by_weekday(
    site_id: int = Query(..., ge=1),
    start_date: date = Query(..., description="First Cyprus calendar day (inclusive)"),
    end_date: date = Query(..., description="Last Cyprus calendar day (inclusive)"),
    datasource_id: list[PositiveInt] | None = Query(None, description="Optional meter IDs; repeat to narrow the selection"),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """Report peak hours by weekday for complete days across the selected, permitted meters."""
    meter_ids = _site_report_meter_ids(start_date, end_date, datasource_id, principal)
    return energy_queries.get_peak_hours_by_weekday(db, site_id, start_date, end_date, datasource_ids=meter_ids)


@router.get("/consumption-trends", response_model=EnergyConsumptionTrendsRead)
async def get_consumption_trends(
    site_id: int = Query(..., ge=1),
    start_date: date = Query(..., description="First Cyprus calendar day (inclusive)"),
    end_date: date = Query(..., description="Last Cyprus calendar day (inclusive)"),
    interval: EnergyTrendInterval = Query("monthly", description="Calendar months or meteorological seasons"),
    datasource_id: list[PositiveInt] | None = Query(None, description="Optional meter IDs; repeat to narrow the selection"),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """Report total and average daily consumption over fully measured days in each month or season."""
    meter_ids = _site_report_meter_ids(start_date, end_date, datasource_id, principal)
    return energy_queries.get_consumption_trends(db, site_id, start_date, end_date, interval, datasource_ids=meter_ids)


@router.get("/herd-production", response_model=HerdEnergyReportRead)
async def get_energy_vs_herd_production(
    site_id: int = Query(..., ge=1),
    start_date: date = Query(..., description="First Cyprus calendar day (inclusive)"),
    end_date: date = Query(..., description="Last Cyprus calendar day (inclusive)"),
    dairy_datasource_id: int = Query(..., ge=1, description="Dairy source at the selected site"),
    datasource_id: list[PositiveInt] | None = Query(None, description="Optional meter IDs; repeat to narrow the selection"),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """Compare daily site consumption with estimated herd production for the paired days."""
    ensure_datasource_access(principal, dairy_datasource_id)
    meter_ids = _site_report_meter_ids(start_date, end_date, datasource_id, principal)
    report = energy_queries.get_energy_vs_herd_production(db, site_id, start_date, end_date, dairy_datasource_id, meter_ids)
    if report is None:
        raise HTTPException(status_code=404, detail="Datasource not found")
    return report


def _daily_read(row: energy_queries.DailyEnergyAggregate) -> EnergyDailyAggregateRead:
    quality = "missing" if row.observed_hours == 0 else (
        "complete" if row.observed_hours == row.expected_hours else "partial"
    )
    return EnergyDailyAggregateRead(**vars(row), quality=quality,
                                    coverage_percent=100.0 * row.observed_hours / row.expected_hours)


@router.get("/daily.csv", response_class=StreamingResponse, responses={200: {"content": {"text/csv": {}}}})
def export_daily_energy(
    site_id: int = Query(..., ge=1),
    start_date: date = Query(..., description="First Cyprus calendar day (inclusive)"),
    end_date: date = Query(..., description="Last Cyprus calendar day (inclusive)"),
    datasource_id: list[PositiveInt] | None = Query(None, description="Optional meter IDs; repeat to narrow the selection"),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """Download all daily rows for the caller's online energy meters at this site."""
    meter_ids = _site_report_meter_ids(start_date, end_date, datasource_id, principal)
    # Finish the database read before sending headers or releasing the request's DB session.
    output = SpooledTemporaryFile(max_size=1 << 20, mode="w+", encoding="utf-8", newline="")
    try:
        writer = csv.DictWriter(output, fieldnames=["site_id", *EnergyDailyAggregateRead.model_fields])
        writer.writeheader()
        for row in energy_queries.daily_export_rows(db, site_id, start_date, end_date, meter_ids):
            writer.writerow({"site_id": site_id, **_daily_read(row).model_dump(mode="json")})
        output.seek(0)
        return StreamingResponse(
            iter(lambda: output.read(65536), ""), media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="energy-daily-{site_id}-{start_date}-{end_date}.csv"',
                     "Cache-Control": "private, no-store"},
            background=BackgroundTask(output.close),
        )
    except BaseException:
        output.close()
        raise


@router.get("/daily", response_model=PaginatedEnergyDailyAggregateResponse)
async def get_daily_energy(
    start_date: date = Query(..., description="Start date (inclusive)"),
    end_date: date = Query(..., description="End date (inclusive)"),
    datasource_id: int | None = Query(None, description="Filter by datasource ID"),
    timezone: Literal["UTC", "Europe/Nicosia"] = Query("UTC", description="Timezone of the reporting day"),
    hourly_slots_only: bool = Query(False, description="Use only elapsed, on-the-hour readings for totals and coverage"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(
        settings.default_page_size, 
        ge=1, 
        le=settings.max_page_size,
        description="Records per page"
    ),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """
    Get daily energy totals from hourly readings for online energy datasources.

    Dates are inclusive in the requested timezone. Coverage counts distinct
    measured hours against the length of the day. Missing days have null energy.
    Peak and latest readings use elapsed, on-the-hour timestamps within each day.
    """
    if datasource_id is not None:
        ensure_datasource_access(principal, datasource_id)

    if start_date > end_date:
        raise HTTPException(
            status_code=400, 
            detail="start_date must be before or equal to end_date"
        )
    if (end_date - start_date).days + 1 > 366:
        raise HTTPException(status_code=400, detail="Date range cannot exceed 366 days")
    
    records, total = energy_queries.get_daily(
        db=db,
        start_date=start_date,
        end_date=end_date,
        datasource_id=datasource_id,
        datasource_ids=None if principal.is_superuser else list(principal.allowed_datasource_ids),
        timezone=timezone,
        hourly_slots_only=hourly_slots_only,
        page=page,
        page_size=page_size
    )
    
    return PaginatedEnergyDailyAggregateResponse(
        data=[_daily_read(r) for r in records],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size
    )


@router.get("/latest", response_model=EnergyHourlyRead)
async def get_latest_energy(
    datasource_id: int = Query(..., description="Filter by datasource ID"),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """
    Get the most recent hourly energy reading.
    """
    ensure_datasource_access(principal, datasource_id)

    record = energy_queries.get_latest_hourly(db, datasource_id)
    
    if not record:
        raise HTTPException(status_code=404, detail="No energy data found")
    
    return EnergyHourlyRead.model_validate(record)


@router.get("/stats")
async def get_energy_stats(
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """
    Get energy data statistics.
    
    Returns counts, date ranges, and datasource counts.

    Restricted to superuser principals since counts aggregate across all datasources.
    """
    if not principal.is_superuser:
        raise HTTPException(status_code=403, detail="Not available for restricted principals")

    return energy_queries.get_stats(db)
