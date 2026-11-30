# Roadmap

This is the single ordered development roadmap, not a release commitment or status ledger. Owning issues and exact PR checks are the evidence of implementation. Do not open separate issues for every checklist item or speculative feature; split only independently reviewable work when its stage becomes actionable. Update the owning issue with blockers and the next concrete action before handoff.

## Ordered delivery

| Order | Stage and owner | Deliverable / acceptance |
| --- | --- | --- |
| 0 | Foundation: #1, #3, #9 | Policy and native Renovate (including official validation and hosted discovery); no automerge, no duplicate updater, CodeQL on hold. Verify scoped review app access and repository settings. |
| 1 | Executable foundation: #5, #9, #10 | Dependency-free bootstrap and CI, genuine Python 3.15/Django 6.1 (6.1.3 or newer)/PostgreSQL lock with 72-hour cutoff, license admission, minimal Django health and custom user model, private database, nonroot runtime image, CI tests and build; choose one SAST engine on evidence. Run lint and workflow security checks. Plan a reviewed Django 6.2 LTS upgrade when stable; no fake lock, no release. |
| 2 | Isolated test deployment: #14 | Read-only preflight and [runbook](TEST_DEPLOYMENT.md). First health-only test deployment with exact source/image identity, approved access boundary, synthetic data and explicit operator approval. Measure VPS usage; use development environment/CI for builds and browser tests. |
| 3 | UI shell: #7 | Responsive, accessible templates, local assets, configurable branding, light/dark/system, PWA installation with no authenticated data cache; desktop/mobile acceptance. |
| 4 | Local diagnostic support: #16 | Bounded, redacted browser events, manual export and no automatic telemetry; test storage isolation and no sensitive data. Can progress alongside UI after the shell is working. |
| 5 | Authentication and access: #8, #6 | MFA, sessions, custom user/membership, platform/location/coordinator/agent roles, server-side permission and negative cross-scope tests before operational data. |
| 6 | Queue and interactions: #6 | Agree remaining lifecycle/metrics details, implement atomic assignment and manual out-of-order claim, optional contact fields and completion without identifiers; synthetic concurrency tests. |
| 7 | Reporting, exports and privacy: #6, #13 | Authorized own-interaction exports, optional next-contact flag/date, metrics, privacy requests, retention, blocking, deletion and anonymization; separate full identifiers from ordinary views. Privacy and legal gates apply before any real data, not only at this stage. |
| 8 | Deployment/release readiness: #14, #9, #13 | Reproducible runtime-only image, actual artifact SBOM/notices and scans, backup/restore, browser/regression acceptance, approved legal and operational policy. Define Edge/Stable contract before publication; explicit approval for any release or deployment. |

Foundation PRs #11, #4, #17 and #20 are merged; hosted Renovate discovery is evidenced by #19 and #18. Test deployment preparation may precede the executable runtime foundation, but actual deployment remains gated on it. Do not treat the order as permission to merge. Verify live base and exact-head checks every time. Avoid parallel conflicting writes; no stacked PRs required.

## READY_FOR_IONOS execution milestone

The maintainer approved implementation for a private synthetic pilot and individual guarded squash merges under AGENTS.md. Stop when the candidate and runbook are ready for a separate decision to contract and install an IONOS VPS. No purchases, external deployments, image publication or production data are included.

| Priority | Owning issues | Deliverable |
| --- | --- | --- |
| P0, concurrent | #1, #3, #5, #9, #10 | Reconcile baseline evidence, review #33 on its current head and handle the validator-only #35 separately. Evaluate residual OCI findings for each intended environment. Compare Opengrep and Semgrep CE with pinned, license-reviewed rules and synthetic positive and negative fixtures, then retain one engine. Keep CodeQL on hold. |
| P1, concurrent | #7, #8, #6 | Django-rendered responsive shell, themes and installable PWA with private content excluded from caches. Password, TOTP and recovery, account lifecycle, roles and a tested organization/location boundary. Record the pilot's enabled transitions in #6 before writing business migrations. |
| P2 | #6, #7, #8 | Operational queue for authorized locations. Create, claim FIFO or by eligible manual selection, serve immediately where appropriate, and complete without identifiers. Persist actor and times and prevent concurrent double claims in PostgreSQL. |
| P2, concurrent prep | #14, #13, #9 | Update the runbook and build fixtures during development. After off-CI admission, rehearse local builds, migration, TLS, operation, backup, restore and rollback in an authorized private Ubuntu 26.04 amd64 VM on TrueNAS. |
| P3 | #14 | Run regression and capacity tests against the integrated candidate. Record the VPS recommendation, dated costs, install and recovery steps and evidence of all criteria below. |

