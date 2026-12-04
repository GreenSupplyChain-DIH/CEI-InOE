# CEI-InOE Development Patterns

## Application overview

CEI-InOE is a Python data-ingestion and analytics platform with three main code areas:

- **API** — FastAPI service exposing database-backed endpoints. Routes are organized by domain in `api/app/routers/`; query logic is separated into `api/app/db/queries/`.
- **Ingestor** — Scheduled connectors discover or fetch data, wrap it in a common envelope, and pass it through validation, transformation, staging, and loading. Implementation lives in `ingestor/app/`.
- **Shared package** — SQLAlchemy models, Pydantic schemas, and database utilities used across services live in `shared/src/shared/`.

The root `README.md` provides the service overview and local-development entry points.

## API conventions

- Register domain routers in `api/app/main.py`; define URL prefixes, tags, and access dependencies centrally.
- Put endpoint handlers in the corresponding router module. Use FastAPI dependencies for database sessions and authenticated principals.
- Keep database query construction in `api/app/db/queries/`. Routers handle request validation, authorization, query invocation, and response construction. See `api/app/routers/energy.py` and `api/app/db/queries/energy.py`.
- Use shared Pydantic response models and ORM conversion with `model_validate()`. Shared schemas are in `shared/src/shared/schemas.py`.
- Use `HTTPException` for explicit client-facing errors, and router-level dependencies for access control where appropriate.
- Database sessions are provided through `api/app/db/session.py`.

## Ingestor conventions

- Connectors implement the lifecycle and work-discovery contract in `ingestor/app/connectors/base.py`. They discover and fetch inputs; pipeline business validation and transformation happen downstream.
- Connectors produce `InputEnvelope` instances containing the source identifier, content, mapping hints, and provenance metadata.
- `ingestor/app/main.py` configures connectors, schedules discovery, and processes envelopes with a worker pool.
- `ingestor/app/pipeline_runner.py` coordinates deduplication, mapping loading, batch tracking, and pipeline execution.
- `ingestor/app/pipeline.py` runs the data stages and records metrics. Database operations are factored into DAOs under `ingestor/app/dao/`.
- Keep source-specific column mappings and validation/conflict rules in YAML under `ingestor/mappings/`, rather than hard-coding them in connector logic. Examples: `energy_hourly.yaml` and `dairy_production.yaml`.

## Models and database changes

- `shared/src/shared/models.py` is the shared database model source. Models use SQLAlchemy's declarative base and typed `Mapped`/`mapped_column` declarations.
- Shared Pydantic schemas live alongside the models in `shared/src/shared/schemas.py`. ORM-facing read schemas commonly use `ConfigDict(from_attributes=True)`.
- Database changes are represented as Alembic revisions in `alembic/versions/`, applied with `alembic upgrade head`. Coordinate schema changes with model definitions, ingestion mappings, and API responses. (`db/migrations/` is currently empty and is not the active migration path.)
- `CEI-InOE.wiki/Schema-Change-Guide.md` describes a change workflow, but verify its examples against the current code and migration setup before following them.

## Configuration and style

- API settings use Pydantic Settings in `api/app/config.py`.
- Ingestor settings and connector configuration are centralized in `ingestor/app/config.py`. Use environment variables for deployment-specific values and YAML for datasource/site configuration and mappings.
- Python files generally use module docstrings, `logging`, descriptive names, and type annotations. Tests use pytest, fixtures, and mocks; see `ingestor/app/tests/test_pipeline.py`.
- The shared package declares Python 3.11+ in `shared/pyproject.toml`.

## Notes for future development

- Follow the existing separation of concerns: router → query module for API reads; connector → envelope → pipeline → DAO for ingestion.
- Reuse shared models and schemas rather than adding parallel definitions.
- Add or update tests alongside behavior changes, using existing fixtures and mocking patterns.
- Some files show mixed conventions, including quote style, typing style, and library idioms. Prefer the convention already used in the module being changed unless a broader cleanup is explicitly intended.
- Architecture and setup documentation may not always match the current tree. Check the implementation and deployment files before relying on documented paths or examples.
