# CEI-InOE Dataspace Product API — Implementation Brief

## Purpose

Build the first **Product API** used to share approved CEI-InOE data through a dataspace. The API must turn operational edge data into a narrow, stable, governed data product. It is **not** a general-purpose replacement for the existing CEI-InOE API.

The initial product is deliberately conservative:

> **Site Energy Consumption Summary v1** for approved sustainability-analysis consumers.

The raw data, CEI-InOE database, device IDs, ingestion details, and the existing CEI-InOE routes remain private on each farm or factory edge device.

## Confirmed v1 decisions

- **Data holder:** GreenSupplyChain DIH.
- **Product scope:** site energy consumption only; no PV, environmental, dairy, or raw device data.
- **Source table:** `fact_energy_hourly`; daily totals are computed from the hourly records.
- **Data access:** the Product API reads PostgreSQL directly through a least-privileged read-only role.
- **Deployment:** a separate `product-api` container and `docker-compose.product-api.yml` on the edge device.
- **Dataspace integration:** FIWARE Data Space Connector; OIDC is the working authentication assumption pending its exact integration profile.
- **Governance values not yet defined:** retention, incident handling, and revocation targets are deployment configuration, not hard-coded application behaviour.

## What exists in CEI-InOE

The upstream CEI-InOE repository currently contains:

- `api/`: a read-only FastAPI service guarded by one `X-API-Key`;
- `ingestor/`: ETL pipelines loading an edge-local PostgreSQL warehouse;
- `shared/`: SQLAlchemy models and Pydantic schemas used by both services; and
- Alembic migrations and Docker Compose deployments.

The raw API exposes flexible operational routes such as `/api/v1/energy/daily`, `/api/v1/environmental/hourly`, `/api/v1/dairy/daily`, `/api/v1/datasources`, and `/api/v1/batches`. Its fact tables retain source device, ingestion batch and datasource references. These routes and fields must never be used directly as a dataspace contract.

## Decision: separate deployable service, same repository at first

Create a new `product_api/` service beside `api/` and `ingestor/`. It is a separate FastAPI process/container, with its own configuration, API key/trust dependency, tests, OpenAPI document, logs, and deployment entry in Compose/Kubernetes.

```text
Approved consumer
    -> CEADS/FDC connector and policy gateway
    -> Product API (new, private upstream)
    -> read-only PostgreSQL access
    -> CEI-InOE PostgreSQL on the edge device
```

Keep the code in the **same CEI-InOE repository initially**:

- it can reuse `shared/` safely for database connectivity, models, and common value types;
- one edge deployment can version, test, and release the collector and Product API together;
- the Product API remains independently deployable and independently scalable; and
- the security boundary is enforced by separate process credentials, container networking, and separate public routing—not by a Python package boundary.

Do **not** add `/products/...` routes to the existing `api/` service for the pilot. That service is intentionally a raw, operational API and uses a shared static key. Combining it with the Product API risks accidental reuse of raw dependencies, models, response fields, authentication, CORS settings, and public ingress rules.

Extract `product_api/` into its own repository only when it needs an independent release lifecycle, a separate ownership team, multiple non-CEI-InOE upstreams, or shared deployment across many independently operated sites. Its public API contract must remain identical either way.

## Deployment model for edge-held data

Each farm/factory keeps CEI-InOE and PostgreSQL local. The Product API runs **on the same edge device or edge LAN** as CEI-InOE, as its own container deployment. It has no public inbound route.

A centrally managed provider connector can access the site Product API over site-to-site VPN/WireGuard/cloud VPN. It is the only allowed caller. If an individual site has a separate data owner, separate legal terms, or must approve access locally, deploy a separate connector and Product API boundary for that site.

```text
Internet
  -> public CEADS/FDC data-plane endpoint
  -> policy, credential, and contract checks
  -> private VPN
  -> edge Product API :8100
  -> edge PostgreSQL (read-only product role)
```

Never publish the CEI-InOE API port, PostgreSQL, connector administration interfaces, or Product API directly to the internet.

## Edge architecture

```text
                                      provider / cloud environment
┌────────────────────────────────────────────────────────────────────────────────────────────┐
│  CEADS consumer                                                                             │
│       │ HTTPS, credential, contract/purpose                                                 │
│       ▼                                                                                    │
│  FIWARE Data Space Connector (FDC)                                                         │
│  - OIDC / trusted identity verification                                                     │
│  - policy and contract enforcement                                                         │
│  - catalogue and controlled data-plane route                                               │
└──────────────────────────────┬─────────────────────────────────────────────────────────────┘
                               │ private VPN / WireGuard / cloud VPN
                               ▼
                                      farm or factory edge device
┌────────────────────────────────────────────────────────────────────────────────────────────┐
│  product-api container (new; separate Compose project)                                     │
│  - `/products/v1/site-energy-consumption-summary`                                          │
│  - validates caller context, aliases and query limits                                      │
│  - aggregates `fact_energy_hourly`; returns only public DTOs                               │
│  - writes structured audit events                                                          │
│       │ read-only database network and database role                                       │
│       ▼                                                                                    │
│  CEI-InOE PostgreSQL ─────── CEI-InOE API container ─────── CEI-InOE ingestor container    │
│  - `fact_energy_hourly`       raw operational API         loads device / source data        │
│  - site/datasource mapping    never used externally       retains raw provenance            │
└────────────────────────────────────────────────────────────────────────────────────────────┘
```

