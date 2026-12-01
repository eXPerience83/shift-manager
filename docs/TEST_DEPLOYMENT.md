# Isolated test deployment runbook (draft)

Container builds, migrations and health are exercised in GitHub Actions. This runbook covers a future private Ubuntu 26.04 amd64 rehearsal and a separate IONOS installation decision. See #14 for current CI and approval evidence.

## Host preparation

Use a dedicated Linux test VPS, Docker Engine and Compose v2. Keep provider access, SSH key, DNS records, actual hostname and credentials outside this public repository. Use an operator account with only necessary privileges; Docker socket access is root-equivalent. Verify SSH key login in a second session before restricting password/root login; retain a recovery console. Patch the OS, review firewall and IPv4/IPv6 rules, limit SSH to trusted access, and expose only approved HTTPS ingress (HTTP if necessary for certificate issuance/redirect). Docker-published ports may bypass host firewall rules; verify actual external reachability. No public PostgreSQL or Docker API.

From the reviewed checkout on the proposed host, as the intended operator:

```sh
bash scripts/check-test-host.sh
```

This read-only script records OS, architecture, memory, current filesystem free space and local Docker/Compose availability. It does not install anything, change firewall or inspect a remote Docker daemon. It assumes a standard local socket; rootless or other configurations require separate review. Review capacity and actual Docker data filesystem separately. Do not interpret success as a deployment or security pass.

## Runtime handoff checklist

- Review the exact source commit, genuine dependency lock and license/SBOM evidence, approved scanner and applicable CI. Verify actual pinned images and their provenance. Build both images on the authorized host. Measure build peaks during the rehearsal and select a VPS with sufficient headroom before proceeding.
- Define a test-only configuration contract: unique environment/project name, explicit host/origin allowlists, DEBUG off for networked use, private database network, PostgreSQL named volume, dedicated secrets outside Git, HTTPS and trusted proxy settings. Confirm PostgreSQL volume path against the selected image version. Use a reviewed TLS reverse proxy; no choice committed yet. Bind app to private network or loopback only.
- Generate test secrets locally using a vetted cryptographic generator. Restrict configuration/backup access. Never reuse production credentials, data or integrations. Use the configuration and local build commands in [CONTAINERS.md](CONTAINERS.md).
- Before starting: validate resolved Compose configuration without disclosing secrets, check available storage, record exact commit and image identities. Start database, verify readiness, execute migrations explicitly, start application, verify liveness/readiness and HTTPS from an independent client. Do not expose an administrative endpoint before the authentication/access boundary is reviewed; an early health-only milestone can remain behind SSH tunnel/private access.
- Record deployment evidence (redacted), CPU/memory/disk and response times at idle and under representative synthetic concurrency. Measure rather than promising production capacity. Test restart/persistence, encrypted backup and restore in an isolated environment. Retain previous known-good revision/configuration and image digests; review schema compatibility before rollback, never blindly downgrade or delete a volume.

## Recovery rehearsal

Container CI encrypts a synthetic custom-format backup using GnuPG before restoring it into a fresh, separately named Compose project and volume. GnuPG runs independently of the images. The workflow verifies the migration state without applying migrations and checks the restored synthetic record. Its temporary passphrase, archive and decrypted staging file stay on the disposable runner.

For the private VM use a unique restore project, separate credentials and a new volume. Keep the retained archive encrypted. Store an operator-generated high-entropy passphrase outside Git and separately from the archive and database. Verify the archive identity against the operator's separately retained checksum. The following commands assume the source project is running the approved candidate. Set `source_project`, `source_env`, `restore_project`, `restore_env`, `passphrase_file` and `backup_file` privately. Prepare the restore environment file with its own database passwords and Django session secret, and the separately held MFA encryption key needed by the restored seeds. Clear conflicting Compose variable exports before running the commands. Ensure `restore_project` names a new project with no existing containers or volumes.

```bash
set -euo pipefail
umask 077
source_compose() {
  docker compose --env-file "$source_env" -f compose.yaml -p "$source_project" "$@"
}
source_compose exec -T db sh -ec '
  PGPASSWORD="$SHIFT_MANAGER_DB_PASSWORD" exec pg_dump -h 127.0.0.1 \
    -U shift_app -d "$POSTGRES_DB" --format=custom --no-owner --no-acl
' | gpg --batch --no-symkey-cache --pinentry-mode loopback --passphrase-fd 3 --cipher-algo AES256 \
  --symmetric --output "$backup_file" 3< "$passphrase_file"
sha256sum -- "$backup_file"
```

