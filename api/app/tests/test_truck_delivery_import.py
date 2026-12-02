"""Tests for receipt export parsing and transactional uploads."""
import csv
import io
from datetime import datetime
from decimal import Decimal

import openpyxl
import pytest
import xlwt
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.session import get_db
from app.main import app
from app.truck_delivery_import import FARMS, HEADERS, ImportValidationError, parse_file
from shared.models import TruckMilkDelivery, TruckMilkDeliveryImportGroup


def source_rows():
    header = [""] * 14
    for index, value in HEADERS.items():
        header[index] = value
    rows = [header]
    for code, name, receipt, amount in [
        ("1000790", FARMS["1000790"], "112-001", "9.794,0"),
        ("123", "Other Farm", "112-002", "4.549,0"),
        ("1002725", FARMS["1002725"], "112-003", "13.157,0"),
        ("456", "Other Farm 2", "112-004", "2.376,0"),
        ("789", "No cow milk", "112-005", ""),
    ]:
        row = [""] * 14
        row[1], row[2], row[4], row[6], row[7], row[13] = (
            code, name, "23/11/2026", "24-TPA640", receipt, amount
        )
        rows.append(row)
    return rows


def csv_data(rows):
    output = io.StringIO(newline="")
    csv.writer(output, delimiter=";").writerows(rows)
    return output.getvalue().encode("utf-8-sig")


def workbook_data(rows, extension):
    output = io.BytesIO()
    if extension == "xlsx":
        book = openpyxl.Workbook()
        sheet = book.active
        for row in rows:
            sheet.append(row)
        sheet["E2"] = datetime(2026, 11, 23)
        sheet["N2"] = 9794.0
        book.save(output)
    else:
        book = xlwt.Workbook()
        sheet = book.add_sheet("Receipts")
        for index, row in enumerate(rows):
            for col, value in enumerate(row):
                sheet.write(index, col, value)
        book.save(output)
    return output.getvalue()


@pytest.fixture
def delivery_db(client):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    TruckMilkDeliveryImportGroup.__table__.create(engine)
    TruckMilkDelivery.__table__.create(engine)
    session = Session(engine)
    app.dependency_overrides[get_db] = lambda: session
    yield session
    session.close()
    engine.dispose()


def upload(client, headers, rows, *, confirm="true", filename="receipts.csv"):
    data = csv_data(rows) if filename.endswith(".csv") else workbook_data(rows, filename.rsplit(".", 1)[1])
    return client.post("/api/v1/truck-deliveries/upload", headers=headers,
                       data={"complete_groups": confirm}, files={"file": (filename, data)})


@pytest.mark.parametrize("extension", ["csv", "xlsx", "xls"])
def test_formats_group_all_producers(extension):
    rows = source_rows()
    content = csv_data(rows) if extension == "csv" else workbook_data(rows, extension)
    groups = parse_file(f"receipts.{extension}", content)
    assert len(groups) == 1
    assert groups[0].total == Decimal("29876")
    assert [r.liters for r in groups[0].receipts if r.selected] == [Decimal("9794"), Decimal("13157")]


def test_format_fingerprints_are_stable():
    rows = source_rows()
    fingerprints = [
        parse_file("receipts.csv", csv_data(rows))[0].fingerprint,
        parse_file("receipts.xlsx", workbook_data(rows, "xlsx"))[0].fingerprint,
        parse_file("receipts.xls", workbook_data(rows, "xls"))[0].fingerprint,
    ]
    assert len(set(fingerprints)) == 1


def test_footer_must_match():
    rows = source_rows()
    footer = [""] * 14
    footer[13] = "29.876,0"
    rows.append(footer)
    assert len(parse_file("receipts.csv", csv_data(rows))) == 1
    footer[13] = "29.875,0"
    with pytest.raises(ImportValidationError, match="summary total"):
        parse_file("receipts.csv", csv_data(rows))


@pytest.mark.parametrize("value", ["", "0", "-1", "3,141", "nonsense"])
def test_selected_farm_quantity_is_required(value):
    rows = source_rows()
    rows[1][13] = value
    with pytest.raises(ImportValidationError):
        parse_file("receipts.csv", csv_data(rows))


def test_mismatched_farm_and_duplicate_receipt_rejected():
    rows = source_rows()
    rows[1][1] = "1002725"
    with pytest.raises(ImportValidationError, match="do not match"):
        parse_file("receipts.csv", csv_data(rows))
    rows = source_rows()
    rows[2][7] = rows[1][7]
    with pytest.raises(ImportValidationError, match="duplicate receipt"):
        parse_file("receipts.csv", csv_data(rows))


def test_upload_persists_liters_and_reupload_is_idempotent(client, auth_headers, delivery_db):
    rows = source_rows()
    response = upload(client, auth_headers, rows)
    assert response.status_code == 200, response.text
    assert response.json() == {"inserted": 2, "skipped": 0, "groups": 1}
    deliveries = delivery_db.query(TruckMilkDelivery).order_by(TruckMilkDelivery.receipt_number).all()
    assert len(deliveries) == 2
    assert deliveries[0].cow_milk_delivered_liters == Decimal("9794")
    assert all(d.total_cow_milk_in_truck_liters == Decimal("29876") for d in deliveries)
    assert all(d.cow_milk_delivered_kg is None and d.total_milk_in_truck_liters is None
               and d.silo_number is None for d in deliveries)
    edited = client.patch(f"/api/v1/truck-deliveries/{deliveries[0].id}", headers=auth_headers,
                          json={"silo_number": 3, "production_batch_numbers": "B1"})
    assert edited.status_code == 200, edited.text
    again = upload(client, auth_headers, rows, filename="receipts.xlsx")
    assert again.status_code == 200, again.text
    assert again.json() == {"inserted": 0, "skipped": 2, "groups": 1}


