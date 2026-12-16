# Image audit and SBOM (private test)

Part of #9. Trivy 0.77.0 (Apache-2.0, exact upstream tag LICENSE reviewed) is an independently executed CI scanner, not a component of the application or database runtime. Official GHCR index pin: ghcr.io/aquasecurity/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36. The scoped Renovate regex manager owns scanner updates. The upload-artifact action v7.0.2 is pinned to its upstream commit; MIT license reviewed. No additional application service or dependency.

After Compose smoke checks, export the actual tested app and database images by local image ID, not container filesystems or live volumes. Record source commit, image IDs/platform/repository digests, archive SHA-256, scanner pin and vulnerability DB metadata. Obtain a fresh database in a separate scanner invocation, then scan exported archives offline with no Docker socket, no checkout mount, no telemetry, no root privileges, dropped capabilities, read-only root and no network. Use a dedicated runner-disk temporary directory for database download and scan extraction, rather than a small tmpfs; clean the temporary directory alongside archives and cache. Capture complete vulnerability/license JSON and separate SPDX JSON per image. Do not upload archives, environment, database records, cache or credentials. CI reports only are retained 14 days.

The initial policy blocks every reported HIGH/CRITICAL finding including unfixed findings, and fails on scanner errors, missing OS or expected application package coverage, or invalid/empty SBOM. Lower severities and license findings remain in full reports for review. Review actual findings and their applicability; no blanket ignore or downgrade. A report is not legal clearance; actual notices, source/relink obligations, provenance, image inventory gaps (including standalone binaries and application assets), and complete SPDX validation must still be reviewed before distribution. The SBOM describes tested images, not the builder or hosted tools. No image release or deployment is authorized.

References: https://github.com/aquasecurity/trivy/releases/tag/v0.77.0 ; https://github.com/aquasecurity/trivy/pkgs/container/trivy ; https://trivy.dev/docs/latest/guide/target/container_image/ ; https://trivy.dev/docs/latest/guide/supply-chain/sbom/ .

## Initial scan and remediation

Run 46419606948 on 0dfd10f completed both SPDX reports (124 app and 155 database package entries); the gate correctly failed on 159 HIGH/CRITICAL component findings (app 59 HIGH, db 98 HIGH and 2 CRITICAL). Reports artifact 15378410934. Debian DSA-6657-1 confirms libzstd1 fix 1.5.7+dfsg-1+deb13u1; install that version from the existing signed snapshot in the app image. Remove system pip, setuptools if present and ensurepip from the final app stage: dependency installation remains in the builder and the locked runtime virtual environment is not modified. Re-scan to establish whether the extra Python findings disappear, rather than assuming their origin. Emit scanner target/class for blocking findings to distinguish OS, Python and Go binaries. Database image remains upstream-pinned for now: its zstd fix and Go binary provenance require separate review. No exceptions or ignored findings. https://security-tracker.debian.org/tracker/DSA-6657-1 ; https://security-tracker.debian.org/tracker/CVE-2026-6653 .

## Database remediation candidate

Run 46420852443 confirmed app HIGH findings decreased from 59 to 53 and SPDX entries from 124 to 105 after removing unused installers and patching libzstd1. DB findings remain 98 HIGH and 2 CRITICAL. Both actual critical targets are identified: libxml2 (CVE-2026-6653, no Debian trixie fix reported) and `/usr/local/bin/gosu` (Go stdlib CVE-2025-68121). DSA-6657-1 covers the database's zstd/libzstd1 as well. Build a minimal local derivative of the same official PostgreSQL image with both fixed packages from the existing snapshot. Rebuild unmodified gosu 1.20 at upstream commit 29b939aa5bd4dc588af765b8248f6e39150d2565, preserving upstream go.mod/go.sum; Go 1.27.4 official multiarch image index checked against docker-library/repo-info. Go modules are downloaded with checksum verification then built without network, CGO disabled. Gosu and moby/sys/user v0.4.1 use Apache-2.0; Go and x/sys v0.1.0 BSD-style licenses reviewed; retain available license and notice files. Source/tag updates require reviewed commit and dependency inventory; Renovate native Docker manager should maintain Go and PostgreSQL image pins (observe hosted extraction). Verify the actual new binary metadata, privilege drop and remaining Trivy findings; do not assume all Go advisories disappear. Rebuild both services in CI; independent review and complete third-party distribution obligations remain pending. No ignore flags, exemptions or gate changes.

