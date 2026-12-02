"""Truck milk delivery endpoints."""

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session
from sqlalchemy import func, extract
from sqlalchemy.exc import IntegrityError
from datetime import date
from typing import Optional

from app.db.session import get_db
from shared.models import TruckMilkDelivery, TruckMilkDeliveryImportGroup
from app.truck_delivery_import import MAX_FILE_BYTES, ImportValidationError, parse_file
from shared.schemas import (
    TruckMilkDeliveryCreate,
    TruckMilkDeliveryRead,
    TruckMilkDeliveryUpdate,
    PaginatedResponse,
)

router = APIRouter()


@router.post("/upload")
async def upload_deliveries(
    file: UploadFile = File(...),
    complete_groups: bool = Form(...),
    db: Session = Depends(get_db),
):
    """Import complete vehicle/date groups from a producer receipt export."""
    if not complete_groups:
        raise HTTPException(status_code=400, detail="Confirm that each vehicle/date group is complete.")
    if not file.filename:
        raise HTTPException(status_code=400, detail="A filename is required.")
    content = await file.read(MAX_FILE_BYTES + 1)
    try:
        groups = parse_file(file.filename, content)
    except ImportValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    inserted = 0
    skipped = 0
    try:
        for group in groups:
            existing_group = db.query(TruckMilkDeliveryImportGroup).filter_by(
                reception_date=group.day, truck_id=group.truck
            ).first()
            if existing_group and existing_group.fingerprint != group.fingerprint:
                raise HTTPException(
                    status_code=409,
                    detail=f"Conflicting or incomplete group: {group.day} / {group.truck}.",
                )
            if not existing_group:
                existing_group = TruckMilkDeliveryImportGroup(
                    reception_date=group.day, truck_id=group.truck,
                    fingerprint=group.fingerprint, row_count=len(group.receipts),
                    total_cow_milk_liters=group.total,
                )
                db.add(existing_group)
                db.flush()
                is_new = True
            else:
                is_new = False

            for receipt in group.receipts:
                if not receipt.selected:
                    continue
                existing = db.query(TruckMilkDelivery).filter_by(receipt_number=receipt.receipt).first()
                if existing:
                    if (not is_new and existing.import_group_id == existing_group.id
                            and existing.reception_date == group.day
                            and existing.truck_id == group.truck
                            and existing.farm_of_origin == receipt.producer_name
                            and existing.cow_milk_delivered_liters == receipt.liters
                            and existing.total_cow_milk_in_truck_liters == group.total):
                        skipped += 1
                        continue
                    raise HTTPException(
                        status_code=409,
                        detail=f"Row {receipt.line}: receipt {receipt.receipt!r} conflicts with an existing delivery.",
                    )
                if not is_new:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Row {receipt.line}: previously imported receipt {receipt.receipt!r} is missing.",
                    )
                db.add(TruckMilkDelivery(
                    reception_date=group.day,
                    truck_id=group.truck,
                    receipt_number=receipt.receipt,
                    farm_of_origin=receipt.producer_name,
                    cow_milk_delivered_liters=receipt.liters,
                    total_cow_milk_in_truck_liters=group.total,
                    import_group_id=existing_group.id,
                ))
                inserted += 1
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="An upload or receipt conflicts with another transaction; refresh and retry.",
        ) from exc
    return {"inserted": inserted, "skipped": skipped, "groups": len(groups)}


@router.post("/", response_model=TruckMilkDeliveryRead, status_code=201)
def create_delivery(
    payload: TruckMilkDeliveryCreate,
    db: Session = Depends(get_db),
):
    """Record a new truck milk delivery."""
    existing = db.query(TruckMilkDelivery).filter(
        TruckMilkDelivery.receipt_number == payload.receipt_number
    ).first()
    if existing:
        raise HTTPException(
            status_code=409,
            detail=f"Delivery with receipt number '{payload.receipt_number}' already exists.",
        )

    delivery = TruckMilkDelivery(**payload.model_dump())
    db.add(delivery)
    db.commit()
    db.refresh(delivery)
    return TruckMilkDeliveryRead.model_validate(delivery)


