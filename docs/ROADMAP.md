# Roadmap

This is the single ordered development roadmap, not a release commitment or status ledger. Owning issues and exact PR checks are the evidence of implementation. Do not open separate issues for every checklist item or speculative feature; split only independently reviewable work when its stage becomes actionable. Update the owning issue with blockers and the next concrete action before handoff.

## Delivery milestones

- **Technical pilot (IONOS_PILOT_VALIDATED):** isolated VPS, synthetic queue flow, exact image acceptance, recovery and measured capacity. Runs in parallel with local product development; not a prerequisite for UI or domain work.
- **Functional MVP:** approved synthetic workflows for platform administration, location administration, assigned-location coordination and agents, including optional interaction details and initial reports/exports.
- **Real-data readiness:** controller-approved purposes, fields, access and retention, tested rights, restriction/blocking/deletion and recovery controls. Design these boundaries before dependent schema, forms and exports; no real data before acceptance.
- **Production:** explicit approval of the exact candidate, entity rights, security/privacy, measured capacity and operational recovery.
- **Future features and artifact distribution:** separate scope and acceptance; no implicit image publication or production authorization.

## Ordered product delivery

The following phases describe integration order, not a requirement to finish every independent task serially. Reuse owning issues and accepted contracts. Prefer small usable vertical slices over additional planning or tooling infrastructure. Privacy/access design starts alongside screen design, not after collecting data.

