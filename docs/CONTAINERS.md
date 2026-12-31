# Private container baseline

Part of #5 and #14; local development/private test only. No release, registry push, public ingress or production configuration. The [application Dockerfile](../Dockerfile) pins the official Python slim-trixie base and the uv builder. The [database Dockerfile](../docker/postgres.Dockerfile) pins PostgreSQL and the Go builder. Use those references for the actual versions and index digests. Renovate groups uv toolchain version changes in pyproject.toml and the digest-pinned builder image; digest-only refreshes remain separate. The exact required-version is enforced by uv inside the build, so inconsistent updates fail closed. uv is copied into the builder only, exact runtime wheels are installed with the reviewed lock, and the final image contains the runtime virtual environment and application source, not the builder, uv, tests or dev dependencies. Both recipes specify the signed dated Debian and security archives and the exact native package pins. The application installs libpq5 from those archives. APT signature and package hash verification remain enabled; expiration checks are disabled only for these intentionally historical sources. The build fails if the archives or pinned version are unavailable; no live-mirror fallback. This freezes package inputs, not a claim of byte-identical OCI builds. Record actual image identity and package inventory per build. Review the snapshot and libpq pin together at least weekly and promptly for security advisories; refresh by reviewed PR with current signed archives, full container tests and vulnerability/OS inventory evidence. Do not interpret snapshot pinning as ongoing security maintenance. Renovate continues owning supported base/image/version updates; automatic snapshot refresh is not implemented. See https://snapshot.debian.org/ and https://manpages.debian.org/trixie/apt/sources.list.5.en.html. Distribution is blocked by #9 including LGPL, system libraries, notice and SBOM obligations.

## Local steps

Use Docker Engine with Compose v2 on a dedicated trusted Linux host. Run from the reviewed checkout; no real records. Create a local protected .env with three distinct generated values:

```sh
umask 077
cp .env.example .env
```

Fill the empty values with cryptographically random values (for example, separate outputs of `openssl rand -hex 32`); do not log them or commit the file. Keep the .env readable only by the operator. Compose reads these variables; the database administrator password is not passed to the app container. Operators with Docker access can inspect environment values; production secret management is a later review. Never reuse credentials or a volume from another environment.