@router.get("/", response_model=PaginatedResponse)
def list_deliveries(
    start_date: Optional[date] = Query(None, description="Filter by reception date (from)"),
    end_date: Optional[date] = Query(None, description="Filter by reception date (to)"),
    truck_id: Optional[str] = Query(None, description="Filter by truck identifier"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """List truck milk deliveries with optional filters."""
    if start_date and end_date and start_date > end_date:
        raise HTTPException(
            status_code=400, detail="start_date must be before or equal to end_date"
        )

    q = db.query(TruckMilkDelivery)
    if start_date:
        q = q.filter(TruckMilkDelivery.reception_date >= start_date)
    if end_date:
        q = q.filter(TruckMilkDelivery.reception_date <= end_date)
    if truck_id:
        q = q.filter(TruckMilkDelivery.truck_id == truck_id)

    total = q.count()
    records = (
        q.order_by(TruckMilkDelivery.reception_date.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    return PaginatedResponse(
        data=[TruckMilkDeliveryRead.model_validate(r) for r in records],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
    )


@router.get("/{delivery_id}", response_model=TruckMilkDeliveryRead)
def get_delivery(delivery_id: int, db: Session = Depends(get_db)):
    """Get a single truck milk delivery by ID."""
    delivery = db.get(TruckMilkDelivery, delivery_id)
    if not delivery:
        raise HTTPException(status_code=404, detail="Delivery not found")
    return TruckMilkDeliveryRead.model_validate(delivery)


@router.patch("/{delivery_id}", response_model=TruckMilkDeliveryRead)
def update_delivery(
    delivery_id: int,
    payload: TruckMilkDeliveryUpdate,
    db: Session = Depends(get_db),
):
    """Partially update a truck milk delivery (e.g. fill in batch info)."""
    delivery = db.get(TruckMilkDelivery, delivery_id)
    if not delivery:
        raise HTTPException(status_code=404, detail="Delivery not found")

    updates = payload.model_dump(exclude_unset=True)
    if delivery.import_group_id is not None and set(updates) - {
        "silo_number", "production_batch_numbers", "batch_produced_date"
    }:
        raise HTTPException(status_code=409, detail="Imported receipt fields cannot be edited.")
    if "receipt_number" in updates and updates["receipt_number"] != delivery.receipt_number:
        conflict = db.query(TruckMilkDelivery).filter(
            TruckMilkDelivery.receipt_number == updates["receipt_number"]
        ).first()
        if conflict:
            raise HTTPException(
                status_code=409,
                detail=f"Receipt number '{updates['receipt_number']}' already used by delivery {conflict.id}.",
            )

    for field, value in updates.items():
        setattr(delivery, field, value)

    db.commit()
    db.refresh(delivery)
    return TruckMilkDeliveryRead.model_validate(delivery)


@router.get("/summary/monthly", response_model=list[dict])
def get_monthly_summary(
    start_date: Optional[date] = Query(None, description="Filter by reception date (from)"),
    end_date: Optional[date] = Query(None, description="Filter by reception date (to)"),
    db: Session = Depends(get_db),
):
    """Get farm-delivered cow milk by month, separately in kilograms and liters."""
    if start_date and end_date and start_date > end_date:
        raise HTTPException(
            status_code=400, detail="start_date must be before or equal to end_date"
        )
    
    # Build query for monthly aggregation
    q = db.query(
        extract('year', TruckMilkDelivery.reception_date).label('year'),
        extract('month', TruckMilkDelivery.reception_date).label('month'),
        TruckMilkDelivery.farm_of_origin,
        func.sum(TruckMilkDelivery.cow_milk_delivered_kg).label('total_milk_kg'),
        func.sum(TruckMilkDelivery.cow_milk_delivered_liters).label('total_milk_liters'),
        func.count(TruckMilkDelivery.id).label('delivery_count'),
    )
    
    if start_date:
        q = q.filter(TruckMilkDelivery.reception_date >= start_date)
    if end_date:
        q = q.filter(TruckMilkDelivery.reception_date <= end_date)
    
    q = q.group_by(
        extract('year', TruckMilkDelivery.reception_date),
        extract('month', TruckMilkDelivery.reception_date),
        TruckMilkDelivery.farm_of_origin
    ).order_by('year', 'month', TruckMilkDelivery.farm_of_origin)
    
    results = q.all()
    
    return [
        {
            "year": int(r.year),
            "month": int(r.month),
            "farm_of_origin": r.farm_of_origin,
            "total_milk_kg": float(r.total_milk_kg) if r.total_milk_kg is not None else None,
            "total_milk_liters": float(r.total_milk_liters) if r.total_milk_liters is not None else None,
            "delivery_count": r.delivery_count,
        }
        for r in results
    ]


@router.delete("/{delivery_id}", status_code=204)
def delete_delivery(delivery_id: int, db: Session = Depends(get_db)):
    """Delete a truck milk delivery record."""
    delivery = db.get(TruckMilkDelivery, delivery_id)
    if not delivery:
        raise HTTPException(status_code=404, detail="Delivery not found")
    if delivery.import_group_id is not None:
        raise HTTPException(
            status_code=409,
            detail="Imported deliveries cannot be deleted individually because they belong to a complete import group.",
        )
    db.delete(delivery)
    db.commit()