The Product API is deployed with its **own `docker-compose.product-api.yml`**, Dockerfile, environment file, database role, and private network attachment. It may join the CEI-InOE database network as an external network, but it does not share the CEI-InOE API container or expose a host port.

## Upstream data access

Use **direct, read-only PostgreSQL access** for the first implementation. The Product API queries `fact_energy_hourly` as the source of truth for both hourly and daily results:

1. **Hourly output:** select the approved hourly records, group by hourly UTC/site-local time bucket if necessary, and sum energy consumption.
2. **Daily output:** group the same approved hourly records by the configured local calendar day and sum energy consumption.

Use a dedicated database role with `SELECT` permission only on a purpose-built view (preferred) or only the necessary tables. The role must have no write, migration, DDL, superuser, ingestion, or access to unrelated data privileges. Build response DTOs inside `product_api/`; never serialize CEI-InOE ORM models directly.

## Proposed repository layout

```text
CEI-InOE/
  api/                         # existing operational/raw FastAPI service
  ingestor/                    # existing ETL service
  shared/                      # existing models, database helpers, selected common types
  product_api/                 # NEW independently deployable FastAPI service
    app/
      main.py
      config.py
      dependencies.py
      auth.py
      routers/
        health.py
        products.py
      services/
        site_energy_consumption.py
        site_access.py
        audit.py
      repositories/
        energy_repository.py
      schemas/
        product_v1.py
      policies/
        site_product_registry.yaml
    tests/
      unit/
      integration/
      contract/
    Dockerfile
    requirements.txt
  docker-compose.product-api.yml # separate Product API deployment; do not expose its port publicly
```

The `shared/` package may provide database/session infrastructure, but it must not contain product-specific policy, pseudonymisation mappings, public schemas, or dataspace authentication logic. Those belong in `product_api/`.

## v1 product family and contract

Use a common site-energy-consumption base rather than one broad data dump. Start with the daily summary; add the hourly product only after the daily product is approved.

| Product ID | Endpoint | Resolution | v1 status |
|---|---|---|---|
| `site-energy-consumption-summary` | `GET /products/v1/site-energy-consumption-summary` | Daily | Implement now |
| `site-energy-consumption-hourly` | `GET /products/v1/site-energy-consumption-hourly` | Hourly | Future; separate approval and limits |

Both products derive exclusively from `fact_energy_hourly`. They have separate catalogue entries, policies, query limits, schemas, and release decisions. Do not turn `granularity` into a free-form switch in one endpoint.

### Endpoint

```http
GET /products/v1/site-energy-consumption-summary?site=site-pilot-01&start_date=2026-10-01&end_date=2026-10-31
```

Only the daily summary endpoint is exposed to the connector in the first pilot. No optional `fields`, datasource ID, device ID, free-form aggregation, raw timestamp, or SQL-like query parameters are accepted.

### Request validation

| Parameter | Requirement |
|---|---|
| `site` | Required. A configured **pseudonymous** product-site ID, not a CEI-InOE numerical ID or farm/factory name. |
| `start_date`, `end_date` | Required ISO dates. `start_date <= end_date`. |
| Date window | At most 31 calendar days. Reject rather than silently truncate. |
| Granularity | Fixed at `daily`; do not expose a parameter. |
| Caller | Must be the expected connector/service identity; reject direct public callers. |
| Authorisation context | Require connector-verified identity, policy/contract ID, purpose, and request/correlation ID in a trusted, authenticated form. Do not trust arbitrary client-supplied headers. |

### Successful response

```json
{
  "product_id": "site-energy-consumption-summary",
  "product_version": "1.0",
  "site": "site-pilot-01",
  "period": {
    "start_date": "2026-10-01",
    "end_date": "2026-10-31"
  },
  "granularity": "daily",
  "generated_at": "2026-11-03T09:00:00Z",
  "data": [
    {
      "date": "2026-10-01",
      "energy_consumption_kwh": 431.2,
      "data_quality": "complete"
    }
  ]
}
```

This consumption-only v1 deliberately excludes PV. Sites with no PV therefore need no special response treatment. Add solar generation later as a separate product or a separately versioned contract, once scope and policy are approved.

