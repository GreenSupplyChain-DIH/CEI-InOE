# Product API — developer guide for future features

Reference for extending [product_api/](../product_api). For setup and operations see
[product_api/README.md](../product_api/README.md); for the original requirements see
[CEI_INOE_PRODUCT_API_IMPLEMENTATION_BRIEF.md](./CEI_INOE_PRODUCT_API_IMPLEMENTATION_BRIEF.md) and
[FDC_INFRASTRUCTURE_AND_INSTALLATION.md](./FDC_INFRASTRUCTURE_AND_INSTALLATION.md).

## 1. What it is

A separate, private FastAPI service (port 8100, no published host port) that exposes governed *data products* from the
edge CEI-InOE PostgreSQL to the FIWARE Data Space Connector (FDC). FDC (APISIX, VCVerifier, OPA) does credential,
policy and contract enforcement; the Product API independently enforces domain controls (aliases, windows, field
selection, aggregation, schema). It is not the operational `api/` service and shares none of its routes, models, auth
or CORS.

```
consumer -> FDC (APISIX + VCVerifier + OPA) -> [private VPN] -> product-api:8100 -> PostgreSQL (product_api_ro, view only)
```

## 2. Current product

`GET /products/v1/site-energy-consumption-summary?site=&start_date=&end_date=` — daily kWh per local calendar day.

- Window `start <= end`, max `PRODUCT_API_MAX_DAYS` (31); oversized is rejected (422), never truncated.
- Unknown query params rejected (`extra="forbid"`). Days not yet started in the site timezone are omitted.
- Quality per day: `complete` (all expected hours for all datasources; 23/25 h on DST days), `partial` + `coverage_percent`,
  or `missing` (`energy_consumption_kwh: null`). Rule pending product-owner approval.
- Unknown and not-permitted site both return `403 Access denied`.
- Codes: 401 auth, 403 context/purpose/site, 422 validation, 429 rate limit, 503 DB down.

## 3. The database view `product_energy_hourly_v1`

This is **not** an ORM model/table. It is a database *view* created by Alembic revision
`a8b9c0d1e2f3` (`alembic/versions/20261104_1700_...`) on top of `fact_energy_hourly`:

```sql
SELECT ts, energy_kwh, datasource_id FROM fact_energy_hourly WHERE datasource_id IS NOT NULL
```

Why it exists (design decision from the brief: "SELECT only on a purpose-built view (preferred)"):

1. **Least privilege.** The role `product_api_ro` is granted `SELECT` on the view only and has no access to
   `fact_energy_hourly`, `datasource`, `site`, etc. A compromised Product API cannot read device ids, batch ids, source
   endpoints or other tables.
2. **Column allow-list at the database level.** Only `ts`, `energy_kwh`, `datasource_id` are visible.
3. **Contract buffer.** If `fact_energy_hourly` changes, the view is the single place to adapt (e.g. when `ts` becomes UTC).

Consequences:
- It is intentionally absent from `shared/src/shared/models.py`; the Product API does not import `shared`.
- It exists only after `alembic upgrade head`. Without the migration the endpoint returns 503 (`relation does not exist`).
- Alembic autogenerate ignores views, so it will not try to drop it.
- If you prefer not to use a view, the alternative is `GRANT SELECT (ts, energy_kwh, datasource_id) ON fact_energy_hourly`
  (column-level grant) and querying the table directly; change `_DAILY_SQL` in `energy_repository.py` and the migration.

## 4. Code map and layering

```
router (validate, audit fields) -> service (business rules, DTOs) -> repository (SQL) -> view
```

| File | Responsibility |
|---|---|
| `app/main.py` | `create_app()` factory (injectable collaborators for tests), lifespan, audit middleware, no CORS, docs only in dev |
| `app/config.py` | `PRODUCT_API_*` settings; `validate_runtime()` fail-fast guards |
| `app/auth.py` | `AuthorisationContext`, `Authenticator` protocol, `build_authenticator()` |
| `app/auth_oidc.py` | JWT validation (JWKS, `iss`, `aud`, `exp`/`nbf`, client id, claims); glossary in the docstring |
| `app/auth_mock.py` | Dev-only mock; requires `PRODUCT_API_ENV=development` |
| `app/dependencies.py` | `get_authorisation_context` (auth + rate limit + audit context), registry/repository getters |
| `app/routers/products.py` | Product endpoints (`/products/v1`); `health.py` for `/health`, `/ready` |
| `app/schemas/product_v1.py` | Public contract: query model + response DTOs |
| `app/services/site_access.py` | `SiteRegistry` (alias -> datasources + timezones) |
| `app/services/site_energy_consumption.py` | Daily assembly, expected hours (DST), quality rules |
| `app/services/audit.py` | JSON audit events, request-id resolution, per-subject rate limiter |
| `app/repositories/energy_repository.py` | `EnergyRepository` protocol + `PostgresEnergyRepository` |
| `tests/` | `unit/`, `integration/` (needs `PRODUCT_API_TEST_DATABASE_URL`), `contract/` (OpenAPI) |

