# Agent and contributor instructions

## Scope and workflow

- Read the current branch, owning issue, local documentation and existing code before changing anything.
- Keep one focused objective per issue and PR. No direct writes to main, automatic merges, releases or deployments without explicit maintainer authorization.
- Verify current main, exact PR head/base, applicable checks and unresolved review threads immediately before an authorized merge. Update stale branches and rerun required checks; use guarded squash merge where appropriate.
- Keep changes small, reproducible and tested. Verify automated review findings against code and behavior rather than accepting blindly. CodeRabbit is supplementary; skipped or quota-limited reviews are not passes. Distinguish local tests, CI, independent review and real runtime acceptance.
- Record blockers and evidence in the owning issue; keep public technical documentation self-contained.

## Privacy, security and licensing

- Generic functionality only. Never commit private organizational materials, identifiers, customer/staff data, secrets, production exports or private infrastructure references, including in issues, PRs, fixtures and CI artifacts. Use synthetic fixtures.
- Confirm ownership and third-party license compatibility before adding code or assets. Preserve the unmodified PolyForm license and required notices; do not imply separate commercial authorization.
- Deny access by default. Enforce organization/location isolation and role-based authorization on the server for every operation, export and query. Require explicit review of authentication, authorization, data retention, backup/restore and migration boundaries before production.
- Use least-privilege workflow permissions, reviewed SHA-pinned external Actions, no persisted checkout credentials unless required, and no untrusted execution with write credentials. Never introduce long-lived tokens or extra external services without approval.
- Do not suppress alerts or weaken checks to obtain a green result.

## Dependency and release policy

- Prefer a reproducible locked dependency graph and native Renovate as the single owner of ordinary updates. Propose a reviewed maturity policy, separate major upgrades and no automerge. Validate configuration and actual bot behavior before claiming coverage.
- Define tests, lint, security scans and image build gates with the runtime baseline. Preserve exact dependency locks and supported version floors.
- Releases, image publication and deployment are distinct. Require explicit approval, exact artifact identity, applicable acceptance, rollback and tested restore. No release or deployment merely because a PR was merged.
