# CEI-InOE provider deployment runbook — FIWARE Data Space Connector

## Goal

Expose selected CEI-InOE data through the FIWARE Data Space Connector (FDC) as a governed provider service. FDC is the access, policy, trust and audit layer; it does not replace CEI-InOE, its warehouse, or its ingestor.

`Approved CEADS consumer -> FDC/APISIX -> data-product API -> private CEI-InOE API -> CEI-InOE PostgreSQL`

Never publish CEI-InOE's raw API, database, API key, or FDC administration services.

## Prerequisites from CEADS

Obtain these in writing before implementation:

1. DSP version and authentication profile: **DCP or OID4VC**.
2. Onboarding process, organisation DID, credential types and claims.
3. Trust-anchor/TIR, catalogue and test-consumer endpoints.
4. Required DCAT/JSON-LD metadata, ODRL terms, audit evidence and retention.
5. DNS/TLS, network, support and conformance-test requirements.
6. The first product's data holder, legal basis/consent, consumer, purpose, fields, aggregation, retention and revocation process.

Do not select DCP versus OID4VC independently: provider and consumer must use the CEADS-selected profile.

## Infrastructure choice

Use **GKE Standard** in a European GCP region for the external pilot. It integrates with Cloud DNS, IAM, Secret Manager, Cloud SQL, monitoring and billing. GKE Standard also provides direct node sizing; Autopilot bills provisioned pod resources and can be less predictable for FDC's multi-component stack.

| Phase | Platform | Suggested starting point |
|---|---|---|
| Development | Docker Compose, kind, k3d, or local k3s | No cloud spend |
| Integration test | GKE Standard | 3 x `e2-standard-2` nodes; test data only |
| External CEADS pilot | GKE Standard | 3 x `e2-standard-4` nodes; validate Helm requests |
| Production | GKE Standard | Separate node pools and managed PostgreSQL; size after load testing |

