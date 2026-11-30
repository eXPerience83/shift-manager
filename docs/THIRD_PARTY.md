# Third-party use and distribution policy

See #9 for decisions and actual version/license review. This document is a policy, not a completed component inventory or legal clearance.

## Mandatory no-paid-license requirement

No feature, required development/build/test/security tool or deployment component may require a paid third-party software license or subscription for the intended commercial self-hosted use. Optional hosted tools are conveniences only: verify eligibility, limits and terms, and retain a practical independent no-paid-license fallback. Review the actual use case and exact versions, rules, assets, extras and transitive dependencies; reject or replace components whose terms do not permit the intended use without mandatory license fees. Infrastructure, domains, operational expenses and professional services are separate costs, not a promise of zero operating cost. No new paid service or purchase authorized.

Maintain three separate acceptance decisions:

- **Public source:** publish generic first-party code under the unchanged PolyForm Small Business license; preserve third-party notices and verify rights to contributions and assets. Public availability is not authorization for every company to use it.
- **Commercial self-hosted service:** before real use, confirm the applicable first-party rights and any separate written grant to the operating entity (including permission to build, install, run and maintain as needed); verify applicable third-party commercial-use and network-service terms, company approval, privacy/data protection and security acceptance. Browser users normally do not receive server binaries; check separately any browser-delivered assets and transfers between legal entities. Do not publish organization-specific permissions or agreements.
- **Artifact distribution:** if delivering source bundles, container images or other copies, review the actual contents and recipient/legal-entity boundary; comply with notices, source availability, replacement/relink and other applicable license obligations. Keep strict distribution review distinct from private synthetic CI. No assumption that deployment on a company server avoids distribution obligations, and no legal clearance solely from a scanner.

Initial delivery is public generic source/build instructions and local image builds on the authorized deployment host, without public precompiled image publication. This does not resolve obligations for a transfer to a separate entity or authorize actual use. Use independently executable license-reviewed tools rather than relying on a hosted free tier or restricted engine for a mandatory capability. CodeQL remains on hold; CodeRabbit is supplementary, not a prerequisite for the product to run. The owner-approved no-paid-license requirement does not change PolyForm, grant third-party rights, waive security gates or authorize production. Legal or data-protection ambiguities must be resolved with the appropriate rights holder/company/legal reviewer before real use.

## Scope

| Class | Examples (candidates until admitted) | Evidence required |
| --- | --- | --- |
| Runtime application | Django, Gunicorn, database driver, MFA packages | Exact locked runtime graph, upstream terms, notices, source/relink obligations where applicable, actual final image SBOM |
| Shipped assets | JavaScript/CSS, icons, fonts, PWA assets | Exact source, version, digest or lock, applicable licenses and notices |
| Development/build/CI only | Ruff, mypy, Biome if justified, pytest, Playwright, uv, SAST, Trivy | Exact tool pins/locks where applicable, permitted usage and separate inventory or lock evidence; no false runtime SBOM entries |
| Hosted service | Renovate, CodeRabbit, GitHub Actions | Scope, access, service terms and privacy; not packaged components unless bytes are actually shipped |
| Separate service image | PostgreSQL, reverse proxy if distributed | Exact image digest, provenance, separate SBOM/notice evidence as applicable |

Use multi-stage builds and install only the locked runtime dependency group in the final application image. Do not copy the entire development virtual environment, tool caches, browser, test tree or build toolchain. Keep notices for components actually distributed, including transitive libraries and OS packages. A tool that is redistributed in a source archive, builder image or final image must be accounted for in that artifact even if its normal role is development. Do not infer distribution from its name or group alone.

## Evidence and gates

- Review direct/transitive lock, actual installed/runtime package metadata, static assets and base image contents; distinguish SPDX AND/OR expressions, missing metadata and scoped reviewed exceptions. A tool-use exception does not automatically permit distribution. Unknown/unapproved terms in selected application dependencies, shipped assets or newly introduced components require resolution before admission, not silent normalization. Inherited packages in reviewed upstream OS/database images are inventoried in private synthetic CI; unresolved scanner classifications remain visible for distribution review. Generate a complete machine-produced platform inventory and its delta in the CI artifact; adopt it only after review of relevant provenance, base/direct-package changes and applicable terms. No manual per-package legal waiver exercise or automatic admission. Use Debian copyright metadata for focused obligations review. Verify source, digest, new direct APT packages and source-built binaries on each relevant PR. Do not equate the scanner's repository class with cryptographic provenance.
- Use native Renovate as version owner; dependency changes carry matching lock and applicable license/notice changes. No second updater for the same inputs. Before dependency-bearing merges, implement license admission for actual selected graph and verify repository dependency-review coverage.
- Generate SPDX JSON for each actual distributable OCI image using a reviewed pinned scanner (Trivy candidate), validate the document and associate it with exact source and image identity. Maintain a separate development/tool inventory; do not copy it into runtime SBOM. Supplement scanner omissions with exact verified evidence for shipped assets or standalone binaries. Validate shipped notices against actual artifact contents; review obligations not inferable from SBOM.
- Keep reports/notice files without confidential values. SBOM generation and vulnerability scanning belong in CI/build environment, not a service on the application server. No release until applicable evidence passes; periodic review of licenses and published immutable image vulnerabilities can be added once artifacts exist.

CodeQL engine remains on hold under #9. The SAST pilot #10 is a separate implementation task. The lock license gate and image audit are implemented separately; passing private CI is not redistribution clearance. See IMAGE_AUDIT.md for current scope and remaining acceptance.
