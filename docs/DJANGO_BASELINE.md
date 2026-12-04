# Private health-only Django baseline

Scope: #5. Uses the existing fail-closed environment configuration and locked Python 3.15 / Django 6.1 stack. No login, signup, admin, business data, organization model or public ingress. The custom user derives from AbstractUser before the first migration, with no domain-specific fields; #8 owns MFA and authentication design, #6 owns membership and authorization. DEBUG is always false. No proxy headers are trusted yet. HTTPS/secure session configuration and external ingress require separate review; run only in an isolated test environment.

Set the seven SHIFT_MANAGER_* variables required by bootstrap_config.py using synthetic/local secrets (never commit actual values). Install the locked environment with uv sync --locked --no-build. With PYTHONPATH=src and DJANGO_SETTINGS_MODULE=shift_manager.settings, run python -m django check, python -m django makemigrations --check --dry-run, python -m django migrate --noinput and python -m pytest using the locked virtual environment. Tests require a dedicated disposable PostgreSQL 19 database with test database creation rights. Never use production credentials. The pure Python psycopg driver requires system libpq. The CI database is isolated and bound to loopback, with synthetic credentials only. PostgreSQL service image is pinned to the official index digest `postgres:19.0-trixie@sha256:4ea94de574c17f0372722806c949757050fbb1cd7648410fe45d6bba275cc00e`. PostgreSQL uses the [PostgreSQL License](https://www.postgresql.org/about/licence/); upstream [official image packaging](https://github.com/docker-library/postgres/blob/master/LICENSE) uses MIT. This is an independently executed disposable CI service, not an image redistributed by this PR. The image also includes OS packages and other licenses; exact image inventory, notices, SBOM and distribution approval remain #9 gates.

GET/HEAD /health/live/ returns generic process liveness; /health/ready/ verifies database connectivity and the visit privacy checkpoint with a three-second connection and statement timeout (not a hard end-to-end deadline; DNS/network may add latency), returning 503 on database errors. Responses are not cacheable and reveal no exception details. The integration test requests a randomly named nonexistent database from the same disposable PostgreSQL server, restores the original settings and verifies readiness recovery without modifying database contents. Readiness requires the privacy checkpoint schema and, when bound, the current independent journal. Migrations remain explicit before rollout. No admin exposure. Production deployment, artifact license/SBOM/scanning, ingress, full auth and Docker Compose are not claimed by this slice.

PostgreSQL 19.0 was released on 2026-11-19. Adopt the latest stable major for the pre-deployment baseline, subject to actual PostgreSQL and container validation. Only initialize a fresh disposable volume; never reinterpret or delete an existing 18 volume. Any retained data requires a separately reviewed backup/restore or pg_upgrade procedure and verification. See https://www.postgresql.org/docs/19/release-19.html and https://docs.djangoproject.com/en/6.1/ref/databases/.

## Interface translations and version

The shared shell uses Django's English source strings and the Spanish catalog in
`src/shift_manager/locale/es/LC_MESSAGES/`. After changing translated strings,
update `django.po` and regenerate `django.mo` with Django's
`compilemessages -l es` from `src/shift_manager` in a development environment
with GNU gettext available. Commit the source and compiled catalog so neither CI
nor the runtime image needs a new package. `pyproject.toml` supplies the product
version in the footer. The PWA asset revision is maintained separately.

## Local queue diagnostics

In an isolated synthetic environment, start Django with
`SHIFT_MANAGER_QUEUE_DIAGNOSTICS=1` to show the optional diagnostics panel on the
authorized queue page. Recording starts only when enabled in that panel. The
preview holds up to 32 connection transitions in the visible page's memory,
clears when the page is hidden or left, and can be downloaded after confirmation.
The JSON contains the application version and fixed technical codes.
Run the existing browser smoke with `SHIFT_SMOKE_QUEUE_REGRESSION=diagnostics` to
check offline/reconnect, safe download and clearing when the page is hidden.
