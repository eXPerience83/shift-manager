# Development handoff — 2026-12-11

This dated checkpoint is evidence, not a second roadmap. [ROADMAP.md](ROADMAP.md) governs priority, [ARCHITECTURE.md](ARCHITECTURE.md) design, and owning issues govern acceptance. Re-read GitHub on restart; never assume these SHAs or checks remain current. Update this checkpoint at integration boundaries and before a planned session handoff. Keep history in Git, avoid duplicate trackers, private references, credentials, actual customers/staff and deployment-specific information.

## Verified baseline and open PRs

Main cf866f22f99a049bebfb0be4163bb0b18cf8bbd3 after #188; push CI 48830105942, Container 48830105957, Python 48830105980 all success. #187 identity and #188 owner feedback integrated. #183 architecture proposal, #181 languages, #131 one-use account activation, #136 authenticated password change, #167 500-character notes (server/DB/counter), #165 evidence generation, #179 uv parity guard, #170 glibc security fix, #156/#160/#163 prospective PolyForm Noncommercial, #139/#158/#153 licensing/lock evidence integrated. Preserve earlier grants, scope and historical acceptance. No fresh physical acceptance, production approval or publication.

| PR | Exact head | Base at readback | Evidence and next action |
| --- | --- | --- | --- |
| #186 | ce27da0f5e1394b0c9da53f0e2b42716be9f462a | dd33fdea4851140a87e360fb497f9e57b54b424e | Draft; 48829870810 Container, 48829870813 SAST, 48829870837 Python green; 48829870844 Bootstrap red, job 150141046756, 240 passed/2 failed/62 subtests. See below. Reuse, don't duplicate. |
| #174 | 4481445e581c282e4df8260707740863637fd3a6 | d3c2aa2e71c51df634ff303c35a3b7e5a483e855 | 48793482492/460/489/463 green (CI/Container/SAST/Python respectively: full IDs 48793482492, 48793482460, 48793482489, 48793482463). CodeRabbit approved exact head 2026-12-11 13:41:40 UTC, no threads at previous check. Stale base, reconcile with #186 smoke delta; PWA upgrade/rollback acceptance outstanding. |
| #184 | f3d4f9e8f25d4902fe68e28f8a4b0a2c6864043d | d3c2aa2e71c51df634ff303c35a3b7e5a483e855 | Draft; CI 48793995022, Container 48793995021, SAST 48793995047, Python 48793995033 green; isolated encrypted restore step job 150014190399 passed. Independent security/compatibility review pending; preserve strictest archive/current/default session limits, v1 retry and rollback; refresh base. |
| #178 | 68d646f24a3ae84fe3301c038c248dcaf960b271 | cf866f22f99a049bebfb0be4163bb0b18cf8bbd3 | CI 48830383061 and Container 48830383038 fail; Python 48830383027 green. Still builder-only uv 0.13.14 vs TOML 0.13.13 despite #179; check hosted extraction/eligibility and coherent paired proposal, never force bot branch or bypass age. |
| #185 | 769bc37a3de4ea9600b708a137dfe46cd6a0a529 | cf866f22f99a049bebfb0be4163bb0b18cf8bbd3 | Renovate advanced to 45.30.1, official tag published 2026-12-11 16:44:41 UTC. Four green: 48830413149/48830413152/48830413445/48830413284. Conservative 72h from release no earlier than 2026-12-14 16:44:41 UTC; verify registry provenance/age and new head. |

### First functional blocker

#186 retains original claim redirect; adds conditional unique active agent index, preflight count without modifying historical data, service/transfer/UI guards and tests. Do not merge. CI log shows test_single_active_agent_migration_preserves_conflicting_visits uses historical queue-only model state lacking current accounts_organization.agent_mfa_required; setup raises NOT NULL before try/finally. Subsequent cross-store race test returns two successful IDs. Hypothesis (not yet verified): failed setup left DB at queue 0007 without new constraint; repair fixture targets and guaranteed schema restoration, assert installed constraint and rerun isolated and full PostgreSQL tests, including competing transfer/claim and direct writes. No deletion/automatic closure in real migrations; authorized resolution on compatible prior version. Category hidden policy vs mandatory reason needs explicit resolution; do not make hidden personal fields required or permit stale direct finish bypass. Existing immediate service allowed only when no waiting ticket; verify owner intention and FIFO semantics rather than silently changing. Review privacy journal unavailable path and active draft lifecycle including transfers, logout, retention, no local PII storage. Single-store grant invariant #109 separate, preserve coordinators and historic scope; check all grant/provision/restore paths and fixture compatibility. Review #174/#186 overlap before branch update.

## Inventory — all 30 open issues at baseline

