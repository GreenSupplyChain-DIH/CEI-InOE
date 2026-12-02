# Truck delivery upload

Open `/truck-delivery-upload` and provide a superuser API key and a UTF-8 semicolon CSV,
`.xlsx`, or legacy `.xls` receipt export (maximum 10 MiB). Excel workbooks must contain
exactly one worksheet with the expected receipt headers. The previous placeholder
`/api/v1/upload/data` endpoint and generic form have been removed.

The upload groups **all producer rows** by arrival date and normalized vehicle, and sums
ordinary cow milk (column N) in liters. It saves one receipt per Blue Farm (producer
1000790) or LK Farm (producer 1002725) row. Other producers contribute to the truck
total but are not saved as deliveries. Blank cow-milk quantities from other producers
are ignored; a selected farm needs a positive quantity. A final total row is checked
against the receipt rows. Silo and all-species truck totals are unknown until supplied.

**Every upload must contain complete vehicle/date groups.** Multiple physical trips
on the same date are combined; no trip identifier is available. The system cannot
determine if a file omits a producer. Uploads require explicit confirmation.

Existing kilogram deliveries stay in kilograms. Imported deliveries use separate liter
fields; no conversion is performed. Monthly totals are farm-delivered cow milk, split
by unit, not sums of repeated truck totals. The `total_milk_kg` monthly response field
therefore now reports farm cow-milk kg rather than truck totals; `total_milk_liters`
is separate. Unknown values are null, not zero.

Group fingerprints include all producer rows and allow identical re-uploads to be
skipped. A changed or partial previously imported group, a conflicting receipt, or a
legacy receipt without import provenance is rejected. The complete upload is atomic.
If source data needs correction, use a reviewed administrative process rather than
overwriting an import. Imported receipt details cannot be edited or deleted individually,
because doing so would break group provenance. Later silo and batch edits do not change
source fingerprints.

The API is `POST /api/v1/truck-deliveries/upload`, protected by the same superuser
API-key authentication as the other delivery endpoints:

```bash
curl -X POST http://localhost:8000/api/v1/truck-deliveries/upload \
  -H "X-API-Key: YOUR_API_KEY" \
  -F "file=@receipts.csv" -F "complete_groups=true"
```

Successful responses contain `inserted`, `skipped`, and `groups` counts. Validation
errors return HTTP 422; conflicting groups or receipts return HTTP 409. No rows are
committed on failure. The old schema migration must be followed by the new Alembic
revision before using imports. Downgrade refuses to discard imported or silo-less
records.
