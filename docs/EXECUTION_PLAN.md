# Assignment cards

[Roadmap](ROADMAP.md) sets priority and sequence. [Architecture](ARCHITECTURE.md) defines invariants and pending P decisions. [UI specifications](UI_UX.md) supply visual gates. [Handoff](HANDOFF.md) records PR status and blockers. Rows below are scope and acceptance contracts, not authorization or a second schedule.

## Common conditions

For each ID start by checking the named issue, dependencies, exact main and existing PR. Reproduce the named risk with a targeted regression or collect baseline evidence. Reuse the indicated components. Exclude unrelated features and changes to privileges. S is localized, M spans related surfaces and L needs staged review. F sizes cover feasibility only. Suffixes are internal deliveries. Record evidence-only results in the owning issue.

No migration assumed for presentation, checks or studies. For new persistent data, settings or constraints document schema delta, compatibility, conflict preflight, upgrade, restore and rollback before approval. Test both authorized and denied paths, direct writes, errors and relevant concurrent operations. Require risk-appropriate independent review for security, privacy, authorization, migrations, CI and other material risks, UX review for user journeys and provenance review for assets and builds. Substantive, successful CodeRabbit review on the exact head satisfies ordinary independent review. When unavailable, an independent AI reviewer can supply equivalent documented review only where a CodeRabbit pass is not explicitly required. Follow AGENTS.md for specialist reviews, technical gates and exceptions ([owner review clarification in #1](https://github.com/eXPerience83/shift-manager/issues/1#issuecomment-8011466687)).

Update affected guides with integrated behavior. Follow [review rules](../AGENTS.md), including applicable CodeRabbit review, Bootstrap, Container, Python audit and Opengrep. Record exact base/head, resolve threads, recheck compatibility and require all applicable gates before authorized guarded squash. Skips and cancellations remain visible. No automerge. Publication and deployment require separate approval.

| ID | Owners | Prerequisites | Size | Scope, checks and required outcome |
|---|---|---|---|---|
| P00 | #7/#140/#109/#117 | Owner approval | M | #189 only. Reconcile the five linked documents and issue bodies. Verify 55 assignments, 27 decisions, 25 findings, seven risks, 16 layouts, links and historical continuity. Stop for review. |
| S01 | #8 | P00 | M | #184 accounts/recovery.py, restore tests and VISIT_PRIVACY. Require independent recovery review of reference compatibility, rollback and revocation. Keep enrollment and commercial grants separate. |
| W01 | #7 | P00 | M | Refresh #174 on current main. Check packaged-content revision changes only with relevant bytes, public asset allowlist, installed upgrade, offline denial and rollback. Preserve scripts/smoke_queue_browser.cjs before A01. Branding belongs to C09. |
| T01 | #3 | Native eligibility | S | #178. Observe Renovate discovery, eligibility, grouping and regeneration for both uv references. Verify Dockerfile and pyproject parity under #179, lock and provenance. Never hand-edit the bot branch. |
| T02 | #3 | Artifact maturity | S | #185. Verify validator workflow digest, provenance, age and strict validation on refreshed base. Review CI tooling independently. Keep #171 separate. |
| A01 | #140 | W01 | L | Reuse #186 for global exclusivity and automatic form opening. Review conditional unique index migration, rollback, claims and transfers on PostgreSQL. Reserve changed immediate semantics for A06. |
| A02 | #140/#8 | A01 | M | Share accounts/sessions.py eligibility between transfer_recipients, transfer_service and snapshots. Test optional and required MFA, mixed roles, inactive or unusable accounts, grant revocation and occupancy races. |
| A03 | #140/#13 | A02, P03 and P04 resolved | L | Unify catalog, form and completion service. Reject legacy bypass, enforce reason visibility on subsequent reads and preserve active service on journal failure. Validate Spanish and international identifiers according to P04 and preserve historical records. |
| A04 | #109/#14/#8 | S01, A03 | L | Preflight and constrain commercial grants. Reconcile fixtures, account administration, invitations, CLI, imports, reassignment, races and restore. Verify access denial and continuity before and after transfer. |
| A05 | #140/#13 | A03 | M | Protect form memory and submit revision. Test two tabs, device handover, duplicate sends, invalid input, polling, navigation, logout and ownership loss. Persistent drafts excluded. |
| A06 | #117/#108 | A01–A03 | L | Reuse queue/service.py, wait.html, forms, snapshot, events and reports. Test explicit creation, atomic immediate start and recovery clocks. Migrate provenance if required. Arrival name belongs to C05. |
| B01 | #7 | A04, approved detailed design | M | Centralize shell navigation using existing authorization, collapsible desktop sidebar and fixed agent mobile bottom navigation. Verify four roles, mixed accounts and zero extra choices for one store. |
| B02 | #7/#117 | B01, A06 | M | Queue and polling W-01–W-04 and W-08. Use approved generic green default and 15–20-second refresh target without full reload or input loss. Test primary viewport, tablet wrapping, focus, second session updates, duplicate submit and independent FIFO. |
| B03 | #7/#140 | B01, A03, A05 | M | Dedicated form page W-05–W-07, all authorized fields visible from the outset; single accessible Finish action and transfer using existing eligibility and draft protection. Verify one-tap valid finish, virtual keyboard, offscreen errors and dirty input retention. |
| B04 | #111/#108/#7 | B01 | M | Reuse agenda.py, follow_up.py, reports.py and exports.py for W-09–W-11. Verify weekly views, pending title, counters, filter return and named export scope. Reserve search position for C04. |
| B05 | #7 | B02–B04 | M | Run UI matrix for ES/EN, six palettes and three modes; system default, compact accessible density and local icons with text for primary actions. Include MFA, empty states, errors, PWA, CSV, privacy and missing optional selectors. |
| B06 | #142/#7 | W01 | M | Integrated in #191: packaged version, actual revision and channel in minimal About. Regression only in Block B; verify against build provenance and explicitly identify unverifiable local builds. Do not reimplement. |
| B07 | #14/#7 | A01–A06, B01–B06 | M | Record DEMO 1 criteria below by SHA and artifact. Distinguish emulation, automation and physical acceptance. |
| U01a / U01b | #7/#140 | B03, B07 | M | Integrated in #261 and #288. [Synthetic comparison](https://github.com/eXPerience83/shift-manager/issues/140#issuecomment-8222120639) covers compact service actions and focus. Physical keyboard, insets, native zoom and installed PWA acceptance remain separate. |
| N01 | #117 | A06 | M | Bind retries to one creation operation for queued and immediate visits. Preserve new intentions with identical data. Recheck scope, serialize concurrent requests, reject changed payloads and protect historical records during upgrade and rollback. |
| C01 | #13 | A03 | L | C01a in #290 covers dependent fields and company identifier inference after partial rectification. C01b in #292 applies the shared policy across queries and presentation. Check agenda counts, authorization and exports. Preserve installed defaults and migrate only persisted changes. |
| C02 | #140 | C01 | M | Separate the organization carrier catalog from visit capture. Preserve historical labels and distinguish unset, unknown and other. Test manual selection, deactivation, visibility, rights, recovery and reason independence. |
| C03 | #108 | C01, A04, A06; E01-MFA design before implementation and acceptance before report acceptance | L | Reconcile personal history and transfer metrics then apply policy to ranges, translations and CSV under revocation. Only company dimension depends on C02. |
| C04 | #111 | C01, B04 | M | Extend bounded paginated search across Agenda, Pending and history. Compact week/date/period controls; verify note-only matches, permitted identifiers, selected filters and safe return context. Measure before indexing. |
| C05 | #117/#13 | A06, C01, P07 | L | Define protected arrival storage and expiry before extending the same creation form. Test permissions, cancellation, absence, recovery, erasure and restore. Exclude public display. |
| C06 | #111/#13 | C04, P08 | L | Model standalone follow-ups with an independent lifecycle. Verify required identifier and next action, optional name, date only for scheduling and zero artificial visits. |
| C07.1 | #109/#7 | A04, B01 | M | Integrated presentation slices #238/#240/#243/#245/#246/#247/#249; grouped browser acceptance completed. Historical checklist: [the existing checklist](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-7863386850), current routes and permissions; correct only verified defects. No new grants or lifecycle actions. |
| C07.2 | #109 | C07.1, A04 | M | Complete remaining team lifecycle: one-use invitation, audited scope changes, accurate MFA instructions and emergency access without increasing grants. Preserve C01/privacy dependencies for any affected data. |
| C07.3 (proposal) | #109/#7/#13 | C07.2, approved scope/authorization/migration design | Study | Evaluate configurable flat territories per organization, optional store assignment, scoped coordinator access and safe migration from explicit store grants. Separate from C07.1; no implementation or automatic grants approved. Before territory-aware C08 only if accepted. |
| C08 | #108 | B01, C03 | M | Use scoped summaries in W-13. Verify store drill-down denial and measure query count over representative stores. |
| C09 | #110 | W01, B06, P09–P11 | L | Separate identity settings from file processing. Test limits, real decoding, normalization, proportions, preview, reset, favicon and installed PWA upgrade. Exclude active uploads and remote assets. |
| C10 | #9/#7/#142 | B06, exact evidence | M | W-16. Verify local installed license, notices, attribution, repository and applicable corresponding sources against packaged inventory. Reuse existing generation. |
| C11 | #14 | B07, approved C scope | M | Record DEMO 2 regression, guide accuracy, physical checks and owner disposition. Distinguish deferred features. |
| D01 | #111/#142 | Architecture review | M | Static capability catalog in existing shell and domains. Test omitted, forbidden, inactive and incompatible features on direct routes, jobs and exports. No dynamic loading. |
| D02 | #111 | D01 | L | Keep existing Agenda enabled on upgrade. Test disabled writes, restricted resolution, rights, exports, reminder suppression, retention and reactivation without loss. |
| D03 | #142/#110 | D01 | M | W-15 and About. Test actual revision, dependencies, unavailable reasons, audited changes and denial of forbidden activation. |
| D04 | #144 | D01 policy for activation | L | Separate transport settings from transactional enablement. Verify protected secrets, transport failures, dependent shutdown and independent emergency recovery. |
| D05 | #144/#108 | D04, C03, verified recipients, P12 | M | Use lightweight periodic scheduling. Verify separate opt-in, authorization at send, minimization, duplicate prevention and redacted traces. |
| E01-MFA | #8/#108/#13 | Approved exact policy design and security review; design before C03 | M–L | P1 bounded slice of E01, not a new independent issue: independent login MFA and reports MFA settings, superadmin-only audited changes, report step-up and direct endpoint enforcement. Preserve privileged MFA, enrollment and recovery. No runtime change by this plan. See [owner decision and criteria](https://github.com/eXPerience83/shift-manager/issues/8). |
| E01 | #145/#8 | Security review | L | Check MFA enrollment, QR lifecycle, session limits, revocation and emergency access including last administrator and optional-factor password changes. |
| E02 | #146 | D04, E01 | L | Verify professional email and password reset with expiry, one use, MFA preservation, revocation and mail failure. |
| E03 | #13 | Approved lifecycle | L | Exercise rights, retention, restriction, erasure and protected replay across every admitted entity. Check restored deletions. |
| E04 | #10 | Reviewed rules | M | Check pinned Opengrep safe and unsafe fixtures and least-privilege SARIF boundaries. Keep CodeQL on hold. |
| E05 | #148 | Representative baseline | M–L | Measure queries, locks, memory and latency first. Change only evidenced bottlenecks or duplication and repeat measurements. |
| E06 | #141 | Representative schema | M | Measure PostgreSQL growth, indexes, TOAST, compression, autovacuum, backup and restore before proposing tuning. |
| E07 | #142 | Isolated rehearsal, P14 for acceptance | L | Verify staging, channel identity, encrypted off-host backup, independent journal and keys, fresh restore and migration-compatible rollback. |
| E08 | #14/#16 | P15, P16 for startup | M | Validate bounded diagnostics, physical devices, network and representative load in authorized isolation. Separate sessions and locations. |
| E09 | #9/#150/#171 | Exact candidate | M–L | Reconcile rights, SBOM, vulnerabilities, notices, sources and Debian discovery. Require real native Python evidence and separate admission decisions. |
| E10 | #107/#1 | Authorized installation rehearsal | L | Validate fresh-server runbook, least privilege, ownership, governance and maintenance continuity. Record gaps before any production decision. |
| E11 | #142/#107 | Applicable E01–E10, P13 | M | Assess exact Stable candidate, recovery proof, open risks and explicit owner decision. P17 before delivery or real data. No automatic release. |
| F01 | #143 | Approved study | S | Professional profiles. Demonstrate historical reporting without coupling titles to permissions or reasons. |
| F02 | #177 | Reviewed complete catalog | S | Evaluate Valencian, Catalan, Basque and Galician independently. Test complete journeys. Aranese remains outside current scope. |
| F03 | #108 | C03, proven need | S | Validate advanced metrics against reconciled report definitions and visibility. |
| F04 | #118 | Publication consent | S | Assess independent professional contact, WhatsApp and review QR controls including third-party exposure. |
| F05 | #112 | Public boundary review | S | Assess minimal external display with separate identity and no customer names. |
| F06 | #112 | A06, abuse review | S | Assess isolated self-ticketing with mandatory category and abuse controls. |
| F07 | #12 | Approved booking model | S | Assess external appointment isolation, concurrency and public access separately from internal Agenda. |
| F08 | #111/#12 | Privacy review | S | Assess calendar synchronization, permissions, revocation and conflict handling. |
| F09 | #107 | Operator authorization | S | Assess separately excludable Tor and Tailscale infrastructure. No automated web ingress changes. |
| F10 | #142 | Demonstrated need | S | Assess independent updates only with provenance, compatibility matrix, migrations, atomic recovery and rollback. |

## Additional acceptance cases

### S01 · protected restore

Require v2 for fresh recovery. Verify strictest idle and absolute limits across archive, current policy and defaults with each independently stricter. Reject missing or invalid values, new v1 references, identity or digest mismatch and incompatible schemas. Accept a legitimate historical receipt retry idempotently. Invalidate old sessions and trusted devices, preserve revocations and emergency MFA. Extend compatibility tests with A01 and A04.

### A01 · keep #186 focused

1. Coordinate historical accounts and queue states. Ensure restoration from the first schema change and discard an isolated test database on failed cleanup. Run the cross-store race and migration separately on clean PostgreSQL, then CI order, reversed order, full suite and repeated independent connections.
2. Inspect queue migration 0008 against the actual graph. Check installed index column, open-intervention predicate, uniqueness and validity before and after migration, rollback and restore. Race same and distinct entries across locations, transfer vs claim, direct writes, two devices and double clicks. Require one admissible result and no lost history.
3. Verify automatic opening for each supported start and creation while busy. Keep A06 semantics, A03 closure and A04 grants separate. Recheck smoke overlap after W01.

### A02–A06 · operator regression

- A02 must preserve one visit and all interventions through A → B → A. Reject a busy recipient or concurrent loss of eligibility.
- A03.1 tests the last usable category, concurrent deactivation and old configuration in queue/catalog.py. A03.2 checks preselection, changes, journal rollback and obsolete direct submissions in details, views and service. A03.3 tests international phone, Spanish DNI/NIE/company NIF/CIF format and control, flexible alphanumeric passports/foreign/other documents, and email, independently and together. Verify hidden fields, Unicode 500/501 at browser and server, dated and undated tasks, invalid data preservation, historical identifiers and completion without personal data.
- A04.1 completes single-store synthetic fixture compatibility. Reuse A01's distinct-agent capacity mode in seed_pilot and the browser smoke. Audit bulk provisioning and restore. A04.2 adds conditional LocationGrant uniqueness and audited reassignment. Test coordinator and administrative independence, pending-work refusal, concurrent grants, revoked access and incompatible recovery. C03 owns historical reporting.
- A05 tests session loss with active work, re-entry and stale submission after transfer. Verify automatic updates leave dirty controls intact. Never promise recovery of unsaved input after a forced reload.
- A06.1 rejects stale uncategorized requests and resets explicit selection after success. A06.2 regression F22 starts immediate service with three waiting entries and two free agents. Verify unchanged queue, provenance, form opening, second start denial and other agent FIFO. Repeat with concurrency, category withdrawal and intervention failure. Require total rollback. A06.3 exercises absence, tail recovery and cancellation. Display current wait since re-entry separately from original wait and service duration. F22 is a regression case only.

### Block B planning gate — 2026-12-13

P01/P02 and the nine additional visual decisions are approved in [UI_UX.md](UI_UX.md#dirección-visual-aprobada). Astra prepares the detailed layouts and focused assignment plan; the owner reviews and approves them before Sol implements or creates functional PRs. SOL performs initial review and requests CodeRabbit when authorized and eligible. Owner-authorized integration uses the current AGENTS.md review gates; independent technical review does not routinely require both CodeRabbit and another AI. ASTRA retains architectural review and LUNA handles bounded maintenance and documentation. See [HANDOFF.md](HANDOFF.md#restart). This documentation checkpoint does not authorize implementation, release, startup or deployment. Preserve Block A and B06, all privacy and authorization gates, and separate C/D/E/F scope.

### B07 · DEMO 1

Pass the A contracts and B matrix on an identified synthetic candidate. Record four roles, multi-user PostgreSQL, accessible first viewport, direct Agenda and Pending, Reports history, tablet wrapping, themes, ES/EN, PWA update scope, exact CI, generic visuals, limitations and owner acceptance. Mark partial outcomes explicitly.

### U01 · mobile active service

- Reproduce at 390 × 844 before input focus, with two eligible synthetic agents, keyboard open, scroll to the final field, validation errors and interrupted Finish. Existing focus-mode navigation hiding is a baseline, not a substitute for checking unfocused space.
- Keep Finish reachable, minimize stacked bars, preserve 44–48 px touch targets, safe-area/zoom, draft and error focus. A compact secondary transfer affordance must keep explicit recipient and confirmation; no hidden second Finish, lost data or new entitlement. Measure useful visible form area before/after rather than impose an arbitrary height.

### Quality checks

N04 in #289 compares current Spanish singular messages and contexts with the compiled catalog. Extend the test when introducing plural or multiline entries. The [N03 profile](https://github.com/eXPerience83/shift-manager/issues/148#issuecomment-8224306246) measures query growth at one and 25 visits under two policies. Reuse it for C04 and C03. Apply N05 to scoped invariants, N09 to keyboard and focus states, and N10 to upgrades using historical synthetic fixtures. The [storage sample](https://github.com/eXPerience83/shift-manager/issues/141#issuecomment-8223948921) is a synthetic E06 baseline.

### N01 · creation retries

- Test lost responses after commit, concurrent submissions and distinct forms with identical input. Check expiry, scope changes, inactive categories and completed or transferred visits. Verify polling preserves the operation and same-user reauthentication renews it. Preserve one active service, FIFO and existing authorization. Keep operation identifiers out of URLs and public evidence.
- Verify old installations and schema compatibility. Require independent security and migration review. Extend this contract before adding any new creation fields under C05.

### C · product regression

- C07.1: verify administrative paths on current main before redesign (organization detail, store list, assigned staff, administrative roles, invitations and settings). Use generic synthetic 1-store and 34-store cases; distinguish role from store scope, current account from managed identity, and organization-wide settings from store operations. Remove duplicate navigation only if the destination remains reachable for every effective grant and mixed-role state. Check direct URLs/POST denial, active navigation, snapshot fingerprint, revoked access, back navigation and ES/EN mobile/desktop. Group current settings without changing MFA/session/recovery/retention semantics. Search only already authorized data; do not create global user enumeration by implication.
- C07.2: preserve one commercial store globally, audited reassignment, active-work reconciliation, recent MFA on sensitive mutations, invitation and revocation semantics and last-admin/recovery protection. No automatic technical-admin customer data access. Detailed lifecycle proposals retain their existing approval gates.
- C07.3 design: compare explicit store grants with derived territory scope; decide one optional territory per store, unassigned stores, authorized create/edit/move, existing grants, mixed roles, audit/revocation on store move, historical reporting, data minimization, direct-route and export denial, restore and rollback. No fixed territory names, new global staff directory, nested hierarchy or permission expansion without approval. Use synthetic 1-store and 34-store cases; preserve agent single-store constraint. Store edit semantics and territory migrations need separate acceptance.
- C09/C10: natural word wrapping of guest brand and long configurable names, fixed image proportions, no horizontal overflow; test home/sign-in and authenticated shell at representative widths and native zoom. Preserve immutable public assets and private cache exclusion. C11 collects a small representative four-role set, not a combinatorial screenshot matrix.

- C01.1 evaluates organization, store, role, owner, field, policy, privacy status, restriction and retention. C01.2 applies that result before every match, sort, count and export.
- C03.1 tests one visit transferred A → B and closed by B. Expect two interventions, one outgoing transfer by A, one closure by B and one unique completed store visit. Use local intervention end day. Test midnight, time changes, recovery and relocation. Separate immediate starts with wait and exclude artificial waits from queue averages. C03.2 reconciles localized CSV with authorized UI, including hidden fields and revocation.
- C04 searches a synthetic note containing the sole occurrence of iPhone. Only authorized readers match. Verify counts, exports, URLs, logs, caches and filter return. Preserve name and phone search and extend authorized document search to every P04-supported identification type: Spanish DNI, NIE and company NIF/CIF, passports from any country, foreign national identity documents and other accepted documents. Verify synthetic matches for each type (including alphanumeric foreign identifiers), preserve historical records, and apply the same authorization, hidden-field, retention and no-leakage rules to every type. Preserve weekly agenda, overdue, today, upcoming, undated, rescheduling and resolution. Keep team agenda count-only. Reuse personal search across history, pending and agenda before pagination. Keep Agenda as the first future optional capability.
- C05.1 covers expiry, rights and journal reconciliation before C05.2 adds protected display. C06 uses a valid phone or document and meaningful note, subject to independent approval.
- C11 repeats B07 and verifies applicable C01–C10 outcomes including cross-store denial, transfer reconciliation, reversible identity, guides, installation and physical PWA update. Document pending approvals and require owner review of exact scope.

### E01-MFA · P1 policy and reports

Define the report-view boundary and recent verification window before implementation. Cover login-only, reports-only, both and neither only where the existing role-specific baseline permits optional MFA; report-only ordinary login remains possible for eligible accounts. Only the superadmin can change settings; require sensitive-action reauthentication and audit. Verify enrollment for report-only mode, active-session policy changes, trusted devices not silently bypassing report step-up, direct report generation/download/export including CSV, unauthorized policy changes, scope/visibility and revocation. Coordinate C03/C08 acceptance with #108; maintain all existing privileged-role requirements and recovery protections. Require independent security review and a separately authorized implementation.

### C07.1 / U01 · grouped acceptance

Use the existing synthetic HTTPS browser infrastructure; plan a narrowly scoped extension if needed, not a new server. Run at 390 × 844 and 1440 × 900 with 1-store and 34-store fixtures as applicable, ES/EN and representative keyboard/focus/overflow checks. Record exact SHA, profile, fixture scope, screenshots and failed assertions in #109/#7/#140, using synthetic-only sanitized artifacts; do not upload authentication material or sensitive traces. #239 date spacing is complete; test remaining U01 independently. Do not equate browser emulation with physical PWA/native zoom acceptance. No scope or CI bypass changes.

### D–F · release and evolution

Keep one runtime, lock and update path. D04 transport preparation can proceed independently of activation. Disable dependent mail features safely. E01 tests one-use invitation, private TOTP QR hidden after verified enrollment, sensitive reauthentication, recovery codes, trusted devices up to 30 days and actual idle/absolute constraints against the eight-hour cookie. E03 verifies restriction and deletion after replay. E09 retains strict artifact admission even during synthetic development.

Use the [operations map](HANDOFF.md#operations-map) before installation planning. Measure CPU, memory, disk, p95, errors, locks, growth, backup and recovery times with independent users, realistic polling and 30–34 synthetic locations. Verify no data loss, double assignment or cross-store disclosure. For E10 document clean Ubuntu/Linux, users and least privilege, SSH, firewall, DNS, certificates, HTTPS, Docker and Compose, external secrets, private PostgreSQL, explicit migrations, health, persistence and restart checks. For E07 verify loss of the original server, independent key custody, restored revocation and no resurrection of erased records. Compare measured recovery against approved objectives. Keep OS patching separate from application updates. Test alerts, encrypted copies independent of snapshots, journal replay, rollback and clean rebuild. Retain Main/Edge, Beta, Stable and rollback candidates subject to historical obligations. Future studies require owner review before schema, public API or infrastructure work.

### C07.1 acceptance and visual follow-up — 2026-12-22

C07.1 accepted 2026-12-22 on integrated main `11c7b3ac0f18e3e872a464fa554f6ca535da0c9b` (#259): five push workflows green, [admin run 50999841821](https://github.com/eXPerience83/shift-manager/actions/runs/50999841821) passed, 11 synthetic captures, ZIP SHA-256 `c24cac72cf255dbf589c301888918a7d3fbb05d9d2b63ad5aa01bf8951b2ea78`, owner visual acceptance. [Follow-up #109](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-7942346571). Physical devices, installed PWA and native zoom remain separate. Strict release admission remains blocked.

C07.2 visual follow-up: compact administrative mobile header, tidy selector footer, consistent navigation/action hierarchy, separate identity text from Reassign button, improve focus-outline spacing, and search only authorized stores/users (no new enumeration or grants). C07.3 conditional design: territory grouping/filtering after approved scope design. U01 remains active-service mobile density; capture representative before/after evidence using existing synthetic runner, no duplicate infrastructure.
