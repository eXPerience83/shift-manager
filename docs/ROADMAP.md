# Roadmap

This is the single ordered development roadmap, not a release commitment or status ledger. Owning issues and exact PR checks are the evidence of implementation. Do not open separate issues for every checklist item or speculative feature; split only independently reviewable work when its stage becomes actionable. Update the owning issue with blockers and the next concrete action before handoff.

## Ordered delivery

| Order | Stage and owner | Deliverable / acceptance |
| --- | --- | --- |
| 0 | Governance and dependency automation (#1, #3) | Implemented with acceptance pending. Native Renovate proposals and workflow validation are observed. Confirm a meaningful hosted lock-maintenance update and finish applying the technical merge gates. |
| 1 | Runtime and security foundation (#5, #9, #10) | Implemented for synthetic CI. Locked Django/PostgreSQL runtime, image scans, SBOM, license inventory and pinned local Opengrep. SAST coverage is partial and SARIF ingestion is pending. Simplify the license baseline in #57 and track scenario-specific obligations in #9. Review exact lab images before authorization. |
| 2 | Queue, authentication and authorization (#6, #8) | Implemented for the pilot with acceptance pending. Atomic claim, queue lifecycle, store-scoped roles and MFA are integrated. Verify the complete operator flow, isolation and concurrent assignments in the lab. |
| 3 | Responsive interface and PWA (#7) | Implemented with acceptance pending. Validate themes and responsive behavior, worker update and installation on physical Android and desktop. |
| 4 | Private isolated IONOS laboratory (#14, #9) | Runbook integrated. Authorized access, exact local build and scan, startup decision, recovery and capacity acceptance are pending. |
| 5 | Local diagnostics (#16) | Designed. Decide whether a small local-only implementation is warranted after the first pilot. |
| 6 | Reporting, exports and real-data privacy (#6, #13) | Backlog. Retention and disclosure requirements need decisions and acceptance before any real data. |
| 7 | Release and distribution (#9, #13, #14) | Backlog. Review distribution rights, artifact notices and release policy before an explicitly authorized release. |

The owning issues hold detailed evidence and open decisions. Verify the live base and checks for the exact head before merging.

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

- Native Renovate owns ordinary Python, Actions and image updates. Weekly lock maintenance is configured with the resolver cutoff. Confirm it on a meaningful hosted proposal (#3). Do not add periodic version-fetch workflows for inputs Renovate already owns.
- Review CodeRabbit findings independently; drafts need no automatic review. Preserve read-only validation, SHA-pinned Actions, no checkout credentials, no automatic merge, native branch cleanup.
- Keep build/dev-only tools out of the final runtime image; separate use permission from redistribution evidence. See [third-party policy](THIRD_PARTY.md). Generate SBOM for actual final artifacts; no fictitious component entries. Add periodic immutable-image rescans only after images are published.
- Add focused CI jobs when code/artifacts exist; no empty scanner, SBOM, frontend or release jobs just to claim coverage. No new secrets or duplicate checks. Frontend tooling (Biome candidate) only when JavaScript/CSS warrants it.

## Third-party licenses in the application (#9)

When browser-delivered components or the approved distribution scope warrant it, add a **Third-party licenses** entry to the application menu. Link it to an accessible, keyboard-navigable page with the applicable credits and notices for the delivered components. Use evidence from the reviewed build and the original texts required with the delivered material. Keep independent development and CI tools in the project documentation. Verify that menu access and notices match the actual build before acceptance. Track scope and evidence in [#9](https://github.com/eXPerience83/shift-manager/issues/9).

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