| Issue | Disposition / next actionable acceptance |
| --- | --- |
| #1 | Foundation integrated; verify remaining app permissions/ownership before production, no rebuild. |
| #3 | Renovate integrated; #179 merged, real uv paired proposal still missing (#178); maturity unchanged. |
| #7 | Stage 2 direct navigation, first viewport, ES/EN, accessibility, theme/device acceptance; no duplicate branding work. |
| #8 | Security parallel: #184, MFA/session/revocation core; #145/#146 remaining lifecycle. |
| #9 | Parallel licensing: preserve current gates, defer generalized automation; Stage 3 versioned About with packaged notices, strict actual distribution/rights before release. |
| #10 | Opengrep integrated; verify meaningful coverage/SARIF eligibility, no CodeQL or second engine. |
| #12 | Later external appointment isolated, disabled by default; separate trust boundary. |
| #13 | Cross-cutting scope/retention/rights; owner defaults authorized own details, restrictions always win; controller approval before real data. |
| #14 | Synthetic technical pilot incomplete: physical PWA, exact images, encrypted restore/rollback, measured 34-store load. |
| #16 | Local opt-in diagnostics implemented; physical acceptance #14; no telemetry/persistence by default. |
| #19 | Bot dashboard, don't manually rewrite. |
| #107 | Definitive host production gate; optional operator network integrations, not web switches. |
| #108 | Stage 3 own reports and details first; advanced trends later; use existing date ranges. |
| #109 | Stage 1 single agent store; preserve explicit roles; reassignment/remaining account admin. |
| #110 | Stage 3 configurable generic name/logo/favicon/PWA identity, safe decode, no duplicate dependencies, #174 prerequisite. |
| #111 | Stage 2 direct agenda/pending; Stage 3 scoped search by DNI/phone/name/authorized text, overdue/undated; Stage 4 first capability toggle; preserve existing weekly views. |
| #112 | Later optional displays and self-ticketing, separate boundaries and default off. |
| #117 | Stage 1 compact queue actions, quick without data, authorized optional details; no required reason at arrival. |
| #118 | Later optional professional contact/review QR, independent controls. |
| #140 | Stage 1 #186, one active/one finish/reason; Stage 3 optional operator catalog. 500 limit done. |
| #141 | Measure storage/TOAST/autovacuum, backup compression, restore and growth; no speculative maintenance. |
| #142 | Immutable version/Edge/Stable, staging, backup/snapshot, compatible rollback; future module update feasibility. |
| #143 | Later staff work profiles distinct from auth and service categories; historical reporting. |
| #144 | Optional SMTP, separate transactional and weekly report activation; secure transport before #146. |
| #145 | Privileged MFA remains mandatory; verified QR lifecycle and safe reset, emergency no-mail recovery. |
| #146 | Verified professional email/password reset after #144 and #145; never reset MFA by email alone. |
| #148 | Pre-release measured performance/quality/duplication; earlier only critical proven defects. |
| #150 | #165 merged; next native lock window 2026-12-14 before 04:00 UTC, verify real eligible proposal, not generated approval. |
| #171 | Upstream Debian xz/age discovery blocked; 45.29.1 still gzip-only, upstream #44330/#35865 open at last verification; preserve Trivy/manual reviewed signed-snapshot fix path. |
| #177 | Additional reviewed Valencian/Catalan/Basque/Galician later; Aranese not planned but not permanently banned. Existing ES/EN correction Stage 2. |

## License coordination (read-only reference)

Remote Dev Containers #53 standing review, #462 release, #453 source recovery, third-party-sources #25 retention/link study. Current #53 reports historical artifact evidence recovered but not all permanent/public access proven; exact Astral CPython 20261208 source mapping gap, earlier Python set not sufficient, existing Berkeley DB payload may be reused only after verification. #453 event recovery design not yet implemented; #25 evaluate exact legal mode and verified upstream availability, not blanket link substitution. This is a different Ubuntu/Astral platform from Shift Manager Debian/Python OCI; reuse method/evidence schema only after validation, not package approvals or source identities. No new cross-repo credential, archive or scanner. Existing local licensing gates and concrete security fixes continue; defer broad distribution automation until reference method stable. About local UI can proceed with already-reviewed packaged materials without promising missing source access.

## Install / operation documentation map

- TEST_DEPLOYMENT.md (#14): existing isolated Linux/Ubuntu preflight, SSH/console, Docker/Compose, ingress/TLS, audit/start, recovery and browser measurements. Keep pilot distinct from definitive production (#107).
- CONTAINERS.md: local pinned build, accounts, synthetic role smoke; ADMIN_GUIDE.md and USER_GUIDE.md: existing operator guides, update changed journeys.
- VISIT_PRIVACY.md (#13/#184): retention, restricted rights, external privacy journal, protected startup/recovery; preserve independent key custody.
- THIRD_PARTY.md, IMAGE_AUDIT.md, PYTHON_AUDIT.md, PYTHON_DEPENDENCIES.md: existing exact evidence and admission. No real data or release implied.
- #107/#141/#142: consolidate definitive fresh-host install/config, firewall/SSH/least privilege, TLS/DNS, secrets external to Git, DB isolation, versioned updates and migrations, OS patch/restart separately, staging, encrypted off-host DB backup plus snapshot, privacy replay, fresh-host restore, tested compatible rollback, resource/capacity and alerting. Agree cadence/retention/RPO/RTO, no assumption or automatic deployment.

## Restart / independent planning review

1. Read AGENTS.md, ROADMAP.md, ARCHITECTURE.md, this checkpoint and latest issue comments/PR head/base/diff/checks. Compare changed files since recorded main, identify active contributors and don't overwrite branches.
2. Independent architect reviews issue contradictions, code and tests (migration/concurrency, authorization, privacy, category, draft lifecycle, role transfer, PWA, UI with actual browser where authorized, modules, dependencies and operational guides). Distinguish confirmed defects from hypotheses and proposals; recommend focused sequence, acceptance and what NOT to do. Do not implement or merge during plan audit. Record findings with code references in existing issues and roadmap delta; no duplicate tracker.
3. After owner accepts sequence, prepare focused implementation PRs using existing owners. Separate author/reviewer; check CodeRabbit findings independently and fix verified defects only. Exact current base/head, all applicable CI, resolved threads and risk-appropriate review before guarded squash; documentation exception per AGENTS.md, no skip treated as pass.
4. At each slice record decision, code/PR, exact SHA, CI run IDs, findings, outstanding gates, tested/not tested, next step and updated roadmap only if priority changed. At session change leave checkpoint and active branch/worker ownership; never poll indefinitely or spend duplicate review quota.
5. Freeze an immutable synthetic candidate only after agreed functional/UI/security gates, test desktop/mobile/physical PWA with fictional data, record exact acceptance and residual blockers. No deployment/publication without explicit approval. Production remains separate.
