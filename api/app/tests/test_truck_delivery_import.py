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


def upload(client, headers, rows, *, filename="receipts.csv"):
    data = csv_data(rows) if filename.endswith(".csv") else workbook_data(rows, filename.rsplit(".", 1)[1])
    return client.post("/api/v1/truck-deliveries/upload", headers=headers,
                       files={"file": (filename, data)})


@pytest.mark.parametrize("extension", ["csv", "xlsx", "xls"])
def test_formats_group_all_producers(extension):
    rows = source_rows()
    content = csv_data(rows) if extension == "csv" else workbook_data(rows, extension)
    groups = parse_file(f"receipts.{extension}", content)
    assert len(groups) == 1
    assert groups[0].total == Decimal("29876")
    assert [r.liters for r in groups[0].receipts if r.selected] == [Decimal("9794"), Decimal("13157")]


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


def test_upload_stores_every_producer_and_reupload_is_rejected(client, auth_headers, delivery_db):
    rows = source_rows()
    response = upload(client, auth_headers, rows)
    assert response.status_code == 200, response.text
    assert response.json() == {"inserted": 5, "groups": 1}
    deliveries = delivery_db.query(TruckMilkDelivery).order_by(TruckMilkDelivery.receipt_number).all()
    assert len(deliveries) == 5
    assert deliveries[0].cow_milk_delivered_liters == Decimal("9794")
    assert deliveries[4].cow_milk_delivered_liters == Decimal("0")
    assert all(d.total_cow_milk_in_truck_liters == Decimal("29876") for d in deliveries)
    assert all(d.cow_milk_delivered_kg is None and d.total_milk_in_truck_liters is None
               and d.silo_number is None for d in deliveries)
    assert delivery_db.query(TruckMilkDeliveryImportGroup).one().row_count == 5
    edited = client.patch(f"/api/v1/truck-deliveries/{deliveries[0].id}", headers=auth_headers,
                          json={"silo_number": 3, "production_batch_numbers": "B1"})
    assert edited.status_code == 200, edited.text
    again = upload(client, auth_headers, rows, filename="receipts.xlsx")
    assert again.status_code == 409, again.text
    assert delivery_db.query(TruckMilkDelivery).count() == 5


def test_duplicate_in_new_file_rolls_back_everything(client, auth_headers, delivery_db):
    rows = source_rows()
    assert upload(client, auth_headers, rows).status_code == 200
    rows[2][13] = "4.550,0"
    response = upload(client, auth_headers, rows)
    assert response.status_code == 409
    assert delivery_db.query(TruckMilkDelivery).count() == 5
    assert delivery_db.query(TruckMilkDeliveryImportGroup).one().total_cow_milk_liters == Decimal("29876")
    rows = source_rows()
    rows[1][13] = ""
    response = upload(client, auth_headers, rows)
    assert response.status_code == 422
    assert delivery_db.query(TruckMilkDelivery).count() == 5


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


def test_removed_route_and_pages(client, auth_headers, delivery_db):
    assert client.post("/api/v1/upload/data", headers=auth_headers).status_code == 404
    assert client.get("/truck-delivery-upload").status_code == 200
    assert client.get("/truck-delivery-form").status_code == 200


def test_multiple_receipts_from_same_farm_and_summary(client, auth_headers, delivery_db):
    rows = source_rows()
    extra = rows[1].copy()
    extra[7] = "112-006"
    extra[13] = "1.000,0"
    rows.append(extra)
    response = upload(client, auth_headers, rows)
    assert response.status_code == 200, response.text
    assert response.json()["inserted"] == 6
    blue = delivery_db.query(TruckMilkDelivery).filter_by(farm_of_origin=FARMS["1000790"]).all()
    assert len(blue) == 2
    assert all(record.total_cow_milk_in_truck_liters == Decimal("30876") for record in blue)
    summary = client.get("/api/v1/truck-deliveries/summary/monthly", headers=auth_headers)
    assert summary.status_code == 200, summary.text
    blue_summary = next(row for row in summary.json() if row["farm_of_origin"] == FARMS["1000790"])
    assert blue_summary["total_milk_liters"] == 10794
    assert blue_summary["total_milk_kg"] is None


