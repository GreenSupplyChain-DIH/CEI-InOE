"""Dairy production endpoints."""

from fastapi import APIRouter, Query, HTTPException, Depends
from datetime import date, datetime
from zoneinfo import ZoneInfo
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.db.queries import dairy as dairy_queries
from app.config import settings
from app.auth import AuthenticatedPrincipal, ensure_datasource_access, verify_api_key

from shared import DairyPeriodSummaryRead, DairyProductionRead, MilkYieldThiReportRead, MonthlyMilkYieldRead, PaginatedDairyDailyResponse

router = APIRouter()


@router.get("/daily", response_model=PaginatedDairyDailyResponse)
async def get_dairy_production(
    start_date: date | None = Query(None, description="Start date (inclusive)"),
    end_date: date | None = Query(None, description="End date (inclusive)"),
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
    Get dairy production records.
    
    Returns paginated dairy data.
    """
    ensure_datasource_access(principal, datasource_id)

    if start_date and end_date and start_date > end_date:
        raise HTTPException(
            status_code=400, 
            detail="start_date must be before or equal to end_date"
        )
    
    records, total = dairy_queries.get_production(
        db=db,
        start_date=start_date,
        end_date=end_date,
        datasource_id=datasource_id,
        page=page,
        page_size=page_size
    )
    
    return PaginatedDairyDailyResponse(
        data=records,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size
    )


@router.get("/period-summary", response_model=DairyPeriodSummaryRead)
async def get_dairy_period_summary(
    site_id: int = Query(..., ge=1),
    datasource_id: int = Query(..., ge=1, description="Dairy source at the selected site"),
    start_date: date = Query(..., description="First Cyprus calendar day (inclusive)"),
    end_date: date = Query(..., description="Last Cyprus calendar day (inclusive)"),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """Return mean daily yield per cow, estimated herd total and coverage for each measure."""
    ensure_datasource_access(principal, datasource_id)
    if start_date > end_date or (end_date - start_date).days >= 366:
        raise HTTPException(status_code=400, detail="Select a date range of 1 to 366 days")
    report = dairy_queries.get_period_summary(db, site_id, datasource_id, start_date, end_date)
    if report is None:
        raise HTTPException(status_code=404, detail="Datasource not found")
    return report


@router.get("/monthly-yield", response_model=list[MonthlyMilkYieldRead])
async def get_monthly_milk_yield(
    site_id: int = Query(..., ge=1),
    datasource_id: int = Query(..., ge=1, description="Dairy source at the selected site"),
    end_date: date = Query(..., description="Last Cyprus calendar day (inclusive)"),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """Return twelve monthly averages per cow, estimated herd totals and their respective day counts."""
    ensure_datasource_access(principal, datasource_id)
    if end_date.year < 2 or end_date > datetime.now(ZoneInfo("Europe/Nicosia")).date():
        raise HTTPException(status_code=422, detail="Select a valid historical end date")
    report = dairy_queries.get_monthly_yield(db, site_id, datasource_id, end_date)
    if report is None:
        raise HTTPException(status_code=404, detail="Datasource not found")
    return report


@router.get("/yield-vs-thi", response_model=MilkYieldThiReportRead)
async def get_milk_yield_vs_thi(
    site_id: int = Query(..., ge=1),
    start_date: date = Query(..., description="First Cyprus calendar day (inclusive)"),
    end_date: date = Query(..., description="Last Cyprus calendar day (inclusive)"),
    dairy_datasource_id: int = Query(..., ge=1, description="Dairy source at the selected site"),
    environmental_datasource_id: int = Query(..., ge=1, description="Environmental sensor at the selected site"),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """Compare milk yield per cow with daily mean THI and report Pearson r across paired days."""
    ensure_datasource_access(principal, dairy_datasource_id)
    ensure_datasource_access(principal, environmental_datasource_id)
    if start_date > end_date or (end_date - start_date).days >= 366:
        raise HTTPException(status_code=400, detail="Select a date range of 1 to 366 days")
    report = dairy_queries.get_milk_yield_vs_thi(
        db, site_id, start_date, end_date, dairy_datasource_id, environmental_datasource_id,
    )
    if report is None:
        raise HTTPException(status_code=404, detail="Datasource not found")
    return report


@router.get("/latest", response_model=DairyProductionRead)
async def get_latest_dairy(
    datasource_id: int = Query(..., description="Filter by datasource ID"),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """
    Get the most recent dairy production record.
    """
    ensure_datasource_access(principal, datasource_id)

    record = dairy_queries.get_latest(db, datasource_id)
    
    if not record:
        raise HTTPException(status_code=404, detail="No dairy data found")
    
    return DairyProductionRead.model_validate(record)


@router.get("/stats")
async def get_dairy_stats(
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(verify_api_key),
):
    """
    Get dairy data statistics.
    
    Returns counts, date ranges, and averages.
    """
    if not principal.is_superuser:
        raise HTTPException(status_code=403, detail="Not available for restricted principals")

    return dairy_queries.get_stats(db)
