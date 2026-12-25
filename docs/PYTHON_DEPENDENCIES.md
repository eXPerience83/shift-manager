# Python dependency admission (development and private test)

This is a review policy for Python dependency candidates, not legal clearance or an OCI SBOM.
The reviewed terms, metadata and notice requirements are in [dependency-licenses.json](dependency-licenses.json). The exact candidate versions are derived exclusively from `uv.lock`.
Evidence comes from the exact locked wheels and the trusted-base report described below.
The approved expressions are deliberately explicit: the packaging OR expression has two permissive alternatives; arbitrary AND/OR expressions are not automatically interpreted or accepted. Unknown packages, scopes, sources, expressions and metadata fail the gate. Ordinary entries use the PyPI project URL in policy. The checker derives the release URL and version from the lock. Pinned legacy entries retain a version in policy. Psycopg uses the exact wheel decision below. Runtime entries with a notice baseline still require all declared notice SHA-256 values to match; individually reviewed, non-distributed internal tools marked `pr-evidence` use the exact locked wheels and PR review below instead. Entries without this evidence remain exact-version pinned. The sole legacy refresh rule covers runtime asgiref with exactly License: BSD-3-Clause, no License-Expression or license classifiers, and one declared LICENSE matching the reviewed SHA-256. Duplicate singleton license headers fail. Other legacy entries remain pinned. Pluggy declares its license in the License field; pytest-django includes the BSD-3-Clause text; sqlparse uses a generic BSD classifier and its exact upstream LICENSE was reviewed. Preserve the notice files and applicable attribution.

Linux runtime graph: Django, asgiref, sqlparse, Gunicorn, psycopg. tzdata is locked for Windows only. Development-only: pytest, pytest-django, Ruff, iniconfig, packaging, pluggy, Pygments; colorama is Windows-only. The two Windows-only entries are reviewed from their exact PyPI releases but are not installed or validated by Linux CI; no Windows artifact approval.

## psycopg exception

The [Psycopg entry](dependency-licenses.json) is the sole decision for the unmodified pure-Python wheel (LGPL-3.0-only) in development and private tests. During the transition, the existing 3.3.9 wheel keeps main working and the reviewed 3.3.10 wheel permits the native lock update in #272. Remove 3.3.9 from the exception in the next planned policy change after the lock moves to 3.3.10. Roll back the lock and its decision together if needed.

The gate selects exactly one reviewed wheel by locked version and requires the PyPI registry, exact URL, pure wheel filename, SHA-256, metadata and installed LICENSE.txt hash. It rejects C and binary extras. The app audit derives the PURL, version and notice path from the same checked inventory and accepts the matching exception only in private CI. The smoke test checks the Python implementation and loaded libpq. Production and distribution remain blocked.

The driver loads system libpq dynamically; see https://www.psycopg.org/psycopg3/docs/basic/install.html. System libpq and its dependencies must be inventoried in actual images. Do not distribute an image until #9 verifies the LGPL notices, corresponding source availability, replacement/relinking and applicable installation/reverse-engineering rights under https://www.gnu.org/licenses/lgpl-3.0.html. A successful dependency gate is not authorization to distribute under the project's PolyForm license. Do not bundle dev dependencies in the runtime image.

## CI tooling and remaining checks

uv 0.13.15 (MIT OR Apache-2.0) and pinned setup-uv are independently executed tooling, not runtime packages. The exact uv version is defined once in pyproject.toml (required-version); setup-uv reads that file, and the scoped Renovate regex manager maintains that pin. Ruff is locked in the dev group. Review exact tool/action licensing and any additional bundled components separately from the Python package inventory. CI verifies lock freshness, installs locked wheels without source builds in runtime-only then dev mode, and checks the actual installed package sets and metadata before executing tests. No dependency updater beyond Renovate; new versions require human review of the exact candidate before merge. Actual container licenses/notices, SBOM, vulnerability scans and license evidence for any future assets remain open in #5/#9. PostgreSQL integration and private container smoke tests are implemented and validated. No release or deployment. [uv 0.13.15 release](https://github.com/astral-sh/uv/releases/tag/0.13.15) · [uv CLI reference](https://docs.astral.sh/uv/reference/cli/#uv-audit)

## Renovate maintenance