def test_duplicate_rolls_back_other_new_groups(client, auth_headers, delivery_db):
    rows = source_rows()
    assert upload(client, auth_headers, rows).status_code == 200
    new = rows[1].copy()
    new[4] = "22/11/2026"
    new[7] = "112-new"
    rows.append(new)
    assert upload(client, auth_headers, rows).status_code == 409
    assert delivery_db.query(TruckMilkDeliveryImportGroup).count() == 1
    assert delivery_db.query(TruckMilkDelivery).count() == 5


def test_imported_receipt_fields_cannot_be_edited(client, auth_headers, delivery_db):
    assert upload(client, auth_headers, source_rows()).status_code == 200
    delivery = delivery_db.query(TruckMilkDelivery).first()
    response = client.patch(f"/api/v1/truck-deliveries/{delivery.id}", headers=auth_headers,
                            json={"receipt_number": "other"})
    assert response.status_code == 409
    assert delivery_db.query(TruckMilkDelivery).count() == 5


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


def test_invalid_file_rejected_and_partial_reupload_rejected(client, auth_headers, delivery_db):
    response = client.post("/api/v1/truck-deliveries/upload", headers=auth_headers,
                           files={"file": ("file.xlsx", b"not a workbook")})
    assert response.status_code == 422
    rows = source_rows()
    assert upload(client, auth_headers, rows).status_code == 200
    assert upload(client, auth_headers, rows[:-1]).status_code == 409
    assert delivery_db.query(TruckMilkDelivery).count() == 5


def add_receipt(client, headers, receipt="manual-1", producer="Other Farm", liters="100.50",
                day="2026-11-23", truck="24-tpa640"):
    return client.post("/api/v1/truck-deliveries/receipts", headers=headers, json={
        "reception_date": day, "truck_id": truck, "receipt_number": receipt,
        "producer_name": producer, "cow_milk_liters": liters,
    })


def group_state(db):
    db.expire_all()
    group = db.query(TruckMilkDeliveryImportGroup).one()
    totals = {d.total_cow_milk_in_truck_liters for d in db.query(TruckMilkDelivery).all()}
    return group.row_count, group.total_cow_milk_liters, totals


def test_form_adds_receipt_to_uploaded_group(client, auth_headers, delivery_db):
    assert upload(client, auth_headers, source_rows()).status_code == 200
    delivery = delivery_db.query(TruckMilkDelivery).order_by(TruckMilkDelivery.receipt_number).first()
    client.patch(f"/api/v1/truck-deliveries/{delivery.id}", headers=auth_headers,
                 json={"silo_number": 2, "production_batch_numbers": "B1"})
    response = add_receipt(client, auth_headers)
    assert response.status_code == 201, response.text
    assert group_state(delivery_db) == (6, Decimal("29976.50"), {Decimal("29976.50")})
    assert delivery.silo_number == 2 and delivery.production_batch_numbers == "B1"
    assert delivery_db.query(TruckMilkDeliveryImportGroup).count() == 1


def test_form_creates_group_and_normalizes_farm_name(client, auth_headers, delivery_db):
    response = add_receipt(client, auth_headers, producer=" " + FARMS["1000790"].lower() + "  ")
    assert response.status_code == 201, response.text
    assert delivery_db.query(TruckMilkDelivery).one().farm_of_origin == FARMS["1000790"]
    assert group_state(delivery_db) == (1, Decimal("100.50"), {Decimal("100.50")})
    assert delivery_db.query(TruckMilkDeliveryImportGroup).one().truck_id == "24-TPA640"


def test_form_rejects_duplicates_including_uploaded_and_kg_receipts(client, auth_headers, delivery_db):
    assert upload(client, auth_headers, source_rows()).status_code == 200
    assert add_receipt(client, auth_headers, receipt="112-002").status_code == 409
    assert add_receipt(client, auth_headers, receipt="112-005", producer="No cow milk").status_code == 409
    delivery_db.add(TruckMilkDelivery(
        reception_date=datetime(2026, 11, 23).date(), truck_id="KG", receipt_number="kg-1",
        farm_of_origin="Farm", cow_milk_delivered_kg=1, total_cow_milk_in_truck_kg=2,
        total_milk_in_truck_kg=2, silo_number=1,
    ))
    delivery_db.commit()
    assert add_receipt(client, auth_headers, receipt="kg-1").status_code == 409
    assert add_receipt(client, auth_headers, receipt="manual-1").status_code == 201
    assert add_receipt(client, auth_headers, receipt="manual-1").status_code == 409
    assert group_state(delivery_db)[:2] == (6, Decimal("29976.50"))


