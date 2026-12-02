"""Parse producer receipt exports into complete vehicle/date groups."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import openpyxl
import xlrd
from openpyxl.utils.exceptions import InvalidFileException
from zipfile import BadZipFile, ZipFile

HEADERS = {
    1: "Κωδ. Παραγωγού",
    2: "Ονοματεπώνυμο Παραγωγού",
    4: "Ημ/νία Άφιξης",
    6: "Αρ. Κυκλοφορίας Βυτίου",
    7: "Αρ. Παραστατικού",
    13: "ΑΓΕΛΑΔΙΝΟ ΓΑΛΑ - Ποσότητα σε Λίτρα",
}
FARMS = {
    "1000790": "Κ.& N. ΚΑΛΛΕΝΟΣ ΦΑΡΜΑ ΛΤΔ",
    "1002725": "L.K. DAIRY FARM LTD",
}
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_ROWS = 100_000
MAX_QUANTITY = Decimal("9999999999.99")


class ImportValidationError(ValueError):
    pass


def clean(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return unicodedata.normalize("NFC", str(value)).strip()


def normalized(value: object) -> str:
    return " ".join(clean(value).split()).casefold()


def vehicle(value: object) -> str:
    return " ".join(clean(value).split()).upper()


def quantity(value: object, location: str) -> Decimal | None:
    text = clean(value)
    if not text:
        return None
    try:
        if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
            number = Decimal(str(value))
        else:
            if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,\d+)?", text):
                raise ValueError
            number = Decimal(text.replace(".", "").replace(",", "."))
        if not number.is_finite() or number < 0 or number > MAX_QUANTITY or number.as_tuple().exponent < -2:
            raise ValueError
        return number
    except (InvalidOperation, ValueError):
        raise ImportValidationError(f"{location}: invalid cow-milk quantity {text!r}.") from None


def arrival(value: object, location: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(clean(value), "%d/%m/%Y").date()
    except ValueError:
        raise ImportValidationError(f"{location}: invalid arrival date {clean(value)!r}.") from None


def matches_header(row: tuple | list) -> bool:
    return all(len(row) > index and clean(row[index]) == expected for index, expected in HEADERS.items())


def excel_text(cell) -> object:
    value = cell.value
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        fmt = str(cell.number_format).split(";")[0]
        if re.fullmatch(r"0+", fmt) and value == int(value):
            return str(int(value)).zfill(len(fmt))
    return value


def file_rows(filename: str, data: bytes) -> list[tuple[int, list]]:
    extension = Path(filename).suffix.lower()
    if not data or len(data) > MAX_FILE_BYTES:
        raise ImportValidationError("File is empty or exceeds the 10 MiB limit.")
    if extension == ".csv":
        try:
            text = data.decode("utf-8-sig")
            rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=";", strict=True))
        except (UnicodeDecodeError, csv.Error) as exc:
            raise ImportValidationError(f"Invalid UTF-8 semicolon CSV: {exc}") from exc
        if not rows or not matches_header(rows[0]):
            raise ImportValidationError("CSV headers do not match the expected receipt export.")
        return [(index, row) for index, row in enumerate(rows[1:], 2)]
    if extension == ".xlsx":
        try:
            with ZipFile(io.BytesIO(data)) as archive:
                if sum(member.file_size for member in archive.infolist()) > 100 * 1024 * 1024:
                    raise ImportValidationError("Uncompressed workbook exceeds the 100 MiB limit.")
            book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            candidates = []
            for sheet in book.worksheets:
                it = sheet.iter_rows()
                header = next(it, ())
                if matches_header([cell.value for cell in header]):
                    rows = []
                    for index, row in enumerate(it, 2):
                        if index > MAX_ROWS + 1:
                            raise ImportValidationError("Worksheet exceeds the row limit.")
                        rows.append((index, [excel_text(cell) for cell in row]))
                    candidates.append(rows)
            book.close()
        except (BadZipFile, InvalidFileException, OSError, ValueError, KeyError) as exc:
            if isinstance(exc, ImportValidationError):
                raise
            raise ImportValidationError(f"Invalid XLSX workbook: {exc}") from exc
        if len(candidates) != 1:
            raise ImportValidationError("Workbook must contain exactly one worksheet with the expected headers.")
        return candidates[0]
    if extension == ".xls":
        try:
            book = xlrd.open_workbook(file_contents=data)
            candidates = []
            for sheet in book.sheets():
                if sheet.nrows and matches_header(sheet.row_values(0)):
                    if sheet.nrows > MAX_ROWS + 1:
                        raise ImportValidationError("Worksheet exceeds the row limit.")
                    rows = []
                    for index in range(1, sheet.nrows):
                        cells = sheet.row(index)
                        row = [cell.value for cell in cells]
                        if len(cells) > 4 and cells[4].ctype == xlrd.XL_CELL_DATE:
                            row[4] = xlrd.xldate.xldate_as_datetime(cells[4].value, book.datemode)
                        rows.append((index + 1, row))
                    candidates.append(rows)
        except (xlrd.XLRDError, ValueError, IndexError) as exc:
            if isinstance(exc, ImportValidationError):
                raise
            raise ImportValidationError(f"Invalid XLS workbook: {exc}") from exc
        if len(candidates) != 1:
            raise ImportValidationError("Workbook must contain exactly one worksheet with the expected headers.")
        return candidates[0]
    raise ImportValidationError("Only .csv, .xlsx and .xls files are supported.")


@dataclass(frozen=True)
class Receipt:
    line: int
    receipt: str
    producer_code: str
    producer_name: str
    liters: Decimal | None
    selected: bool


@dataclass(frozen=True)
class Group:
    day: date
    truck: str
    receipts: tuple[Receipt, ...]
    total: Decimal
    fingerprint: str


def parse_file(filename: str, data: bytes) -> list[Group]:
    rows = file_rows(filename, data)
    if len(rows) > MAX_ROWS:
        raise ImportValidationError("File exceeds the row limit.")
    groups: dict[tuple[date, str], list[Receipt]] = defaultdict(list)
    seen: set[str] = set()
    footer = None
    total = Decimal(0)
    names = {normalized(name): code for code, name in FARMS.items()}
    for line, row in rows:
        if not any(clean(value) for value in row):
            continue
        if len(row) <= 13:
            raise ImportValidationError(f"Row {line}: missing required columns.")
        location = f"Row {line}"
        code, name, truck, receipt = (clean(row[i]) for i in (1, 2, 6, 7))
        if not any((code, name, clean(row[4]), truck, receipt)):
            if footer is not None:
                raise ImportValidationError(f"{location}: unexpected extra summary row.")
            footer = (line, quantity(row[13], location))
            continue
        if footer:
            raise ImportValidationError(f"{location}: data found after summary row.")
        if not name or not truck or not receipt:
            raise ImportValidationError(f"{location}: producer, vehicle and receipt are required.")
        truck = vehicle(truck)
        if len(truck) > 64 or len(receipt) > 64 or len(name) > 255:
            raise ImportValidationError(f"{location}: vehicle, receipt or producer exceeds the database limit.")
        day = arrival(row[4], location)
        value = quantity(row[13], location)
        name_code = names.get(normalized(name))
        if (code in FARMS or name_code) and (code != name_code):
            raise ImportValidationError(f"{location}: selected farm name and producer code do not match.")
        selected = name_code is not None
        if selected and (value is None or value == 0):
            raise ImportValidationError(f"{location}: selected farm requires a positive cow-milk quantity.")
        if receipt in seen:
            raise ImportValidationError(f"{location}: duplicate receipt {receipt!r} in the file.")
        seen.add(receipt)
        total += value or Decimal(0)
        groups[(day, truck)].append(Receipt(line, receipt, code, name, value, selected))
    if footer and (footer[1] is None or footer[1] != total):
        raise ImportValidationError(f"Row {footer[0]}: summary total does not match the receipt rows.")
    if not groups:
        raise ImportValidationError("No delivery rows found.")
    result = []
    for (day, truck), items in sorted(groups.items()):
        group_total = sum((item.liters or Decimal(0) for item in items), Decimal(0))
        if group_total > MAX_QUANTITY:
            raise ImportValidationError(f"{day} / {truck}: group total exceeds the database limit.")
        canonical = sorted((item.receipt, item.producer_code, normalized(item.producer_name),
                            str((item.liters or Decimal(0)).quantize(Decimal("0.01"))))
                           for item in items)
        fingerprint = hashlib.sha256(json.dumps(canonical, ensure_ascii=False).encode("utf-8")).hexdigest()
        result.append(Group(day, truck, tuple(items), group_total, fingerprint))
    return result
