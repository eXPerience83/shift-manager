# Roadmap

**DEMO 1 functional acceptance complete** on `fed5e576251c23bc47306de4d72ddc26398a9842` under the [owner decision in #14](https://github.com/eXPerience83/shift-manager/issues/14#issuecomment-7741220134). [#231](https://github.com/eXPerience83/shift-manager/pull/231) preserves the in-page draft when Finish is interrupted, confirms visit status before enabling manual retry, and prevents editing while the submission or status check is in progress. All five [post-merge workflows](https://github.com/eXPerience83/shift-manager/actions?query=sha%3Afed5e576251c23bc47306de4d72ddc26398a9842), six required jobs, [SARIF processing](https://github.com/eXPerience83/shift-manager/actions/runs/49583998234) and both authenticated [INF-01 profiles](https://github.com/eXPerience83/shift-manager/actions/runs/49584521853) passed on that exact commit.

The [final B07 report in #14](https://github.com/eXPerience83/shift-manager/issues/14#issuecomment-7741378731) records the synthetic evidence and the remaining physical Android/iPhone and manual accessibility checks, native 200% zoom, installed PWA update and external artifact admission. Image admission remains limited to private synthetic CI. Keep #7 and #14 open for the outstanding scope. INF-01 remains optional.

B01–B05 were integrated through #219 and #225–#228. B06, implemented in #191, passed identity regression on `15ce19d8fb73114c2c4749d3fd5663b05a270aae`, which also passed both synthetic restores. #230 added PostgreSQL concurrency and interrupted-response coverage. The [approved F13 contract](https://github.com/eXPerience83/shift-manager/issues/14#issuecomment-7735268548) keeps contact dates optional: a valid date schedules or reschedules, clearing it removes the appointment and leaves the follow-up pending, and invalid dates are rejected.

B01 landed in `5385bafbfd192dae11279485fd4ec30aa4d80eaf` via [#219](https://github.com/eXPerience83/shift-manager/pull/219). B02 was squash-merged through [#225](https://github.com/eXPerience83/shift-manager/pull/225) at main commit `275991cf84677db590c3e09c15aa4d97a81e88af`. Its five push workflows passed; [Static security checks](https://github.com/eXPerience83/shift-manager/actions/runs/49402509716) published SARIF from main. The optional [INF-01 workflow](https://github.com/eXPerience83/shift-manager/actions/runs/49403432752) passed authenticated `focus` and `transfer` on that exact main SHA. This is synthetic browser emulation, not physical-device acceptance. Keep INF-01 optional pending its promotion criteria. B03 landed through [#226](https://github.com/eXPerience83/shift-manager/pull/226) at `0d443dd153742428e5fed64ce3747e8c64f00f72`. Its five push workflows and [main SARIF](https://github.com/eXPerience83/shift-manager/actions/runs/49474045929) passed. [INF-01](https://github.com/eXPerience83/shift-manager/actions/runs/49476342966) passed both authenticated profiles on that SHA. B04 W-09–W-11 landed via [#227](https://github.com/eXPerience83/shift-manager/pull/227) at `21beb439be027d3cb0758b1582f511a6aa404641`. All five [post-merge workflows](https://github.com/eXPerience83/shift-manager/actions?query=sha%3A21beb439be027d3cb0758b1582f511a6aa404641) passed, including [SARIF publication](https://github.com/eXPerience83/shift-manager/actions/runs/49497353609). [INF-01](https://github.com/eXPerience83/shift-manager/actions/runs/49502932787) passed both authenticated profiles on that SHA. #7, #111, #108 and #140 remain open for further work. Physical acceptance remains pending.

This document defines the single current execution order for Shift Manager. The owner decisions dated 2026-12-12 supersede conflicting historical requirements, demonstration assumptions and earlier planning sequences.

Detailed implementation assignments and acceptance criteria are maintained in [EXECUTION_PLAN.md](EXECUTION_PLAN.md). Functional invariants and trust boundaries are maintained in [ARCHITECTURE.md](ARCHITECTURE.md). The proposed interface and responsive acceptance criteria are maintained in [UI_UX.md](UI_UX.md). Dated evidence and restart instructions are maintained in [HANDOFF.md](HANDOFF.md).

Owning issues and exact pull request evidence establish implementation and acceptance status. A planned requirement must remain distinguishable from integrated functionality, synthetic acceptance, release admission and production authorization.

DEMO 1 and DEMO 2 are incremental acceptance checkpoints. Ready, independently reviewable work may advance whenever its actual dependencies, privacy requirements and security gates are satisfied. Demonstration, publication, deployment and real-data use require their respective authorizations.

## Current execution order — 2026-12-12

Read left to right within each lane when one implementer is available. The dependency gates in [assignments](EXECUTION_PLAN.md) control eligibility. Substeps share their parent issue.

| Priority | Preferred order | Outcome and owners |
|---|---|---|
| Current | P00 | Reconcile contracts, design, issue scope and restart record in #189 |
| P0 safety and integration | S01 → W01 | Protected restore #8 and PWA assets #7 |
| Maintenance | T01, T02 | Eligible native proposals #3, independent of feature sequence |
| P0 operations | A01 → A02 → A03.1–A03.3 → A06.1–A06.3 → A04.1–A04.2 → A05 | Exclusive service, validated completion, queue, grants and draft safety #140 #117 #109 #13 |
| P0 usability | Approved detailed design → B01 → B02 → B03 → B04 → B05 → B07 (B06 regression) | DEMO 1 #7 #111 #108 #142 #14 |
| P1 product and usability | U01 → C07.1 → C01 → C04 → C05 → C02 → C03 → C07.2 → C08 → C06 → C09 → C10 → C11 | DEMO 2 #7 #13 #111 #117 #140 #108 #109 #110 #9 #14 |
| P1 architecture | D01–D03 → D04 | Capability policy and optional transport #111 #142 #144 |
| Release readiness | E01–E04 → E05–E09 → E10–E11 | Security, quality, admission, operations and candidate decision #8 #13 #9 #107 #142 |
| Conditional evolution | D05 and F01–F10 | Separately approved needs and feasibility |

P00, S01, W01, A01, A02 and B06 are integrated through #189, #184, #174,
#186, #192 and #191. The owner resolved P03 (reason visibility) and P04
(international identification) for A03.
A03 is integrated through #193–195 and A06 through #196. A04.1 and A04.2
are integrated together through #198. A05 is integrated through #199. The
Block A implementation is integrated. Authenticated HTTPS smoke and physical
acceptance remain in #14. T01/T02 maintenance is tracked in #201 and #3.
Ordinary Renovate maintenance is weekly. Review exact maturity and artifact
admission before integration. See #3 and #9 for the current candidate gates.
See the latest [handoff](HANDOFF.md) for evidence and remaining acceptance.

2026-12-14: P01/P02 and the nine additional visual decisions are approved in [UI_UX.md](UI_UX.md#dirección-visual-aprobada). B01–B05 are integrated and B06 regression is verified. Later slices require their own authorization. E04 security tooling is integrated through #207/#209–#215; #10 and #150 retain operational acceptance and native evidence follow-up. See their current records and [security checks](SECURITY_CHECKS.md).

## DEMO 2 refinement — 2026-12-16

The owner prioritizes responsive repairs and simpler internal store/user administration in the generic product. Preserve completed DEMO 1 functional evidence. A representative synthetic walkthrough at 390 × 844 and 1440 × 900 identified layout improvements; relevant shared templates and CSS were inspected on main, but new generic browser reproduction and physical acceptance remain open. No new functional or authorization regression is inferred from screenshots alone.

- **U01 (#7/#140, P1):** reclaim mobile active-service form space, retain accessible Finish and transfer, preserve focus/keyboard, interrupted requests and draft safety. This presentation slice can precede C01 without changing field policy.
- **C07.1 (#109/#7, P1):** advance administration navigation and existing store/user journeys before the remaining product slices. First remove verified duplicate destinations with mixed-role fallback, then validate compact organization/store hierarchy, authorized staff list and grouped settings. No new permission, endpoint entitlement or account lifecycle action by implication. C07.2 retains the remaining secure administration lifecycle at its existing dependency position.
- **C07.3 (#109/#7/#13, proposed design gate):** configurable organization-level territories, store assignment and territory-aware coordination. Evaluate after C07.2; if approved, schedule separate bounded migrations and authorization PRs before any territory-aware C08 work. This is not a mandatory DEMO 2 deliverable until the design, scope and acceptance are approved. Preserve explicit current per-store grants until then. Organization-wide appearance remains the default; per-store overrides are backlog feasibility only.
- **C04 (#111, P1 search / P2 layout):** compact agenda date/week controls and pending filters as part of the authorized search slice. Preserve selected periods, results, policy and safe return context.
- **C03/C08 (#108, P2/P3 layout):** improve report/filter density and labeled metrics with populated synthetic fixtures, not a cosmetic dashboard expansion.
- **C09 (#110, expedited P1):** generic configurable identity and natural guest title wrapping; may advance when W01/B06 and P09–P11 clear, subject to shared-shell serialization. No assets or rights inferred. **C10/C11:** remaining presentation consistency, meaningful empty states, guides and targeted visual/physical acceptance. Avoid repeating integrated work.

Use the existing test infrastructure for narrow, risk-based regressions; defer a broad screenshot battery until C11/owner approval. Detailed interaction proposals in [UI_UX.md](UI_UX.md#refinamiento-demostración-2--2026-12-16) must be checked against the actual scope and approved invariants. No deployment, publication, real-data or permission expansion is authorized by this planning change.

## Owner-approved operational contract

Agents may have at most one active service globally and one operational agent location assignment. Coordinators retain authorized multi-location scope. Administrative grants remain explicit and independent.

Create ticket is the single waiting-ticket creation action. Every newly created ticket requires an explicitly selected active service category belonging to the authorized organization. No default category may be submitted implicitly. Personal information remains optional.

Authorized free agents may serve a customer without a ticket even while other customers are waiting. Creation and service start must be atomic, preserve existing waiting ticket order, numbers and timestamps, record immediate service with waiting customers explicitly, and open the same editable service form used by FIFO and manual claims.

Busy agents may create waiting tickets, resume their current service, transfer it to an eligible recipient or complete it. Starting an additional service and receiving a transfer are prohibited.

A single Finish action requires a valid service reason and validates all supplied optional fields. Follow-up requires a usable supported identifier and a meaningful next-action note. A date is required for calendar scheduling. Undated pending follow-ups remain supported. Preserve the existing 500-character limit.

Protect active form contents against automatic refresh, accidental navigation, invalid submissions and stale concurrent writes. Persistent drafts require a separate approved privacy and retention design.

Provide direct access to Queue, Agenda, Pending follow-ups and Reports. Support authorized search by name, phone, supported identification document and permitted note text. Enforce visibility, retention, authorization and export policy across results, filters and counts.

## Execution dependencies and parallel work

S01 can proceed independently of W01. Land W01 before refreshing A01 because both touch the browser smoke. Serialize shared shell, policy, fixture and migration edits. Recheck integration on the combined head. Parallel work needs separate authorization, compatible branches and disjoint changes. Urgent security work takes priority.

Advance search, protected arrival name, reports, identity and About when their actual gates clear. Skip blocked items in the preferred order and record the reason. A checkpoint neither freezes subsequent work nor authorizes another assignment.

## DEMO 1 acceptance checkpoint

B07 requires the A and B regression suites, PostgreSQL races and restore checks, categorized immediate service with waiting customers, four-role browser journeys, responsive ES/EN and verifiable build identity. Record gaps and owner disposition against the exact candidate in #14. The current functional checkpoint is recorded above. Physical checks and external artifact admission have separate acceptance criteria.

## DEMO 2 acceptance checkpoint

C11 repeats B07 and reconciles the approved product scope, access and exports, transfer metrics, search, administration, identity, About, guides and physical PWA update. Mark conditional items explicitly deferred. Partial demonstrations need separate approval.

## Stable and production gates

E11 requires exact identity and admission, independent review, security, privacy, rights, operations, restore, rollback and measured capacity evidence. Decide Stable numbering separately. Require explicit decisions for publication, deployment and real data.

## Security and dependency maintenance

Preserve [project controls](../AGENTS.md), privileged MFA, least privilege and protected recovery. See [CI security checks and evidence](SECURITY_CHECKS.md) for the implemented SAST and workflow-security baseline and outstanding acceptance. #3 owns native Renovate, 72-hour maturity where applicable and parity. #19 is bot-managed. #150 needs a real meaningful update and #171 needs Debian index coverage. Retain alerts, pinned Actions, Opengrep, Trivy and SBOM. CodeQL remains on hold.

## Licensing adoption track

#9 and E09 retain strict artifact gates, PolyForm Noncommercial, historical grants, notices and corresponding-source duties. Reuse shared evidence by exact identity, with separate Debian validation. Defer general automation pending shared acceptance. See [dated status](HANDOFF.md).

## Technical pilot acceptance

#14 owns [isolated rehearsal](TEST_DEPLOYMENT.md), exact startup authorization, physical PWA, network isolation, encrypted recovery and measured headroom at 34 synthetic locations. #107 owns definitive installation. Pilot acceptance cannot establish production readiness.

## Optional capabilities and future backlog

Use D01 policy for optional functionality. Weekly reporting depends on verified recipients and approved scope. Future studies have individual owners in [the execution plan](EXECUTION_PLAN.md).

## Historical delivery and superseded plans

The [complete previous roadmap at 61c6705](https://github.com/eXPerience83/shift-manager/blob/61c670531a01dde1ab031c16c0aeb5acdbff89ed/docs/ROADMAP.md) preserves delivery milestones, earlier sequences, acceptance records and the December 11 contract. Earlier separate creation paths, category-free arrivals, empty closure, multi-store agent fixtures and the empty-queue restriction on immediate service are superseded. Preserve compatible evidence and outstanding acceptance under the owning issues.

| Phase and owner | Current state | Delivery and acceptance |
| --- | --- | --- |
| 0. Foundation (#1, #3, #5, #9, #10) | Integrated for synthetic CI; some acceptance pending. | Retain Django/PostgreSQL, MFA, scoped grants, queue transactions, PWA, existing three required checks, SBOM, Opengrep and Renovate. License simplification merged (#57, #61); Noncommercial migration and shared source adoption tracked below. Track specific legal questions in #9, lock maintenance in #3 and SARIF in #10; no repeated architecture audit. |
| 1. Frontend quality (#7, #3, #5, #9) | Integrated as dev-only tooling; native Renovate discovery verified in #65. | Biome checks maintained JS/CJS, CSS and selected JSON; it is pinned, CI-integrated and excluded from runtime. The djLint trial found no template lint errors and its formatter would rewrite all six templates, so it was not adopted. Mise was not added because `.node-version` already supplies the exact Node pin to CI and Renovate. A temporary formatting violation was rejected by the frontend check and restored. Renovate updated the Node pin through #65. Keep the frontend tooling development-only. |
| 2. UI design and role journeys (#7, #6, #8) | Mockups reviewed and visual direction accepted for the shared UI in #66. | Reuse the accepted navigation, actions, responsive views and empty/error/offline states. Validate administration and reporting journeys when their approved slices are implemented, including a complete visit without customer identifiers and coordination across assigned locations. |
| 3. Privacy and data/access contracts (#13, #6, #8) | Synthetic expiry, operator rights, protected recovery and a disabled daily entry point implemented. Real-data acceptance pending. | The superadministrator sets one organization-wide period from definitive local closure. Restricted shell commands handle access, correction, restriction and erasure. Rehearse the protected PostgreSQL cutover with an independent, current access reference and privacy journal. Before real data, approve the case process, periods and hold disposition, recipient obligations, operational and employee-data lifecycles, and statistical safeguards. Before activation, rehearse recovery on the authorized host and enable scheduling explicitly. See [visit privacy operations](VISIT_PRIVACY.md). |
| 4. Shared UI (#7, #8) | Shared interface integrated in #66; local browser evidence recorded, device acceptance pending. | The scoped navigation, collapsible desktop sidebar, menu, footer/About, project version, three themes and Spanish/English now share one shell. The queue puts the agent's open visits first and refreshes on reconnection before enabling writes. Keep full branding configuration for a separate approved need and third-party notices conditional. Verify physical PWA installation and update on the pilot track. |
| 5. Queue and operator workflow (#6, #8, #7) | FIFO/manual claim, immediate service, atomic assignment, closure and automatic refresh integrated through #67. Waiting-ticket lifecycle and immediate same-store transfer implemented. | The visible queue refreshes with no offline mutations. It shows whole-store counts, wait since server-recorded arrival and update time in the store time zone. Measure real capacity on the pilot track. Support marking a waiting ticket absent, permanent cancellation while waiting, and recovery at the end of the queue with its original number and arrival plus a separate rejoin time. A transfer ends the current intervention and opens a new one for the eligible recipient. The original turn and arrival stay with the visit. Global visit totals count the visit once. Test same-ticket claims, cross-store denial, duplicate submits and preserved history on PostgreSQL. Completion without contact data remains valid. |
| 6. Scoped administration (#6, #8, #7) | The superadministrator can create organizations and stores, manage shared organization categories and assign or remove store administrator and coordinator roles for existing identities. Store administrators manage agents in their own stores. | Roles are explicit per store and may coexist. A coordinator may cover several stores. Administrative roles carry no agent permission. Category is optional and historical tickets keep their catalog identifier and recorded label. Accept with direct URL, privilege escalation, existing identity, revocation and cross-organization tests. Service stations and any additional staff delegation remain pending. |
| 7. Optional intervention details and follow-up (#6, #13) | Optional capture at closing, organization field settings and own intervention history implemented for synthetic use. | Keep contact data and notes separate from the visit and its timestamps. Support closure without personal data (reason mandatory under current contract), both customer types, DNI/NIE for either type and CIF for Business. Verify authorized capture, pending follow-up filter, date updates and resolution, scoped search by visible customer identifiers and absence of personal values in PWA caches, operational snapshots, URLs and logs. A follow-up flag does not authorize contact. |
| 7a. Follow-up agenda (#89, #13) | Date picker, personal reminders, weekly personal and store views, and actionable follow-up validation implemented for synthetic use. | Require a usable phone or supported document number and a meaningful next-action note for pending follow-ups; name recommended, not required. Date required for calendar entries, optional for separately listed undated tasks. Ordinary closure without personal data remains valid; reason mandatory under the current contract. Enforce shared server-side eligibility across writes, lists, reminders and both agendas; account for hidden fields, existing incomplete tasks and privacy corrections without losing underlying visits or blocking rights. Personal follow-ups remain limited to the authorized final agent; store administrators see scoped counts. Complete targeted PostgreSQL/browser regressions and controller approval of purposes, channels and employee visibility before real use. Does not block the isolated synthetic technical pilot. |
| 8. Reports and authorized exports (#6, #13, #8) | Daily operational reports and personal exports of own closed visits implemented for synthetic use. | Count each closed visit once on its local closure date and each intervention on its local end date. Separate initial and post-rejoin wait. Apply authorized store and agent scopes. Personal export is available within existing visit visibility unless the superadministrator restricts it by organization, store or user. A higher restriction wins. Test spreadsheet safety, revocation and no change to consultation. The external integration format and real-data acceptance remain pending. |
| 9. Local diagnostics (#16, #7, #13) | Opt-in queue connection diagnostics implemented for synthetic instances. | Accept bounded technical events held in the visible page, manual preview and download, and continued queue operation when diagnostics fail. Any persistence, wider recording scope or external sharing requires a separate privacy decision. |
| 10. Acceptance and operation (#5, #6, #7, #8, #9, #10, #13, #14, #16) | Synthetic functional acceptance recorded for `d4b8de4`. Technical pilot, real-data and production acceptance pending. | Incremental tests and short operator/admin guidance; final PostgreSQL/browser role journeys, accessibility, load, privacy, restore/rollback and exact-candidate review. Complete real-data controls under #13 before real use, and obtain separate owner decisions for production and publication. |