Record the successful dump and encryption. Before restore, verify the recorded checksum and the fresh target project and volume. Reuse the exact running image IDs through project-local aliases and start only PostgreSQL. Its first startup initializes the new database and owner with the restore environment. Run the following in the same shell as the source helper. The restore application runs temporarily and publishes no ports.

```bash
set -euo pipefail
umask 077
restore_compose() {
  docker compose --env-file "$restore_env" -f compose.yaml -p "$restore_project" "$@"
}
restore_compose config --quiet
for service in db app; do
  container="$(source_compose ps -q "$service")"
  candidate="$(docker inspect --format '{{.Image}}' "$container")"
  docker image tag "$candidate" "${restore_project}-${service}"
done
restore_compose up -d --no-build --wait --wait-timeout 90 db
restore_dir="$(mktemp -d)"
trap 'rm -rf -- "$restore_dir"' EXIT
gpg --batch --no-symkey-cache --pinentry-mode loopback --passphrase-fd 3 --output "$restore_dir/db.dump" \
  --decrypt "$backup_file" 3< "$passphrase_file"
restore_compose exec -T db sh -ec '
  PGPASSWORD="$SHIFT_MANAGER_DB_PASSWORD" exec pg_restore -h 127.0.0.1 \
    -U shift_app -d "$POSTGRES_DB" --single-transaction --exit-on-error --no-owner --no-acl
' < "$restore_dir/db.dump"
restore_compose run --rm --no-deps app python -m django migrate --check
```

Use a temporary app container to check synthetic counts and scoped operations on the restored database. Record restore duration and evidence. Keep the original database volume intact. Roll back an app image against its current database only when their schema compatibility was tested. If a rollback requires a backup, restore to a fresh volume, verify the expected data-loss window and confirm the switch with the operator.

## Capture rehearsal measurements

When using the Playwright load mode with a private test CA, configure both the browser and the Node.js request client to trust that CA. Use the approved host CA store or point `NODE_EXTRA_CA_CERTS` to the verified CA PEM before the Node process starts. Keep certificate verification enabled.

Record the build wall time and peak host RAM in a clean checkout. Use `docker stats --no-stream` for app and database CPU and resident memory at idle and during the test, and `docker system df` and `df -h` for images, volumes and host free space before and after the build. Include temporary image and backup storage in sizing. Record the PostgreSQL restore wall time separately.

Test the operator walkthrough on a small synthetic setup first. Then test transactions across 34 fictional operating locations. Record fixture count, concurrent users, completed operations, p95 response latency and errors for each run. Include simultaneous claims at one location and separate activity at other locations. Record expected conflict responses separately from server errors. A sizing recommendation requires the absence of duplicate assignment, cross-site disclosure, OOM or data loss and measured headroom for both serving and building locally. Offer and cost checks belong in the dated final #14 report.

## Browser acceptance

Use only fictional organizations, locations, accounts and customer records. Provide a test URL privately after TLS and access boundary are approved. Use temporary dedicated accounts for each role and separate organizations; no shared production or permanent administrator credentials. Deliver access through an approved secure mechanism; do not commit passwords, MFA seeds, recovery codes or session state. Revoke access and sessions after testing. Automated tests must run only against a clearly identified authorized test target; no real emails, SMS, external integrations or customer contacts.

| Stage | Minimum evidence |
| --- | --- |
| Health-only | HTTPS or private tunnel; app/database health; no external DB/app port; exact revision; restart |
| UI shell | desktop/mobile widths, keyboard navigation, light/dark/system, PWA installation on supported real browsers; no sensitive browser cache |
| Authentication | valid/invalid login, MFA, expiry, logout, revocation; no access without authentication; role-specific and cross-organization denial |
| Queue | synthetic entries including no customer data, FIFO/manual selection, two concurrent claims, transfer/cancel rules once approved |
| Reporting and privacy | scope, complete authorized exports, denial of unapproved fields, spreadsheet safety, retention/blocking/restore tests |