## Temporary private CI baseline (2026-11-30)

The exact scan 46452222718 verified the zstd and gosu fixes: 125 high/critical component findings remain, 21 unique Debian CVEs, no fixed version reported. The maintainer agreed to continue under the proposed private-only 30-day policy. `private-ci-vulnerabilities.json` records exact service/CVE/package/installed-version/severity combinations and individual rationale/tracker references. These are temporary risk deferrals for synthetic CI, not false positives, and the critical libxml2 residual is explicitly not cleared for production. The health-only app, private database, no real data, no XML input and tested isolation bound this decision; reassess when feature or exposure boundaries change. Expires at the start of 2026-12-30 UTC; no automatic renewal. The policy matches only Debian 13.8 amd64 OS findings from the Debian source, with no reported fixed version. New, changed, escalated, fixed or expired high/critical findings block; never filter the raw reports. The gate emits strict release status even on private CI success. Run `python3 scripts/check_image_audit.py REPORT_DIRECTORY` (without `--private-ci`) for strict mode on the exact artifact reports: all high/critical findings block, including unfixed. No release/deployment workflow is authorized or implemented. The private smoke workflow runs daily at 04:53 UTC as well as PR/main/manual. Independent review, license obligations and production review remain mandatory.

## Durable baseline evidence

The original uploaded ZIP was reopened and its SHA-256 `cd094d77fab3bea8daec5d9c8277750178356f1956d7b5e81c3ac25b672e7224` matches the GitHub artifact API digest (15393388574, run 46452222718, source `a97b830c48f3983018e3ad4e63a51ac4cd78dd37`). Routine raw artifacts expire after 14 days; this redacted record and the 125 exact finding entries in [private-ci-vulnerabilities.json](private-ci-vulnerabilities.json) remain in version control.

Scanner: `ghcr.io/aquasecurity/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb`. DB schema 2; UpdatedAt `2026-11-30T13:07:49.908137254Z`; NextUpdate `2026-12-01T13:07:49.908136829Z`; DownloadedAt `2026-11-30T15:37:43.58619579Z`. Platform linux/amd64, Debian 13.8.

| Evidence | App | DB |
| --- | --- | --- |
| Docker inspect image ID | sha256:fab3888383f2e9b862c1b66587c209bdf546966ee3065f26d4af0654e3fb9df0 | sha256:984a361bc39b0656e6aa1d08fb73c41f62236f1acc870c11995ddbcfabe28d07 |
| Trivy report Metadata.ImageID | sha256:ae71d65997e2775de28eaf05d6838005cf0f168392e5e667aa30014edf9138d9 | sha256:7aadc206609c33fb238ba14e1da7c7a287ae03000b952cf42556761e0c7ae329 |
| Saved archive SHA-256 | b03195f91afbb6043d2e7a42e10fd003545d621a5f088e190e197e44d33ef1a0 | 2de9c602bfae89da11c52179f532e2ed8fb2dc68f33dce5dd4ba08fae5dae6c1 |
| Vulnerability/license JSON SHA-256 | ce6eb923f8c982964abcf87c5495de239049407541455173904619a3985d168c | 5142b3b126f08756ce5a3b07cec6630fcb6d958f1400b8df22f17c30a1f72d1f |
| SPDX JSON SHA-256 | 596b4c67ab6c25e0942b92ed1fad2845ebd29288fbf5736291a197786a52b680 | d88ac7aaddfea7ea6340b38ce44bf467b99549ed2ee925a705db4778d95ad4ea |
| HIGH / CRITICAL findings | 53 / 0 | 71 / 1 |

Docker and Trivy report different identifier forms; preserve both as recorded rather than equating them. Raw reports are not committed. All baseline exceptions were derived from the exact scanner results and no fixes were reported at that time. The SPDX checker validates required document/creation metadata and package identity structure; this is not full SPDX schema validation or a legal clearance. See https://spdx.github.io/spdx-spec/v2.3/document-creation-information/ and https://spdx.github.io/spdx-spec/v2.3/package-information/.

## OCI license admission and distribution review

Maintainer decision (2026-11-30): retain PolyForm Small Business and distinguish private synthetic CI from artifact redistribution. The initial strict prototype reported 247 license blockers (including unknown, unapproved and missing scanner evidence), not 247 incompatible licenses. Do not create individual license waivers for every inherited Debian package.

