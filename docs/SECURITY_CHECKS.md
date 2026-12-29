# CI security checks — implementation and evidence

Scope: #10 / E04. This record describes the integrated public repository, not production admission, a new policy exception, or a release authorization.

The #285 candidate retains the check names and ruleset. Its private container and Python audit jobs report vulnerabilities, including HIGH and CRITICAL, without failing solely on severity. Invalid scanner output, incomplete coverage and independent controls still fail the applicable job. Strict image admission blocks unresolved CRITICAL findings by default. Review the reports before any distribution decision. The policy on main changes upon integration.

## Integrated controls

| Control | Scope and evidence |
| --- | --- |
| Workflow Security | #207 integrated SHA-pinned Actionlint, ShellCheck and online Zizmor. Zizmor retains high severity / medium confidence; all three tools passed on main at bbf2222 ([run 49099760276](https://github.com/eXPerience83/shift-manager/actions/runs/49099760276)). |
| Static security checks | #209 integrated the existing checksum-pinned Opengrep 2.1.0, local Django settings and request-to-raw-SQL rules, including a differential interfile fixture. #210 removes workflow-level path filters so the check can report on all PRs targeting main, without changing the engine or rules. #212 adds JavaScript PWA taint rules and tracked JS coverage; #213 and #214 add same-scan SARIF validation and isolated trusted-main publication. |
| Locked Python dependency audit | See [Python audit](PYTHON_AUDIT.md). |
| Container audit, SBOM and license admission | See [image audit](IMAGE_AUDIT.md) and [third-party policy](THIRD_PARTY.md); separate from SAST. |

Opengrep runs in the existing digest-pinned container with no network, read-only mounts, no capabilities, and no new privileges. It checks tracked nonempty Python and JavaScript files under `src/` against the scan report; empty files are counted separately. Missing expected paths, invalid tracked source paths, scanner errors and inconsistent exit status fail the scan. Any findings still fail the required local scan job, even when a complete validated report is eligible for publication from main. The original Django settings rule remains active; the SQL and response-to-HTML rules opt into interfile taint analysis. No remote rule pack or second SAST engine is introduced.

## Verified baseline

- #209 exact head `86b52b849713a77a864b18c31a42e9aad3dc5787`: [SAST run 49099825801](https://github.com/eXPerience83/shift-manager/actions/runs/49099825801), differential fixtures detected five expected findings without interfile and six with it, including exactly one additional cross-file SQL sink. Safe fixtures stayed clean. The source scan reported 68/68 nonempty tracked Python files covered, nine empty files, no findings or scanner errors. All five PR workflows passed and CodeRabbit approved that exact head before integration.
- #210 exact head `f4f00be9b938da752325107907bf4a3a75a29009`: [SAST run 49105402449](https://github.com/eXPerience83/shift-manager/actions/runs/49105402449) reconfirmed the fixture result and 68/68 source coverage. All five PR workflows passed; owner authorized a one-time CodeRabbit exception after documented author self-review of the trigger-only change. This is not independent review or a general waiver.

- #211 documentation-only PR: [SAST run 49106685852](https://github.com/eXPerience83/shift-manager/actions/runs/49106685852) proves the #210 trigger outside the former path filter.
- #212: [SAST run 49107747373](https://github.com/eXPerience83/shift-manager/actions/runs/49107747373) verified 68/68 Python and 2/2 JS nonempty targets, nine empty files, six expected baseline findings versus eight interfile findings, and no source findings or errors.
- #213: [SAST run 49111304320](https://github.com/eXPerience83/shift-manager/actions/runs/49111304320) verified three rules and exact JSON/SARIF primary finding parity (eight fixture findings; zero source findings).
- #214: [trusted-main run 49127365789](https://github.com/eXPerience83/shift-manager/actions/runs/49127365789), revision `0053f117661515651154e8681d87cf2f6ea32dff`, validated the source-only one-day artifact, matched its SHA-256 on download and completed GitHub processing. Publication was skipped on the reviewed PR. All five postmerge workflows passed. Only the MIT upload action is used; no CodeQL engine.

These are historical results for the stated revisions and rules, not a guarantee of all-source or future vulnerability coverage. Template output, additional source/sink shapes, subprocess flows, and application authorization/tenant isolation require separate evidence. CodeQL engine remains on hold. Do not infer CodeQL parity or full SQL coverage.

## Remaining acceptance

- #210 postmerge and #211 unrelated-path validation are complete. Native required checks still need authorized administration and read-back; see the checklist below. This record does not change the ruleset.
- #150 remains open: the narrow, owner-approved Zizmor trigger exception is documented in [third-party policy](THIRD_PARTY.md). It is not GitHub authorization to execute the workflow. Earlier startup failures require actual event-policy investigation and a subsequent eligible native dependency proposal; do not infer acceptance from the green SAST scan.
- Clean trusted-main SARIF ingestion is verified. Actual nonempty alert presentation, fingerprint deduplication and resolution remain observational acceptance; do not manufacture a vulnerability or publish a fixture to close this item. No CodeQL engine, synthetic fixture alerts or additional paid service.

## Administrator checklist (no policy changes authorized by this document)

1. Read the effective main ruleset and its integration identities before editing. The previously audited ruleset is [28332478](https://github.com/eXPerience83/shift-manager/rules/28332478). Preserve its existing conditions, bypass actors, enforcement, strict up-to-date requirement, merge methods and all required checks: `Bootstrap tests`, `Container smoke tests`, `Locked Python vulnerability audit`. If current state differs, reconcile rather than replacing it.
2. Add only the three observed GitHub Actions checks: `actionlint`, `zizmor`, `Opengrep local rules`. Do not require `Publish Opengrep SARIF`: it is deliberately skipped on PRs. Verify actual check names and GitHub Actions integration source before saving, read back the effective ruleset afterward, and observe a subsequent normal PR. See [required-check troubleshooting](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks).
3. Separately investigate #150 in repository Settings > Actions > Policies / Policy insights and the failed [run 49094663965](https://github.com/eXPerience83/shift-manager/actions/runs/49094663965). At the 2026-12-13 checkpoint 21 historical `pull_request_target` runs had `startup_failure`; the inspected run had zero jobs. No later eligible run has been observed. GitHub's [default event policy](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target), enforced on affected public repositories from 2026-12-02, is a plausible cause, not a confirmed repository diagnosis.
4. An Actions event-policy exception is a separate owner decision. Inspect all effective policies and their matching conditions. Only consider an exact-path allowance for `.github/workflows/dependency-license-evidence.yml` if every other workflow remains protected and the trusted-base-only read-only boundary is preserved. If the policy cannot express this safely, redesign instead. No broad opt-out, no added secrets or privileges, no candidate code execution, no blanket actor exemption. Read back the policy and verify a meaningful native Renovate proposal; preserve the license admission gate. See [workflow execution policies](https://docs.github.com/en/actions/how-tos/administer/control-workflow-execution).

See [security policy](../SECURITY.md), [project controls](../AGENTS.md) and [execution plan](EXECUTION_PLAN.md).