Exports, reports, contact information, advanced queue transitions awaiting owner decisions, external bookings (#12), expanded diagnostics (#16) and production acceptance (#13) remain backlog. Use native Renovate as sole updater, a project-owned lock and existing CI. Preserve PolyForm and dependency admission. Classify license deltas in #9 by source, exact version, license and service; attach verifiable evidence and escalate incompatibilities. Image exceptions scoped to synthetic CI require a separate owner decision before use in the lab or VPS.

### Acceptance

1. An operator can log in with MFA, select an authorized store, create, claim and complete a synthetic ticket on desktop and mobile, and log out. Playwright covers the workflow and denial cases. Record installation and launch on compatible Android and desktop, keyboard and contrast checks, and offline behavior without authenticated cache contents.
2. PostgreSQL tests prove single assignment under concurrent claims and deny all cross-organization and unauthorized cross-store operations. Test delegation, session expiry/revocation and recovery. Public code, issues and artifacts contain synthetic data only.
3. Record an integrated candidate commit, applicable CI and current independent review, exact image identities and current SPDX/scan evidence. Resolve or obtain explicit, environment-specific owner acceptance of residual risks. Verify intended private license use with the operator and document distribution-only obligations separately.
4. An authorized private Ubuntu 26.04 amd64 VM passes installation from a clean host, explicit migration, health, observed network isolation, restart/persistence, encrypted backup, isolated restore and compatible rollback. Build locally in the rehearsal VM and specify the same local build on the future IONOS host.
5. Measure build/runtime disk, memory, CPU, errors, p95 latency and restore time at pilot load and with 34 synthetic locations. Verify no double assignment, cross-store disclosure, OOM or data loss. Recommend the smallest offered VPS with measured headroom and report one-off and recurring costs.
6. Record candidate, evidence, VPS requirements and dated offer, configuration, install procedure and rollback in #14. Contracting and installing on the authorized destination are subsequent operator decisions.

### Execution checkpoint

- 2026-12-01: main at `e777843f6dbb46d00cd5a42c04158698763c6cc8` provides the locked health-only baseline. #33 head `f2d4eac23ea73c44e6516aa7aaebc2169f6645fd` has four technical workflows green, exact-head independent review pending and no unresolved threads. See [run 46532010408](https://github.com/eXPerience83/shift-manager/actions/runs/46532010408). Reports show 125 HIGH/CRITICAL matches and CI-only exceptions expiring 2026-12-30 UTC. Neither TrueNAS nor VPS admission has been verified.
- #35 changes only the validator image pin. Official 45.6.3 registry digest matches and four technical checks pass. Integrating it first would require refreshing #33's base and rerunning its applicable checks.
- Next executable work: #7 shell and static-only PWA, then #8/#6 authentication and membership. In parallel prepare #9 license deltas and #14 lab runbook. Record later review, CI, lab access and physical Android evidence in the owning issues.

## Cross-cutting maintenance

- Native Renovate owns ordinary Python, Actions and image updates. Add lock maintenance only after the real resolver lock and reviewed exception exist (#3). Do not add periodic version-fetch workflows for inputs Renovate already owns.
- Review CodeRabbit findings independently; drafts need no automatic review. Preserve read-only validation, SHA-pinned Actions, no checkout credentials, no automatic merge, native branch cleanup.
- Keep build/dev-only tools out of the final runtime image; separate use permission from redistribution evidence. See [third-party policy](THIRD_PARTY.md). Generate SBOM for actual final artifacts; no fictitious component entries. Add periodic immutable-image rescans only after images are published.
- Add focused CI jobs when code/artifacts exist; no empty scanner, SBOM, frontend or release jobs just to claim coverage. No new secrets or duplicate checks. Frontend tooling (Biome candidate) only when JavaScript/CSS warrants it.

## Future backlog (not MVP)

- Full follow-up task agenda; generic export/integration interfaces beyond the approved initial export.
- Secure external appointment booking feasibility (#12; disabled by default, independent threat model and security review before enabling).
- Advanced reporting/notification automation only after a concrete need and approved privacy boundary.
- No external proprietary integrations, organization-specific workflows or private assets in this repository.

No dates or stable release numbers are committed yet.

## Current execution checkpoint

- #33 merged as `0488f15e37a8836f9aa1e17a0e382fb7719bec79`. Independent review caught a missing gosu coverage check. The fix passed the omission regression, original artifact replay and [hosted container audit](https://github.com/eXPerience83/shift-manager/actions/runs/46539072375).
- #35 remains separate. Update to the current base and verify its validator run before considering integration.
- #37 PWA shell passed initial hosted checks and independent review. Local Playwright Chromium verified 320/1280 px layouts, keyboard entry, themes, exact four-asset cache, browser installability and offline fallback. Actual device installation, update and authenticated logout checks are still pending. Reassess the CI image policy against this functional change as part of reviewing the refreshed PR.
- #38 introduces scoped location roles and has PostgreSQL acceptance in CI. Next functional work is #8 MFA/session setup and #6 transactional queue. Use owning issues for per-PR evidence. Start off-CI review with the critical libxml2 DB finding and keep license grouping in #9.