- Private CI still blocks unknown/unapproved project-selected language dependencies and unreviewed standalone binaries; the locked Python dependency admission gate remains authoritative for exact Python versions and installed metadata. The existing private psycopg exception is unchanged. For rebuilt gosu, require the exact reviewed four-module inventory and upstream license evidence in `image-license-policy.json`; retain notices. New binary/module versions need review. Scanner omissions are not claimed as resolved.
- For the reviewed digest-pinned official Python/PostgreSQL images and signed dated Debian package sources, match OS inventory from both Trivy reports by name, complete version and PURL, require the scanner's official repository classification, and restrict deferral to the exact reviewed service-scoped platform inventories. These OS license classifications remain distribution-review items rather than private CI blockers; all exact installed versions and raw findings remain in the SPDX/JSON artifacts. Review any newly introduced direct APT packages and base changes in the PR (including their license/provenance); the repository class is an inventory cross-check, not proof of authenticity or an automated review of new direct APT dependencies.
- Strict default mode retains full image license checks and blocks unresolved findings; the automated result does not grant legal clearance. Before any release/distribution, resolve missing/unknown/unapproved terms, verify actual notices and source/relink obligations, and account for scanner gaps (including standalone binaries, base runtime and assets). No production or redistribution authorization. Vulnerability deferrals, expiry, full raw reports, daily scan and strict vulnerability checks are unchanged.

The prior reviewed upstream source inputs for the private platform are the exact Dockerfile pins and signed snapshot; libpq5, libzstd1 and zstd were selected from official Debian packages, not new unreviewed language dependencies. Their source and license notices and all inherited package obligations remain subject to artifact distribution review. No automatic release/deployment.

### Review of uv 0.13.15 for private CI

