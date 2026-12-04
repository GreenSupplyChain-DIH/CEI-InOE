# Truck delivery upload and receipts

Open `/truck-deliveries` for a single page with navigation to upload receipts,
add or remove receipts, and search or export reports. The older
`/truck-delivery-upload`, `/truck-delivery-form`, and `/truck-delivery-search`
links open the same page at the corresponding section.

Use the upload section to upload an Excel
(`.xlsx` or `.xls`) or UTF-8 semicolon CSV receipt export, up to 10 MiB.
Excel workbooks must contain exactly one worksheet with the expected headers.
The previous placeholder `/api/v1/upload/data` endpoint and generic form have
been removed.

The forms and all truck-delivery API endpoints are enabled only when the API's
`ACTIVE_SITE=charalambides`. A different or unset value returns HTTP 404. The
API container receives this value from `.env`; restart the API after changing it.

**Security:** Truck-delivery endpoints on the Charalambides deployment have no
user authentication. Anyone able to reach them can read or change deliveries.
Restrict the API port to the trusted site network or VPN with a firewall or
network controls before enabling the feature. `ACTIVE_SITE` does not enforce
network access, and browser cross-site requests can also pose a risk. Other API
routes retain their existing authentication.

All producer receipts are stored in liters and grouped by arrival date and
normalized vehicle. Ordinary cow milk quantities come from column N. Blank
quantities for nonselected producers are stored as zero; Blue Farm (producer
1000790) and LK Farm (producer 1002725) receipts require a positive quantity.
A final total row, if present, must equal the sum of the file's rows. Silo and
all-species truck totals are unknown until supplied.

Each upload must contain only new receipt numbers. If any number already
exists, including an exact repeat or a kilogram receipt, the entire upload is
rejected with HTTP 409. Multiple trips by the same vehicle on the same day are
combined because no trip identifier is available.

Use the receipt section to add a receipt in liters for any producer. Silo and
batch details are optional. The same form removes receipts by number, including
existing kilogram receipts. Removing a receipt also removes its silo and batch
details. Deleting a liter receipt by ID also updates its group. For liter
receipts, adding or removing a receipt updates the total on every remaining
delivery in its group without changing their silo or batch details. That total
reflects the receipts recorded so far, not necessarily a complete truck load.
Receipt fields other than silo and batch details cannot be edited; remove and
re-add the receipt instead.

Search defaults to Blue Farm; select LK Farm or all producers to change the
filter. The selection applies to both search results and monthly totals. Existing
kilogram deliveries remain in kilograms, with no conversion. Monthly totals
sum producer-delivered cow milk separately by unit, not repeated truck totals.
The monthly `total_milk_kg` field reports producer cow-milk kilograms, and
`total_milk_liters` reports liters separately. Unknown values are null, not zero.

Older imports did not save other producers' individual receipts. Those receipts
cannot be removed, and adding one again cannot be detected as a duplicate.
Concurrent changes to a group are serialized; if two requests create the same
new group at once, one fails with HTTP 409 and can be retried.

## API

The following endpoints do not require an API key on the Charalambides site:

- `POST /api/v1/truck-deliveries/upload`: multipart `file`; returns `inserted`
  and `groups` counts. The former `complete_groups` and `skipped` fields no
  longer apply.
- `POST /api/v1/truck-deliveries/receipts`: add a liter receipt using
  `reception_date`, `truck_id`, `receipt_number`, `producer_name`,
  `cow_milk_liters` and optional `silo_number`, `production_batch_numbers` and
  `batch_produced_date`.
- `DELETE /api/v1/truck-deliveries/receipts/{receipt_number}`: remove a receipt.
- `GET /api/v1/truck-deliveries/` and
  `GET /api/v1/truck-deliveries/summary/monthly`: optionally filter by
  `farm=blue` or `farm=lk`. Without the parameter, all producers are returned.

Validation errors return HTTP 422; duplicate receipts return HTTP 409. The
complete upload and each receipt addition or removal are atomic, so no rows
are committed on failure. Clients relying on idempotent re-uploads must be
updated.

Example upload:

```bash
curl -X POST http://localhost:8000/api/v1/truck-deliveries/upload \
  -F "file=@receipts.csv"
```

Example receipt addition:

```bash
curl -X POST http://localhost:8000/api/v1/truck-deliveries/receipts \
  -H "Content-Type: application/json" \
  -d '{"reception_date": "2026-11-23", "truck_id": "24-TPA640", "receipt_number": "112-009",
       "producer_name": "Some Farm", "cow_milk_liters": "125.50"}'
```

Run `alembic upgrade head` before using imports; the fingerprint-removal
revision drops the unused group `fingerprint` column. Downgrade refuses to
discard imported or silo-less records.