Use a trusted development environment with Codex and Playwright MCP for interactive smoke checks, if already available. Verify the matched Chromium version, security status and access to the authorized test origin; keep browser automation on synthetic data and avoid untrusted websites. Do not expose agent terminals or add container-engine sockets to agent containers. Actual Docker build and PostgreSQL tests belong in CI or an authorized separate host. Prefer reproducible project-owned browser tests with reviewed Playwright and matched browser versions when justified, plus manual checks on real Android and desktop. MCP smoke checks do not replace automated regression coverage. See #16 for local diagnostics acceptance. Report actual results, not a screenshot as proof of authorization or concurrency. Agents must use available, authorized browser capability; do not assume a chat can control a browser or bypass MFA.

### Device acceptance

Use the approved HTTPS origin and a separate disposable login per device. On Android Chrome and a compatible desktop browser, install from the browser's install control, launch from the OS icon, and record the browser version, OS and whether the app opens in standalone display mode. Verify the default system theme, both explicit themes, keyboard focus on desktop and the complete synthetic queue flow. Log out, revisit a previous queue URL online, then disconnect and reload it. Confirm the login redirect online and the generic offline response without private content. Record only outcomes and synthetic counts.

For the cache update, first load an approved older revision in the same rehearsal origin and browser profile. During the authorized revision switch, retain the origin, reload and verify that the worker activates the candidate's asset version and removes the older application cache. Verify the resulting asset URLs against the fixed public list in the candidate worker. The update test can use a separate browser profile and an earlier static-only version. Check the effective deployed source and migration compatibility before any revision switch.

## First rollout gate

Host preflight, reviewed #5 baseline and applicable security/license gates, exact revision, private boundary or approved HTTPS access, synthetic-only data, and explicit operator approval. No production until #13 privacy/legal and production acceptance gates are met.

## IONOS sizing and cost inputs

Use Ubuntu 26.04 LTS amd64 with Docker Engine and Compose v2. IONOS documents an Ubuntu 26.04 + Docker image in its VPS panel. Verify the selected region and image in the actual order summary before any purchase. Record the OS image and installed tool versions at host preflight. Compare the smallest VPS against the actual application and image build measurements, including peak build RAM, disk for both images and temporary archives, recovery workspace, and margin during 34-store load. A capacity result for the currently approved lab is required before selecting a plan.

| IONOS Spain advertised reference, checked 2026-12-01 | vCPU / RAM / NVMe | First 3 months | Listed regular price | Setup |
| --- | --- | --- | --- | --- |
| VPS S+ | 1 / 2 GB / 60 GB | €2/month | €5/month | €10 |
| VPS M+ | 2 / 4 GB / 120 GB | €4/month | €12/month | €10 |

These figures exclude VAT and optional costs. The displayed promotion plus setup totals €16 for S+ and €22 for M+ over the first three months, before tax. Verify renewal, commitment, region, tax, backup storage and any certificate or domain expense in the final offer. The public tariff pages show different configurations and promotion values by entry page. IONOS also documents restrictions on changing VPS+ plans, so verify migration options separately. No purchase or plan selection follows from these figures.

[IONOS VPS tariffs](https://www.ionos.es/servidores/vps?ar=1) · [Ubuntu 26.04 + Docker image](https://www.ionos.es/ayuda/server-cloud-infrastructure/images-vps/reinstalar-imagen-vps/) · [Plan change restrictions](https://www.ionos.es/ayuda/infraestructuras-servidores-cloud/informacion-general-vps/informacion-importante-sobre-el-cambio-de-tu-pack-de-vps-a-una-gama-superior/)

## Pilot acceptance record

Record these result groups together in #14 for the exact integrated candidate SHA. Keep infrastructure details, certificate material and credentials in the authorized private record.

| Gate | Evidence to record |
| --- | --- |
| Artifact admission | Commit, independent review, checks, both local image IDs, scanner version and database date, SBOM, and the owner decision in #9 for any residual risk on this exact environment. |
| Clean rehearsal | Ubuntu and Docker versions, isolated ingress, HTTPS and socket permissions, migration state, recovery from independent encrypted backup, compatible rollback and observed durations. |
| Browser use | Chromium flow under true HTTPS, installed Android and desktop launch, theme and keyboard behavior, worker update, offline logout and authenticated cache separation. |
| Capacity and cost | Synthetic workload shape, same-store claim conflict, 34-store p95/errors, memory/disk/CPU peaks during build and serving, measured headroom, dated offers and rationale for the smallest viable VPS. |