Apply to [Google for Startups Cloud Program](https://cloud.google.com/startup). It currently advertises up to USD 2,000 for pre-funded MVPs and up to USD 200,000 (USD 350,000 for qualifying AI-first startups), subject to eligibility and terms. See [eligibility and benefits](https://cloud.google.com/startup/benefits?hl=en) and [GKE pricing](https://cloud.google.com/kubernetes-engine/pricing).

Alternatives: **Scaleway Kapsule** (managed EU Kubernetes), **DigitalOcean Kubernetes** (simple, predictable managed nodes), or **Hetzner Cloud plus self-managed k3s** (lowest compute cost but GSC owns cluster operations and recovery).

## CEI-InOE provider API work

CEI-InOE comprises PostgreSQL, ingestor, Grafana and a read-only FastAPI API. It provides energy, environmental, dairy, forecast, site, datasource and ingestion-batch APIs. Its `/api/v1/*` routes use one shared `X-API-Key`.

Do not place these raw endpoints directly behind FDC. Build an internal **data-product API** between FDC and CEI-InOE. Start with one bounded product, for example:

`GET /products/v1/site-energy-summary?site=<pseudonymous-id>&start_date=2026-01-01&end_date=2026-01-31&granularity=daily`

This service must:

- call CEI-InOE only through the private network;
- hold CEI-InOE's API key in Secret Manager/Kubernetes Secrets;
- constrain date ranges, granularity, pagination and fields;
- pseudonymise identifiers and aggregate/suppress where needed;
- exclude device/source and ingestion metadata unless approved;
- provide versioned OpenAPI and JSON Schema;
- validate output and log product, identity, purpose, policy/contract reference, request ID and result count;
- independently enforce consent, data-holder and field-level restrictions.

## Authentication model

| Connection | Mechanism |
|---|---|
| Consumer connector -> FDC | CEADS-compatible verifiable credentials via OID4VP or DCP |
| FDC/APISIX -> product API | Private Kubernetes network plus authenticated service route |
| Product API -> CEI-InOE | Existing `X-API-Key`, internal secret only |
| Human administrator -> FDC admin | Private VPN/IAP/bastion with role-based administration |

External consumers must never receive CEI-InOE's API key. They authenticate to FDC with organisation/connector identity and CEADS-recognised credentials. VCVerifier checks trust, APISIX protects the route and OPA evaluates ODRL policy.

For the first pilot APISIX may inject CEI-InOE's API key only on its private upstream call. Later replace this static key with a signed service JWT or mTLS. Do not trust caller-controlled identity headers.

## Prioritised plan

1. Obtain the CEADS prerequisites.
2. Choose one product and complete data-holder, consent and GDPR assessment.
3. Implement, test and document the data-product API.
4. Convert CEI-InOE Compose deployment to Kubernetes: PostgreSQL to Cloud SQL/managed PostgreSQL; Alembic to Job; API to Deployment and `ClusterIP`; ingestor to Deployment/CronJob; Grafana private/optional.
5. Deploy a development FDC provider using test credentials and non-sensitive data.
6. Create the GKE test cluster and deploy FDC separately from CEI-InOE.
7. Test valid and denied access with CEADS.
8. Enable DSP/FDSC-EDC and central catalogue only when CEADS requires them.

## Deployment procedure

### 1. Provision platform

1. Create the GKE Standard cluster in the selected EU region.
2. Enable Workload Identity and a billing-budget alert.
3. Create namespaces:

   ```bash
   kubectl create namespace cei-inoe
   kubectl create namespace gsc-provider
   ```

4. Install/configure ingress/load balancing, `cert-manager`, network policies, metrics/logs and backup monitoring.
5. Provision Cloud SQL PostgreSQL with private IP and separate least-privilege databases/users for CEI-InOE and FDC.
6. Store credentials, API keys and signing/TLS materials outside Git using Secret Manager plus External Secrets or controlled CI/CD injection.

### 2. Deploy CEI-InOE privately

1. Deploy FastAPI as a Kubernetes Deployment with a `ClusterIP` Service.
2. Run Alembic migrations as a Job before API/ingestor processing.
3. Deploy ingestor as a Deployment or CronJob.
4. Validate `/health` and `/ready` inside the cluster.
5. Do not create a public LoadBalancer or Ingress for CEI-InOE.

### 3. Configure public host names

Create `connector.greensupplychain.eu` for the APISIX-protected product API; `verifier.greensupplychain.eu` for credential verification; and, only if required, `did.greensupplychain.eu` and `dsp.greensupplychain.eu`.

### 4. Obtain and pin FDC

Use a pinned version, not `latest`:

```bash
git clone https://github.com/FIWARE/data-space-connector.git
cd data-space-connector
helm dependency update charts/data-space-connector
```

Record the Git revision/chart version in the infrastructure repository and review release notes before upgrades.

### 5. Enable provider essentials

Enable/configure Keycloak, VCVerifier, Trusted Issuers List, APISIX, OPA, ODRL-PAP, external PostgreSQL, plus DID Helper **or** Identity Hub according to the CEADS profile.

Initially disable unless CEADS requires them: local marketplace, TM Forum API, contract management, FDSC-EDC/DSP and Scorpio.

### 6. Write `provider-values.yaml`

Keep values in a private infrastructure repository and use external Secret references. Configure public hosts and TLS, CEADS trust-anchor/TIR and GSC DID, credential types/claims/trust lists/scopes, external database Secret references, APISIX route from `/products/...` to the private product API, upstream-only CEI-InOE key injection, ODRL/OPA policy, resources, and FDSC-EDC/Identity Hub only if CEADS requires them.

### 7. Render, inspect and install

```bash
helm template gsc-provider charts/data-space-connector \
  --namespace gsc-provider \
  --values provider-values.yaml > rendered-provider.yaml

helm upgrade --install gsc-provider charts/data-space-connector \
  --namespace gsc-provider \
  --create-namespace \
  --values provider-values.yaml \
  --wait --timeout 25m
```

Verify deployment:

```bash
kubectl get pods,svc,ingress -n gsc-provider
kubectl get pods,svc -n cei-inoe
kubectl get events -n gsc-provider --sort-by=.lastTimestamp
```

Only the intended verifier, product data-plane and, if required, DSP endpoints may be public. PostgreSQL, Keycloak admin, APISIX admin, policy administration, trusted-issuer administration, CEI-InOE and raw data must remain private.

### 8. Add first policy and test

Use least-privilege policy: CEADS-approved participant, sustainability-analysis purpose, no onward sharing, no re-identification, time-bound access and auditable access. Enforce equivalent field/query/aggregation controls in the product API.

Test a valid request plus wrong participant, expired/revoked credential, wrong purpose, raw route and oversized query. Confirm gateway, verifier, OPA and product-API logs correlate by request ID.

### 9. Enable DSP only when required

If CEADS requires DSP, enable FDSC-EDC and the selected identity profile. Test catalogue discovery, contract negotiation, controlled transfer and data-plane access with an independent CEADS consumer connector.

## Acceptance checklist

- [ ] CEADS trust profile, onboarding, DID, credentials and test endpoint confirmed.
- [ ] One documented, bounded data product deployed.
- [ ] CEI-InOE is private; product API is its only connector-facing path.
- [ ] Secrets are external to Git and plaintext manifests.
- [ ] FDC release is pinned and rendered output reviewed.
- [ ] Valid credential/policy is allowed.
- [ ] Incorrect participant, expired/revoked credential, wrong purpose, raw route and oversized query are denied.
- [ ] Gateway, verifier, OPA and product-API logs correlate by request ID.
- [ ] Policy/credential revocation removes access within the agreed period.
- [ ] DSP transfer proven if DSP is enabled.

## Sources

- [FIWARE provider role guide](https://github.com/FIWARE/data-space-connector/blob/main/doc/deployment-integration/roles/provider/README.md)
- [FIWARE DSP integration guide](https://github.com/FIWARE/data-space-connector/blob/main/doc/DSP_INTEGRATION.md)
- [Google for Startups Cloud Program](https://cloud.google.com/startup)
- [Google Kubernetes Engine pricing](https://cloud.google.com/kubernetes-engine/pricing)

## Marketplace and data-space glossary

The marketplace terminology is based on the TM Forum model used by FIWARE. In the marketplace user interface, a "product" may be used informally to mean a product specification or offering. The distinctions below are useful when modelling a real data product.

| Term | Meaning | CEI-InOE mapping |
|---|---|---|
| **DID** | A decentralised identifier for an organisation, connector, person or service. It resolves to a DID document containing public keys and service endpoints. The DID method defines how it is created and resolved. | GSC's organisation/connector identity, e.g. a CEADS-approved `did:web` identity under `greensupplychain.eu`. |
| **Verifiable Credential (VC)** | A signed digital statement issued by a trusted issuer. A verifier checks its signature, issuer trust, validity and revocation status. | A CEADS-issued or CEADS-recognised participant/membership credential used by a consumer or GSC connector. |
| **Claim** | An individual assertion inside a VC. | Participant DID, issuer, credential type, provider/consumer role, membership status, target/audience, validity, and any CEADS-approved entitlement or purpose claims. |
| **Data product** | A versioned, documented, governed and reusable data/service offer for a defined user need. It is not a database or all raw data. | `Daily Energy and Solar Summary v1`, with a schema, permitted queries, quality/provenance, update frequency, policy and support owner. |
| **Resource** | Internal technical building block used to deliver a service. It is normally not what a consumer purchases. | Edge device, CEI-InOE API deployment, PostgreSQL database, private VPN/tunnel, storage and Kubernetes workload. |
| **Service** | The operational capability delivered to a consumer. A service specification describes the reusable technical service template. | An authenticated REST data service that returns the approved energy summary. |
| **Product specification** | The reusable description of what a customer receives: content, characteristics, schema, quality and service relationship. | `Energy and Solar Summary v1`: fields, units, date-range parameters, update schedule and OpenAPI schema. |
| **Product offering** | The actionable offer built around a product specification. It adds availability, policy/terms and optionally price. | `Site A Energy Summary — CEADS Pilot — sustainability use only — max 31-day query`. |
| **Product** | A provisioned entitlement/instance created after a consumer obtains an offering. | Consumer X's active, time-bounded right to access Site A's summary API. |
| **Catalogue** | An organised collection of product specifications and offerings for discovery/search. | GSC's catalogue listing energy, dairy and environmental offerings for the three sites. |
| **Catalogue procedure** | The agreed process for publishing, reviewing, changing, withdrawing and discovering products/offers. | CEADS tells GSC whether it must register metadata in a central catalogue, expose a direct DSP catalogue, or publish through a marketplace; it also supplies metadata and approval rules. |
| **Accepted policy vocabulary** | The controlled policy language and terms a data space accepts and can interpret. FDC commonly uses ODRL policies enforced through OPA. | Terms such as CEADS-approved participant, sustainability-analysis purpose, time limit, max query range, no re-identification and audit obligation. |
| **Legal basis** | The documented authority for disclosure and, where personal data are involved, the lawful GDPR basis for collection, transformation and sharing. | GSC must document data-holder authority, controller/processor roles, whether data are personal/pseudonymous/anonymous, purpose compatibility, retention and withdrawal/revocation. |

### The relationship between the terms

```text
Catalogue
  -> Product Offering: Site A Energy Summary, CEADS Pilot
       -> Product Specification: Energy and Solar Summary v1
            -> Service: protected REST data service
                 -> Resources: product API, CEI-InOE API, database, edge network

Consumer obtains the offering
  -> Product: Consumer X's active access entitlement
```

### Data product versus CEI-InOE raw API

| Concern | CEI-InOE raw API | Dataspace data product |
|---|---|---|
| Scope | Operational endpoints for energy, environmental, dairy, forecasts, sites, datasources and batches | One purposeful, bounded output for a defined consumer need |
| Access | One shared `X-API-Key` on `/api/v1/*` | CEADS credential, policy, agreement/entitlement and controlled FDC route |
| Identifiers | May expose `site_id`, `datasource_id`, device/source and operational metadata | Stable pseudonymous IDs; omit source/device details unless expressly approved |
| Query control | Generic endpoint parameters and pagination | Explicit allowed fields, date limit, granularity, aggregation threshold and schema |
| Data model | Implementation-level CEI-InOE objects | Stable, versioned public schema with units, provenance, quality and update frequency |
| Legal/policy control | Not a marketplace/data-space contract model | Purpose, recipient, retention, onward-sharing, revocation and audit terms |
| Example | `GET /api/v1/energy/daily?datasource_id=17&...` | `GET /products/v1/site-energy-summary?site=pseudonym-A&start_date=...&end_date=...` |

## FDC deployment options for three CEI-InOE edge installations

The deciding factor is not the number of CEI-InOE servers. It is the number of independent data-sovereignty, trust, policy and operations boundaries.

### Option A — one GSC provider FDC in the cloud

Use one connector when GSC operates all three sites, is the single legal provider, uses the same CEADS trust profile/DID, and secure private connectivity to each site is available.

```text
                         CEADS consumer connector
                                    |
                       HTTPS + VC / DSP when required
                                    |
                         GKE: GSC provider FDC
          +-------------------------+-------------------------+
          | Keycloak, VCVerifier, Trusted Issuers List        |
          | APISIX, OPA, ODRL-PAP, audit/logging              |
          +-------------------------+-------------------------+
                                    |
                   private VPN / WireGuard / cloud VPN links
                    /                 |                  \\
                   /                  |                   \\
        Edge Site A               Edge Site B            Edge Site C
        CEI-InOE API              CEI-InOE API           CEI-InOE API
        PostgreSQL                PostgreSQL             PostgreSQL
```

Publish one offering per site when ownership, access terms or policy differ, while reusing one product specification where the public schema is identical. Optionally publish a fourth, aggregated offering only after validating consent, aggregation and re-identification controls.

Typical private FDC routes:

```text
/products/site-a/energy-summary  -> private product API / CEI-InOE Site A
/products/site-b/energy-summary  -> private product API / CEI-InOE Site B
/products/site-c/energy-summary  -> private product API / CEI-InOE Site C
/products/regional/energy-summary -> approved aggregation service
```

This is the recommended first GSC pilot: one FDC to operate, central trust/audit management, and no public inbound access to the edge APIs.

### Option B — one provider FDC per edge site

Use three connectors when each site has a distinct data owner/legal provider, distinct DID/trust/policy requirements, needs local policy enforcement before data leaves the site, has intermittent cloud connectivity, or requires independent resilience and low-latency access.

```text
        CEADS consumer connector
           /          |          \\
          /           |           \\
  Edge Site A   Edge Site B   Edge Site C
  +---------+   +---------+   +---------+
  | FDC A   |   | FDC B   |   | FDC C   |
  | APISIX  |   | APISIX  |   | APISIX  |
  | OPA/IAM |   | OPA/IAM |   | OPA/IAM |
  +----+----+   +----+----+   +----+----+
       |             |             |
  CEI-InOE A    CEI-InOE B    CEI-InOE C
  PostgreSQL A  PostgreSQL B  PostgreSQL C
```

Each site has its own connector release, persistent state, certificates, monitoring, upgrades, backup/recovery and potentially DID. This provides stronger local sovereignty but costs more and increases operations substantially. FDC is not merely a lightweight edge proxy.

### Selection rule

| Situation | Recommended option |
|---|---|
| One GSC provider, common policies, reliable private network to sites | Option A: one cloud FDC |
| One or more sites have a separate owner, legal agreement, DID or policy boundary | Option B: FDC at each independent site |
| Data must be locally authorised before it can leave a site | Option B |
| First low-cost CEADS pilot | Option A |
| Need a common catalogue but local enforcement later | Start with Option A; evolve toward a hybrid design only if required |
