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

## IONOS_PILOT_VALIDATED

The earlier `READY_FOR_IONOS` plan prepared a private synthetic pilot and proposed an intermediate TrueNAS rehearsal. On 2026-12-01 the maintainer confirmed the purchase of an IONOS S+ and replaced that rehearsal with the contracted VPS as the sole temporary, isolated laboratory. The contract, host access, host setup, exact-image risk decision, and service startup remain distinct decisions. #14 owns the live status and [installation procedure](TEST_DEPLOYMENT.md). #9 owns residual-risk and license evidence.

| Sequence | Owning issues | Deliverable |
| --- | --- | --- |
| Integrated baseline | #1, #3, #5, #6, #7, #8, #9, #10 | Candidate, applicable CI, independent review, Django queue, scoped roles and MFA, responsive three-theme PWA, and pinned Opengrep. |
| Prepare the laboratory | #14, #9 | Maintainer prepares console, firewall and temporary SSH. Verify OS, resources, Docker and prerequisites. Build locally in the authorized lab and scan exact local image IDs before running services. |
| Authorize and validate | #9, #14 | Explicit decision for the reviewed images and environment, migrations, TLS, isolation, operator workflow, physical PWA tests, encrypted backup, isolated restore, compatible rollback and 34-store measurements. |

### Acceptance

1. An operator can log in with MFA, select an authorized store, create, claim and complete a synthetic ticket on desktop and mobile, and log out. Record Android and desktop installation and standalone launch, themes, keyboard and contrast checks, worker update, and offline behavior without authenticated cache contents.
2. On PostgreSQL, prove single assignment under concurrent claims and deny cross-organization and unauthorized cross-store actions. Verify delegation, session expiry/revocation and recovery. Use only fictional identities and data.
3. Record an integrated candidate, applicable CI and independent review, exact local app and DB identities, current SPDX and vulnerability reports, and explicit maintainer acceptance of any unresolved risk for this lab. Verify private-use rights and track distribution or production obligations separately.
4. The authorized Ubuntu 26.04 IONOS VPS passes clean installation, explicit migration, health, observed network isolation, restart/persistence, encrypted backup, isolated restore and compatible rollback.
5. Measure disk, memory, CPU, build and restore times, errors and p95 latency for a small pilot profile and 34 synthetic locations. Record actual concurrent users separately from locations and concurrent requests. Verify no double assignment, cross-store disclosure, OOM or data loss. Decide whether the contracted S+ has sufficient measured headroom.
6. Record evidence, candidate, hosting cost, configuration, installation and recovery in #14. Close this milestone once all gates pass on IONOS. Production and any additional purchases require separate authorization.

### Historical checkpoint

- The synthetic CI scope was established in #33 and retained by #41. The earlier integrated candidate `12ace3a` passed [main CI and encrypted restore](https://github.com/eXPerience83/shift-manager/actions/runs/46594908600). [#9](https://github.com/eXPerience83/shift-manager/issues/9) retains the historical 125 HIGH/CRITICAL matches and the CI-only scope through 2026-12-30 UTC.
- #35, #45 and #50 were subsequently merged. Verified main at the scope change is `e804f761f9daa2bf631c1a29f006470d6efd9497` with [container CI](https://github.com/eXPerience83/shift-manager/actions/runs/46611994983). The contracted VPS has not yet been made available for SSH. No IONOS installation, local image admission or device result is recorded.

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

- Functional pilot integrated through #42, #47 and #49, with hosted PostgreSQL tests and a local HTTPS browser smoke. The latter used a temporary SQLite fixture. #44 supplies separate fictional agent, coordinator and local administrator identities.
- #43 runs the original Django rule with pinned offline Opengrep. #33 and #41 retain the OCI evidence and exact synthetic-CI security scope. Track off-CI review and the grouped residuals in #9.
- #14 holds the live progress and remaining acceptance. #46 configures the socket boundary for the private HTTPS proxy. Complete encrypted recovery, rollback, physical install and measured 34-store load on the authorized IONOS lab before assessing its capacity.