| Phase and owner | Current state | Delivery and acceptance |
| --- | --- | --- |
| 0. Foundation (#1, #3, #5, #9, #10) | Integrated for synthetic CI; some acceptance pending. | Retain Django/PostgreSQL, MFA, scoped grants, queue transactions, PWA, existing three required checks, SBOM, Opengrep and Renovate. License simplification merged (#57, #61); prospective Noncommercial migration and shared source adoption tracked below. Track specific legal questions in #9, lock maintenance in #3 and SARIF in #10; no repeated architecture audit. |
| 1. Frontend quality (#7, #3, #5, #9) | Integrated as dev-only tooling; native Renovate discovery verified in #65. | Biome checks maintained JS/CJS, CSS and selected JSON; it is pinned, CI-integrated and excluded from runtime. The djLint trial found no template lint errors and its formatter would rewrite all six templates, so it was not adopted. Mise was not added because `.node-version` already supplies the exact Node pin to CI and Renovate. A temporary formatting violation was rejected by the frontend check and restored. Renovate updated the Node pin through #65. Keep the frontend tooling development-only. |
| 2. UI design and role journeys (#7, #6, #8) | Mockups reviewed and visual direction accepted for the shared UI in #66. | Reuse the accepted navigation, actions, responsive views and empty/error/offline states. Validate administration and reporting journeys when their approved slices are implemented, including a complete visit without customer identifiers and coordination across assigned locations. |
| 3. Privacy and data/access contracts (#13, #6, #8) | Synthetic expiry, operator rights, protected recovery and a disabled daily entry point implemented. Real-data acceptance pending. | The superadministrator sets one organization-wide period from definitive local closure. Restricted shell commands handle access, correction, restriction and erasure. Rehearse the protected PostgreSQL cutover with an independent, current access reference and privacy journal. Before real data, approve the case process, periods and hold disposition, recipient obligations, operational and employee-data lifecycles, and statistical safeguards. Before activation, rehearse recovery on the authorized host and enable scheduling explicitly. See [visit privacy operations](VISIT_PRIVACY.md). |
| 4. Shared UI (#7, #8) | Shared interface integrated in #66; local browser evidence recorded, device acceptance pending. | The scoped navigation, collapsible desktop sidebar, menu, footer/About, project version, three themes and Spanish/English now share one shell. The queue puts the agent's open visits first and refreshes on reconnection before enabling writes. Keep full branding configuration for a separate approved need and third-party notices conditional. Verify physical PWA installation and update on the pilot track. |
| 5. Queue and operator workflow (#6, #8, #7) | FIFO/manual claim, immediate service, atomic assignment, closure and automatic refresh integrated through #67. Waiting-ticket lifecycle and immediate same-store transfer implemented. | The visible queue refreshes with no offline mutations. It shows whole-store counts, wait since server-recorded arrival and update time in the store time zone. Measure real capacity on the pilot track. Support marking a waiting ticket absent, permanent cancellation while waiting, and recovery at the end of the queue with its original number and arrival plus a separate rejoin time. A transfer ends the current intervention and opens a new one for the eligible recipient. The original turn and arrival stay with the visit. Global visit totals count the visit once. Test same-ticket claims, cross-store denial, duplicate submits and preserved history on PostgreSQL. Completion without contact data remains valid. |
| 6. Scoped administration (#6, #8, #7) | The superadministrator can create organizations and stores, manage shared organization categories and assign or remove store administrator and coordinator roles for existing identities. Store administrators manage agents in their own stores. | Roles are explicit per store and may coexist. A coordinator may cover several stores. Administrative roles carry no agent permission. Category is optional and historical tickets keep their catalog identifier and recorded label. Accept with direct URL, privilege escalation, existing identity, revocation and cross-organization tests. Service stations and any additional staff delegation remain pending. |
| 7. Optional intervention details and follow-up (#6, #13) | Optional capture at closing, organization field settings and own intervention history implemented for synthetic use. | Keep contact data and notes separate from the visit and its timestamps. Support empty closure, both customer types, DNI/NIE for either type and CIF for Business. Verify authorized capture, pending follow-up filter, date updates and resolution, scoped search by visible customer identifiers and absence of personal values in PWA caches, operational snapshots, URLs and logs. A follow-up flag does not authorize contact. |
| 7a. Follow-up agenda (#89, #13) | Date picker, personal reminders, weekly personal and store views, and actionable follow-up validation implemented for synthetic use. | Require a usable phone or supported document number and a meaningful next-action note for pending follow-ups; name recommended, not required. Date required for calendar entries, optional for separately listed undated tasks. Ordinary empty closure remains valid. Enforce shared server-side eligibility across writes, lists, reminders and both agendas; account for hidden fields, existing incomplete tasks and privacy corrections without losing underlying visits or blocking rights. Personal follow-ups remain limited to the authorized final agent; store administrators see scoped counts. Complete targeted PostgreSQL/browser regressions and controller approval of purposes, channels and employee visibility before real use. Does not block the isolated synthetic technical pilot. |
| 8. Reports and authorized exports (#6, #13, #8) | Daily operational reports and personal exports of own closed visits implemented for synthetic use. | Count each closed visit once on its local closure date and each intervention on its local end date. Separate initial and post-rejoin wait. Apply authorized store and agent scopes. Personal export is available within existing visit visibility unless the superadministrator restricts it by organization, store or user. A higher restriction wins. Test spreadsheet safety, revocation and no change to consultation. The external integration format and real-data acceptance remain pending. |
| 9. Local diagnostics (#16, #7, #13) | Opt-in queue connection diagnostics implemented for synthetic instances. | Accept bounded technical events held in the visible page, manual preview and download, and continued queue operation when diagnostics fail. Any persistence, wider recording scope or external sharing requires a separate privacy decision. |
| 10. Acceptance and operation (#5, #6, #7, #8, #9, #10, #13, #14, #16) | Synthetic functional acceptance recorded for `d4b8de4`. Technical pilot, real-data and production acceptance pending. | Incremental tests and short operator/admin guidance; final PostgreSQL/browser role journeys, accessibility, load, privacy, restore/rollback and exact-candidate review. Complete real-data controls under #13 before real use, and obtain separate owner decisions for production and publication. |

## Licensing adoption track (#9)

Maintainer decision, 2026-12-05: target the unmodified PolyForm Noncommercial 1.0.0 (SPDX `PolyForm-Noncommercial-1.0.0`) for future first-party versions, with separate written commercial grants where the rights holder authorizes them. The current Small Business license remains in effect until the focused relicensing PR passes review and merges. Preserve prior grants and upstream licenses. This track runs alongside product development and the synthetic pilot; it does not waive existing lab admission or distribution gates.

| Priority | Work and acceptance |
| --- | --- |
| P0 | Verify first-party exploitation rights, contribution/asset provenance and rights to license separately; resolve the official Noncommercial distribution clause and institutional exceptions against the intended restriction on unauthorized resale. Record the last Small Business revision. Submit a focused prospective license change covering LICENSE, notices, README, metadata, docs and relevant tests/packaging references. Keep historical grants intact. |
| P0 | Reuse exact current app/DB audit evidence; distinguish local synthetic build, commercial self-hosting, browser assets and artifact transfer. Resolve existing off-CI admission questions, especially Psycopg LGPL and PGDG GEQO terms; retain strict gates and scoped exceptions. Verify written grant and entity authorization before real use. |
| P1 | Reuse the public [shared source archive](https://github.com/eXPerience83/third-party-sources) and Remote Dev Containers' reviewed source-access pattern. Compare native Debian source identities and existing SBOM with verified catalog entries and the common digest-pinned Python base used by News Bulletin. Check exact build/patch identity, added packages and actual delivered layers; do not assume Ubuntu or Astral standalone sources match this base. |
| P1 | For actual distribution obligations, retain required original notices and verify complete corresponding-source access/relinking where applicable. Add only missing eligible sources to shared release assets with verified provenance, hashes, availability and retention. Record artifact digest-to-source mappings. No second archive, source payload in runtime images or blanket manual distro audit. |
| P2 | Integrate a minimal catalog/delta check into existing audit/CI only where justified by the reference implementation and actual delivery scope. Review changes in normal Renovate PRs; no duplicate scanner/updater/workflow or mandatory paid tool. Keep vulnerability scans independent. |
| P2 | Reuse existing About/footer for accessible notices where warranted, retain offline notice files and document access. Advance this if required by actual delivery. |

**Execution checkpoint (2026-12-06):** the database licensing investigation is integrated in #103 (main `92ee2f4`) and bounded by that evidence, including its recommended local-acquisition/build model and residual interpretation risk. Do not make other repositories, shared Debian archive publication, or speculative distribution automation a dependency of the functional MVP. Retain the current license, review actual entity rights and exact image/security acceptance before off-CI use, and satisfy source/notice obligations at the actual delivery boundary. No new blanket waiver; the prospective Noncommercial migration remains a separate legal decision. Resume product work with the #89 follow-up quality gate, then remaining scoped administration, functional acceptance and the isolated #14 pilot in parallel.

The owning issue [#9](https://github.com/eXPerience83/shift-manager/issues/9) tracks evidence, blockers and next actions; #14 owns lab acceptance. CodeQL remains on hold; preserve the existing license-compatible security baseline. No separate commercial grant, real-data deployment, new release or image publication is authorized by this roadmap.

## MVP completion sequence — 2026-12-06

Freeze feature expansion until the functional MVP and technical pilot are accepted. This is the ordered remaining work, not a new backlog or a claim that the product is ready.

| Gate | Owner | Exit evidence |
| --- | --- | --- |
| M1. Actionable follow-ups | #89, #6, #13 | Shared server-side eligibility for create/reschedule, operational counts, reminders and both agendas; valid phone OR supported document plus actionable note; name optional. Preserve empty closure, undated pending tasks, legacy resolution and privacy operations. PostgreSQL and browser regressions. |
| M2. Remaining functional scope | #6, #7, #8 | Compare the approved contract with integrated code and acceptance; implement only missing approved administration/role/queue/report/export journeys. Service stations, delegation and external export format require a concrete agreed need before implementation. Record deferred items explicitly; do not rebuild completed features. |
| M3. Integrated synthetic acceptance | #6, #7, #8, #13, #16 | Exact main candidate, four-role end-to-end flows, MFA/revocation, permissions, concurrent claims, privacy lifecycle, export safety, responsive ES/EN and three themes, PWA/offline/cache, diagnostics and concise operator/admin instructions. Reuse earlier acceptance evidence and retest changed paths. |
| M4. IONOS technical pilot (parallel) | #14, #9 | Authorized host, exact-image admission, synthetic-only HTTPS, physical PWA installation/update, encrypted backup, isolated restore/rollback and measured 34-store capacity. Separate from M1–M3; no actual service startup until explicit candidate approval. |
| M5. Real-data/operational release decision | #13, #9, #14, #107 | Approve controller purposes, fields, contact channels, employee visibility, retention, rights and recovery; resolve first-party authorization and applicable third-party obligations, accept exact security evidence, determine hosting capacity and obtain explicit production authorization. No automatic release or image publication. |

- **M1** passed synthetic acceptance and merged in #105. Closure with follow-up requires a usable phone or supported document and a next-action note. Empty closure and resolution of incomplete legacy tasks remain available.
- **M2** found no remaining gaps in the approved four-role administration, queue, reporting and personal export journeys. Service stations, broader delegation, external export formats and expanded agendas remain outside this scope. See #6.
- **M3** passed synthetic PostgreSQL and HTTPS browser acceptance on integrated application candidate `d4b8de4`. See [#6](https://github.com/eXPerience83/shift-manager/issues/6#issuecomment-7457552187) for four-role and browser evidence and [#13](https://github.com/eXPerience83/shift-manager/issues/13#issuecomment-7457552421) for privacy and restore evidence. Use the [staff guide](USER_GUIDE.md) and [administration guide](ADMIN_GUIDE.md) during the walkthrough.

Routine Renovate maintenance continues through its existing checks. The technical pilot remains in #14, with exact-image admission and real-device, recovery and capacity evidence still pending. Controller and release decisions remain in #13, #9 and #14.

## Execution and parallel work

- With the shared UI integrated, work on approved queue and administration slices in separate branches. Keep host preparation on the technical pilot track and avoid overlapping changes to shared files.
- Review established decisions in #6, #7, #8 and #13 before asking for new ones. Consolidate only unresolved workflow/permission/privacy decisions; do not reapprove established FIFO/manual selection or optional empty completion. Seek owner input for consequential changes, not routine implementation choices.
- Use lightweight implementation/review for narrow lint, documentation, translations, tests and isolated styling; stronger independent review for migrations, transaction concurrency, permissions, privacy and deployment. Maintain AGENTS.md merge controls. The roadmap is not a model-specific execution framework.
- Preserve the public generic core, synthetic fixtures and existing legal/security gates. No mandatory paid software dependency, no release, real data or deployment authorization inferred from roadmap acceptance.

For acceptance, keep the following decisions separate.

- **Technical evidence.** Verify the exact integrated candidate, including the four roles, PostgreSQL and browser regressions, restricted rights, disabled daily expiry and isolated replay. Record the results against #6 and #13. Physical PWA and host cutover evidence remain in #14.
- **Controller decisions.** Approve which data may be collected, the period, rights ownership and hold disposition, downstream obligations, and the purposes and safeguards for retained statistics in #13.
- **Operational and deployment decisions.** Prove journal and key custody, encrypted recovery, rollback and monitoring on the approved environment. Require separate authorization for enabling daily expiry with real data, deploying or publishing.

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
5. Measure disk, memory, CPU, build and restore times, errors and p95 latency for a small pilot profile and 34 synthetic locations. The anticipated operational profile is under 30 locations. Keep 34 in the synthetic rehearsal to measure headroom. Record actual concurrent users separately from locations and concurrent requests. Verify no double assignment, cross-store disclosure, OOM or data loss. Decide whether the contracted S+ has sufficient measured headroom.
6. Record evidence, candidate, hosting cost, configuration, installation and recovery in #14. Close this milestone once all gates pass on IONOS. Production and any additional purchases require separate authorization.

### Historical checkpoint

- The synthetic CI scope was established in #33 and retained by #41. The earlier integrated candidate `12ace3a` passed [main CI and encrypted restore](https://github.com/eXPerience83/shift-manager/actions/runs/46594908600). [#9](https://github.com/eXPerience83/shift-manager/issues/9) retains the historical 125 HIGH/CRITICAL matches and the CI-only scope through 2026-12-30 UTC.
- #35, #45 and #50 were subsequently merged. Verified main at the scope change is `e804f761f9daa2bf631c1a29f006470d6efd9497` with [container CI](https://github.com/eXPerience83/shift-manager/actions/runs/46611994983). At that historical checkpoint, the contracted VPS had not yet been made available for SSH. No IONOS installation, local image admission or device result was recorded.

## Cross-cutting maintenance

- Native Renovate owns ordinary Python, Actions and image updates. Weekly lock maintenance is configured with the resolver cutoff. Confirm it on a meaningful hosted proposal (#3). Do not add periodic version-fetch workflows for inputs Renovate already owns.
- Review CodeRabbit findings independently; drafts need no automatic review. Preserve read-only validation, SHA-pinned Actions, no checkout credentials, no automatic merge, native branch cleanup.
- Keep build/dev-only tools out of the final runtime image; separate use permission from redistribution evidence. See [third-party policy](THIRD_PARTY.md). Generate SBOM for actual final artifacts; no fictitious component entries. Add periodic immutable-image rescans only after images are published.
- Add focused CI jobs when code/artifacts exist; no empty scanner, SBOM, frontend or release jobs just to claim coverage. No new secrets or duplicate checks. Frontend quality work is scoped to phase 1; keep it dev-only and avoid redundant tools.

## Post-pilot product priorities (owner decision, 2026-12-06)

First deploy and validate the existing synthetic MVP in the isolated IONOS laboratory (#14), including physical PWA installation on Android and desktop. Preserve exact-image admission (#9). Do not confuse the laboratory with production hardening (#107).

The following are owner-confirmed high-priority product extensions, to be scoped and delivered in small independently reviewed slices after the pilot baseline. The proposed execution order is:

1. Complete web administration (#109): reduce routine terminal-only account administration while preserving explicit role scope, MFA and recovery.
2. Advanced operational statistics and reporting (#108): useful date ranges, trends and authorized comparisons; retain consistent metric definitions and privacy boundaries.
3. Application branding and appearance (#110): **superadministrator only** for shared branding; preserve individual language and theme preferences. Keep the public core generic.
4. Follow-up agenda improvements (#111): build on the completed #89; prioritize practical overdue/upcoming tasks and reminders. Evaluate broader views and delegation before implementation.

Privacy (#13): the configurable visit-detail expiry and restricted terminal rights operations already exist. Test with synthetic data during the pilot; no approved production period or automatic expiry yet. Evaluate a restricted web rights workflow separately, with explicit controller-authorized permissions, not blanket access for technical administrators. Removing contact details alone does not establish anonymity of operational rows. Real-data policy, retention, statistics and rights acceptance remain production gates.

Optional future capabilities only: store queue displays and customer self-ticketing (#112) and external appointment booking (#12). Evaluate after core product validation and a concrete deployment need; independent, disabled by default, no implementation or hardware purchase implied.

## Future backlog (not MVP)

- Third-party notices: follow the licensing adoption track above and #9; extend the existing **About** page only where warranted by actual delivery obligations.
- External calendars and generic export/integration interfaces beyond the approved initial export.
- Optional store queue displays and customer self-ticketing (#112) and secure external appointment booking feasibility (#12); disabled by default, independently scoped and security-reviewed before enabling.
- Advanced notification automation only after a concrete need and approved privacy boundary; advanced operational reporting is tracked separately in #108.
- No external proprietary integrations, organization-specific workflows or private assets in this repository.

No dates or stable release numbers are committed yet.

## Current execution checkpoint

- 2026-12-06: the maintainer verified the recovery console, the SSH host identity and independent administrative access, inventoried Ubuntu and the preinstalled Docker Engine/Compose, created a dedicated administrator and reported a successful package upgrade. No application deployment or image admission has occurred. Continue #14 with a concise verification of access and pilot isolation, then exact candidate build/audit, #9 admission, private HTTPS and authorized startup. Keep full production hardening separate in #107; preserve the pilot security gates. See #14 for current host evidence (no private identifiers).

- Independent audit corrections R01–R08 are integrated and validated. See the [closure evidence in #6](https://github.com/eXPerience83/shift-manager/issues/6#issuecomment-7436518994). Keep physical PWA update acceptance in #14. #89 delivered the contact date picker, personal reminders and lightweight weekly follow-up views; further improvements are tracked in #111.
- Product functionality through #82 passed hosted PostgreSQL and the four-role HTTPS Chromium journey on main. The [synthetic acceptance record in #6](https://github.com/eXPerience83/shift-manager/issues/6#issuecomment-7405071836) includes the capture digest, offline denial, v8-to-v9 update and remaining device checks. Physical devices, exact VPS image admission and measured VPS load remain pending.
- #43 runs the original Django rule with pinned offline Opengrep. #33 and #41 retain the OCI evidence and exact synthetic-CI security scope. Track off-CI review and the grouped residuals in #9.
- The interface refinements in #86 cover the responsive visit form, active queue and 15-minute wait cue, authorized shortcuts, report cards, and administrative forms. See #6 and #7 for the exact integrated candidate and synthetic browser acceptance. Physical PWA acceptance remains in #14.
- #14 holds the live progress and remaining acceptance. #46 configures the socket boundary for the private HTTPS proxy. Complete encrypted recovery, rollback, physical install and measured 34-store load on the authorized IONOS lab before assessing its capacity.
