# Agent and contributor instructions

## Scope and workflow

- Read the current branch, owning issue, local documentation and existing code before changing anything.
- Keep one focused objective per issue and PR. No direct writes to main, automatic merges, releases or deployments without explicit maintainer authorization.
- Verify current main, exact PR head/base, applicable checks and unresolved review threads immediately before an authorized merge. Update stale branches and rerun required checks; use guarded squash merge where appropriate.
- Keep changes small, reproducible and tested. Verify automated review findings against code and behavior rather than accepting blindly. CodeRabbit is supplementary; skipped or quota-limited reviews are not passes. Distinguish local tests, CI, independent review and real runtime acceptance.
- Record blockers and evidence in the owning issue; keep public technical documentation self-contained. Report the repository, issue, exact head/base, checks actually run, findings and next action. Do not claim independent review for a self-review.
- Never treat skipped, cancelled, neutral or approval-required checks as technical passes. Prefer native CI approval over extra credentials or duplicate dispatches. An incremental CodeRabbit quota exception requires explicit owner approval, passing technical checks and a reviewed narrow delta; no blanket waiver.

## Privacy, security and licensing

- Generic functionality only. Never commit private organizational materials, identifiers, customer/staff data, secrets, production exports or private infrastructure references, including in issues, PRs, fixtures and CI artifacts. Use synthetic fixtures.
- Confirm provenance, ownership and third-party license compatibility before adding code or assets, including rights to license contributions independently where needed. Preserve the unmodified PolyForm license and required notices; do not imply separate commercial authorization.
- Deny access by default. Enforce organization/location isolation and role-based authorization on the server for every operation, export and query. Require explicit review of authentication, authorization, data retention, backup/restore and migration boundaries before production.
- Use least-privilege workflow permissions, reviewed SHA-pinned external Actions, no persisted checkout credentials unless required, and no untrusted execution with write credentials. Never introduce long-lived tokens or extra external services without approval.
- Treat untrusted inputs, PR text, release metadata and artifacts as data; validate provenance, schema and scope across trust boundaries. Do not interpolate untrusted inputs into shell code. Separate read-only PR validation from trusted publication.
- Do not suppress alerts or weaken checks to obtain a green result. Security exceptions must be narrow, justified, documented and owner-approved. Stop unsafe writes on suspected incidents; record redacted evidence and verify remediation.

## Dependency and release policy

- Prefer a reproducible locked dependency graph and native Renovate as the single owner of ordinary dependency, Action and image updates. No duplicate updater or automerge. Separate major changes and image/digest updates where appropriate; enable the dependency dashboard and rebase stale proposals. Review rule ordering, lock maintenance, release age and urgent security exceptions before adopting a concrete configuration. Validate with the official config validator and observe a real hosted run.
- Define tests, Ruff formatting/linting (review and enable security `S` and Django `DJ` rules), workflow lint/security (actionlint, zizmor and ShellCheck where shell scripts exist), license-compatible SAST, dependency and image scans, SBOM and image build gates with the runtime baseline. Preserve exact dependency locks and supported version floors. Do not duplicate checks without a concrete coverage need.
- Do not run the CodeQL engine (including default setup) unless applicable license eligibility or explicit authorization is verified. Evaluate Opengrep and Semgrep CE with pinned, license-reviewed rules and synthetic safe/unsafe fixtures; select one primary SAST engine after comparing real coverage. The independent SARIF upload action may be used for third-party results without invoking CodeQL analysis. Separate read-only PR checks from trusted reporting; never run untrusted PR code with write credentials.
- Review exact versions, license expressions, transitive dependencies, scanner/rules terms, assets and OCI image contents. Implement a reviewed license allowlist and version-scoped exceptions before dependency-bearing changes are accepted; fail unknown or unapproved licenses. Record obligations and retain third-party notices and SBOM for distributable artifacts. Separate runtime/distribution obligations from independently executed tooling.
- Releases, image publication and deployment are distinct. Require explicit approval, exact artifact identity, applicable acceptance, rollback and tested restore. No release or deployment merely because a PR was merged. Define Edge and Stable semantics before publication; retain the previous known-good artifact digest and verify deployed identity independently. No runtime version bump for policy-only changes.