The initial reviewed notice hashes are from [Bootstrap job 145599650429](https://github.com/eXPerience83/shift-manager/actions/runs/47496167206/job/145599650429) at `cd68eb1670d83727525778f9b672fdc70034d084`, with the same lock as reviewed main `c6d5fad9a6ed1c9a38d0116558f4fd06d423e281`. Both runtime and dev license checks passed; the job later failed import formatting, unrelated to notice capture. All nine runtime notice records agreed between the two installed environments. The original baseline covered explicit SPDX entries without exceptions or legacy evidence. The asgiref baseline comes from the [#272 evidence](https://github.com/eXPerience83/shift-manager/actions/runs/51163727871/artifacts/17592755498) at head `9ebbdb1b4a2fa2dc5a170c7ef9e3afa54dcf3d2b`. Both 3.13.0 and 3.14.0 have identical LICENSE bytes. PyOTP 2.12.4 and 2.12.5 match the existing MIT baseline. The report ZIP SHA-256 is `575a7b1d6236fca70f8d81c43eecb453dd35435fbea563cf32be699d3d93b63f`. Independent review of this evidence remains required before merge.

The read-only checker derives the exact candidate inventory from the lock (run `python3 scripts/check_dependency_licenses.py inventory`). Bootstrap prints the installed notice SHA-256 evidence for runtime and dev, and container audit retains `python-dependency-inventory.json` with the exact scanner-checked graph. A normal Renovate regeneration therefore does not need a manual inventory-version commit. Runtime packages require their reviewed notice digest baseline. Individually reviewed internal tools marked `pr-evidence` do not require a historical notice digest, but their declared files and exact metadata remain mandatory. Other legacy entries, Windows-only packages and version-scoped exceptions remain pinned. Runtime notice mismatches fail closed and require a focused reviewed policy update. The candidate report is evidence, not automatic license/version approval; review actual upstream release, bundled native components and exact CI before merge. Keep automatic rebases, no automerge, and no new write workflow or credentials.

Renovate is the single update owner. Group PostgreSQL version changes across the CI service and Compose; group PostgreSQL digest-only refreshes separately. Coordinate Python patches across the three setup-python pins, the Docker base, and the SAST sandbox. Refresh the two Python image digests together; major/minor Python changes require separate compatibility review. Both uv version references use the same GHCR Docker datasource and are grouped with `minimumGroupSize: 2`. Only the Dockerfile reference carries a digest. Bootstrap checks exact version parity. The container build runs the executable from the pinned image, and the audit checks the build-input fingerprint. Review actual hosted regeneration before declaring grouping fixed. No group implies automatic acceptance. Verify exact pins, license inventory and CI/Compose consistency, including version assertions and documentation when the PostgreSQL major changes.

### Weekly Renovate maintenance

Ordinary proposals and routine branch updates run on Mondays from 00:00
through 05:59 Europe/Madrid time. The hosted app determines when it actually
runs within that window. Lock maintenance retains its narrower early Monday
window and the resolver's three-day cutoff. Keep no more than five ordinary
open Renovate PRs and keep automerge disabled. Vulnerability alert proposals
retain Renovate's independent scheduling and review path.

A main update outside the window can leave an ordinary proposal behind base.
When an already reviewed candidate legitimately needs a fresh base, use
Renovate's native `rebase` label for that PR and verify the regenerated diff
and checks. Revalidate any new version or digest before acceptance. Await the
next weekly run for ordinary candidate refreshes. Do not edit bot branches.

### GHCR maturity before squash

For changes to the uv builder or Renovate validator tag or digest, verify the exact proposed pair from the current PR head before approval and immediately before squash. The [Docker datasource](https://docs.renovatebot.com/modules/datasource/docker/) supplies release timestamps from Docker Hub. GHCR lacks that support, so Renovate cannot natively select the newest mature GHCR digest. GitHub release dates do not establish registry availability or digest age. A green `renovate/stability-days` can therefore accompany an immature proposal. From a trusted checkout of main, run the read-only verifier with an existing authenticated GitHub CLI that can read the public package records:

```console
python scripts/check_ghcr_maturity.py IMAGE VERSION sha256:DIGEST
```

Use `astral-sh/uv` or `renovatebot/renovate` for `IMAGE`. Record the PR HEAD, exact tag and digest, upstream release time, package version timestamps, and eligibility time in the PR. The check requires the public GHCR package to link to the expected source repository, GitHub Packages to associate the tag with the exact digest, and GHCR to serve matching manifest bytes. Allow at least 72 hours after the latest of the release publication, the registry package version creation and its last recorded update. A missing timestamp, different digest, stale tag, unavailable API or nonzero verifier result holds the merge. A retag must be reviewed against the new digest and its own metadata. Package timestamps are evidence about the digest, and do not establish the date a mutable tag was assigned. A missing timestamp in Renovate alone does not justify overriding this gate.

This is a maintainer merge gate for these two images and does not add a branch protection check. The verifier checks public registry/source metadata and digest integrity; continue to apply applicable provenance, licensing, validation and CI gates. Strict PyPI and npm maturity and the uv resolver cutoff continue to apply independently. Do not patch a Renovate branch to work around an incomplete or immature proposal. Keep issue #3 open until a real hosted run demonstrates coherent native regeneration.

Enable native pep621 lock-file maintenance weekly (Monday before 04:00 Europe/Madrid). Renovate 45.5.0's uv processor delegates maintenance to `uv lock --upgrade` using the project Python and uv constraints. The project's `exclude-newer = "3 days"` remains active (the genuine lock records `exclude-newer-span = "P3D"`); ordinary PyPI proposals retain strict release timestamp and age checks. Review actual lock-only changes, hashes and version-specific inventory, and do not merge failing admission checks. No automatic merge, duplicate updater or security-age bypass. The first hosted extraction/maintenance proposal still needs observation; the local validator alone does not prove hosted grouping. Debian snapshot maintenance remains separate (#9); do not assume Renovate refreshes dated archive URLs.


### Read-only candidate evidence (#150)

**L01 review contract.** `uv.lock` supplies package versions, artifact identities, dependency graph and artifact integrity hashes; `notice_review: pr-evidence` records the separately reviewed distribution boundary, not a license grant. Ruff, pytest, iniconfig, packaging and Pygments are confined to development and CI in the reviewed graph. Runtime uses `uv sync --locked --no-dev --no-build`, copies only the runtime environment from the builder and excludes developer dependencies from the build context. These tools are absent from the reviewed image SBOM. The source and browser-delivered assets do not contain their installations; evidence artifacts can contain license text, not the tool installations. Recheck all delivered artifacts, including transitives, if their contents, build or recipients change. A dev label alone is insufficient. The runtime scope check rejects promotion into the runtime graph, and the existing image audit rejects a marked internal tool found in either app or DB scanner inventory. Scanner coverage is not proof of absence from unscanned artifacts; artifact admission under #9 remains separate. Original notices remain installed with each tool. In the reviewed lock Ruff is a direct lint/format tool, pytest a direct test tool, iniconfig and Pygments are pytest transitives, and packaging is a pytest transitive also used by the evidence generator. The [exact-main image audit](https://github.com/eXPerience83/shift-manager/actions/runs/51085042119/artifacts/17558049167) at `5523176a3177ea6809ec272cbb9e83f385c1ae51` has ZIP SHA-256 `9c3983b5aa182a1c7f1a5321529fa48e4814fa4cb50ea912d3bd3004959243ba` and its app SPDX inventory contains none of the five. No GitHub releases were listed at review time. This evidence does not establish the contents of unpublished or future artifacts.

For every eligible update, a reviewer must inspect the existing trusted-base evidence artifact and record in the PR: exact base and final head SHA, package and both selected wheel URLs and lock hashes, evidence artifact URL and SHA-256 digest, notice comparison, reviewer and decision with justification. Verify the artifact's report matches those SHAs, its downloads match the lock hashes, both records say `wheel_inspected`, declared notices are present, and the archive digest matches. For runtime, compare the installed notice hashes from Bootstrap with the corresponding declared files in the exact candidate wheel report and the reviewed baseline. Hold any mismatch or unexplained extra notice. The report compares one selected Linux wheel on each side, not every platform or sdist; inspect any other artifact delivered or used where relevant. Preserve the evidence in the PR before the seven-day artifact expires, including reproducible identities and the relevant exact texts or durable links where necessary. Re-review after base, head, graph, source, artifact or scope changes.

Identical bytes are evidence of identical inspected texts. Differences, including formatting or metadata, require human review of the exact text; never infer legal equivalence from SPDX or hashes. Record a reasoned decision for non-substantive changes. Unresolved substantive changes, missing or unverifiable evidence, mismatched SHAs, or uncertainty about distribution hold integration. The report's `identical`, `different` and `insufficient` labels describe byte evidence only; none is approval. CI alone does not enforce this human disposition: the maintainer must hold merge until it is complete. Keep mandatory checks, security scanning and artifact admission unchanged.


2026-12-14 — Ruff 0.17.7 candidate #218 (`5e0a2ba4be862830ddd49c6bacc85fe3bfd27c9d`) produced the first successful native hosted candidate evidence after the path-scoped event-policy repair: [run 49192394317](https://github.com/eXPerience83/shift-manager/actions/runs/49192394317), artifact 16708831259, SHA-256 `12947ef04519f7e7974b121db1453b44d22337959fab92a42a2d8c7e491cfd2d`. The ZIP digest and both extracted notice hashes were verified. The exact locked Linux x86_64 wheels retain MIT, the same source and development scope, and the same declared notice set. The sole notice delta adds the Astral Software Inc. (2025–2026) and OpenAI (2026) copyright attributions; permission terms and third-party notice text are unchanged. The old 0.17.6 LICENSE hash is retained; the proposed 0.17.7 refresh is version-specific and matches `f8cefa12192e013795946d1156753043cf70aeaf21995c2e0679e6abb7bed54e`, also reported by the failed Bootstrap admission check. See [Ruff upstream notice at 0.17.7](https://github.com/astral-sh/ruff/blob/0.17.7/LICENSE). This is a focused reviewed-notice proposal, not automatic license, distribution or version approval. Require independent review and technical CI; then let Renovate regenerate/rebase #218 natively and verify the exact refreshed candidate and all gates. No bot branch edits, no weakened checker or maturity exception. Keep #150 open for remaining acceptance.


PR #165 adds a read-only `pull_request_target` job that checks out trusted base code, reads the candidate lock and policy as data, and emits exact locked-wheel metadata, declared/recognized notice bytes, hashes and scope changes as a seven-day artifact. It does not update `dependency-licenses.json`, change the installed-package gate, classify AUTHORS-only edits, grant license admission or provide legal approval. The installed metadata and applicable notice checks remain authoritative; material or ambiguous evidence still needs review.

The immediate #139 Renovate lock proposal was merged after a reviewed version-specific notice update and passed its required checks, but that proposal predates this workflow and did not exercise it. Keep #150 open until an eligible native Renovate proposal produces the hosted evidence artifact and passes ordinary CI without manual repair. Broader acceptance still includes exception/version restrictions, repeat/rebase behavior, complete runtime and dev scope evidence, source and scope changes, and unsafe notice fixtures. Do not treat generated evidence as approval or close #150 when this incremental path is merged.

## Staff MFA

PyOTP 2.12.2 provides RFC 6238 verification. Cryptography 50.0.2 provides authenticated encryption of persisted seeds. The locked Linux CPython graph also adds cffi 2.1.1 and pycparser 3.12. The installed wheel metadata and license files are recorded in `dependency-licenses.json`. MIT-0 and Apache-2.0 OR BSD-3-Clause are permissive expressions and the checker requires exact installed metadata and candidate version matches, with the reviewed notice baseline for version refreshes. Trivy identified both expressions in the installed METADATA and SPDX report in [run 46540894121](https://github.com/eXPerience83/shift-manager/actions/runs/46540894121). Its default classification left MIT-0 uncategorized. The scanner classifies that SPDX identifier as permissive and still reports it. The OCI gate also recognizes the exact dual expression for cryptography. Unclassified or missing evidence still fails. [Trivy license classification](https://trivy.dev/docs/latest/guide/scanner/license/)

Cryptography wheels bundle OpenSSL. Review the exact built image and preserve OpenSSL and other applicable component notices before distribution.

- [PyOTP 2.12.2](https://pypi.org/project/pyotp/2.12.2/)
- [Cryptography 50.0.2](https://pypi.org/project/cryptography/50.0.2/)
- [CFFI 2.1.1](https://pypi.org/project/cffi/2.1.1/)
- [pycparser 3.12](https://pypi.org/project/pycparser/3.12/)

## Local static analysis

CI uses upstream Opengrep v2.1.0 under LGPL-2.1. The Linux x86_64
release binary is verified by SHA-256 and runs independently of the
application in an offline, read-only container. Reports stay in CI.
The runtime images contain neither the engine nor the test fixtures.

Opengrep v2.1.0 and Semgrep CE v1.187.0 each detected all four insecure
Django settings in the synthetic fixture and emitted zero findings on its
safe counterpart and the project's settings. Ruff emitted no findings on
the comparison fixture. Opengrep runs as a standalone binary and avoids a
separate Python environment. Only the original checked-in rule is loaded.
No hosted account, registry rules, paid engine, CodeQL or SARIF upload is required.
[Opengrep v2.1.0](https://github.com/opengrep/opengrep/releases/tag/v2.1.0)
· [Opengrep license](https://github.com/opengrep/opengrep/blob/v2.1.0/LICENSE)
· [Semgrep CE comparison version](https://github.com/semgrep/semgrep/releases/tag/v1.187.0)