### Explicitly excluded from v1

- farm/factory names, addresses, coordinates, owner/administrator data;
- numeric CEI-InOE site IDs and datasource IDs;
- device serial numbers and `source_device_id`;
- batch IDs, source endpoints, ingest timestamps, source types, and ETL metadata;
- raw device/source records (the daily total is derived from them, but they are never returned);
- environmental and dairy data;
- record creation timestamps and database primary keys; and
- arbitrary statistics or data export routes.

Do not infer relationships from an externally supplied site ID. Maintain an edge-local configuration mapping from the product-site alias to the approved internal site/datasource IDs. Treat that map as sensitive configuration.

## Product API responsibilities

The service must:

1. Authenticate only the trusted connector/gateway, ideally with mTLS plus an OIDC workload token or a private-network identity. The connector performs external participant/credential/policy enforcement; the API independently verifies the caller is the connector.
2. Validate all request bounds before querying data.
3. Resolve the pseudonymous site to the permitted local datasource set.
4. Query `fact_energy_hourly` and aggregate it to daily consumption only for that allow-listed set and requested window.
5. Produce only the v1 schema and validate it before returning it.
6. Write structured audit events without including secrets or raw data rows.
7. Return consistent errors: `400` malformed input, `401` unauthenticated connector, `403` rejected entitlement/site/purpose, `404` unknown product-site (consider returning `403` if existence itself is sensitive), `422` invalid dates, `429` rate limited, and `503` upstream unavailable.

The service must **not** make the dataspace policy decision on behalf of FDC/CEADS, issue consumer credentials, expose raw data, or become a second data warehouse.

## Required configuration

Use Pydantic settings and secret injection; do not place credentials, aliases, or identities in source code.

```dotenv
PRODUCT_API_DATABASE_URL=postgresql+psycopg://product_reader:...@postgres:5432/ocei
PRODUCT_API_ALLOWED_CONNECTOR_CLIENT_IDS=fdc-provider-gateway
PRODUCT_API_TRUSTED_PROXY_SUBJECTS=spiffe://provider/fdc-gateway
PRODUCT_API_MAX_DAYS=31
PRODUCT_API_AUDIT_RETENTION_DAYS=0              # 0 = retain until an approved policy defines a limit
PRODUCT_API_REVOCATION_TARGET_MINUTES=0         # 0 = policy-defined; record actual revocation evidence
PRODUCT_API_INCIDENT_CONTACT=unconfigured
PRODUCT_API_INCIDENT_RUNBOOK_URL=unconfigured
PRODUCT_API_AUDIT_LOG_FORMAT=json
PRODUCT_API_SITE_REGISTRY_PATH=/run/secrets/product-site-registry.yaml
```

`0` is a deliberate placeholder, not an operational policy: it prevents the application from inventing a retention or revocation value. Before any external sharing is enabled, configure a non-zero agreed retention period and revocation target. Keep product-to-datasource mappings, private CA material, and database credentials in a secret manager or protected edge configuration. Do not commit them to Git or expose them from `/docs`.

## OIDC authentication and authorisation — to be specified

The Product API will use OIDC to authenticate the trusted FIWARE Data Space Connector (FDC) or gateway. The exact integration profile is intentionally deferred until the FDC deployment, identity provider, and CEADS requirements are confirmed.

The future design must define:

- OIDC issuer URL and trusted signing keys;
- expected token audience for the Product API;
- permitted connector client ID(s);
- required claims, including connector identity, participant identity, purpose, policy/contract ID, expiry, and request ID;
- token validation rules: signature, issuer, audience, expiry, not-before time, and key rotation;
- how policy/contract context is conveyed securely from FDC to the Product API;
- whether mTLS or another workload identity mechanism is also required between FDC and the Product API;
- development/test authentication that cannot be enabled accidentally in production; and
- rejection behaviour and audit fields for missing, invalid, expired, or revoked credentials.

The existing CEI-InOE `X-API-Key` protects the raw operational API. The Product API reads PostgreSQL directly and must not use that shared key as dataspace authentication or authorisation. A separate internal secret may be added as defence in depth, but OIDC claims and the connector policy decision remain the basis for identity and access control.

## Audit event

For every request, log one structured record containing:

```json
{
  "timestamp": "2026-11-03T09:00:00Z",
  "request_id": "uuid",
  "product_id": "site-energy-consumption-summary",
  "product_version": "1.0",
  "connector_subject": "fdc-provider-gateway",
  "consumer_participant_id": "verified-by-connector",
  "purpose": "sustainability-analysis",
  "policy_or_contract_id": "contract-123",
  "site_alias": "site-pilot-01",
  "date_range_days": 31,
  "result_count": 31,
  "outcome": "allowed",
  "status_code": 200
}
```

