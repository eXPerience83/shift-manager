# Python dependency admission (development and private test)

This is a version-scoped review of the Python lock, not legal clearance or an OCI SBOM.
The exact package inventory and observed Linux metadata are in [dependency-licenses.json](dependency-licenses.json).
Evidence: hosted CI run 46282262774 and the exact release pages listed in the inventory.
The approved expressions are deliberately explicit: the packaging OR expression has two permissive alternatives; arbitrary AND/OR expressions are not automatically interpreted or accepted. Unknown versions, scopes, sources, expressions and metadata fail the gate. Legacy metadata is matched exactly for reviewed versions only: asgiref and pluggy declare their licenses in the License field; pytest-django includes the BSD-3-Clause text; sqlparse uses a generic BSD classifier and its exact upstream LICENSE was reviewed. Preserve the notice files and applicable attribution.

Linux runtime graph: Django, asgiref, sqlparse, Gunicorn, psycopg. tzdata is locked for Windows only. Development-only: pytest, pytest-django, Ruff, iniconfig, packaging, pluggy, Pygments; colorama is Windows-only. The two Windows-only entries are reviewed from their exact PyPI releases but are not installed or validated by Linux CI; no Windows artifact approval.

## psycopg exception

Only the unmodified pure-Python psycopg 3.3.9 package (LGPL-3.0-only) is admitted for development/private testing. No binary or C extras are approved. The driver loads system libpq dynamically; see https://www.psycopg.org/psycopg3/docs/basic/install.html. System libpq and its dependencies must be inventoried in actual images. Do not distribute an image until #9 verifies the LGPL notices, corresponding source availability, replacement/relinking and applicable installation/reverse-engineering rights under https://www.gnu.org/licenses/lgpl-3.0.html. A successful dependency gate is not authorization to distribute under the project's PolyForm license. Do not bundle dev dependencies in the runtime image.

## CI tooling and remaining checks

uv 0.13.10 (MIT OR Apache-2.0) and pinned setup-uv are independently executed tooling, not runtime packages. The exact uv version is defined once in pyproject.toml (required-version); setup-uv reads that file, and the scoped Renovate regex manager maintains that pin. Ruff is locked in the dev group. Review exact tool/action licensing and any additional bundled components separately from the Python package inventory. CI verifies lock freshness, installs locked wheels without source builds in runtime-only then dev mode, and checks the actual installed package sets and metadata before executing tests. No dependency updater beyond Renovate; new versions require inventory review. Actual container licenses/notices, SBOM, vulnerability scans, full PostgreSQL integration and license evidence for any future assets remain open in #5/#9. No release or deployment.