The independent admission for #178 uses the exact
[container audit at 2ce13c3](https://github.com/eXPerience83/shift-manager/actions/runs/49046355154/artifacts/16646699453).
Against the main build at `2faa4ab`, the app and DB package identities,
scanner package set, notice contents, native obligations and runtime Python
inventory are unchanged. Matching vulnerability tuples leave the existing
private synthetic CI policy and strict release block in place. The candidate
contains a builder-only uv change. The upstream OCI index
`sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027`
was verified against the live manifest and the GitHub build attestation for
the upstream [0.13.15 commit](https://github.com/astral-sh/uv/commit/4beab086383cda16c11141168a697f9ef11197db).
MIT and Apache-2.0 notices are unchanged. The four changed third-party Cargo
versions retain MIT or Apache-2.0 terms. The final images do not contain uv.

The policy can stage one fully reviewed build-input hash transition so the
current main and native candidate can both pass the same fingerprint gate
during integration. The source hash must match the current approval for the
same path. All other paths, inventory, notices, SBOM, and vulnerability
checks still apply. A changed candidate needs fresh exact evidence and review. #178 used the
staged uv hash. The subsequent Python alignment retires that transition.

### Review of CPython 3.15.3 for private CI

The [exact evidence candidate](https://github.com/eXPerience83/shift-manager/pull/204)
at `be7f720b64eb8d89e300d5f6a2a0d5f47e44e24b` uses the official
`3.15.3-slim-trixie` index
`sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d`
in the app build and SAST sandbox. The manifest bytes match Docker Hub and
the official image recipe pins the verified CPython source tarball. The PSF
license file is unchanged. The Ubuntu 26.04 runner archive used by Bootstrap
matches SHA-256 `520c4207bf9767a58657cf11e238232685786afadca3b00643786070ba0e3135`
from the [official runner release](https://github.com/actions/python-versions/releases/tag/3.15.3-48195386273).
The evidence branch passed Bootstrap, Python audit and SAST.

The [exact Container artifact](https://github.com/eXPerience83/shift-manager/actions/runs/49077567427/artifacts/16660791679)
has the same app/DB package and scanner identities, notice member bytes,
native obligation rows, runtime wheel inventory and vulnerability tuples as
[the integrated uv baseline](https://github.com/eXPerience83/shift-manager/actions/runs/49077535652).
After #190 updated only the runner references, #205 aligns both images
with those runners and updates the complete reviewed Dockerfile fingerprint
in the same PR. The old transient uv input is retired. No runtime, license
or vulnerability deferral has changed. Strict distribution stays blocked.

### Platform inventory and notice evidence

The reviewed Linux amd64 platform inventories for [app](image-platform-app.tsv) and [DB](image-platform-db.tsv) distinguish Debian main, project-selected Debian packages and the six PGDG binaries. The policy records the table fingerprints and the hashes of the reviewed build inputs. Trivy's repository classification is a cross-check. The pinned base images, signed Debian snapshots and [historical provenance ledger](https://github.com/eXPerience83/shift-manager/blob/b8b4abd07f292376f8e7f04d1be2d4f31be57402/docs/source-license-evidence.json) document the reviewed origins.

CI archives dpkg source and binary versions, exact-image SPDX and Trivy JSON, notice archives, and per-service platform TSV candidates and JSON deltas. Update a baseline from the candidate in the dependency PR after confirming changed origins, sources and terms, and record its SHA-256 in the policy. Empty origins require review. The checker compares exact dpkg identities and the official scanner inventory and blocks changes pending review. Debian main is reviewed as a platform under the DFSG. Individual notices and distribution obligations still apply.

Capture overrides entrypoints with dpkg-query, find and tar. Containers run with an isolated network namespace, dropped capabilities, read-only root and no host mounts. To inspect built images before startup, use `--built-images APP_ID DB_ID`. Notice checks compare required installed paths and SHA-256 values for Psycopg, GPL/LGPL, libpq, libxcrypt, PGDG and the rebuilt gosu licenses. The distribution gate accepts explicitly reviewed expressions and simple conjunctions of admitted terms. New alternatives and unknown references require review.

The [historical artifact](https://github.com/eXPerience83/shift-manager/actions/runs/46913891540/artifacts/15624916733) was generated from `e736741e0b3a128cb0c981f19b2a53daf51c66ca`. Its ZIP SHA-256 is `4cbfcaeb5f4ce9c41791f3fadda61b29d308e8413b6fa87628e80ab8671ae6c7`. The app and DB identities are `sha256:ec5670271ffc2039afde374b57782f6373b32c2691f10d768f3c915c3a22a02d` and `sha256:4705bfa8efdba9ee5f5fccc896c60084810b112b3102f1f65b799a72ed89bbd7`. The artifact has 100 exact source/version groups across 246 installed binary occurrences. The [libxcrypt inputs](https://github.com/eXPerience83/shift-manager/tree/76bcaab501bae88d0bc1b230f9eba1e48c1736b2/third_party/notices/debian/libxcrypt) and historical ledger preserve the source composition. The concatenation of the exact Debian copyright template and LICENSING matches the installed notice in both images.

The existing image admission check compares every complete reviewed build-input SHA-256 in `image-license-policy.json` while producing each service's `platform-delta.json`. It retains `build_inputs_match` and adds a deterministic `build_input_mismatches` list with each affected relative path, expected SHA-256 and observed SHA-256 (null when missing); the CI log prints only those mismatches, using `MISSING` for absent files. A mismatch remains a blocker. This read-only diagnostic does not update expected values or admit a changed baseline. The existing workflow uploads the delta with `always()`, preserving mismatch evidence. Full-file fingerprints retain coverage of every change to the Dockerfiles and Compose input; inventory, provenance, notices, SBOM, vulnerability and distribution gates remain unchanged. Any fingerprint update requires a reviewed maintenance change against exact generated image evidence. Mend's [hosted-app configuration documentation](https://docs.renovatebot.com/mend-hosted/hosted-apps-config/#allowed-post-upgrade-commands) states that only a limited, changing set of post-upgrade commands is allowed and directs users to the hosted app logs for the current `allowedCommands`; it does not publish a stable command list. Since availability cannot be established from the public docs alone, no hosted post-upgrade task is configured and Renovate remains the only updater.

The historical replay has 252 private CI license deferrals and no license blockers. Strict mode retains 248 unresolved license findings. Vulnerabilities are evaluated independently. See [Third-party use and distribution](THIRD_PARTY.md) for scenario-specific decisions.

## Proposed IONOS laboratory risk decision

The [e804f76 CI artifact](https://github.com/eXPerience83/shift-manager/actions/runs/46611994983/artifacts/15469077300) identifies Linux amd64 app `sha256:14ff4d744a3c2111b179ff7a4f142f7c6ff612d8ef36cc04d399754b8f504edd` and DB `sha256:3860175499816686007c5fc6d5a4500496b6cc6916495d091040851a665e424d`. Trivy 0.76.2 found the same 125 CI-policy matches across 21 CVEs, with no fixed version reported. The app has 53 HIGH and PostgreSQL has 71 HIGH plus CVE-2026-6653 CRITICAL in libxml2. These are CI identities, not the lab build's. Compared with 12ace3a, package/version/PURL/license entries and the reviewed Debian inventory have no delta. See #9 for the grouped evidence.

**Pending explicit maintainer decision.** Use the [pre-start procedure](TEST_DEPLOYMENT.md#4-build-audit-and-only-then-start) for exact clean source, local image IDs, fresh database, reports, SBOM, and strict gate result. If remediation is available in supported Trixie, prefer it and requalify. Debian lists a fix in later suites but no supported Trixie fix was established. A replacement supported base would require separate review and complete validation. Do not mix unstable packages into the current base. PostgreSQL XML remains a library exposure even with no approved XML ingestion. [Debian CVE tracker](https://security-tracker.debian.org/tracker/CVE-2026-6653)

Record the decision privately with the exact source/app/DB IDs, scanner version and database time, exact residual tuples, named operators and allowlisted routes, approved UTC start/end and owner. Proposed scope is one isolated, synthetic rehearsal, for at most 24 hours after approval or until testing finishes, whichever is earlier. Require private PostgreSQL, strict least-privilege app role, loopback-only app TCP, trusted HTTPS via the permissioned Unix socket, restricted SSH/HTTPS ingress and no XML imports or operator arbitrary SQL beyond reviewed operational commands. Preserve runtime hardening and use encrypted backups with an independent restore. The CI exception remains CI-only and expires on 2026-12-30 UTC.

Hold or stop on incomplete or stale scan, new or worsened findings, a supported fix, image/configuration drift, outside-allowlist reachability, actual data, control failure or a suspected incident. Isolate the workload and obtain a fresh decision before any restart. Production and distribution remain gated on security remediation/acceptance, legal authority, notices, source/relink obligations and complete artifact review. Host Nginx, OpenSSH and GnuPG are independently installed tools. At host preflight record exact Ubuntu package versions and corresponding copyright files; the CI SPDX describes only app and DB. Preserve the project license and verify the maintainer's private-use rights before running the lab. [Nginx license](https://nginx.org/en/docs/faq/license_copyright.html) · [OpenSSH licensing](https://www.openssh.org/history.html) · [GnuPG licensing](https://gnupg.org/faq/HACKING.html)

### 2026-12-16 — scoped shadow and gosu security refresh candidate

Run [49757439030](https://github.com/eXPerience83/shift-manager/actions/runs/49757439030), job 153283658190, exact source `d190275664be986c6ce2074720f0b3f6ec1cb16e`, artifact 16979232409 SHA-256 `beae79fcef795c33166e277caf9ed08c2235081cd3473062e3ce3db02359c95d` established the observed inventory delta. Signed Trixie security snapshot supplies login.defs and passwd 1:4.17.5-0+deb13u1 (shadow; [DSA-6714-1](https://security-tracker.debian.org/tracker/DSA-6714-1)). Both images differ from the approved native inventories in exactly these two package rows; explicitly pinned security updates are classified Debian main (project selected). The unchanged gosu source and module versions are rebuilt with official digest-pinned Go 1.27.5 ([release](https://go.dev/doc/devel/release#go1.27.5), [official image index](https://github.com/docker-library/repo-info/blob/master/repos/golang/remote/1.27.5-trixie.md)). Raw Go binary inventory differs only in stdlib version. Comparing the complete captured copyright/notice regular-file path and SHA-256 maps against previous artifact 16969990050 showed no changes for either image; shadow notices SHA-256 `305494b6f5f6bb65ead9160077d4fdf45ccdf06de7c958ff96f27a632b8729a3`; Go LICENSE and PATENTS retain their approved hashes. Updated only exact native inventory rows, inventory/build-input fingerprints, and Go stdlib identity/reference. The first run recorded 117 deferred/0 blocking vulnerabilities, strict release BLOCKED; license gate correctly rejected the stale inventories. This is candidate evidence, not independent review or final admission. Fresh full CI, inventory/notice equality and independent review required; no new exception beyond the separately reviewed SQLite entry, no scanner/gate changes, no expiry extension and no startup/distribution approval.