def test_upload_after_form_rejects_the_whole_file(client, auth_headers, delivery_db):
    assert add_receipt(client, auth_headers, receipt="112-002", liters="5").status_code == 201
    assert upload(client, auth_headers, source_rows()).status_code == 409
    assert group_state(delivery_db) == (1, Decimal("5"), {Decimal("5")})


@pytest.mark.parametrize("liters", ["0", "-1", "1.234", "abc"])
def test_form_validation(client, auth_headers, delivery_db, liters):
    assert add_receipt(client, auth_headers, liters=liters).status_code == 422
    assert delivery_db.query(TruckMilkDelivery).count() == 0
    assert delivery_db.query(TruckMilkDeliveryImportGroup).count() == 0


def test_form_group_total_limit_rolls_back(client, auth_headers, delivery_db):
    assert add_receipt(client, auth_headers, receipt="big", liters="9999999999.99").status_code == 201
    assert add_receipt(client, auth_headers, receipt="over", liters="0.01").status_code == 422
    assert group_state(delivery_db) == (1, Decimal("9999999999.99"), {Decimal("9999999999.99")})


def test_remove_receipt_updates_group_and_keeps_other_details(client, auth_headers, delivery_db):
    assert upload(client, auth_headers, source_rows()).status_code == 200
    kept = delivery_db.query(TruckMilkDelivery).filter_by(receipt_number="112-001").one()
    client.patch(f"/api/v1/truck-deliveries/{kept.id}", headers=auth_headers, json={"silo_number": 1})
    assert client.delete("/api/v1/truck-deliveries/receipts/112-002", headers=auth_headers).status_code == 204
    assert group_state(delivery_db) == (4, Decimal("25327"), {Decimal("25327")})
    assert kept.silo_number == 1
    assert delivery_db.query(TruckMilkDelivery).filter_by(receipt_number="112-002").count() == 0
    assert add_receipt(client, auth_headers, receipt="112-002", producer="Other Farm", liters="4549").status_code == 201
    assert group_state(delivery_db) == (5, Decimal("29876"), {Decimal("29876")})


def test_remove_selected_farm_receipt_by_number_and_by_id(client, auth_headers, delivery_db):
    assert upload(client, auth_headers, source_rows()).status_code == 200
    by_id = delivery_db.query(TruckMilkDelivery).filter_by(receipt_number="112-003").one()
    assert client.delete("/api/v1/truck-deliveries/receipts/112-001", headers=auth_headers).status_code == 204
    assert client.delete(f"/api/v1/truck-deliveries/{by_id.id}", headers=auth_headers).status_code == 204
    assert group_state(delivery_db) == (3, Decimal("6925"), {Decimal("6925")})


def test_remove_unknown_and_legacy_kg_receipt(client, auth_headers, delivery_db):
    assert client.delete("/api/v1/truck-deliveries/receipts/unknown", headers=auth_headers).status_code == 404
    delivery_db.add(TruckMilkDelivery(
        reception_date=datetime(2026, 11, 23).date(), truck_id="KG", receipt_number="kg-1",
        farm_of_origin="Farm", cow_milk_delivered_kg=1, total_cow_milk_in_truck_kg=2,
        total_milk_in_truck_kg=2, silo_number=1,
    ))
    delivery_db.commit()
    assert client.delete("/api/v1/truck-deliveries/receipts/kg-1", headers=auth_headers).status_code == 204
    assert delivery_db.query(TruckMilkDelivery).count() == 0


def test_form_preserves_silo_and_batch_details(client, auth_headers, delivery_db):
    response = client.post("/api/v1/truck-deliveries/receipts", headers=auth_headers, json={
        "reception_date": "2026-11-23", "truck_id": "truck",
        "receipt_number": "manual-storage", "producer_name": "Other Farm",
        "cow_milk_liters": "100.25", "silo_number": 2,
        "production_batch_numbers": "B1", "batch_produced_date": "2026-11-24",
    })
    assert response.status_code == 201, response.text
    record = delivery_db.query(TruckMilkDelivery).one()
    assert record.silo_number == 2
    assert record.production_batch_numbers == "B1"
    assert record.batch_produced_date.isoformat() == "2026-11-24"


