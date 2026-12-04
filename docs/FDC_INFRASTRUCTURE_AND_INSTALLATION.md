# FIWARE Data Space Connector (FDC) infrastructure and installation guide for the CEADS pilot

## Purpose and scope

This guide describes the recommended **provider-side FIWARE Data Space Connector (FDC)** deployment for GSC/EMBION. The term FDC means the FIWARE Data Space Connector, also called FIWARE DSC in its official documentation.

FDC is a Helm-deployed, integrated data-space stack. It protects and governs a data service, but it does **not** replace the existing farm, factory, weather, or IoT databases. The data-product API remains a separate application and continues to retrieve, filter, aggregate, pseudonymise, and validate data from those systems.

```text
CEADS participant / consumer
             |
  Verifiable credentials + policy-controlled HTTPS request
             v
 APISIX gateway (PEP) ---> OPA (policy decision)
             |
             v
      Data-product API (external to FDC)
             |
             v
 Existing GSC/EMBION data systems

Keycloak + DID + VCVerifier + trusted issuer lists + ODRL-PAP
             |
          FDC provider stack
             |
       PostgreSQL and audit/operations services
```

## 1. Required infrastructure

| Area | Pilot minimum | Production expectation |
|---|---|---|
| Compute platform | Development Kubernetes (k3s, kind, or managed Kubernetes) | Managed or operated Kubernetes with at least three worker nodes, availability design, capacity monitoring, and node-pool separation where appropriate |
| Deployment tooling | Helm 3, kubectl, OCI registry access, Git | CI/CD, GitOps or infrastructure-as-code, version-pinned chart/image releases, vulnerability scanning |
| Persistent data | PostgreSQL and persistent volumes | Managed/high-availability PostgreSQL, encrypted backups, point-in-time recovery, restore tests |
| DNS and connectivity | Test domains plus HTTPS | Organisation-controlled public DNS, trusted TLS certificates, load balancer/ingress, firewall rules, network policies, outbound HTTPS to CEADS trust services |
| Identity material | Isolated test keys and credentials | Protected DID/credential signing keys in Vault, cloud KMS, or HSM; key rotation and access audit trail |
| Protected application | A reachable data-product API | Highly available, private data-product API with schema validation, consent rules, rate controls, logs, and a controlled release process |
| Operations | Pod logs and health checks | Central logs, metrics, traces, alerts, security event monitoring, audit retention, backup and disaster-recovery procedures |

### Planning baseline

For a functional provider pilot, plan for a Kubernetes environment of about **three 4-vCPU / 16-GB RAM worker nodes**, plus PostgreSQL. FDC runs more services than bare EDC, so validate resource requests using the Helm chart in a test cluster before committing capacity. Production sizing depends on credential-verification traffic, gateway throughput, availability targets, and whether optional marketplace/DSP components are enabled.

## 2. FDC components and supporting services

### Components supplied by the FDC Helm chart

| Component | Needed for a provider? | Role |
|---|---:|---|
| Keycloak | Yes | Issues credentials for the provider organisation's users/services and manages local identity configuration. |
| DID Helper, or Identity Hub for DCP | Yes, according to trust profile | Publishes the organisation identity and, for DCP, supports DID/credential services required by the protocol. |
| Managed PostgreSQL | Yes for pilot, or connect external PostgreSQL | Persists IAM and connector component state. |
| VCVerifier | Yes | Verifies incoming verifiable credentials and creates an access token for a valid request. |
| Credentials Config Service | Yes | Defines the credential types, claims, trusted participants, and scopes accepted by each protected service. |
| Trusted Issuers List | Yes | Holds trusted credential issuers, in conjunction with the CEADS trust anchor. |
| APISIX | Yes | API gateway and Policy Enforcement Point (PEP); it is the only public path to the protected data-product API. |
| OPA | Yes | Policy Decision Point (PDP); returns allow/deny decisions to APISIX. |
| ODRL-PAP | Yes | Policy Administration Point; manages ODRL policies and translates them for enforcement. |
| Scorpio Context Broker | Required by some bundled TM Forum functions; not your data store | Backend for FIWARE/TM Forum-related functions. Do not use it as a replacement for your existing operational data system. |
| FDSC-EDC | Conditional | Enable when CEADS requires DSP interoperability with EDC or other DSP-compliant connectors. |
| Identity Hub | Conditional | Enable where the selected DSP/DCP trust profile requires it. |
| TM Forum API and Contract Management | Conditional | Enable when publishing formal product offers/orders or automating access activation/revocation from contract events. |
| Marketplace portal | No for first pilot | A provider-hosted user interface for product discovery and ordering. It needs extra MongoDB and adds operational overhead. |

### Services outside FDC that must be available

