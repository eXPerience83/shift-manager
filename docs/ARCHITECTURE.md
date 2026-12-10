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

## First-party optional capabilities (design, not implementation)

Keep accounts, queue and web shell installed at startup in one Django runtime. Use a small static catalog of shipped capabilities, with explicit organization enablement and store restrictions only where justified. Effective access requires shipped capability, enabled scope and existing role authorization; enforce this on every direct route, mutation, export and scheduled task. Superadministrators control organization availability; store administrators may only restrict or configure explicitly delegated settings. Do not change Django app registration per tenant, query the database during application initialization, dynamically install third-party code or introduce a plugin SDK/event bus without a concrete need.

Mandatory core: queue/visits/interventions, accounts, authorization, MFA/session policies, scoped administration, audit, privacy/retention, basic reports/exports and UI/PWA. First proposed optional capability is the existing internal agenda (#111), enabled for existing deployments. Disabling must not delete schema or data, bypass privacy/retention, strand pending follow-ups or weaken ordinary empty closure. Block new disabled-feature writes server-side; design explicit authorized read-only resolution/export paths, navigation and reminders. Test cross-tenant/store access, direct URLs, cached/offline behavior, dependencies and lifecycle. Internal follow-up is separate from external booking.

Future independently scoped capabilities: advanced reporting (#108), optional scheduled reports/SMTP (#144), professional contact and review shortcuts (#118), external calendars, store displays and self-ticketing (#112), external appointment booking (#12). External-facing capabilities default off and have separate trust boundaries. Tailscale/Tor are optional operator-managed deployment integrations under #107/#9, not web-admin controls; no automatic ingress changes. Keep one application version with Edge/Stable semantics under #142; avoid independent module release matrices and combinatorial images. This records the proposal from #111/#112, not implementation or deployment approval.

## Deployment acceptance

Keep the database on a private network; never expose it publicly. Persist data in controlled volumes, manage secrets outside Git, use HTTPS, document migrations and health checks, and verify backup restoration in an isolated environment.

Use synthetic data for development and test deployments. Establish capacity with representative workloads rather than claiming a fixed installation size. No production data or deployment before security, privacy, ownership and operator acceptance.
