# CI security checks — implementation and evidence

Scope: #10 / E04. This record describes the integrated public repository, not production admission, a new policy exception, or a release authorization.

## Integrated controls

| Control | Scope and evidence |
| --- | --- |
| Workflow Security | #207 integrated SHA-pinned Actionlint, ShellCheck and online Zizmor. Zizmor retains high severity / medium confidence; all three tools passed on main at bbf2222 ([run 49099760276](https://github.com/eXPerience83/shift-manager/actions/runs/49099760276)). |
| Static security checks | #209 integrated the existing checksum-pinned Opengrep 2.1.0, local Django settings and request-to-raw-SQL rules, including a differential interfile fixture. #210 removes workflow-level path filters so the check can report on all PRs targeting main, without changing the engine or rules. |
| Locked Python dependency audit | See [Python audit](PYTHON_AUDIT.md). |
| Container audit, SBOM and license admission | See [image audit](IMAGE_AUDIT.md) and [third-party policy](THIRD_PARTY.md); separate from SAST. |

Opengrep runs in the existing digest-pinned container with no network, read-only mounts, no capabilities, and no new privileges. It checks tracked nonempty Python files under `src/` against the scan report; empty Python files are counted separately. Missing expected paths, invalid tracked Python paths, scanner errors, findings and nonzero source scan status fail the job. The original Django settings rule remains active; the new SQL rule opts into interfile taint analysis. No remote rule pack or second SAST engine is introduced.

## Verified baseline

- #209 exact head `86b52b849713a77a864b18c31a42e9aad3dc5787`: [SAST run 49099825801](https://github.com/eXPerience83/shift-manager/actions/runs/49099825801), differential fixtures detected five expected findings without interfile and six with it, including exactly one additional cross-file SQL sink. Safe fixtures stayed clean. The source scan reported 68/68 nonempty tracked Python files covered, nine empty files, no findings or scanner errors. All five PR workflows passed and CodeRabbit approved that exact head before integration.
- #210 exact head `f4f00be9b938da752325107907bf4a3a75a29009`: [SAST run 49105402449](https://github.com/eXPerience83/shift-manager/actions/runs/49105402449) reconfirmed the fixture result and 68/68 source coverage. All five PR workflows passed; owner authorized a one-time CodeRabbit exception after documented author self-review of the trigger-only change. This is not independent review or a general waiver.

These are historical results for the stated revisions and rules, not a guarantee of all-source or future vulnerability coverage. JavaScript and template output, additional source/sink shapes, subprocess flows, and application authorization/tenant isolation require separate evidence. CodeQL engine remains on hold. Do not infer CodeQL parity or full SQL coverage.

## Remaining acceptance

- Verify #210 postmerge main CI and an unrelated-path PR before considering native required status check changes; retain the existing required checks and independently read back the effective ruleset. This record does not change it.
- #150 remains open: the narrow, owner-approved Zizmor trigger exception is documented in [third-party policy](THIRD_PARTY.md). It is not GitHub authorization to execute the workflow. Earlier startup failures require actual event-policy investigation and a subsequent eligible native dependency proposal; do not infer acceptance from the green SAST scan.
- SARIF is separate: actual eligibility/settings, least-privilege trusted-main upload, report validation and ingestion remain unverified. No CodeQL engine, synthetic fixture alerts or additional paid service.

See [security policy](../SECURITY.md), [project controls](../AGENTS.md) and [execution plan](EXECUTION_PLAN.md).
