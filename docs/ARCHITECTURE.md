# Proposed architecture

Status: draft; validate requirements and technology choices before implementation.

## Baseline proposal

- Python and Django 5.2 LTS; Gunicorn for application serving.
- PostgreSQL for persistent relational data and transactions.
- Server-rendered HTML with HTMX and Bootstrap as candidates; evaluate Chart.js when reporting needs it.
- OCI containers and Docker Compose for reproducible local and hosted environments; reverse proxy with HTTPS at the deployment boundary.
- A modular monolith initially. Avoid separate workers, services and queues until demonstrated needs justify them.

Exact versions, dependency locking, hosting topology and capacity must be validated separately.

## Domain and trust boundaries

Model organizations, locations, staff membership, permissions, queue entries and service interactions. Confirm the state transitions, assignment rules and reporting requirements before freezing a schema. Define which roles can see or change each resource.

Enforce organization and location scope server-side for all reads, writes, exports and aggregate queries. Treat guessed identifiers and cross-location access as adversarial test cases. Handle concurrent assignment and queue transitions with database transactions and constraints; test on PostgreSQL.

Use secure session handling, CSRF protection, administrator MFA, auditable privileged actions, data minimization and explicit retention rules. Do not collect customer identifiers unless a validated requirement and lawful deployment policy justify them.

## Deployment acceptance

Keep the database on a private network; never expose it publicly. Persist data in controlled volumes, manage secrets outside Git, use HTTPS, document migrations and health checks, and verify backup restoration in an isolated environment.

Use synthetic data for development and test deployments. Establish capacity with representative workloads rather than claiming a fixed installation size. No production data or deployment before security, privacy, ownership and operator acceptance.
