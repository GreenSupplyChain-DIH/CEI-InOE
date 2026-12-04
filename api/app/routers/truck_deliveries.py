"""Truck milk delivery endpoints."""

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session
from sqlalchemy import func, extract
from sqlalchemy.exc import IntegrityError
from datetime import date
from decimal import Decimal
from typing import Literal, Optional

from app.db.session import get_db
from shared.models import TruckMilkDelivery, TruckMilkDeliveryImportGroup
from app.truck_delivery_import import (
    FARMS, MAX_FILE_BYTES, MAX_QUANTITY, ImportValidationError, Receipt,
    normalized, parse_file, vehicle,
)
from shared.schemas import (
    TruckMilkDeliveryCreate,
    TruckMilkDeliveryRead,
    TruckMilkDeliveryUpdate,
    TruckMilkReceiptAdd,
    PaginatedResponse,
)

router = APIRouter()


FARM_NAMES = {normalized(name): name for name in FARMS.values()}


def farm_names(farm: Literal["blue", "lk"]) -> tuple[str, str]:
    if farm == "blue":
        return (FARMS["1000790"], "Blue Farm")
    return (FARMS["1002725"], "LK Farm")


def refresh_total(db: Session, group: TruckMilkDeliveryImportGroup, delta: Decimal) -> None:
    """Apply a change to the group's liter total and copy it to every receipt in the group."""
    group.total_cow_milk_liters += delta
    if group.total_cow_milk_liters > MAX_QUANTITY:
        raise HTTPException(status_code=422, detail="The vehicle/date group total exceeds the database limit.")
    db.flush()
    db.query(TruckMilkDelivery).filter_by(import_group_id=group.id).update(
        {"total_cow_milk_in_truck_liters": group.total_cow_milk_liters}
    )


def add_receipts(
    db: Session, day: date, truck: str, receipts: list[Receipt], *,
    silo_number: Optional[int] = None, production_batch_numbers: Optional[str] = None,
    batch_produced_date: Optional[date] = None,
) -> int:
    """Add receipts from any producer to a vehicle/date group, creating the group if needed."""
    group = db.query(TruckMilkDeliveryImportGroup).filter_by(
        reception_date=day, truck_id=truck
    ).with_for_update().first()
    if group is None:
        group = TruckMilkDeliveryImportGroup(
            reception_date=day, truck_id=truck, row_count=0, total_cow_milk_liters=Decimal(0)
        )
        db.add(group)
        db.flush()
    added = Decimal(0)
    for receipt in receipts:
        if db.query(TruckMilkDelivery).filter_by(receipt_number=receipt.receipt).first():
            raise HTTPException(status_code=409, detail=f"Receipt {receipt.receipt!r} already exists.")
        liters = receipt.liters or Decimal(0)
        added += liters
        db.add(TruckMilkDelivery(
            reception_date=day,
            truck_id=truck,
            receipt_number=receipt.receipt,
            farm_of_origin=receipt.producer_name,
            cow_milk_delivered_liters=liters,
            total_cow_milk_in_truck_liters=Decimal(0),
            import_group_id=group.id,
            silo_number=silo_number,
            production_batch_numbers=production_batch_numbers,
            batch_produced_date=batch_produced_date,
        ))
    group.row_count += len(receipts)
    refresh_total(db, group, added)
    return len(receipts)


def remove_receipt(db: Session, delivery: TruckMilkDelivery) -> None:
    """Remove a liter receipt and subtract its quantity from its group total."""
    group = db.query(TruckMilkDeliveryImportGroup).filter_by(
        id=delivery.import_group_id
    ).with_for_update().one()
    delivery = db.query(TruckMilkDelivery).filter_by(id=delivery.id).populate_existing().first()
    if delivery is None:
        raise HTTPException(status_code=404, detail="Receipt not found.")
    amount = delivery.cow_milk_delivered_liters or Decimal(0)
    db.delete(delivery)
    group.row_count -= 1
    db.flush()
    refresh_total(db, group, -amount)


def commit_or_409(db: Session, work):
    """Run work in one transaction; any failure leaves the database unchanged."""
    try:
        result = work()
        db.commit()
        return result
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A receipt conflicts with another request; refresh and retry.",
        ) from exc


@router.post("/upload")
async def upload_deliveries(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Add the receipts of every producer in an export; any duplicate rejects the whole file."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="A filename is required.")
    content = await file.read(MAX_FILE_BYTES + 1)
    try:
        groups = parse_file(file.filename, content)
    except ImportValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    inserted = commit_or_409(db, lambda: sum(
        add_receipts(db, group.day, group.truck, list(group.receipts)) for group in groups
    ))
    return {"inserted": inserted, "groups": len(groups)}


@router.post("/receipts", status_code=201)
def add_receipt(payload: TruckMilkReceiptAdd, db: Session = Depends(get_db)):
    """Add a receipt, in liters, for any producer to a vehicle/date group."""
    truck = vehicle(payload.truck_id)
    receipt_number = payload.receipt_number.strip()
    name = " ".join(payload.producer_name.split())
    name = FARM_NAMES.get(normalized(name), name)
    if not truck or not receipt_number or not name:
        raise HTTPException(status_code=422, detail="Vehicle, receipt number and producer are required.")
    item = Receipt(0, receipt_number, "", name, payload.cow_milk_liters, False)
    commit_or_409(db, lambda: add_receipts(
        db, payload.reception_date, truck, [item], silo_number=payload.silo_number,
        production_batch_numbers=payload.production_batch_numbers,
        batch_produced_date=payload.batch_produced_date,
    ))
    return {"receipt_number": receipt_number}


@router.delete("/receipts/{receipt_number:path}", status_code=204)
def delete_receipt(receipt_number: str, db: Session = Depends(get_db)):
    """Remove a receipt, updating its vehicle/date group total when applicable."""
    def work():
        delivery = db.query(TruckMilkDelivery).filter_by(receipt_number=receipt_number).first()
        if delivery is None:
            raise HTTPException(status_code=404, detail="Receipt not found.")
        if delivery.import_group_id is None:
            db.delete(delivery)
        else:
            remove_receipt(db, delivery)
    commit_or_409(db, work)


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
    farm: Optional[Literal["blue", "lk"]] = Query(None, description="Filter by farm"),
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
    if farm:
        q = q.filter(TruckMilkDelivery.farm_of_origin.in_(farm_names(farm)))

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
    farm: Optional[Literal["blue", "lk"]] = Query(None, description="Filter by farm"),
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
    if farm:
        q = q.filter(TruckMilkDelivery.farm_of_origin.in_(farm_names(farm)))
    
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
        commit_or_409(db, lambda: remove_receipt(db, delivery))
        return
    db.delete(delivery)
    db.commit()