def test_form_rejects_invalid_silo_without_creating_receipt(client, auth_headers, delivery_db):
    response = client.post("/api/v1/truck-deliveries/receipts", headers=auth_headers, json={
        "reception_date": "2026-11-23", "truck_id": "truck",
        "receipt_number": "manual-invalid", "producer_name": "Other Farm",
        "cow_milk_liters": "100", "silo_number": 4,
    })
    assert response.status_code == 422
    assert delivery_db.query(TruckMilkDelivery).count() == 0


def test_entry_and_search_pages_expose_expected_controls(client):
    form = client.get("/truck-delivery-form").text
    assert 'id="receiptForm"' in form
    assert 'id="removeForm"' in form
    assert 'id="deliveryForm"' not in form
    assert 'id="cow_milk_delivered_kg"' not in form
    search = client.get("/truck-delivery-search").text
    assert '<option value="blue" selected>Blue Farm</option>' in search
    assert '<option value="lk">LK Farm</option>' in search
    assert '<option value="">All producers</option>' in search


def test_farm_filter_applies_before_pagination_and_to_summary(client, auth_headers, delivery_db):
    assert upload(client, auth_headers, source_rows()).status_code == 200
    delivery_db.add(TruckMilkDelivery(
        reception_date=datetime(2026, 11, 23).date(), truck_id="KG", receipt_number="kg-blue",
        farm_of_origin="Blue Farm", cow_milk_delivered_kg=10,
        total_cow_milk_in_truck_kg=20, total_milk_in_truck_kg=20, silo_number=1,
    ))
    delivery_db.commit()
    result = client.get("/api/v1/truck-deliveries/?farm=blue&page_size=1", headers=auth_headers)
    assert result.status_code == 200, result.text
    assert result.json()["total"] == 2
    assert len(result.json()["data"]) == 1
    summary = client.get("/api/v1/truck-deliveries/summary/monthly?farm=blue", headers=auth_headers)
    assert summary.status_code == 200, summary.text
    assert {row["farm_of_origin"] for row in summary.json()} == {FARMS["1000790"], "Blue Farm"}
    lk = client.get("/api/v1/truck-deliveries/?farm=lk", headers=auth_headers)
    assert lk.json()["total"] == 1
    assert lk.json()["data"][0]["farm_of_origin"] == FARMS["1002725"]
    assert client.get("/api/v1/truck-deliveries/", headers=auth_headers).json()["total"] == 6
    assert client.get("/api/v1/truck-deliveries/?farm=other", headers=auth_headers).status_code == 422


def test_remove_last_receipt_leaves_empty_group_that_can_be_reused(client, auth_headers, delivery_db):
    assert add_receipt(client, auth_headers, receipt="a/1", liters="7").status_code == 201
    assert client.delete("/api/v1/truck-deliveries/receipts/a/1", headers=auth_headers).status_code == 204
    assert group_state(delivery_db) == (0, Decimal("0"), set())
    assert add_receipt(client, auth_headers, receipt="a/1", liters="7").status_code == 201
    assert group_state(delivery_db) == (1, Decimal("7"), {Decimal("7")})


def test_truck_delivery_workflows_without_api_key(client, delivery_db):
    assert upload(client, {}, source_rows()).status_code == 200
    result = client.get("/api/v1/truck-deliveries/")
    assert result.status_code == 200
    assert result.json()["total"] == 5
    assert client.get("/api/v1/truck-deliveries/summary/monthly").status_code == 200
    record_id = result.json()["data"][0]["id"]
    assert client.patch(f"/api/v1/truck-deliveries/{record_id}", json={"silo_number": 1}).status_code == 200
    payload = {"reception_date": "2026-11-23", "truck_id": "T", "receipt_number": "r",
               "producer_name": "P", "cow_milk_liters": "1"}
    assert client.post("/api/v1/truck-deliveries/receipts", json=payload).status_code == 201
    assert client.delete("/api/v1/truck-deliveries/receipts/r").status_code == 204