| Service | Required? | Why it is outside the connector |
|---|---:|---|
| Data-product API | Yes | Implements the domain controls: consent mapping, field selection, aggregation, pseudonymisation, purpose limitations, and JSON/OpenAPI validation. |
| Existing databases, data collection and raw APIs | Yes | Remain the authoritative data systems. FDC gives approved consumers controlled access; it does not become the system of record. |
| CEADS trust anchor/operator services | Yes | Provides onboarding, registration of the organisation DID, trust information, credential types/claims, and CEADS-required endpoints. |
| Certificate issuer / cert-manager | Yes | Supplies and renews trusted TLS certificates for all public endpoints. cert-manager may be enabled through the Helm chart. |
| Secret manager/KMS | Strongly recommended | Stores database passwords, Keycloak credentials, DID private keys, and external API secrets outside Git and static Helm values. |
| Ingress/load balancer | Yes | Routes external HTTPS traffic to APISIX and any expressly public identity/DSP endpoint. |
| Log/metric/trace platform | Yes for real data | Correlates gateway decisions, verifier outcomes, OPA decisions, and data API requests into an auditable operational record. |
| Object storage | Optional | Use only for large files or report exports; it is not needed for a live REST data product. |

## 3. Decisions to obtain from CEADS before installation

1. The required trust framework and credential flow: OID4VC, DCP, Gaia-X/ELSI, or another CEADS-defined profile.
2. The registered organisation identifier/DID, credential issuer rules, credential claims, trust-anchor/TIR URL, and onboarding procedure.
3. Whether DSP is mandatory. If it is, enable FDSC-EDC and the appropriate identity components.
4. Whether CEADS supplies a central catalogue/marketplace. Do not deploy a local marketplace if the shared one fulfils the pilot need.
5. Approved public host names, TLS requirements, network allow-lists, log-retention requirements, and incident contacts.
6. The first data product, permitted purpose, participating consumer organisations, access duration, and revocation procedure.

## 4. Installation sequence

### Phase A — prepare the platform and data service

1. Establish separate development, test, and production Kubernetes environments or namespaces.
2. Install an ingress controller, `cert-manager` or equivalent certificate service, an observability agent, and network policies.
3. Provision PostgreSQL with a dedicated least-privilege account, encrypted backups, and a tested recovery procedure. An external managed PostgreSQL service is preferable for production.
4. Deploy the versioned data-product API independently of FDC. It must only be reachable from the private cluster network or the APISIX gateway.
5. Allocate organisation-controlled host names, for example:

   ```text
   api.gsc.example.org             # public, APISIX-protected data product
   did.gsc.example.org             # DID document, if did:web is selected
   verifier.gsc.example.org        # credential-verification discovery/endpoint
   dsp.gsc.example.org             # FDSC-EDC endpoint, only if DSP is enabled
   api.internal.gsc.example.org    # private upstream data-product API
   ```

6. Complete CEADS onboarding before exposing the service: register the DID, obtain trust-anchor data, and confirm the credential/claim model.

### Phase B — obtain and pin the chart

Use an explicitly tested FDC chart release. Review its release notes before upgrading because FDC major versions can change component charts and Keycloak configuration.

```bash
helm repo add fiware-dsc https://fiware.github.io/data-space-connector
helm repo update
helm search repo fiware-dsc/data-space-connector --versions
```

Record the selected chart version in source control and in the deployment release manifest. Do not base a production deployment on a moving chart version.

### Phase C — create provider configuration

Create a `provider-values.yaml` in a private, version-controlled infrastructure repository. Keep secrets in Kubernetes Secrets or an external secret manager; reference them from values rather than committing values such as passwords, tokens, or private keys.

The configuration must cover:

| Configuration group | Set or verify |
|---|---|
| Certificates | `cert-manager`/issuer configuration, TLS secret names, public host names, and renewal monitoring |
| Keycloak | Realm, provider user/service-client model, verifiable credential configuration, external database, signing-key storage, admin secret references |
| DID/Identity Hub | Organisation DID, DID document host, certificate/key material, and DCP settings where required |
| VC verification | Accepted credential types and claims, CEADS trust-anchor/TIR URL, trusted participants/issuers, service scopes |
| APISIX routes | A discovery route to the verifier plus an authenticated/authorised route from the public product host to the **private** data-product API upstream |
| ODRL/OPA | Provider DID, policies, policy repository/administration access, and any required contextual information source |
| Database/storage | Production storage class or external PostgreSQL, persistence, backups, resource requests and limits |
| DSP | `fdsc-edc.enabled: true` and Identity Hub/DSP settings only when CEADS requires DSP |
| Optional commerce | Enable TM Forum API/Contract Management only when product ordering must automate access; leave marketplace disabled for the first pilot unless explicitly needed |

The initial deployment shape should conceptually look like this; the exact keys must be taken from the selected chart version's provider example:

```yaml
# provider-values.yaml — conceptual outline, not a copy/paste production file
cert-manager:
  enabled: true

keycloak:
  # realm, external PostgreSQL, and Secret/KMS-backed signing configuration

did:
  enabled: true                 # or use identityhub for the selected DCP profile

decentralizedIam:
  vcAuthentication:
    managedPostgres:
      enabled: false            # false when using an approved external PostgreSQL service
  odrlAuthorization:
    apisix:
      ingress:
        enabled: true
      routes:
        # verifier discovery route
        # protected /products/... route -> private data-product API

fdsc-edc:
  enabled: true                 # only if CEADS requires DSP

tm-forum-api:
  enabled: false                # enable later for formal offers/orders
contract-management:
  enabled: false                # enable later for automatic entitlement activation
marketplace:
  enabled: false                # not needed for the first provider pilot
```

