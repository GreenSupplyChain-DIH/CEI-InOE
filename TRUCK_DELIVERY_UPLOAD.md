# Truck delivery upload

Open `/truck-delivery-upload` and provide a superuser API key and a UTF-8 semicolon CSV,
`.xlsx`, or legacy `.xls` receipt export (maximum 10 MiB). Excel workbooks must contain
exactly one worksheet with the expected receipt headers. The previous placeholder
`/api/v1/upload/data` endpoint and generic form have been removed.

The upload groups **all producer rows** by arrival date and normalized vehicle, and sums
ordinary cow milk (column N) in liters. **Every producer's receipt is saved** as a liter
delivery row; a blank quantity is stored as 0. A selected farm (Blue Farm, producer
1000790, or LK Farm, producer 1002725) needs a positive quantity. A final total row is
checked against the receipt rows. Silo and all-species truck totals are unknown until
supplied.

Multiple physical trips on the same date are combined; no trip identifier is available.

## Adding and removing receipts

Receipt numbers are unique across all deliveries, including kilogram ones.

- **A receipt number that already exists rejects the whole upload** (HTTP 409) and nothing
  is saved. Re-uploading a file therefore fails; upload each receipt once.
- **Forgot something?** Use `/truck-delivery-form` (or
  `POST /api/v1/truck-deliveries/receipts`) to add one receipt, in liters, for any producer
  to a vehicle/date group. The group is created if it does not exist.
- **Added by mistake?** Remove it using the form's receipt-number field (or
  `DELETE /api/v1/truck-deliveries/receipts/{receipt_number}`). Liter and legacy
  kilogram receipts can both be removed. Deleting a liter delivery by id also
  updates its group.

Adding or removing a receipt changes the group's total, and the new total is written to
every receipt in the group. Silo and batch details on other receipts are untouched. The
total reflects the receipts recorded so far; the system cannot tell whether a producer was
left out. Removing a receipt also discards its own silo and batch details.

```bash
curl -X POST http://localhost:8000/api/v1/truck-deliveries/receipts \
  -H "X-API-Key: YOUR_API_KEY" -H "Content-Type: application/json" \
  -d '{"reception_date": "2026-11-23", "truck_id": "24-TPA640", "receipt_number": "112-009",
       "producer_name": "Some Farm", "cow_milk_liters": "125.50"}'
```

The entry form records liters and can optionally record silo and batch details.
Existing kilogram deliveries stay in kilograms. Imported deliveries use separate liter
fields; no conversion is performed. Monthly totals sum each producer's delivered cow milk,
split by unit, not repeated truck totals. The `total_milk_kg` monthly response field
therefore reports producer cow-milk kg rather than truck totals; `total_milk_liters` is
separate. Unknown values are null, not zero.

## Behavior notes

- The complete upload is atomic, as is every add or remove. Receipt fields other than
  silo and batch details cannot be edited; remove and re-add the receipt instead.
- Groups imported before this change did not save other producers' receipts. Those cannot
  be removed, and adding one of them again is not detected as a duplicate.
- Concurrent requests for one group are serialized. If two requests create the same new
  group at once, one fails with 409 and can be retried.
- Search defaults to Blue Farm and can be changed to LK Farm or all producers. The
  selected farm filter applies to both the results and monthly summaries; the API
  returns all producers by default if no farm filter is supplied.

## API

The upload API is `POST /api/v1/truck-deliveries/upload`, protected by the same superuser
API-key authentication as the other delivery endpoints:

```bash
curl -X POST http://localhost:8000/api/v1/truck-deliveries/upload \
  -H "X-API-Key: YOUR_API_KEY" \
  -F "file=@receipts.csv"
```

Successful responses contain `inserted` (receipts added) and `groups` counts. The former
`complete_groups` field and `skipped` count no longer exist; clients that relied on
idempotent re-uploads must be updated. Validation errors return HTTP 422; duplicate receipts
return HTTP 409. No rows are committed on failure. Run `alembic upgrade head` before using
imports; the latest revision drops the unused group `fingerprint` column. Downgrade refuses
to discard imported or silo-less records.