For this disposable synthetic smoke only, set `SHIFT_MANAGER_RECOVERY_PROFILE=synthetic` explicitly. The protected profile is the default. Use [the protected recovery procedure](VISIT_PRIVACY.md#protected-startup-and-access-recovery) for a protected installation.

```sh
docker compose config --quiet
docker compose build --pull app db
docker compose up -d --wait db
docker compose run --rm --no-deps app python -m django migrate --noinput
docker compose up -d --wait app
curl --fail http://127.0.0.1:8000/health/live/
curl --fail http://127.0.0.1:8000/health/ready/
```

Use a private SSH tunnel if accessing a remote test host. The app is bound to host loopback only, the database has no published port and is on an internal network; confirm actual firewall/reachability before rollout. App UID 10001, read-only root, bounded temporary filesystem, dropped capabilities and no-new-privileges. One Gunicorn worker with two threads is a conservative initial test choice, not a sizing claim.

PostgreSQL 19 stores PGDATA in /var/lib/postgresql/19/docker, so the named volume mounts /var/lib/postgresql (not the pre-18 path). The first-init SQL creates an application database owner without superuser, database creation or role creation privileges; the CI uses synthetic passwords only. The initial volume retains database roles and passwords, so changing .env alone does not rotate them; manage rotation explicitly. Migrations run as the application DB owner for this private baseline; separate migration and least-privilege runtime roles before production. Health readiness checks connectivity, not schema version; migrations must precede app startup. Use a fresh dedicated volume for this pre-deployment major update. The official image detects older PG_VERSION directories and refuses initialization when the target major is absent; never reuse, reinterpret or delete retained 18 data to bypass that guard. A retained installation requires a separately reviewed backup/restore or pg_upgrade procedure. Never remove a retained volume as routine cleanup. Stop with `docker compose down` (keeps data); CI removes only its disposable uniquely named project and volume. Backups/restores, public TLS and production security, OS license/SBOM and vulnerability scan gates remain separate.

The successive-interactions migration retains existing ticket links, intervention IDs, timestamps and agents. After a transfer has been recorded, recovery must preserve the newer schema and its history or use a separately reviewed restore procedure. The previous database schema supports one intervention per visit.

References: https://docs.docker.com/compose/compose-file/05-services/ ; https://github.com/docker-library/postgres ; https://docs.astral.sh/uv/guides/integration/docker/ .

For #33 remediation the database is a locally built derivative of the exact official PostgreSQL 19.0 image, not a different server. The official entrypoint and volume layout are inherited unchanged. Both images use the same signed Debian snapshot; the database additionally installs the fixed libzstd1 and zstd, and replaces the upstream gosu binary with the original 1.20 source rebuilt in a separate pinned build stage. #236 upgraded the builder from Go 1.27.4 to 1.27.5. #269 updated the digest for Go 1.27.5. No compiler enters the runtime. Verify fresh initialization, runtime role, privilege drop, persistence and actual image scans before acceptance. The ordinary Django CI service retains the official PostgreSQL image and the container smoke job exercises the derivative. This is a private-test candidate, not release authorization.

Initial delivery policy: build images from a reviewed checkout on the authorized deployment host, not a public image registry. For IONOS, follow the [pre-start build and admission procedure](TEST_DEPLOYMENT.md#4-build-audit-and-only-then-start) before applying any startup commands from this page. Before company use, confirm the applicable authorization and legal-entity boundary, privacy/security acceptance and applicable obligations. The CI-generated platform inventory/delta is review evidence, not distribution clearance. See THIRD_PARTY.md and IMAGE_AUDIT.md.


### Staff accounts and second factors

The health-only smoke tests can omit `SHIFT_MANAGER_MFA_KEY`. For staff sign-in, provision a separate Fernet key with the installed runtime's `Fernet.generate_key()` in the operator's private environment. Store it separately from the database backup and Django secret. Preserve it for an authorized restore. Reset staff factors and revoke sessions if that key is lost. Set up HTTPS before submitting credentials. When using a trusted reverse proxy, verify that Gunicorn accepts the HTTPS scheme indication only from that proxy and that the proxy overwrites the forwarded scheme. Direct HTTP sign-in is denied.

For the private rehearsal, bind the host HTTPS reverse proxy to a loopback port and reach it through the approved tunnel or equivalent private access. Use a certificate trusted by the test clients with the actual private hostname in its SAN. Keep the application TCP backend on loopback. Set `SHIFT_MANAGER_ALLOWED_HOSTS` to include the certificate hostname and `localhost` for the container health check.

Create a dedicated host socket directory outside the checkout, owned by the host-mapped UID and GID for container user and group 10001, with mode `2750`. Grant the proxy worker membership in that dedicated host group and keep its membership limited to the approved proxy and operators. Gunicorn assigns its runtime UID/GID to the socket. Set `SHIFT_MANAGER_PROXY_SOCKET_DIR` to that directory. Use `docker compose -f compose.yaml -f compose.private-https.yaml config --quiet` and the same files for build and startup. The container creates `app.sock` with no access for other users. Verify the actual socket owner and permissions with `stat`. The external proxy connects to that Unix socket and preserves the incoming `Host`, sets `X-Forwarded-Proto` to `https` on its TLS listener and replaces any client-supplied value. Gunicorn accepts that header through the Unix socket only. Its TCP listener ignores forwarded schemes from every peer, including the Docker gateway.

For the Ubuntu rehearsal, a host Nginx server block can use this shape. Replace every placeholder privately and validate with `nginx -t` before an approved reload. The socket directory remains accessible to the Nginx worker group only. Enable the private origin in the browser through the approved tunnel and trust its certificate before running the browser smoke.

```nginx
upstream shift_manager_socket {
    server unix:/PRIVATE/SOCKET/DIRECTORY/app.sock;
}

server {
    listen 127.0.0.1:8443 ssl;
    server_name PRIVATE_TEST_HOSTNAME;
    ssl_certificate /PRIVATE/CERTIFICATE/CHAIN.pem;
    ssl_certificate_key /PRIVATE/CERTIFICATE/KEY.pem;

    location / {
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_pass http://shift_manager_socket;
    }
}
```

With the socket enabled, verify that both a normal HTTP request and an HTTP request with a forged scheme to the loopback TCP backend return 403 for `/sign-in/`. Verify the HTTPS proxy returns 200 with a secure CSRF cookie and no-store. Also verify the backend's loopback-only publication and the proxy group's access from the authorized host. Record private paths, group IDs and addresses outside this repository.

Create staff users through `python -m django create_staff <username>` and run `python -m django enroll_factor <username>` in an approved private terminal. Enrolling replaces the old factor and recovery codes and revokes existing sessions on their next request. Send the seed and one-time recovery codes through the approved private handoff. Keep passwords, seeds and recovery codes out of commands, shell history, screenshots and logs. Run `python -m django purge_auth_state` daily to remove expired sessions, expired trusted devices and stale sign-in counters. Enrollment and reset events record only the staff identity, action and time.

### Prepare fictional operator roles

After the approved candidate has migrated the dedicated `shift_test` database, create a distinct synthetic agent for each store, a coordinator and a local administrator. Use the private operator terminal and the staff provisioning and MFA commands above. Keep the enrollment and recovery material out of this repository and its CI artifacts.

With a fresh organization inventory, seed the browser smoke profile.

```bash
docker compose run --rm --no-deps app python -m django seed_pilot \
  --confirm-synthetic --locations 2 --agent synthetic-agent \
  --additional-agent synthetic-second \
  --coordinator synthetic-coordinator --location-admin synthetic-location-admin
```

Use `--timezone Europe/Madrid` to test a specific IANA time zone in the fictional operating stores. Existing locations and seeds without this option default to UTC. The queue displays the store zone and calculates waiting time from the server timestamps.

Each agent receives explicit access to one fictional operating location. The coordinator can view those same locations and the local administrator is restricted to the first location. A separate control organization is created without grants. Use a second dedicated database and project for the 34-location capacity profile so the measurements and fixture history remain distinguishable.

### Synthetic browser smoke and load

Run `node scripts/smoke_queue_browser.cjs` with the existing Playwright installation against an explicitly authorized test HTTPS origin. Set `SHIFT_SMOKE_URL`, `SHIFT_SMOKE_LOCATION`, `SHIFT_SMOKE_USERNAME`, `SHIFT_SMOKE_PASSWORD` and `SHIFT_SMOKE_TOTP_SEED` privately. Use a disposable synthetic agent and an empty queue. The client must trust the origin certificate and have a synchronized clock.

The same runner supports optional queue regressions on a disposable synthetic store. Run them separately:

- `SHIFT_SMOKE_QUEUE_REGRESSION=csrf` signs out and signs back in as the same agent in another tab. Supply one unused recovery code privately via `SHIFT_SMOKE_REAUTH_RECOVERY`. It checks that the original tab keeps its category and focus and can submit after refreshing.
- `SHIFT_SMOKE_QUEUE_REGRESSION=focus` requires the first account to have both agent and coordinator grants in the store and a second account to have agent and location administrator grants. Supply `SHIFT_SMOKE_PEER_USERNAME`, `SHIFT_SMOKE_PEER_PASSWORD` and `SHIFT_SMOKE_PEER_TOTP_SEED` privately. It checks retained focus, removal of stale controls and fallback focus on revocation. Restore the first account's agent grant in the synthetic fixture before repeating the test.

- `SHIFT_SMOKE_QUEUE_REGRESSION=lifecycle` checks marking a waiting ticket absent, cancelling after confirmation, restoring at the end of the queue, and both manual and FIFO calling.

- `SHIFT_SMOKE_QUEUE_REGRESSION=transfer` checks dialog dismissal and confirmation, the recipient’s automatic refresh, a stale close after a round trip, and both outcomes of scoped revocation. Give the first synthetic account both agent and location administrator grants on the store. Supply the same peer variables as the focus regression and restore the peer’s agent grant before repeating the test.

For an authorized capacity rehearsal, prepare a separate empty synthetic
database. Provision and enroll one synthetic agent per store using the staff
commands above. Supply the first username with `--agent` and repeat
`--additional-agent` for every remaining store. For two stores:

```bash
docker compose run --rm --no-deps app python -m django seed_pilot \
  --confirm-synthetic --locations 2 --agent synthetic-first \
  --additional-agent synthetic-second
```

Set `SHIFT_SMOKE_URL`, `SHIFT_SMOKE_LOAD_ROUNDS` (1–25) and
`SHIFT_SMOKE_LOAD_STORES` (1–34). Supply `SHIFT_SMOKE_LOAD_AGENTS` through the
private credential handoff as a JSON array with one object per store. Each
object has `username`, `password` and `seed` string fields. Keep this value out
of command arguments, history, logs and artifacts.

Load mode runs separately from the interactive queue smoke. It signs each
agent into an isolated browser context, verifies that each can see exactly one
distinct store, and measures concurrent transactions across stores. Two calls
on the same agent in the first store must yield one win and one conflict per
round. It reports completed tickets, request count, expected conflicts, wall
time and HTTP p95. Measure server metrics independently. Keep the fixture
databases isolated and retain only aggregate measurements.

The organization catalog migration carries the built-in categories into each existing
organization and preserves the label and category reference on each historical ticket.
Use a verified pre-migration backup for rollback after catalog customization. A downgrade
refuses to discard customized categories or historical labels.

Queue migration `0011_creation_operation` leaves older tickets without a creation
identifier. Downgrade stops if a ticket has a recorded operation. The service
rechecks access and matches the stored identifier, actor, store, action and
original category. An `enqueue` retry returns the original ticket regardless
of its current state. An immediate-service retry requires the original
intervention to remain active and assigned to that agent.

The restore rehearsal repeats `enqueue` directly at the service layer. Protected
recovery invalidates restored sessions. A form signed for the old session cannot
be reused after sign-in. Check the queue before submitting a new form.

Migration `0012_carrier` starts with an empty organization catalog. Any catalog
record, including an inactive one, prevents its removal. Migration
`0013_visit_carrier` leaves existing visit details blank. A recorded value,
including an explicit unknown or other carrier, prevents removal of the field.
Check the [independent privacy journal](VISIT_PRIVACY.md#protected-startup-and-access-recovery)
as well as the database when assessing compatibility. An empty field in a backup
does not rule out a later correction that requires the newer schema.

The administrative-role migration labels prior store grant audit events as agent events.
After an administrative role change has been audited, the migration refuses downgrade to
a schema that cannot preserve which role changed.

Optional visit details are stored separately from operational visits and interventions.
A database downgrade refuses to drop the optional details table once it contains data.
Retain those records using a compatible version or a separately reviewed recovery procedure.
The visibility migration also refuses downgrade once an organization customizes
which visit fields are visible.

Personal visit CSV is scoped to the agent's own closed visits and selected local
closing date. The spreadsheet text prefix for formula-like cells keeps leading
symbols in identifiers, phone numbers and notes. This CSV is for manual use;
its spreadsheet representation does not define an external integration format.
The export restriction migration refuses downgrade after a policy or its audit
history has been recorded.

### Installed build identity

About shows the packaged application version and any embedded revision and
channel. The private container smoke embeds channel `ci` with the exact
checked-out commit, then checks the metadata in the running container and the
rendered About panel. CI identity does not confer release, distribution or
deployment approval.

For an unstamped local build, use a fresh checkout or verify that the build
context has no `src/shift_manager/_build_identity.json`. Git ignores this
generated file, but Docker can copy it if it is present. CI requires the file
to be absent and untracked before it writes a stamp for the exact checkout.
An unstamped application reports an unverified revision and channel.

Verify an artifact's identity against its image digest and provenance. Edge,
Beta and Stable publication policies remain separate.

### Optional automated functional smoke

The **Functional browser smoke** workflow runs focus and transfer in separate
GitHub-hosted jobs. Each job uses an empty loopback PostgreSQL service, locked
dependencies, an ephemeral TLS authority and synthetic passwords and TOTP.
Use the workflow dispatch on the candidate branch after the workflow lands on
main. The run URL identifies the source SHA and the two job results. The
workflow is optional and its runtime evidence does not confer image admission.

For an equivalent local run, use the repository's pinned Node and Python
environments, install the locked dependencies and provide an admitted,
disposable PostgreSQL instance on loopback. Start with an empty database named
`shift_test` and set the existing `SHIFT_MANAGER_DB_*` variables. Provision
`certutil` and the locked Playwright release's Chromium headless shell using
the environment's approved tooling. Set an absolute
`PLAYWRIGHT_BROWSERS_PATH` for that installation and run from the repository root:

```sh
PYTHONPATH=src .venv/bin/python scripts/run_functional_smoke.py focus
```

Repeat with `transfer` against a newly created empty database. The local
operator owns teardown of the disposable PostgreSQL instance. The launcher
removes its temporary credentials and certificate store and stops Gunicorn.
CI destroys its own database at job teardown. Browser output is limited to
status messages. Keep database exports, traces and authentication captures out
of CI artifacts.

The infrastructure pilot and its integration order are tracked in #222. The
landscape logout assertion for B01 belongs to #219. Revert the infrastructure
through a PR if needed. The workflow adds no mandatory check or product migration.