### Phase D — install the provider release

First render the chart and inspect the generated resources in a test environment. This catches invalid host names, missing Secret references, and component combinations before anything is exposed.

```bash
helm template ceads-provider fiware-dsc/data-space-connector \
  --namespace ceads-provider \
  --version <tested-chart-version> \
  --values provider-values.yaml > rendered-provider.yaml

helm upgrade --install ceads-provider fiware-dsc/data-space-connector \
  --namespace ceads-provider \
  --create-namespace \
  --version <tested-chart-version> \
  --values provider-values.yaml \
  --wait --timeout 15m
```

Then verify component readiness and public endpoint certificates:

```bash
kubectl get pods,ingress -n ceads-provider
kubectl get events -n ceads-provider --sort-by=.lastTimestamp
```

Keep internal administration endpoints private. In production, do not publicly expose direct Scorpio access, ODRL-PAP administration, Trusted Issuers List management, Credentials Config Service, APISIX administration, PostgreSQL, or Keycloak administration.

### Phase E — configure the first data product and policies

1. Define the API product, for example `GET /products/dairy-energy-milk/v1?period=YYYY-MM`.
2. In the Credentials Config Service, register the protected data service and the credential types/scopes a CEADS consumer must present.
3. In the Trusted Issuers List, accept only CEADS-approved credential issuers/participants.
4. In ODRL-PAP, add the first policy: approved participant; sustainability-analysis purpose; no onward sharing; no re-identification; bounded validity; auditable access.
5. Configure the APISIX route so a valid credential is verified, OPA is consulted, and only an authorised request reaches the private data-product API.
6. Independently enforce consent, pseudonymisation, permitted data fields, query constraints, aggregation, and schema validation in the data-product API. Gateway policy must not be the only domain-level control.

### Phase F — test end to end

Use an EMBION or CEADS test identity/consumer to prove:

1. A valid credential obtains the expected token and can invoke the allowed endpoint.
2. A non-participant, wrong credential type, expired credential, wrong purpose, prohibited path, or expired agreement is denied.
3. The data-product API returns only its permitted, pseudonymised, schema-valid response.
4. The request can be traced through APISIX, VCVerifier, OPA, policy metadata, and the data-product API audit log.
5. Credential/DID revocation or policy change removes access within the agreed operational window.
6. If DSP is enabled: test catalogue discovery, contract negotiation, and a controlled transfer with an independent DSP consumer connector.

## 5. Recommended CEADS pilot topology

```text
                              CEADS / approved consumer
                                           |
                         HTTPS + verifiable credential / DSP if enabled
                                           v
                              Ingress / load balancer
                                           |
                                  APISIX policy gateway
                         /                 |                  \
                  VCVerifier              OPA              FDSC-EDC (optional)
                         |                 |                        |
Credentials Config Service, TIL, Keycloak, ODRL-PAP, DID/Identity Hub
                                           |
                                 private data-product API
                                           |
                           existing GSC/EMBION systems

PostgreSQL, secret manager, management APIs, raw APIs and admin interfaces: private only.
```

## 6. What to defer for the first pilot

- A local marketplace portal and its MongoDB dependency.
- TM Forum ordering and automated contract activation, unless CEADS explicitly requires a formal order flow.
- A separate public NGSI-LD broker; expose the existing data-product API instead.
- Bulk object storage, streaming, or multi-region deployments until a concrete data product requires them.
- Any direct public route to raw systems or connector administration interfaces.

## 7. Delivery checklist

- [ ] CEADS trust profile, onboarding, DID, credential claims, and trust-anchor details confirmed
- [ ] Versioned data-product API deployed privately and tested for consent, pseudonymisation, and schema validation
- [ ] FDC chart release pinned and rendered successfully in a test environment
- [ ] Public DNS/TLS and private-network boundaries configured
- [ ] Keycloak, DID/Identity Hub, VCVerifier, TIL, APISIX, OPA, and ODRL-PAP configured
- [ ] PostgreSQL persistence, backups, secret management, monitoring, and audit retention in place
- [ ] First product route and least-privilege policy deployed
- [ ] Allowed and denied access cases tested with an independent CEADS/EMBION identity
- [ ] DSP flow tested if FDSC-EDC is enabled
- [ ] Upgrade, revocation, incident, and restore procedures documented

## Sources

- [FIWARE Data Space Connector repository](https://github.com/FIWARE/data-space-connector)
- [FIWARE provider deployment guide](https://github.com/FIWARE/data-space-connector/blob/main/doc/deployment-integration/roles/provider/README.md)
- [FIWARE Dataspace Protocol integration guide](https://github.com/FIWARE/data-space-connector/blob/main/doc/DSP_INTEGRATION.md)
- [FIWARE Data Space Connector release notes](https://github.com/FIWARE/data-space-connector/blob/main/doc/release-notes/10-x.md)
