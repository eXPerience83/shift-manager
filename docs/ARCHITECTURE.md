# Architecture

## Pilot baseline

- Python 3.15, Django 6.1 and Gunicorn, with exact artifacts governed by `uv.lock` and the image definitions.
- PostgreSQL 19 for relational data, migrations and per-location transaction locking.
- Server-rendered HTML with local CSS and JavaScript. The service worker caches only the public assets listed in the worker.
- Docker Compose builds the application and database on the authorized host. An optional private host TLS proxy speaks to Gunicorn through a permissioned Unix socket.
- The application is a modular monolith with the accounts, queue and web shell in one runtime.

## Domain and trust boundaries

Model organizations, locations, staff membership, permissions, queue entries and service interactions. Confirm the state transitions, assignment rules and reporting requirements before freezing a schema. Define which roles can see or change each resource.

Enforce organization and location scope server-side for all reads, writes, exports and aggregate queries. Treat guessed identifiers and cross-location access as adversarial test cases. Handle concurrent assignment and queue transitions with database transactions and constraints; test on PostgreSQL.

Use secure session handling, CSRF protection, administrator MFA, auditable privileged actions, data minimization and explicit retention rules. Do not collect customer identifiers unless a validated requirement and lawful deployment policy justify them.

## Deployment acceptance

Keep the database on a private network; never expose it publicly. Persist data in controlled volumes, manage secrets outside Git, use HTTPS, document migrations and health checks, and verify backup restoration in an isolated environment.

Use synthetic data for development and test deployments. Establish capacity with representative workloads rather than claiming a fixed installation size. No production data or deployment before security, privacy, ownership and operator acceptance.
