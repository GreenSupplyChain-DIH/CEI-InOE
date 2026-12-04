# Truck delivery receipts

Use `/truck-delivery-upload` with a superuser API key to upload an Excel
(`.xlsx` or `.xls`) or UTF-8 semicolon CSV receipt export, up to 10 MiB.
Excel workbooks must contain exactly one worksheet with the expected headers.

All producer receipts are stored in liters and grouped by arrival date and
normalized vehicle. Blank quantities for nonselected producers are stored as
zero; Blue Farm and LK Farm receipts require a positive quantity. A final total
row, if present, must equal the sum of the file's rows.

Each upload must contain only new receipt numbers. If any number already
exists, including an exact repeat or a kilogram receipt, the entire upload is
rejected with HTTP 409. Multiple trips by the same vehicle on the same day are
combined because no trip identifier is available.

Use `/truck-delivery-form` to add a receipt in liters for any producer. Silo and
batch details are optional. The same form removes receipts by number, including
existing kilogram receipts. Removing a receipt also removes its silo and batch
details. For liter receipts, adding or removing a receipt updates the total on
every remaining delivery in its group. That total reflects the receipts
recorded so far, not necessarily a complete truck load.

Search defaults to Blue Farm; select LK Farm or all producers to change the
filter. The selection applies to both search results and monthly totals. Existing
kilogram deliveries remain in kilograms, with no conversion. Monthly totals
sum producer-delivered cow milk separately by unit, not repeated truck totals.

Older imports did not save other producers' individual receipts. Those receipts
cannot be removed, and adding one again cannot be detected as a duplicate.

## API

The following endpoints require a superuser `X-API-Key`:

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
complete upload and each receipt addition or removal are atomic. Run
`alembic upgrade head` before using imports.