The authoritative consumer identity and policy fields must arrive from a connector-authenticated token or signed/secure context, not a spoofable HTTP header. Define the exact claims with the FDC/CEADS integration team.

## FastAPI implementation outline for Copilot

Implement the following in `product_api/`:

1. An application factory/lifespan with `/health` and `/ready` endpoints. Health is reachable only from edge orchestration; readiness checks database/upstream connectivity without leaking details.
2. A `GET /products/v1/site-energy-consumption-summary` router with strict Pydantic query models and an explicit `response_model`.
3. A connector-auth dependency which validates mTLS/OIDC/proxy identity and creates an internal `AuthorisationContext`. In development, use a clearly labelled local mock—not the raw CEI-InOE `X-API-Key`.
4. A site registry service resolving pseudonymous aliases to local allow-listed sources.
5. An `EnergyRepository` interface plus a PostgreSQL implementation. Query `fact_energy_hourly` with parameterised SQLAlchemy queries; never concatenate SQL. Ensure the query is scoped to allow-listed datasource IDs and date range, then aggregate by the configured local calendar day.
6. A product service that converts query results to public response models and assigns a documented quality value (`complete`, `partial`, `missing`, or `estimated`).
7. JSON structured audit logging, request-ID propagation, and OpenTelemetry-ready instrumentation.
8. Unit tests for date bounds, alias isolation, excluded fields, authentication failures, and response schema; integration tests against PostgreSQL; and consumer-driven/OpenAPI contract tests.

Avoid automatic ORM serialization. Define explicit response models so a future CEI-InOE model addition cannot accidentally become an externally shared field.

## Security and operational acceptance criteria

- The Product API has a separate container, non-root runtime user, resource limits, health checks, and its own service account/credentials.
- It listens only on edge-private networking; its port is not mapped to a public host interface.
- Network policy/firewall permits Product API access only from the connector/VPN path and permits upstream access only to CEI-InOE/PostgreSQL.
- It uses a least-privileged read-only database role limited to required views/tables.
- An approved connector request succeeds and leaves correlatable connector + Product API audit records.
- Direct Product API requests, raw CEI-InOE routes, oversized date ranges, unknown aliases, absent/invalid connector identity, wrong purpose, and revoked/expired entitlement are denied.
- Responses contain no direct identifiers, datasource/device/ingestion metadata, or unapproved fields.
- OpenAPI is generated and reviewed as a public contract; incompatible changes create `/products/v2/...`.

## Open questions to resolve before coding beyond the skeleton

1. Confirm the FDC integration profile for the Product API. The current working assumption is OIDC; decide its issuer, audience, required claims, key rotation, and how the connector securely conveys contract/purpose context.
2. GreenSupplyChain DIH is the legal data holder. Confirm the site aliases and datasource mappings it authorises for each published product.
3. Confirm which internal datasources represent energy consumption for each site and the site's canonical timezone for daily aggregation.
4. Agree the data-quality rules below with the product owner.
5. Set audit retention, incident contacts/runbook, and revocation target through deployment configuration before external sharing is activated.

## What “data-quality rules” means

Data-quality rules define what the Product API says when the underlying hourly data cannot be treated as a reliable complete daily total. They do **not** change the raw data; they make quality visible to the consumer and make the output reproducible.

For this product, decide and configure rules for:

| Situation in `fact_energy_hourly` | Example product behaviour to decide |
|---|---|
| Expected hourly readings are all present | Return the daily sum with `data_quality: "complete"`. |
| One or more expected hours are absent | Return the available sum with `data_quality: "partial"` and `coverage_percent`, or omit/reject that day. |
| Data arrived after the daily report was first available | Recalculate the day; set `data_status: "revised"` and an optional `revised_at` timestamp. |
| Duplicate data exists | Use a documented deterministic deduplication rule, preferably the ingestion/database uniqueness rule; never double-count. |
| A value is invalid or outside plausible configured bounds | Exclude it and mark the day `partial`, or reject the day; record the reason internally. |
| An estimated/imputed value is permitted | Return it only with `data_quality: "estimated"`; otherwise omit/reject it. |
| The site timezone crosses UTC midnight | Aggregate using the site’s configured IANA timezone, and return that timezone in the response metadata. |

For the pilot, a safe default is: return daily totals only when all expected hours are present; otherwise return the day as `partial` with a coverage percentage. The product owner should approve the final rule before publishing it.

## Definition of done for the first pilot

The Product API is ready for connector integration when its separate Compose deployment serves the daily consumption endpoint from one edge site through a private path, derives schema-valid pseudonymised daily totals from `fact_energy_hourly`, rejects every prohibited request above, and emits audit records that can be correlated with the connector's credential/policy/contract decision.