def test_conflicting_group_and_invalid_file_roll_back(client, auth_headers, delivery_db):
    rows = source_rows()
    assert upload(client, auth_headers, rows).status_code == 200
    rows[2][13] = "4.550,0"
    response = upload(client, auth_headers, rows)
    assert response.status_code == 409
    assert delivery_db.query(TruckMilkDelivery).count() == 2
    assert delivery_db.query(TruckMilkDeliveryImportGroup).count() == 1
    rows = source_rows()
    rows[1][13] = ""
    response = upload(client, auth_headers, rows)
    assert response.status_code == 422
    assert delivery_db.query(TruckMilkDelivery).count() == 2


def test_import_rejects_receipt_collision_with_legacy_record(client, auth_headers, delivery_db):
    delivery_db.add(TruckMilkDelivery(
        reception_date=datetime(2026, 11, 23).date(), truck_id="24-TPA640",
        receipt_number="112-001", farm_of_origin="legacy",
        cow_milk_delivered_kg=10, total_cow_milk_in_truck_kg=20,
        total_milk_in_truck_kg=20, silo_number=1,
    ))
    delivery_db.commit()
    response = upload(client, auth_headers, source_rows())
    assert response.status_code == 409
    assert delivery_db.query(TruckMilkDeliveryImportGroup).count() == 0
    assert delivery_db.query(TruckMilkDelivery).count() == 1


def test_confirmation_and_removed_route(client, auth_headers, delivery_db):
    assert upload(client, auth_headers, source_rows(), confirm="false").status_code == 400
    assert client.post("/api/v1/upload/data", headers=auth_headers).status_code == 404
    assert client.get("/truck-delivery-upload").status_code == 200


def test_multiple_receipts_from_same_farm_and_summary(client, auth_headers, delivery_db):
    rows = source_rows()
    extra = rows[1].copy()
    extra[7] = "112-006"
    extra[13] = "1.000,0"
    rows.append(extra)
    response = upload(client, auth_headers, rows)
    assert response.status_code == 200, response.text
    assert response.json()["inserted"] == 3
    blue = delivery_db.query(TruckMilkDelivery).filter_by(farm_of_origin=FARMS["1000790"]).all()
    assert len(blue) == 2
    assert all(record.total_cow_milk_in_truck_liters == Decimal("30876") for record in blue)
    summary = client.get("/api/v1/truck-deliveries/summary/monthly", headers=auth_headers)
    assert summary.status_code == 200, summary.text
    blue_summary = next(row for row in summary.json() if row["farm_of_origin"] == FARMS["1000790"])
    assert blue_summary["total_milk_liters"] == 10794
    assert blue_summary["total_milk_kg"] is None


def test_group_conflict_rolls_back_other_new_groups(client, auth_headers, delivery_db):
    rows = source_rows()
    assert upload(client, auth_headers, rows).status_code == 200
    new = rows[1].copy()
    new[4] = "22/11/2026"
    new[7] = "112-new"
    rows.append(new)
    rows[2][13] = "4.550,0"
    assert upload(client, auth_headers, rows).status_code == 409
    assert delivery_db.query(TruckMilkDeliveryImportGroup).count() == 1
    assert delivery_db.query(TruckMilkDelivery).count() == 2


def test_imported_receipt_cannot_be_edited_or_deleted(client, auth_headers, delivery_db):
    assert upload(client, auth_headers, source_rows()).status_code == 200
    delivery = delivery_db.query(TruckMilkDelivery).first()
    response = client.patch(f"/api/v1/truck-deliveries/{delivery.id}", headers=auth_headers,
                            json={"receipt_number": "other"})
    assert response.status_code == 409
    response = client.delete(f"/api/v1/truck-deliveries/{delivery.id}", headers=auth_headers)
    assert response.status_code == 409
    assert delivery_db.query(TruckMilkDelivery).count() == 2


def test_workbook_requires_one_matching_sheet():
    book = openpyxl.Workbook()
    for row in source_rows():
        book.active.append(row)
    second = book.create_sheet("Other matching sheet")
    for row in source_rows():
        second.append(row)
    output = io.BytesIO()
    book.save(output)
    with pytest.raises(ImportValidationError, match="exactly one worksheet"):
        parse_file("receipts.xlsx", output.getvalue())


def test_invalid_file_and_incomplete_group_rejected(client, auth_headers, delivery_db):
    response = client.post("/api/v1/truck-deliveries/upload", headers=auth_headers,
                           data={"complete_groups": "true"},
                           files={"file": ("file.xlsx", b"not a workbook")})
    assert response.status_code == 422
    rows = source_rows()
    assert upload(client, auth_headers, rows).status_code == 200
    assert upload(client, auth_headers, rows[:-1]).status_code == 409
    assert delivery_db.query(TruckMilkDelivery).count() == 2