## 5. Key design rules (keep these when adding features)

- **Explicit DTOs only.** Never return ORM objects or `from_attributes` models. Add fields to the DTO deliberately.
- **Never expose** datasource/device/batch ids, site names, coordinates, ingest metadata, raw rows.
- **Versioned contract.** The OpenAPI schema is the contract; breaking change = `/products/v2/...`. The contract test
  in `tests/contract/test_openapi.py` will fail on drift: update it intentionally.
- **No free-form query features** (fields, aggregation, granularity switches). One product = one endpoint = one schema.
- **Authentication is the connector's identity**, never the raw `X-API-Key`. Identity/purpose/contract come from verified
  token claims, never from spoofable headers (`X-Request-ID` is correlation only).
- **Parameterised SQL only**, scoped to allow-listed datasource ids from the registry.
- **Audit every product request** (one JSON line; no tokens, secrets or rows).
- **Don't make the dataspace policy decision here**; FDC/OPA does. This service adds defence in depth.

## 6. Timestamps and timezones

`fact_energy_hourly.ts` is a naive `timestamp`. Assumed stored as Cyprus local time (`Asia/Nicosia`) — **unverified**.
Each datasource in the registry has `ts_timezone`; the site has a reporting `timezone` that defines the calendar day.
SQL: `((ts AT TIME ZONE <ts_timezone>) AT TIME ZONE <reporting tz>)::date`. When data is migrated to UTC (+ a timezone
field), set `ts_timezone: UTC` per datasource (and update the view if column types change); no Python change needed.
DST: expected hours per local day are 23/24/25; the autumn repeated hour has one stored reading per datasource
(unique `(datasource_id, ts)`), so nothing is double-counted.

## 7. How to add a new product (checklist)

Example: `site-energy-consumption-hourly` or a solar product.

1. **Approval first:** purpose, fields, limits, quality rules, and policy (ODRL) for the product.
2. **Database:** add a *new view* (e.g. `product_<name>_v1`) in a new Alembic revision with only the approved columns;
   `GRANT SELECT` to `product_api_ro` on it. Do not widen existing grants. Add the downgrade.
3. **Schemas:** new DTOs in `app/schemas/` (e.g. `product_<name>_v1.py`) with `PRODUCT_ID`/`PRODUCT_VERSION`.
4. **Repository:** add a method (and protocol entry) with a parameterised query on the new view.
5. **Service:** new module in `app/services/` for assembly and quality rules.
6. **Router:** add the endpoint to `app/routers/products.py` (or a new router registered in `main.py` under
   `/products/v1`). Reuse `get_authorisation_context`, set audit fields (`product_id`, `site_alias`, ...), enforce
   limits *before* querying, resolve the site via the registry (same 403 for unknown/forbidden).
7. **Registry:** if the product needs other datasources, extend the registry schema in `site_access.py` and the example
   YAML (keep backward compatible).
8. **Tests:** unit (service/rules/limits), API tests (isolation, excluded fields, auth), integration SQL test, update
   the contract test. Run the Postgres test too.
9. **Docs:** update `product_api/README.md`, this file, and the FDC route/policy configuration (see FDC guide, Phase E).

## 8. Authentication reference

- `PRODUCT_API_AUTH_MODE=oidc`: `Authorization: Bearer <JWT>`. Validated: signature via JWKS (`kid`), `iss` == issuer,
  `aud` contains audience, `exp` required, `nbf` if present (leeway), asymmetric algorithms only, client id (`azp`) in
  allow-list, participant/purpose/contract claims present, purpose in allow-list. 401 for token/client problems, 403 for
  missing context or disallowed purpose. Claim names configurable via `PRODUCT_API_CLAIM_*`.
- `mock`: dev only; app refuses to start otherwise (checked in `validate_runtime` and `MockAuthenticator`).
- Tests mint tokens with a throw-away RSA key and inject `key_resolver` (see `tests/conftest.py`).

## 9. Running and testing

```bash
cd product_api && pip install -r requirements.txt && python -m pytest tests
PRODUCT_API_TEST_DATABASE_URL=postgresql://user:pw@localhost:5432/db python -m pytest tests/integration   # disposable DB
```

Migration: `PRODUCT_API_DB_PASSWORD='...' alembic upgrade head` (from the repo root, with `DATABASE_URL` set).
`psycopg2-binary` has no wheel for Python 3.14; the Docker image uses Python 3.12. Locally on 3.14 use
`postgresql+psycopg://` with `pip install "psycopg[binary]"`.

## 10. Known limitations and open items

- Rate limiter and JWKS cache are in-process (single worker/container); use the gateway for global limits.
- Verify `ts` timezone per datasource; agree FDC token claim names/issuer/audience and whether mTLS is also required.
- Data-quality rule, site aliases, datasource mapping, retention/revocation/incident values need owner approval.
- Hourly product, PV and other domains are out of scope until separately approved.
- Compose file publishes no port: add a private-address binding or put the connector on the same network.
