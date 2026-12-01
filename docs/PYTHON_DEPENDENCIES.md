# Python dependency admission (development and private test)

This is a version-scoped review of the Python lock, not legal clearance or an OCI SBOM.
The exact package inventory and observed Linux metadata are in [dependency-licenses.json](dependency-licenses.json).
Evidence: hosted CI run 46282262774 and the exact release pages listed in the inventory.
The approved expressions are deliberately explicit: the packaging OR expression has two permissive alternatives; arbitrary AND/OR expressions are not automatically interpreted or accepted. Unknown versions, scopes, sources, expressions and metadata fail the gate. Legacy metadata is matched exactly for reviewed versions only: asgiref and pluggy declare their licenses in the License field; pytest-django includes the BSD-3-Clause text; sqlparse uses a generic BSD classifier and its exact upstream LICENSE was reviewed. Preserve the notice files and applicable attribution.

Linux runtime graph: Django, asgiref, sqlparse, Gunicorn, psycopg. tzdata is locked for Windows only. Development-only: pytest, pytest-django, Ruff, iniconfig, packaging, pluggy, Pygments; colorama is Windows-only. The two Windows-only entries are reviewed from their exact PyPI releases but are not installed or validated by Linux CI; no Windows artifact approval.

## psycopg exception

Only the unmodified pure-Python psycopg 3.3.9 package (LGPL-3.0-only) is admitted for development/private testing. No binary or C extras are approved. The driver loads system libpq dynamically; see https://www.psycopg.org/psycopg3/docs/basic/install.html. System libpq and its dependencies must be inventoried in actual images. Do not distribute an image until #9 verifies the LGPL notices, corresponding source availability, replacement/relinking and applicable installation/reverse-engineering rights under https://www.gnu.org/licenses/lgpl-3.0.html. A successful dependency gate is not authorization to distribute under the project's PolyForm license. Do not bundle dev dependencies in the runtime image.

## CI tooling and remaining checks

uv 0.13.10 (MIT OR Apache-2.0) and pinned setup-uv are independently executed tooling, not runtime packages. The exact uv version is defined once in pyproject.toml (required-version); setup-uv reads that file, and the scoped Renovate regex manager maintains that pin. Ruff is locked in the dev group. Review exact tool/action licensing and any additional bundled components separately from the Python package inventory. CI verifies lock freshness, installs locked wheels without source builds in runtime-only then dev mode, and checks the actual installed package sets and metadata before executing tests. No dependency updater beyond Renovate; new versions require inventory review. Actual container licenses/notices, SBOM, vulnerability scans and license evidence for any future assets remain open in #5/#9. PostgreSQL integration and private container smoke tests are implemented and validated. No release or deployment.

## Renovate maintenance

Renovate is the single update owner. Group PostgreSQL version changes across the CI service and Compose; group PostgreSQL digest-only refreshes separately. Coordinate Python patch updates across setup-python and the Docker base; major/minor Python changes require separate compatibility review. The uv toolchain version and builder image remain grouped. No group implies automatic acceptance: verify the exact pins, license inventory and CI/Compose consistency, including version assertions and documentation when the PostgreSQL major changes.

Enable native pep621 lock-file maintenance weekly (Monday before 04:00 UTC). Renovate 45.5.0's uv processor delegates maintenance to `uv lock --upgrade` using the project Python and uv constraints. The project's `exclude-newer = "3 days"` remains active (the genuine lock records `exclude-newer-span = "P3D"`); ordinary PyPI proposals retain strict release timestamp and age checks. Review actual lock-only changes, hashes and version-specific inventory, and do not merge failing admission checks. No automatic merge, duplicate updater or security-age bypass. The first hosted extraction/maintenance proposal still needs observation; the local validator alone does not prove hosted grouping. Debian snapshot maintenance remains separate (#9); do not assume Renovate refreshes dated archive URLs.


## Staff MFA

PyOTP 2.12.2 provides RFC 6238 verification. Cryptography 50.0.2 provides authenticated encryption of persisted seeds. The locked Linux CPython graph also adds cffi 2.1.1 and pycparser 3.12. The installed wheel metadata and license files are recorded in `dependency-licenses.json`. MIT-0 and Apache-2.0 OR BSD-3-Clause are permissive expressions and the checker still requires exact version and metadata matches. Trivy identified both expressions in the installed METADATA and SPDX report in [run 46540894121](https://github.com/eXPerience83/shift-manager/actions/runs/46540894121). Its default classification left MIT-0 uncategorized. The scanner classifies that SPDX identifier as permissive and still reports it. The OCI gate also recognizes the exact dual expression for cryptography. Unclassified or missing evidence still fails. [Trivy license classification](https://trivy.dev/docs/latest/guide/scanner/license/)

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
