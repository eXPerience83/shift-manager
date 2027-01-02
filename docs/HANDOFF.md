# Development handoff — 2026-12-12

**DEMO 1 functional acceptance complete** on `fed5e576251c23bc47306de4d72ddc26398a9842` under the [owner decision in #14](https://github.com/eXPerience83/shift-manager/issues/14#issuecomment-7741220134). [#231](https://github.com/eXPerience83/shift-manager/pull/231) preserves the in-page draft when Finish is interrupted, confirms visit status before enabling manual retry, and prevents editing while the submission or status check is in progress. All five [post-merge workflows](https://github.com/eXPerience83/shift-manager/actions?query=sha%3Afed5e576251c23bc47306de4d72ddc26398a9842), six required jobs, [SARIF processing](https://github.com/eXPerience83/shift-manager/actions/runs/49583998234) and both authenticated [INF-01 profiles](https://github.com/eXPerience83/shift-manager/actions/runs/49584521853) passed on that exact commit.

The [final B07 report in #14](https://github.com/eXPerience83/shift-manager/issues/14#issuecomment-7741378731) records the synthetic evidence and the remaining physical Android/iPhone and manual accessibility checks, native 200% zoom, installed PWA update and external artifact admission. Image admission remains limited to private synthetic CI. Keep #7 and #14 open for the outstanding scope. INF-01 remains optional.

B01–B05 were integrated through #219 and #225–#228. B06, implemented in #191, passed identity regression on `15ce19d8fb73114c2c4749d3fd5663b05a270aae`, which also passed both synthetic restores. #230 added PostgreSQL concurrency and interrupted-response coverage. The [approved F13 contract](https://github.com/eXPerience83/shift-manager/issues/14#issuecomment-7735268548) keeps contact dates optional: a valid date schedules or reschedules, clearing it removes the appointment and leaves the follow-up pending, and invalid dates are rejected.

B01 landed in `5385bafbfd192dae11279485fd4ec30aa4d80eaf` via [#219](https://github.com/eXPerience83/shift-manager/pull/219). The [authenticated candidate run](https://github.com/eXPerience83/shift-manager/actions/runs/49362658143) passed focus, transfer, landscape logout at 667 × 375, MFA, PWA recovery and HTTPS trust checks. The optional [INF-01 workflow](https://github.com/eXPerience83/shift-manager/issues/222) is available for later blocks. Record successful exact-SHA runs and retain the workflow as optional pending its promotion criteria. [#7](https://github.com/eXPerience83/shift-manager/issues/7) tracks B01 evidence and the remaining Block B work. Physical acceptance remains pending.

## Current checkpoint — 2027-01-02 (C03 integrated, paused before C05)

The [December 31 decisions](ARCHITECTURE.md#demo-2-product-decisions--2026-12-31) and [report contract](ARCHITECTURE.md#report-mfa-and-csv) supersede earlier proposals. The [resumption record](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8266841946) identifies the original branches. The [inbox](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8260044473) landed in #311 at `d5980faa9cde3d5411676784a126a95821a5ffcb`. [Names and public identity](https://github.com/eXPerience83/shift-manager/issues/110#issuecomment-8262807754) landed in #312 at `1b184fab7aaa23ba99781174cb883ee66ee936bf`. [Store continuity](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8266591041) landed in #313 at `a528d2f81c1e71897483f672f537b0bbcca05c10`. P11 remains conditional.

[#314](https://github.com/eXPerience83/shift-manager/issues/13#issuecomment-8280898225) aligned the product contracts. [#315](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8282027284) integrated assignment and planned moves. [#316](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8283143153) integrated store role filtering. [#317](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8285756343) landed at `5fa807398ba4d58841f2f1c665c1bf2c64442046` with territory authority and protected recovery v3. [#318](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8289408503) landed at `257c576700bcedb36284bbd3f21337c5dec1a978` with scoped territorial management. [#319](https://github.com/eXPerience83/shift-manager/pull/319) separates operational tasks from report history and rechecks session and scope at delivery. [#320](https://github.com/eXPerience83/shift-manager/issues/8#issuecomment-8295333300) integrated report proof, migration 0019 and recovery v4. [#321](https://github.com/eXPerience83/shift-manager/pull/321) covers login policy, report-only enrollment, migrations 0020 and 0021 and recovery v6. [#322](https://github.com/eXPerience83/shift-manager/issues/108#issuecomment-8300735115) integrated C03 at `a861a19573d419c32d609242fb3fc9fc6c29d24c`. [#323](https://github.com/eXPerience83/shift-manager/pull/323) covers the rollback guard for login policy history. The [pause record](https://github.com/eXPerience83/shift-manager/issues/14#issuecomment-8301265940) lists the prepared commits and the next verification steps. Resume with C05.1 under #117 and #13. Keep the remaining changes separate through C11. Use the [synthetic evidence](https://github.com/eXPerience83/shift-manager/issues/14#issuecomment-8281013965) and [physical checklist](https://github.com/eXPerience83/shift-manager/issues/14#issuecomment-8283106856) for C11. Require independent review before integration. Follow the [current sequence](ROADMAP.md) and [acceptance criteria](EXECUTION_PLAN.md). Product approval leaves physical acceptance, distribution and deployment separate.

[#288](https://github.com/eXPerience83/shift-manager/pull/288) landed at `e3ceca18a30194b157439880b1eacff1472f4de9`. The [synthetic comparison](https://github.com/eXPerience83/shift-manager/issues/140#issuecomment-8222120639) records an additional 80.77 CSS px without focus and 123.77 CSS px with name focus at 390 × 844. The keyboard check preserved focus and selection across the desktop breakpoint. Physical acceptance, virtual keyboard, insets, native zoom and installed PWA updates remain open in #7 and #14.

[#289](https://github.com/eXPerience83/shift-manager/pull/289) added the Spanish catalog check at `1c7accd96199d614bd0ca65cfab80f9fcecfad4b`. The [post-merge checks](https://github.com/eXPerience83/shift-manager/issues/7#issuecomment-8224048504) passed.

[C01a](https://github.com/eXPerience83/shift-manager/pull/290) landed at `85594cdf6ca5367ebe1c8f51547ed188d0c4940c`. Dependent field visibility includes partial rectification of a document type. [C01b/c](https://github.com/eXPerience83/shift-manager/issues/13#issuecomment-8234144526) landed in #292 at `564aa6bd180b2c66fce43f9a1f1876318a9295a3`. The shared policy covers history, agenda and counts. Direct requests by coordinators and store administrators are tested with visible and hidden fields. All five push workflows and SARIF passed.

[N01](https://github.com/eXPerience83/shift-manager/pull/291) landed at `8b94b1e469e56ed414556b3184053965a0e7de59`. The [independent review](https://github.com/eXPerience83/shift-manager/pull/291#issuecomment-8230784217) covers queued and immediate creation, replay scope, session expiry, concurrency and migration 0011. The integrated tree matches the reviewed candidate. [#295](https://github.com/eXPerience83/shift-manager/pull/295) landed at `ebea508ea408db821fdd90ec4206cf8f07802e6e`. Both isolated restores preserved the populated operation and a single waiting ticket after replay. The [specialist review](https://github.com/eXPerience83/shift-manager/pull/295#issuecomment-8239831040) covers the fixture hash, session revocation and authenticated queue count. Revalidate each PR and dependent slice against current main. C09 retains P09–P11.

[C02](https://github.com/eXPerience83/shift-manager/issues/140#issuecomment-8228099343) includes the [administrative catalog](https://github.com/eXPerience83/shift-manager/pull/296) integrated at `1ff285df67632b46d7b794deeeef072a2a31f895`. [Manual selection and history](https://github.com/eXPerience83/shift-manager/pull/299) landed at `08cd9cb637f9327ad968aad866a23f69386f7849`. The [candidate checks](https://github.com/eXPerience83/shift-manager/pull/299#issuecomment-8242574074) cover legacy labels and corrected exports without a catalog. The [independent review](https://github.com/eXPerience83/shift-manager/pull/299#issuecomment-8243724175) covers migration 0013, rights, privacy and two isolated restores. [C04 search](https://github.com/eXPerience83/shift-manager/issues/111#issuecomment-8227762529), [compact controls](https://github.com/eXPerience83/shift-manager/issues/111#issuecomment-8228001348) and [filter navigation](https://github.com/eXPerience83/shift-manager/issues/111#issuecomment-8229820000) were tested on the C01b candidate and [rechecked with C02](https://github.com/eXPerience83/shift-manager/issues/111#issuecomment-8241640043). [#301](https://github.com/eXPerience83/shift-manager/pull/301) landed at `a35347a694f5bebca729dd8f83f96af7767455de`. The [privacy review](https://github.com/eXPerience83/shift-manager/pull/301#issuecomment-8247328214) covers the edited agenda date, authorized search and POST context. The [policy regression](https://github.com/eXPerience83/shift-manager/issues/111#issuecomment-8244103725) covers visibility and retention changes during reads. The [search failure tests](https://github.com/eXPerience83/shift-manager/issues/111#issuecomment-8243021579) exercise the privacy boundary in diagnostic reports. The [carrier restore trial](https://github.com/eXPerience83/shift-manager/issues/140#issuecomment-8232982489) and the [document search matrix](https://github.com/eXPerience83/shift-manager/issues/111#issuecomment-8232871442) are separate preflight evidence. Revalidate each branch on current main before review. Keep personal search separate from the store count view. Recheck access, field visibility and retention before matches or counts.

[#303](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8248680390) landed at `752357cf284932ef0d4960d074dd363d4cbf7092`. Mobile administration now separates names from reassignment actions. The [local filter check](https://github.com/eXPerience83/shift-manager/pull/303#issuecomment-8248608042) observed zero network requests while filtering the authorized store, staff and assignment lists. The [withdrawal trial](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8241901168) found a pending task without an authorized resolver. The [approved continuity contract](ARCHITECTURE.md#c072--store-continuity) governs C07.2. [#305](https://github.com/eXPerience83/shift-manager/pull/305) landed at `15efc061d33a5730204e912d137809b35bc62334`. The [security review](https://github.com/eXPerience83/shift-manager/pull/305#issuecomment-8249951098) covers invitation forms, MFA, recovery and former-store denial. The [browser run](https://github.com/eXPerience83/shift-manager/pull/305#issuecomment-8248702087) verified issuance and keyboard exchange, then rejected missing MFA. Django tests cover successful enrollment and recovery. [C03.1](https://github.com/eXPerience83/shift-manager/issues/108#issuecomment-8228487628) reconciles transfer totals on a synthetic candidate. [#300](https://github.com/eXPerience83/shift-manager/pull/300) landed at `75045d118e4f8857e37acf2d380901ead68efe66`. The [authorization review](https://github.com/eXPerience83/shift-manager/pull/300#issuecomment-8244883033) covers the loss of store totals when the user retains agent access. The [CSV label trial](https://github.com/eXPerience83/shift-manager/issues/108#issuecomment-8251825757) compares the visible detail with the exported codes. The owner selected localized display values. The [MFA design review](https://github.com/eXPerience83/shift-manager/issues/8#issuecomment-8247550219) identifies the shared detail and legacy resolution boundaries. Policy acceptance remains a prerequisite for accepting reports. P07 and P08 are resolved.

[#294](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8237084707) landed at `3f23e905c74d395ebc539d0cc7b238e49136b11c`. The private audit captures installed binaries, asset inputs, SBOMs and JIT hashes. Full JIT coverage requires comparison with the exact package. [#307](https://github.com/eXPerience83/shift-manager/issues/14#issuecomment-8251673193) landed at `c4265c9698c545a5728609f1ff86cc28cfad36aa`. It exercises a ticket replay, focus geometry and carrier history in the existing browser profiles. Physical and installed PWA acceptance remain pending. The [user guide](USER_GUIDE.md) covers creation retries, carrier choices and personal search. The [combined trial](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8234387895) verified the changed asset inputs and 11 administrative captures.

[#308](https://github.com/eXPerience83/shift-manager/issues/145#issuecomment-8252673052) landed at `f4ac5de879e2b93f8659deab7d68bbc00e96db85`. Four synthetic terminal cases cover noninteractive input and output, cancellation, factor replacement and one-use recovery. QR and two-step replacement remain design questions. [#309](https://github.com/eXPerience83/shift-manager/pull/309#issuecomment-8256894357) landed at `4418fa17a2b2e8f5d71348ea858f00b0cfd16147` with the recovery and privacy documentation reviewed.

The [licensing assessment](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8219447675) and [installed binary measurements](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8223507632) cover private CI. The [PostgreSQL candidate](https://github.com/eXPerience83/shift-manager/pull/283#issuecomment-8224122587) has a separate measurement, including a [successor JIT comparison](https://github.com/eXPerience83/shift-manager/pull/283#issuecomment-8229324711) on an auxiliary capture branch. [#283](https://github.com/eXPerience83/shift-manager/issues/3#issuecomment-8247832152) landed at `d9dbf750d290513f10c962a85fc19b0775c52109`. [#304](https://github.com/eXPerience83/shift-manager/issues/3#issuecomment-8254049025) landed at `b7a1d4efc5ffc78b563ca99e7a4caff7a4850a3f` and checks parity during Bootstrap. The [three pins](https://github.com/eXPerience83/shift-manager/pull/283#issuecomment-8247769064) match. Private CI checked startup, migration, encrypted backup and two restores. The [initialization analysis](https://github.com/eXPerience83/shift-manager/pull/283#issuecomment-8232632052) excludes WAL recovery. Further licensing work and Docker publication policy changes await a validated infrastructure pilot. [Psycopg substitution](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8223741759) used an isolated interpreter and a synthetic database. The [PGDG client](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8227722387), [JIT](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8227833608), [inherited pip](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8227513839) and [cryptography materials](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8232549520) have separate evidence. The [App libpq and DB startup scripts](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8232640209) have distinct source and notice records. Reuse it only for matching identities. Distribution remains blocked by [security findings](https://github.com/eXPerience83/shift-manager/issues/171#issuecomment-8241365354), source coverage and unresolved rights, replacement and relinking decisions. The Debian comparison records 47 exact catalog entries and a 116-pair delta. The [sqv subset](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8229530139) accounts for 60 of those pairs. The [browser asset receipt](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8229690809) verifies the packaged inputs and notices on the private candidate. The [gosu comparison](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8241666954) covers both module archives and six notices. The [PGDG extension](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8241775504) and [link checks](https://github.com/eXPerience83/shift-manager/issues/9#issuecomment-8242745065) account for SQL, libraries, wrapper, configuration and a manual link covered by the inherited dpkg exclusion. Keep PGDG separate and the sqv reconstruction conditional. The [signed Debian index check](https://github.com/eXPerience83/shift-manager/issues/171#issuecomment-8243874439) found no newer matching version. D4 expired without renewal. The [#298 documentation run](https://github.com/eXPerience83/shift-manager/issues/248#issuecomment-8241526119) confirmed the lighter Bootstrap path while retaining container checks.

## Previous checkpoint — 2026-12-30 (U01a integrated)

U01a #261 was integrated at `183ca8672089a3c393d3f45fb23b13435a6f38fe` after the six candidate workflows, CodeRabbit approval and exact-head manual U01 smoke. [U01a closeout in #140](https://github.com/eXPerience83/shift-manager/issues/140#issuecomment-8011462735) records head/base, digest, measured occlusion and remaining diagnostic follow-up. Next U01b under #140/#7; no visual product correction or physical/PWA/native-zoom acceptance is implied. Follow the post-merge exact-SHA checks and current open maintenance PRs. [D4 expired on 2026-12-30 at 00:00 UTC](https://github.com/eXPerience83/shift-manager/issues/171#issuecomment-8204132168). Private synthetic CI retains its content checks and HIGH/CRITICAL reporting. Strict release admission remains blocked.

[owner review clarification in #1](https://github.com/eXPerience83/shift-manager/issues/1#issuecomment-8011466687) confirms ordinary independent review is CodeRabbit, or equivalent independent AI review if unavailable and no explicit CodeRabbit pass is required; no routine duplicate review, no skipped check treated as success, no change to technical/specialist/human gates or explicit merge authorization. Continue the owner-approved execution order below; refresh live issue and PR state at each handoff.

## Previous checkpoint — 2026-12-20 (owner-approved consolidated plan)

Reference main before documentary consolidation: [e8a692757b444f375fc0fcb36161560d39f8b173](https://github.com/eXPerience83/shift-manager/tree/e8a692757b444f375fc0fcb36161560d39f8b173). [#248 final evidence](https://github.com/eXPerience83/shift-manager/issues/248#issuecomment-7891204237) records all five push workflows green after #253. DEMO 1 functional acceptance remains complete; physical/native zoom/PWA acceptance and strict artifact admission remain open. #248 B06a/B06b CI optimization is separate from original B06 build identity: #252 and #253 integrated, full container security retained, measure actual Bootstrap-light savings in a natural eligible PR. #251 security maintenance integrated, strict release BLOCKED; exact private synthetic CI-only deferrals expire exclusively 2026-12-30 UTC (#171).

C07.1 presentation slices #238/#240/#243/#245/#246/#247/#249 are integrated; [grouped browser checklist](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-7863386850) is completed. Next: U01 remaining mobile action density (#7/#140). Use existing authenticated HTTPS Playwright infrastructure and targeted synthetic artifacts; no physical or runtime acceptance claimed for this planning revision. No new feature PR until U01 closes, except urgent independent safety work. Then follow the owner-approved [current order](ROADMAP.md#current-execution-order--2026-12-20-owner-approved), including expedited C09 and the P1 E01-MFA design/implementation coordinated with C03. C07.3 remains a conditional design gate; no permissions expanded.

Existing #142/#107 own the separate immutable-image and isolated interactive test/staging feasibility study. Do not publish, deploy, start an external environment or use real data without exact artifact admission and explicit approval. #221 closed as superseded. See [#150](https://github.com/eXPerience83/shift-manager/issues/150#issuecomment-8072222262) for the evidence and remaining native update checks. The owner approved this planning consolidation only; each implementation and release still requires its applicable gate.

## DEMO 2 checkpoint — 2026-12-17 (historical)

Main `39df89661e57de450f76272cb325ff5e976d929f`: #238 duplicate staff destination, #242 scoped synthetic-CI security maintenance, #239 contact-date focus spacing, #240 roster autofocus and #243 store-first organization settings integrated. #239 six exact-head checks and geometry at 390/1440 passed; #242 strict release remains blocked and exception expiry 2026-12-30 unchanged. #240 merged at `54defccdfa763124f3f345fa69f490995483a278` and #243 at `39df89661e57de450f76272cb325ff5e976d929f`; each five exact-head workflows green and CodeRabbit full review approved before integration. #243 Bootstrap: 359 tests and 62 subtests passed. Physical/visual acceptance remains open. U01 mobile action density remains open. Next C07.1 roster-first and concise visual actions within existing authorization. Owner requested organization-wide appearance, configurable territories and scoped user management; proposed C07.3 is a separate design gate, not implemented or assumed approved for DEMO 2. See #109, #7 and #110. Deployment/artifact study stays #142/#107. No release, startup or permission changes.

## DEMO 2 usability and administration checkpoint — 2026-12-16 (historical)

The owner requested generic responsive refinements and simpler internal store/user menus after DEMO 1. Representative synthetic captures and current shared templates were reviewed; the active-service action area and agenda/filter density are candidate usability improvements, not a failed DEMO 1 functional contract. Code inspection confirms duplicate staff destinations and a flat organization settings action row; detailed internal administration captures and generic browser reproduction are still required.

Original December 16 sequence: U01 mobile service layout, C07.1 administrative navigation/structure, then the C product sequence with C07.2 lifecycle retained. Superseded by the December 20 [current order](ROADMAP.md). Fold calendar/filter compactness into C04, report density into C03/C08, and brand geometry into C09. See [visual refinements](UI_UX.md#refinamiento-demostración-2--2026-12-16) and [assignment criteria](EXECUTION_PLAN.md). Keep #7, #140, #109, #111, #108, #110 and #14 as owners; do not open duplicate feature issues. Reproduce each slice in the generic product with synthetic fixtures and existing browser infrastructure; no full visual matrix yet. Proposed layouts are not implemented or independently accepted by this planning record. Do not change authorization, data policy, deployment or licensing gates.

## Immediate roadmap checkpoint

The A01 starting point was `9b6cfc8cd057f5ccd5c426de4d3a48bbf6457fb9`
([A01 #186](https://github.com/eXPerience83/shift-manager/pull/186)).
P00 #189, S01 #184 and W01 #174 were already integrated. A01's reviewed
candidate was `a0024eb62aefea324a55dd8d3e9d2a7fa6325111`. Its four technical
workflows passed, including 245 tests, 62 subtests and two synthetic restores.
[CodeRabbit approved it](https://github.com/eXPerience83/shift-manager/pull/186#pullrequestreview-6311789357).
The [independent AI-assisted review](https://github.com/eXPerience83/shift-manager/pull/186#issuecomment-7647743958)
and [isolated PostgreSQL run](https://github.com/eXPerience83/shift-manager/actions/runs/48950017702)
record migration preflight, rollback, index validation and races in both
orders and repeated independent connections. Historical conflict resolution,
operational upgrade timing and authenticated HTTPS and physical acceptance
remain separate from source integration.

[A02 #192](https://github.com/eXPerience83/shift-manager/pull/192) integrated
at `f306cfcc50ac8e274607543d6d2f757c87e5fa0a`. Its PostgreSQL regression
confirmed the administrative grant race and verifies transfer and grant
serialization. The owner resolved P03 and P04 for A03. The final P04 decision
includes foreign documents and international telephone numbering. See
[the contracts](ARCHITECTURE.md) for these decisions.
[B06 #191](https://github.com/eXPerience83/shift-manager/pull/191) integrated
at `a89704d7a39e6da9e71c5f2e6c8508edf5547a5d`. The reviewed candidate
`906cdc09f380fd7cb3023cfe5859888e6155505a` passed four technical workflows and
[CodeRabbit](https://github.com/eXPerience83/shift-manager/pull/191#pullrequestreview-6312317734).
The [independent review](https://github.com/eXPerience83/shift-manager/pull/191#issuecomment-7648483806)
covers the build metadata boundary. The equivalent rebase and checked running
container are recorded in the PR. Check the live PRs and
[assignments](EXECUTION_PLAN.md) for current gates and exact evidence.

A03.1 and A03.2 integrated through
[#193](https://github.com/eXPerience83/shift-manager/pull/193) at
`8d8c780e563c9b019f8720d8afd16f790efccf14` and
[#194](https://github.com/eXPerience83/shift-manager/pull/194) at
`c85ddafa28ddce7e41b0b034ff342516563645c3`. Both passed four technical
checks, independent AI-assisted technical review and CodeRabbit on their
integration candidates. The category safeguard and unified required-reason
completion preserve the P03 visibility contract. The P04 validation slice is
integrated through [#195](https://github.com/eXPerience83/shift-manager/pull/195)
at `91f58ed406c4652731d5d7922a125ff7778e3fde`. Candidate
`1b2799e82facbe7d41494e70efd9bb343582cce1` passed the four technical checks
and [incremental CodeRabbit review](https://github.com/eXPerience83/shift-manager/pull/195#pullrequestreview-6313701037).

[A06 #196](https://github.com/eXPerience83/shift-manager/pull/196) integrated at
`7ec675a312481b2033b1d9c9e618db814224d4de`. Candidate
`ee9898eadbe2e99cd79d4f13ed45cec5a3d21d1c` passed the four technical checks
and [incremental CodeRabbit review](https://github.com/eXPerience83/shift-manager/pull/196#pullrequestreview-6314439254).
PostgreSQL covers FIFO and categorized walk-in concurrency, category withdrawal
and preservation of origin on migration. Authenticated HTTPS browser smoke and
physical device acceptance remain tracked in #14.

A04.1 and A04.2 integrated through
[#198](https://github.com/eXPerience83/shift-manager/pull/198) at
`86a1d30cf121dd78ee1a2d1a16f8ff9280bb5fbb` against `7ec675a312481b2033b1d9c9e618db814224d4de`.
Candidate `80d8cf35b867bcd307baedb8ddf78cee1c53f560` passed Bootstrap (322 tests,
62 subtests), Container validation, SAST, Python audit and
[CodeRabbit](https://github.com/eXPerience83/shift-manager/pull/198#pullrequestreview-6315181394).
Independent review verified that current MFA and the journal are checked under
the reassignment locks. The four equivalent fixture patches and their original
evidence remain in [#197](https://github.com/eXPerience83/shift-manager/pull/197),
closed as superseded. #109 remains open for its remaining work and acceptance.

[A05 #199](https://github.com/eXPerience83/shift-manager/pull/199) integrated at
`1d079bb2ea42f6a4e604b4eb1e58ce4392e28ebc` against `86a1d30cf121dd78ee1a2d1a16f8ff9280bb5fbb`.
Candidate `89183055856a254bc6de0941012f524f31ad4d6a` passed Bootstrap, Container
validation, SAST, Python audit and
[CodeRabbit](https://github.com/eXPerience83/shift-manager/pull/199#pullrequestreview-6315912004).
The three functional commits were equivalent on rebase and the follow-up added
one second-tab isolation assertion. No personal draft storage was added.
Authenticated HTTPS browser smoke and physical device acceptance remain in #14.

T01/T02 maintenance in [#201](https://github.com/eXPerience83/shift-manager/pull/201)
integrated at `2faa4abd2fe6bf1f37d459ace7d999859f187943`. Hosted run evidence
in [#3](https://github.com/eXPerience83/shift-manager/issues/3#issuecomment-7662930795)
shows both uv pins regenerated together in #178. [Weekly Renovate maintenance](PYTHON_DEPENDENCIES.md#weekly-renovate-maintenance)
and the [GHCR maturity procedure](PYTHON_DEPENDENCIES.md#ghcr-maturity-before-squash)
define the operating policy. Check the first hosted weekly run for creation,
lock maintenance, stale-branch behavior and the separate alert path. Check
live HEAD and exact artifact evidence rather than reusing past candidates.
[#185](https://github.com/eXPerience83/shift-manager/pull/185) integrated
Renovate 45.31.0 at `58e3175273c0bdd327727f412b4f20a4faac0781`.
[#178](https://github.com/eXPerience83/shift-manager/pull/178) integrated
uv 0.13.15 at `7128490adc3f830ca7005fa7e047e13e7206bdf7` after exact
image admission in #203. Both PRs record the owner's one-run age-only
exception and passed applicable technical checks. The ordinary 72-hour
policy continues. The owner integrated the Python 3.15.3 runner pins in
[#190](https://github.com/eXPerience83/shift-manager/pull/190) at `381fcb3` and
the Renovate 45.32.1 validator in [#206](https://github.com/eXPerience83/shift-manager/pull/206)
at `5815f39`. [#205](https://github.com/eXPerience83/shift-manager/pull/205)
then aligned both OCI pins, integrating at `67ef74fdc9ee0b39b25d645fdd94d02801f2a4f0`.
It records the explicit artifact-specific age exception and the full audited
Dockerfile admission. [#204](https://github.com/eXPerience83/shift-manager/pull/204)
was closed as evidence-only. Distribution obligations remain in
[#9](https://github.com/eXPerience83/shift-manager/issues/9).

## Historical P00 input

P00 documentary checkpoint. Main cf866f22f99a049bebfb0be4163bb0b18cf8bbd3 passed CI, Container validation and Python audit. The table records the input to this revision. Use the live #189 head, checks and review record for the resulting commit. Branch docs/ordered-execution-handoff-20261211. Owner approved planning and documentary application only.

| PR | Input head | Base | Hosted status and next gate |
|---|---|---|---|
| [#189](https://github.com/eXPerience83/shift-manager/pull/189) | 61c670531a01dde1ab031c16c0aeb5acdbff89ed | cf866f22f99a049bebfb0be4163bb0b18cf8bbd3 | Three passed at input. Draft P00, refresh after push. |
| [#186](https://github.com/eXPerience83/shift-manager/pull/186) | ce27da0f5e1394b0c9da53f0e2b42716be9f462a | dd33fdea4851140a87e360fb497f9e57b54b424e | Bootstrap failed, three passed. Draft A01. |
| [#185](https://github.com/eXPerience83/shift-manager/pull/185) | e19fa7fefc954cdb07282086a26979ad42983bc1 | cf866f22f99a049bebfb0be4163bb0b18cf8bbd3 | Four passed, CodeRabbit skipped. T02 maturity pending. |
| [#184](https://github.com/eXPerience83/shift-manager/pull/184) | f3d4f9e8f25d4902fe68e28f8a4b0a2c6864043d | d3c2aa2e71c51df634ff303c35a3b7e5a483e855 | Four passed. Draft S01, independent security review pending. |
| [#178](https://github.com/eXPerience83/shift-manager/pull/178) | 68d646f24a3ae84fe3301c038c248dcaf960b271 | cf866f22f99a049bebfb0be4163bb0b18cf8bbd3 | Bootstrap and Container failed, Python passed. CodeRabbit skipped. T01 parity blocked. |
| [#174](https://github.com/eXPerience83/shift-manager/pull/174) | 4481445e581c282e4df8260707740863637fd3a6 | d3c2aa2e71c51df634ff303c35a3b7e5a483e855 | Four passed and CodeRabbit success. W01 stale base, upgrade and rollback pending. |

[Bootstrap run 48829870844](https://github.com/eXPerience83/shift-manager/actions/runs/48829870844/job/150141046756) recorded 240 passes, 62 passing subtests and two failures. test_single_active_agent_migration_preserves_conflicting_visits hits accounts_organization.agent_mfa_required before restoration protection. test_postgresql_prevents_same_agent_claiming_distinct_tickets[True] observed two successes. A leaked queue.0007 state remains a hypothesis. Follow A01 diagnostic order before attributing cause.

#178 proposes uv 0.13.14 at sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8. Recheck both discovered references and any later evidence before eligibility, earliest 2026-12-13 15:16:26 UTC. #185 now proposes [45.30.2](https://github.com/renovatebot/renovate/releases/tag/45.30.2), released 2026-12-11 20:45:39 UTC. GHCR sha256:7215aa08c5882b90594b9925917f2e602139596b09c519674b35b3fd7749a1e7 created 20:46:02 UTC. Earliest conservative review after 72 hours is 2026-12-14 20:46:02 UTC. Recompute on any artifact change.

Integrated references include #187/#188 identity and owner decisions, #183 architecture proposal, #181 languages, #131 one-use activation, #136 authenticated password change, #167 note limit, #165 Python evidence, #179 uv parity, #170 glibc, #156/#160/#163 license evolution and #139/#158/#153 evidence. Integration does not establish operational acceptance.

## Open owners

| Issue | Scope | Direct assignments |
|---|---|---|
| [#140](https://github.com/eXPerience83/shift-manager/issues/140) | Single active service, immediate editable form and required-reason completion | P00, A01, A02, A03, A05, B03, C02 |
| [#109](https://github.com/eXPerience83/shift-manager/issues/109) | Single agent location and secure staff administration lifecycle | P00, A04, C07 |
| [#117](https://github.com/eXPerience83/shift-manager/issues/117) | Single categorized ticket creation and authorized immediate service | P00, A06, B02, C05 |
| [#7](https://github.com/eXPerience83/shift-manager/issues/7) | Responsive operational UI, navigation, accessibility and PWA | P00, W01, B01, B02, B03, B04, B05, B06, B07, C10 |
| [#110](https://github.com/eXPerience83/shift-manager/issues/110) | Configurable application identity and installation assets | C09, D03 |
| [#111](https://github.com/eXPerience83/shift-manager/issues/111) | Agenda, pending follow-ups, authorized search and standalone tasks | B04, C04, C06, D01, D02, F08 |
| [#108](https://github.com/eXPerience83/shift-manager/issues/108) | Personal reporting, history, operational metrics and authorized exports | A06, B04, C03, C08, D05, F03 |
| [#143](https://github.com/eXPerience83/shift-manager/issues/143) | Configurable professional profiles and historical reporting | F01 |
| [#177](https://github.com/eXPerience83/shift-manager/issues/177) | Additional complete and reviewed regional language catalogs | F02 |
| [#8](https://github.com/eXPerience83/shift-manager/issues/8) | Authentication, MFA, session limits and protected recovery | S01, A02, A04, E01 |
| [#13](https://github.com/eXPerience83/shift-manager/issues/13) | Privacy lifecycle, effective visibility and data subject rights | A03, A05, C01, C05, C06, E03 |
| [#145](https://github.com/eXPerience83/shift-manager/issues/145) | Verified MFA enrollment, QR lifecycle and safe recovery | E01 |
| [#146](https://github.com/eXPerience83/shift-manager/issues/146) | Verified professional email and secure password recovery | E02 |
| [#10](https://github.com/eXPerience83/shift-manager/issues/10) | Opengrep coverage and controlled SARIF reporting | E04 |
| [#16](https://github.com/eXPerience83/shift-manager/issues/16) | Bounded local diagnostics and physical acceptance | E08 |
| [#14](https://github.com/eXPerience83/shift-manager/issues/14) | Integrated synthetic pilot, browser and physical acceptance | A04, B07, C11, E08 |
| [#107](https://github.com/eXPerience83/shift-manager/issues/107) | Definitive server installation, hardening and production acceptance | E10, E11, F09 |
| [#141](https://github.com/eXPerience83/shift-manager/issues/141) | PostgreSQL growth, maintenance and backup measurements | E06 |
| [#142](https://github.com/eXPerience83/shift-manager/issues/142) | Version provenance, isolated staging, backups and recovery | B06, C10, D01, D03, E07, E11, F10 |
| [#148](https://github.com/eXPerience83/shift-manager/issues/148) | Measured performance, simplicity and code quality review | E05 |
| [#1](https://github.com/eXPerience83/shift-manager/issues/1) | Foundation and governance acceptance | E10 |
| [#3](https://github.com/eXPerience83/shift-manager/issues/3) | Native Renovate maturity and coherent dependency updates | T01, T02 |
| [#9](https://github.com/eXPerience83/shift-manager/issues/9) | Artifact admission, first-party rights and third-party obligations | C10, E09 |
| [#19](https://github.com/eXPerience83/shift-manager/issues/19) | Dependency Dashboard | Renovate only |
| [#150](https://github.com/eXPerience83/shift-manager/issues/150) | Validate native Renovate Python license-evidence refresh | E09 |
| [#171](https://github.com/eXPerience83/shift-manager/issues/171) | Debian security update discovery and repository index coverage | E09 |
| [#144](https://github.com/eXPerience83/shift-manager/issues/144) | Optional SMTP transport, transactional mail and weekly reports | D04, D05 |
| [#118](https://github.com/eXPerience83/shift-manager/issues/118) | Optional professional contact and review QR shortcuts | F04 |
| [#112](https://github.com/eXPerience83/shift-manager/issues/112) | External queue displays and customer self-ticketing | F05, F06 |
| [#12](https://github.com/eXPerience83/shift-manager/issues/12) | Secure external appointment feasibility | F07, F08 |

## Findings and additional risks

Validate against the relevant branch before closing. A risk or regression target requires evidence. #186 findings concern that PR.

| ID | Classification | Finding or check | Owners | Assignment |
|---|---|---|---|---|
| AST-01 | Confirmed at baseline | Migration fixture changes schema before cleanup is guaranteed | #140 | A01 |
| AST-02 | Confirmed at baseline | Recorded category missing from initial selector | #140 | A03 |
| AST-03 | Confirmed at baseline | Recipient factor requirement independent of effective policy | #140/#8 | A02 |
| AST-04 | Confirmed at baseline | seed_pilot assigns one agent to multiple locations | #109/#14 | A04 |
| AST-05 | Confirmed at baseline | Load profile uses a multi-store session and direct completion | #14 | A04/E08 |
| AST-06 | Regression check | Check tablet category wrapping for one-character lines | #7 | B02 |
| AST-07 | Confirmed at baseline | Incorrect pending view title | #111 | B04 |
| AST-08 | Confirmed at baseline | Pending view export targets closures by date | #108 | B04/C03 |
| AST-09 | Confirmed at baseline | Wait after absence uses original arrival | #117/#108 | A06 |
| AST-10 | Risk | Unowned follow-ups after reassignment | #109/#111 | A04 |
| AST-11 | Risk | Last usable category could be disabled | #140 | A03 |
| AST-12 | Confirmed at baseline | Configured maximum exceeds global cookie lifetime | #8 | E01 |
| AST-13 | Risk | Password change with optional commercial MFA | #145/#146 | E01/E02 |
| AST-14 | Risk | Stale follow-up counts outside refreshed fragment | #111 | B04 |
| AST-15 | Confirmed at baseline | Application name scattered across surfaces | #110 | B06/C09 |
| AST-16 | Risk | Scripts may assume appearance selectors exist | #7/#110 | B05 |
| AST-17 | Risk | Frequent reads may lock locations | #148 | E05 |
| AST-18 | Risk | CSV internal values may diverge from translated labels | #108/#7 | C03 |
| AST-19 | Confirmed at baseline | Generic MFA message at agent creation | #109 | C07 |
| AST-20 | Confirmed at baseline | Historical licensing counts differ across evidence revisions | #9 | E09 |
| AST-21 | Risk | Session loss during active service | #109/#140 | A04/A05 |
| AST-22 | Risk | Filtered agenda return may lose context | #111 | B04/C04 |
| AST-23 | Risk | Administrative navigation varies with view context | #7 | B01 |
| AST-24 | Risk | Scattered lifecycle and access decisions | #13 | C01 |
| AST-25 | Confirmed at baseline | #186 accepts empty and journal-free direct completion | #140 | A03 |

| Risk | Mitigation |
|---|---|
| P00-D1 | Ambiguous out_of_order · A06 explicit origin |
| P00-D2 | Default category skews metrics · A06 require choice |
| P00-D3 | Catalog changes during editing · A03/A06 revalidate |
| P00-D4 | Partial immediate visit · A06 rollback test |
| P00-D5 | Orphan arrival name · C05 expiry and disposition |
| P00-D6 | Hidden data inference · C01 restrict before matching |
| P00-D7 | Stranded tasks · D02 authorized resolution writes |

## Shared sources and admission

Shared source coordination, 2026-12-12. Python 20261208 corresponding-source publication and public verification are recorded. The existing Berkeley DB payload was reused. Sources #29/#30 and Remote Dev Containers #475/#476 are merged. Event-driven recovery has real evidence and the catalog propagation correction is integrated. Preserve outstanding historical Chromium/FFmpeg work, retention review under Sources #25, Debian manual publication review under Sources #20 and cross-project policy consolidation.

Shift Manager uses Debian-based reviewed images. Reuse the shared archive, provenance model and verified procedures where applicable. Validate exact Debian source identities, notices, build relationships and distribution obligations independently. Retain the existing #153 platform evidence and #165 Python candidate-evidence process. Defer broad additional automation until the shared approach stabilizes while preserving existing admission checks, urgent security fixes and actual distribution obligations.

| Reference | State | Context |
|---|---|---|
| [Remote Dev #53](https://github.com/eXPerience83/remote-dev-containers/issues/53) | Open | Shared review |
| [Remote Dev #453](https://github.com/eXPerience83/remote-dev-containers/issues/453) | Open | Observe natural recovery after integration |
| [Remote Dev #462](https://github.com/eXPerience83/remote-dev-containers/issues/462) | Open | Stabilization |
| [Remote Dev #269](https://github.com/eXPerience83/remote-dev-containers/issues/269) | Open | Evidence retention |
| [Remote Dev #475](https://github.com/eXPerience83/remote-dev-containers/pull/475) | Merged | Python/BDB instructions |
| [Remote Dev #476](https://github.com/eXPerience83/remote-dev-containers/pull/476) | Merged | Updated recovery catalog |
| [Sources #6](https://github.com/eXPerience83/third-party-sources/issues/6) | Open | Debian profile available |
| [Sources #20](https://github.com/eXPerience83/third-party-sources/pull/20) | Draft | Manual Debian publication pending |
| [Sources #25](https://github.com/eXPerience83/third-party-sources/issues/25) | Open | Retention pending |
| [Sources #29](https://github.com/eXPerience83/third-party-sources/pull/29) | Merged | Python manifests |
| [Sources #30](https://github.com/eXPerience83/third-party-sources/pull/30) | Merged | Catalog recovery |
| [eXPerience-DEV #13](https://github.com/eXPerience83/eXPerience-DEV/issues/13) | Open | Shared policy |
| [eXPerience-DEV #14](https://github.com/eXPerience83/eXPerience-DEV/pull/14) | Open | Documentation baseline pending |

[Container evidence 48879828809](https://github.com/eXPerience83/shift-manager/actions/runs/48879828809/job/150318161059) for the main SHA above recorded 113 deferred vulnerability matches across 19 CVEs including CVE-2026-6653 in database libxml2, 252 deferred license matches and zero blockers under the CI exception. Strict distribution **BLOCKED**. Reassess fixes, exact digests, scanner evidence and owner risk decisions before 2026-12-30 expiry. No automatic extension or carryover to other artifacts or startup. #150 real candidate and #171 repository discovery remain open.

Deduplicate by hash and check reachable tags and digests, shared consumers, actual last distribution, notices, recipient access, build and relinking duties. The proposed three-year period under Sources #25 is conditional. No automatic deletion by age or channel.

## Operations map

- [TEST_DEPLOYMENT.md](TEST_DEPLOYMENT.md) (#14): existing isolated Linux/Ubuntu preflight, SSH/console, Docker/Compose, ingress/TLS, audit/start, recovery and browser measurements. Keep pilot distinct from definitive production (#107).
- [CONTAINERS.md](CONTAINERS.md): local pinned build, accounts, synthetic role smoke; [ADMIN_GUIDE.md](ADMIN_GUIDE.md) and [USER_GUIDE.md](USER_GUIDE.md): existing operator guides, update changed journeys.
- [VISIT_PRIVACY.md](VISIT_PRIVACY.md) (#13/#184): retention, restricted rights, external privacy journal, protected startup/recovery; preserve independent key custody.
- [THIRD_PARTY.md](THIRD_PARTY.md), [IMAGE_AUDIT.md](IMAGE_AUDIT.md), [PYTHON_AUDIT.md](PYTHON_AUDIT.md), [PYTHON_DEPENDENCIES.md](PYTHON_DEPENDENCIES.md): existing exact evidence and admission. No real data or release implied.
- #107/#141/#142: consolidate definitive fresh-host install/config, firewall/SSH/least privilege, TLS/DNS, secrets external to Git, DB isolation, versioned updates and migrations, OS patch/restart separately, staging, encrypted off-host DB backup plus snapshot, privacy replay, fresh-host restore, tested compatible rollback, resource/capacity and alerting. Agree cadence/retention/RPO/RTO, no assumption or automatic deployment.

## Restart

Read [current order](ROADMAP.md), [contracts and pending gates](ARCHITECTURE.md), the relevant [assignment](EXECUTION_PLAN.md), [layouts](UI_UX.md) and owning issue. Reconcile live main, PR base/head, CI, comments and unresolved threads. Honor latest explicit owner decisions. Resolve conflicting documents in the same assignment. Record detailed evidence on the owning issue or PR and refresh this summary at block boundaries or before handover. Never include private data.

Use the latest owner authorization and the live dependency gates to select the next assignment. The owner retains all approval authority. The current role split follows the latest owner authorization.

- ASTRA handles architecture, contracts, complex design and specialist audits.
- SOL implements approved slices, prepares fixtures, runs tests and CI, performs the initial review, corrects verified findings and requests CodeRabbit when authorized and eligible.
- The designated coordinator verifies CI, branch protections and required reviews before owner-authorized guarded integration. Apply the independent review rule in AGENTS.md to each exact candidate.
- LUNA handles routine maintenance, documentation and bounded assignments.

Apply [AGENTS.md](../AGENTS.md) to review, CI and integration. The owner retains release and deployment authority.

### Block B design checkpoint — 2026-12-13 (historical)

`BLOCK_B_DESIGN_DECISIONS_APPROVED`: P01 compact operational panel, P02 generic green default and all nine additional visual decisions are approved in [UI_UX.md](UI_UX.md#dirección-visual-aprobada). P03–P06 remain resolved; P07–P17 remain at their existing gates. This design approval and its planning context remain historical; delivery state is recorded below.

### Block B delivery checkpoint — 2026-12-14

B01 #219 is integrated at `5385bafbfd192dae11279485fd4ec30aa4d80eaf`; B02 #225 is integrated in main at `275991cf84677db590c3e09c15aa4d97a81e88af`. The five post-merge workflows passed and main SARIF publication succeeded. INF-01 run [49403432752](https://github.com/eXPerience83/shift-manager/actions/runs/49403432752) passed both authenticated synthetic browser profiles on the exact B02 main SHA. INF-01 remains optional. These runs do not constitute physical acceptance or DEMO 1. B03 #226 landed at `0d443dd153742428e5fed64ce3747e8c64f00f72`. Its [five post-merge workflows](https://github.com/eXPerience83/shift-manager/actions?query=sha%3A0d443dd153742428e5fed64ce3747e8c64f00f72) passed, including [SARIF publication](https://github.com/eXPerience83/shift-manager/actions/runs/49474045929). [INF-01](https://github.com/eXPerience83/shift-manager/actions/runs/49476342966) passed the authenticated focus and transfer profiles on that exact SHA. B04 W-09–W-11 landed via [#227](https://github.com/eXPerience83/shift-manager/pull/227) at `21beb439be027d3cb0758b1582f511a6aa404641`. All five [post-merge workflows](https://github.com/eXPerience83/shift-manager/actions?query=sha%3A21beb439be027d3cb0758b1582f511a6aa404641) passed, including [SARIF publication](https://github.com/eXPerience83/shift-manager/actions/runs/49497353609). [INF-01](https://github.com/eXPerience83/shift-manager/actions/runs/49502932787) passed both authenticated profiles on that SHA. B05 is integrated through #228. B06 is integrated through #191 and was verified as regression-only on the DEMO 1 candidate. The final B07 functional checkpoint and its remaining physical and admission checks are recorded in #14. #7, #111, #108 and #140 stay open.

E04: #207 and #209–#215 integrated. At d25df90606ec1d939be02adafea38bd310fdccaf five push workflows passed. [#10 readback](https://github.com/eXPerience83/shift-manager/issues/10#issuecomment-7676908346) records six required main checks; observe the next ordinary PR. [#150 owner-supplied policy readback](https://github.com/eXPerience83/shift-manager/issues/150#issuecomment-7677399682) records the exact complementary event policies; actual native candidate execution and evidence remain pending. Clean SARIF ingestion is verified, nonempty alert lifecycle observationally pending. Keep CodeQL on hold; preserve maturity, licensing and artifact admission gates. No policy changes are part of this checkpoint.

Physical acceptance, representative capacity, recovery targets and production remain open.

```markdown
## Checkpoint — YYYY-MM-DD

### Reference
- Planning ID:
- Owning issue:
- Pull request:
- Current main SHA:
- Exact head SHA:
- Exact base SHA:
- Active branch:
- Artifact digest, where applicable:

### Decisions
- Approved:
- Superseded:
- Pending owner decision:

### Completed work
- Implemented:
- Integrated:
- Accepted:
- Documentation updated:

### Verification
- Local tests:
- PostgreSQL tests:
- Browser and physical tests:
- Hosted workflow run IDs:
- Independent reviewer:
- Review findings:
- Resolved threads:
- Remaining limitations:

### Risks and blockers
- Confirmed defects:
- Potential risks:
- Unverified hypotheses:
- Security and privacy implications:
- Migration and recovery compatibility:
- Admission and distribution status:

### Continuity
- Next authorized assignment:
- Dependencies:
- Active owner or agent:
- Required reference documents:
- Outstanding authorization:
```

### C07.1 acceptance and visual follow-up — 2026-12-22

C07.1 accepted 2026-12-22 on integrated main `11c7b3ac0f18e3e872a464fa554f6ca535da0c9b` (#259): five push workflows green, [admin run 50999841821](https://github.com/eXPerience83/shift-manager/actions/runs/50999841821) passed, 11 synthetic captures, ZIP SHA-256 `c24cac72cf255dbf589c301888918a7d3fbb05d9d2b63ad5aa01bf8951b2ea78`, owner visual acceptance. [Follow-up #109](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-7942346571). Physical devices, installed PWA and native zoom remain separate. Strict release admission remains blocked.

C07.2 visual follow-up: compact administrative mobile header, tidy selector footer, consistent navigation/action hierarchy, separate identity text from Reassign button, improve focus-outline spacing, and search only authorized stores/users (no new enumeration or grants). C07.3 targets DEMO 2 after independent design review. U01 remains active-service mobile density; capture representative before/after evidence using existing synthetic runner, no duplicate infrastructure.
