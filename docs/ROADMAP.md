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
