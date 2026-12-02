"""Evaluate full Trivy reports; strict by default, bounded private CI exception."""

import argparse
import collections
import csv
import functools
import hashlib
import json
import posixpath
import re
import tarfile
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

DOCS = Path(__file__).resolve().parents[1] / "docs"
REPO_ROOT = DOCS.parent
POLICY = DOCS / "private-ci-vulnerabilities.json"
LICENSE_POLICY = DOCS / "image-license-policy.json"
SPDX_CATALOG = DOCS / "spdx-license-catalog.json"
SOURCE_LICENSE_EVIDENCE = DOCS / "source-license-evidence.json"
PYTHON_LICENSE_POLICY = DOCS / "dependency-licenses.json"
PSYCOPG_LICENSE_PATH = "usr/share/doc/shift-manager/psycopg-3.3.9-LICENSE.txt"
PSYCOPG_LICENSE_SHA256 = "e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118"


def reviewed_keys(policy, today):
    approved = date.fromisoformat(policy["approved_on"])
    expires = date.fromisoformat(policy["expires_on"])
    if policy["scope"] != "private-synthetic-ci" or not 0 < (expires - approved).days <= 30:
        raise ValueError("Invalid private CI exception scope or duration")
    keys = set()
    for entry in policy["entries"]:
        if not entry["rationale"] or not entry["reference"]:
            raise ValueError("Missing individual exception rationale or reference")
        for match in entry["matches"]:
            key = (
                match["service"],
                entry["id"],
                match["package"],
                match["version"],
                match["severity"],
            )
            if key in keys or not all(key):
                raise ValueError("Duplicate or incomplete exception")
            keys.add(key)
    return keys if approved <= today < expires else set()


def classify(service, report, policy, keys):
    metadata = report["Metadata"]
    results = report["Results"]
    if not any(
        result.get("Class") == "os-pkgs" and result.get("Type") == "debian" for result in results
    ):
        raise ValueError(f"{service}: missing Debian OS coverage")
    compatible = (
        policy is not None
        and metadata["OS"] == policy["os"]
        and metadata["ImageConfig"]["architecture"] == policy["architecture"]
    )
    counts = collections.Counter()
    accepted = []
    blocked = []
    for result in results:
        vulnerabilities = result.get("Vulnerabilities", [])
        if not isinstance(vulnerabilities, list):
            raise ValueError(f"{service}: malformed vulnerability list")
        for vuln in vulnerabilities:
            fixed = vuln.get("FixedVersion", "")
            if not isinstance(fixed, str):
                raise ValueError(f"{service}: malformed fixed version")
            severity = vuln["Severity"]
            if severity not in {"UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL"}:
                raise ValueError(f"{service}: invalid vulnerability severity")
            counts[severity] += 1
            if severity not in {"HIGH", "CRITICAL"}:
                continue
            key = (
                service,
                vuln["VulnerabilityID"],
                vuln["PkgName"],
                vuln["InstalledVersion"],
                severity,
            )
            if (
                compatible
                and result.get("Class") == "os-pkgs"
                and result.get("Type") == "debian"
                and vuln.get("DataSource", {}).get("ID") == "debian"
                and not fixed
                and key in keys
            ):
                accepted.append(key)
            else:
                blocked.append(key)
    return counts, accepted, blocked


def validate_sbom(service, sbom):
    """Validate the SPDX 2.3 structure required by this gate, not legal clearance."""
    if (
        sbom["spdxVersion"] != "SPDX-2.3"
        or sbom["dataLicense"] != "CC0-1.0"
        or sbom["SPDXID"] != "SPDXRef-DOCUMENT"
        or not all(
            isinstance(sbom[key], str) and sbom[key] for key in ("name", "documentNamespace")
        )
    ):
        raise ValueError(f"{service}: invalid SPDX document metadata")
    creation = sbom["creationInfo"]
    creators = creation["creators"]
    if (
        not isinstance(creators, list)
        or not creators
        or not all(isinstance(creator, str) and creator for creator in creators)
        or datetime.fromisoformat(creation["created"]).tzinfo is None
    ):
        raise ValueError(f"{service}: invalid SPDX creation information")
    packages = sbom["packages"]
    if not isinstance(packages, list) or not packages:
        raise ValueError(f"{service}: missing SPDX package inventory")
    ids = {sbom["SPDXID"]}
    for package in packages:
        identifier = package["SPDXID"]
        if (
            not isinstance(identifier, str)
            or not identifier.startswith("SPDXRef-")
            or identifier in ids
            or not all(
                isinstance(package[key], str) and package[key]
                for key in ("name", "downloadLocation")
            )
        ):
            raise ValueError(f"{service}: invalid or duplicate SPDX package identifier")
        ids.add(identifier)
    return {package["name"].lower() for package in packages}


def license_inventory(report):
    """Associate license findings with exactly one scanned package identity."""
    index = collections.defaultdict(list)
    identities = set()
    for result in report["Results"]:
        if result.get("Class") not in {"os-pkgs", "lang-pkgs"}:
            continue
        target = "OS Packages" if result["Class"] == "os-pkgs" else result["Target"]
        for package in result.get("Packages", []):
            name = package["Name"].lower()
            version = package["Version"]
            if package.get("Release"):
                version += "-" + package["Release"]
            if package.get("Epoch"):
                version = f"{package['Epoch']}:{version}"
            purl = package["Identifier"]["PURL"]
            identity = (name, version, purl)
            index[(target, name, package.get("FilePath", ""))].append(identity)
            identities.add(identity)
    return index, identities


def verify_app_inventory(sbom, inventory, python_policy):
    """Require the reviewed Linux runtime graph in both scanner outputs."""
    expected = {
        (item["name"], item["version"], f"pkg:pypi/{item['name']}@{item['version']}")
        for item in python_policy["packages"]
        if item["scope"] == "runtime" and item["metadata"] is not None
    }
    installed = {
        (package["name"].lower(), package.get("versionInfo"), ref["referenceLocator"])
        for package in sbom["packages"]
        for ref in package.get("externalRefs", [])
        if ref.get("referenceType") == "purl"
    }
    missing = expected - (installed & inventory)
    if not expected or missing:
        detail = ", ".join(name for name, _, _ in sorted(missing)) or "empty reviewed graph"
        raise ValueError(f"app: missing expected Python runtime package coverage: {detail}")


def official_platform_inventory(report, inventory):
    """Select official Debian identities from the actual scanner inventory."""
    official = {
        (package["Name"].lower(), package["Identifier"]["PURL"])
        for result in report["Results"]
        if result.get("Class") == "os-pkgs" and result.get("Type") == "debian"
        for package in result.get("Packages", [])
        if package.get("Repository", {}).get("Class") == "official"
        and package["Identifier"]["PURL"].startswith("pkg:deb/debian/")
    }
    return {key for key in inventory if (key[0], key[2]) in official}


def platform_proposal(current, reviewed):
    """Generate evidence for review, never modify or approve the policy."""
    previous = {
        (service, item["name"], item["version"], item["purl"])
        for item in reviewed.get("packages", [])
        for service in item["services"]
    }
    actual = {(service, *key) for service, identities in current.items() for key in identities}

    def grouped(rows):
        packages = collections.defaultdict(list)
        for service, name, version, purl in sorted(rows):
            packages[(name, version, purl)].append(service)
        return [
            {"services": services, "name": name, "version": version, "purl": purl}
            for (name, version, purl), services in sorted(packages.items())
        ]

    return {
        "status": "UNREVIEWED_CANDIDATE",
        "packages": grouped(actual),
        "added": grouped(actual - previous),
        "removed": grouped(previous - actual),
    }


def spdx_expression_status(expression, allowed, declared_license_refs=()):
    """Return ALLOWED, NOT_ADMITTED, UNKNOWN_IDENTIFIER or INVALID_SYNTAX."""
    if not isinstance(expression, str) or not expression:
        return "INVALID_SYNTAX"
    identifier = (
        r"(?:DocumentRef-[A-Za-z0-9.-]+:)?LicenseRef-[A-Za-z0-9.-]+|[A-Za-z0-9][A-Za-z0-9.+-]*"
    )
    tokens = re.findall(rf"\s*(\(|\)|AND\b|OR\b|WITH\b|{identifier})", expression)
    if "".join(tokens) != re.sub(r"\s+", "", expression):
        return "INVALID_SYNTAX"
    position = 0

    def primary():
        nonlocal position
        if position >= len(tokens):
            raise ValueError("missing SPDX expression term")
        if tokens[position] == "(":
            position += 1
            node = disjunction()
            if position >= len(tokens) or tokens[position] != ")":
                raise ValueError("unclosed SPDX expression group")
            position += 1
            return node
        identifier = tokens[position]
        if identifier in {"AND", "OR", "WITH", ")"}:
            raise ValueError("unexpected SPDX expression operator")
        position += 1
        if position < len(tokens) and tokens[position] == "WITH":
            position += 1
            if position >= len(tokens) or tokens[position] in {"AND", "OR", "WITH", "(", ")"}:
                raise ValueError("missing SPDX exception identifier")
            identifier += " WITH " + tokens[position]
            position += 1
        return ("license", identifier)

    def conjunction():
        nonlocal position
        nodes = [primary()]
        while position < len(tokens) and tokens[position] == "AND":
            position += 1
            nodes.append(primary())
        return ("AND", nodes) if len(nodes) > 1 else nodes[0]

    def disjunction():
        nonlocal position
        nodes = [conjunction()]
        while position < len(tokens) and tokens[position] == "OR":
            position += 1
            nodes.append(conjunction())
        return ("OR", nodes) if len(nodes) > 1 else nodes[0]

    try:
        tree = disjunction()
        if position != len(tokens):
            return "INVALID_SYNTAX"
    except ValueError:
        return "INVALID_SYNTAX"

    license_ids, exception_ids = spdx_identifier_sets()
    license_ids = {item.casefold(): item for item in license_ids}
    exception_ids = {item.casefold(): item for item in exception_ids}
    refs = {item.casefold(): item for item in declared_license_refs}

    def identifiers(node):
        operator, value = node
        if operator == "license":
            if " WITH " in value:
                license_id, exception_id = value.split(" WITH ", 1)
                return [(license_id, "license"), (exception_id, "exception")]
            return [(value, "license")]
        return [identifier for child in value for identifier in identifiers(child)]

    canonical = {}
    for identifier, kind in identifiers(tree):
        if identifier.casefold() in {"none", "noassertion"}:
            return "INVALID_SYNTAX"
        if kind == "license" and identifier.casefold().startswith(("licenseref-", "documentref-")):
            ref = refs.get(identifier.casefold())
            if ref is None:
                return "UNKNOWN_IDENTIFIER"
            canonical[identifier] = ref
        elif kind == "license":
            base_id = identifier[:-1] if identifier.endswith("+") else identifier
            canonical_id = license_ids.get(base_id.casefold())
            if canonical_id is None:
                return "UNKNOWN_IDENTIFIER"
            canonical[identifier] = canonical_id + ("+" if identifier.endswith("+") else "")
        else:
            exception = exception_ids.get(identifier.casefold())
            if exception is None:
                return "UNKNOWN_IDENTIFIER"
            canonical[identifier] = exception

    def permitted(node):
        operator, value = node
        if operator == "license":
            if " WITH " in value:
                license_id, exception_id = value.split(" WITH ", 1)
                value = f"{canonical[license_id]} WITH {canonical[exception_id]}"
            else:
                value = canonical[value]
            return value.casefold() in {item.casefold() for item in allowed}
        checks = [permitted(child) for child in value]
        return any(checks) if operator == "OR" else all(checks)

    return "ALLOWED" if permitted(tree) else "NOT_ADMITTED"


@functools.lru_cache(maxsize=1)
def spdx_identifier_sets():
    catalog = json.loads(SPDX_CATALOG.read_text(encoding="utf-8"))
    return set(catalog["licenses"]), set(catalog["exceptions"])


def read_doc_directory_aliases(path):
    """Read and validate directory symlinks whose targets stay under /usr/share/doc."""
    aliases = {}
    root = "/usr/share/doc"
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.reader(source, delimiter="\t")
        for row in reader:
            if len(row) != 2:
                raise ValueError(f"{path.name}: malformed documentation directory alias")
            alias, target = row
            if (
                not alias.startswith(root + "/")
                or posixpath.normpath(alias) != alias
                or not target
                or any(part in {"", ".", ".."} for part in Path(alias).parts[4:])
            ):
                raise ValueError(f"{path.name}: unsafe documentation directory alias")
            resolved = posixpath.normpath(
                target
                if target.startswith("/")
                else posixpath.join(posixpath.dirname(alias), target)
            )
            if resolved != root and not resolved.startswith(root + "/"):
                raise ValueError(f"{path.name}: documentation alias escapes /usr/share/doc")
            if alias in aliases and aliases[alias] != resolved:
                raise ValueError(f"{path.name}: ambiguous documentation directory alias")
            aliases[alias] = resolved
    return aliases


def resolve_doc_directory(path, aliases):
    """Resolve validated directory aliases without allowing paths outside the doc tree."""
    root = "/usr/share/doc"
    if not path.startswith(root + "/"):
        return None
    current = path
    visited = set()
    while True:
        matches = [
            alias for alias in aliases if current == alias or current.startswith(alias + "/")
        ]
        if not matches:
            return current
        alias = max(matches, key=len)
        if alias in visited:
            return None
        visited.add(alias)
        current = aliases[alias] + current[len(alias) :]
        if current != root and not current.startswith(root + "/"):
            return None


def inspect_notice_archives(reports, *, required=False):
    """Hash regular notice files and validate required runtime license texts."""
    manifest = {"status": "NOT_COLLECTED_LEGACY_ARTIFACT", "images": {}}
    for service in ("app", "db"):
        path = reports / f"{service}-copyrights.tar"
        if not path.exists():
            if required:
                raise ValueError(f"{service}: missing installed notice archive")
            continue
        files = {}
        sizes = {}
        with tarfile.open(path, "r:") as archive:
            for member in archive.getmembers():
                if member.isdir():
                    continue
                name = member.name
                parts = Path(name).parts
                if Path(name).is_absolute() or ".." in parts or not member.isfile():
                    raise ValueError(f"{service}: unsafe or non-regular notice archive entry")
                stream = archive.extractfile(member)
                if stream is None:
                    raise ValueError(f"{service}: unreadable notice archive entry")
                content = stream.read()
                if name in files:
                    raise ValueError(f"{service}: duplicate notice archive path: {name}")
                files[name] = hashlib.sha256(content).hexdigest()
                sizes[name] = len(content)
        if not files:
            raise ValueError(f"{service}: empty installed notice archive")
        alias_path = reports / f"{service}-doc-directory-aliases.tsv"
        if required and not alias_path.exists():
            raise ValueError(f"{service}: missing documentation directory alias inventory")
        aliases = read_doc_directory_aliases(alias_path) if alias_path.exists() else {}
        manifest["images"][service] = {
            "archive_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "file_count": len(files),
            "files": files,
            "file_sizes": sizes,
            "doc_directory_aliases": aliases,
        }
    if len(manifest["images"]) == 2:
        app_files = manifest["images"]["app"]["files"]
        required_gosu_notices = {
            "usr/local/share/doc/shift-gosu/gosu/LICENSE",
            "usr/local/share/doc/shift-gosu/go/LICENSE",
            "usr/local/share/doc/shift-gosu/moby-user/LICENSE",
            "usr/local/share/doc/shift-gosu/x-sys/LICENSE",
        }
        psycopg_license = app_files.get(PSYCOPG_LICENSE_PATH) == PSYCOPG_LICENSE_SHA256
        app_sizes = manifest["images"]["app"]["file_sizes"]
        db_sizes = manifest["images"]["db"]["file_sizes"]
        checks = {
            "psycopg_license": psycopg_license,
            "libpq_copyright": app_sizes.get("usr/share/doc/libpq5/copyright", 0) > 0,
            "lgpl_3_text": app_sizes.get("usr/share/common-licenses/LGPL-3", 0) > 0,
            "gosu_component_licenses": all(
                db_sizes.get(path, 0) > 0 for path in required_gosu_notices
            ),
        }
        manifest["required_notice_checks"] = checks
        manifest["status"] = "COMPLETE" if all(checks.values()) else "INCOMPLETE"
        if required and manifest["status"] != "COMPLETE":
            missing = sorted(key for key, passed in checks.items() if not passed)
            raise ValueError("Missing required installed license notices: " + ", ".join(missing))
    return manifest


def reconcile_source_notice_evidence(notice_manifest, source_ledger, source_metadata=None):
    """Compare exact installed copyright files with retained source evidence."""
    if notice_manifest.get("status") != "COMPLETE":
        return {"status": "UNAVAILABLE", "groups": [], "summary": {}}

    source_metadata = source_metadata or {}
    result = []
    counts = {}
    for group in source_ledger["groups"]:
        evidence = group.get("license_file_evidence", [])
        if isinstance(evidence, dict):
            evidence = [evidence]
        exact_hashes = {
            item["sha256"]
            for item in evidence
            if item.get("path") == "debian/copyright" and item.get("sha256")
        }
        generated_compositions = group.get("generated_notice_compositions", [])
        group_result = {
            "source_package": group["source_package"],
            "source_version": group["source_version"],
            "provider": group["provider"],
            "images": {},
        }
        for service in group["images"]:
            image = notice_manifest["images"][service]
            installed = image["files"]
            aliases = image.get("doc_directory_aliases", {})
            exact = []
            present = []
            binary_results = []
            for binary in group["binary_packages"]:
                if service not in binary["images"]:
                    continue
                name = binary["name"]
                purl = urlsplit(binary.get("purl", ""))
                architecture = parse_qs(purl.query).get("arch", [None])[0]
                current = source_metadata.get(service, {}).get(
                    (name.lower(), binary["version"], architecture)
                )
                logical_path = f"/usr/share/doc/{name}/copyright"
                resolved = resolve_doc_directory(logical_path, aliases)
                notice_path = resolved.lstrip("/") if resolved else None
                digest = installed.get(notice_path) if notice_path else None
                if digest is not None:
                    present.append(notice_path)
                source_matches = current == (group["source_package"], group["source_version"])
                if source_matches and digest in exact_hashes:
                    status = "MATCHED_EXACT_SOURCE_COPYRIGHT"
                    exact.append(name)
                elif source_matches and digest is not None:
                    status = generated_notice_status(
                        digest, notice_path, evidence, generated_compositions
                    )
                    if status is None and any(
                        item.get("path") == "debian/copyright.in" for item in evidence
                    ):
                        status = "TEMPLATE_AND_INSTALLED_COPYRIGHT_PRESENT_REVIEW_GENERATION"
                    elif status is None:
                        status = "INSTALLED_COPYRIGHT_DIFFERS_FROM_SOURCE_EVIDENCE"
                elif current is None:
                    status = "CURRENT_DPKG_SOURCE_IDENTITY_UNAVAILABLE"
                elif not source_matches:
                    status = "CURRENT_DPKG_SOURCE_IDENTITY_MISMATCH"
                elif digest is None:
                    status = "INSTALLED_COPYRIGHT_NOT_FOUND"
                elif any(item.get("path") == "debian/copyright.in" for item in evidence):
                    status = "TEMPLATE_AND_INSTALLED_COPYRIGHT_PRESENT_REVIEW_GENERATION"
                else:
                    status = "INSTALLED_COPYRIGHT_DIFFERS_FROM_SOURCE_EVIDENCE"
                binary_results.append(
                    {
                        "binary_package": name,
                        "status": status,
                        "installed_copyright_path": notice_path,
                    }
                )
            if binary_results and all(
                item["status"] == "MATCHED_EXACT_SOURCE_COPYRIGHT" for item in binary_results
            ):
                status = "MATCHED_EXACT_SOURCE_COPYRIGHT"
            elif binary_results and all(
                item["status"] == "TEMPLATE_AND_INSTALLED_COPYRIGHT_PRESENT_REVIEW_GENERATION"
                for item in binary_results
            ):
                status = "TEMPLATE_AND_INSTALLED_COPYRIGHT_PRESENT_REVIEW_GENERATION"
            elif binary_results and all(
                item["status"] == "MATCHED_GENERATED_SOURCE_COMPOSITION" for item in binary_results
            ):
                status = "MATCHED_GENERATED_SOURCE_COMPOSITION"
            elif binary_results and all(
                item["status"] == "GENERATED_NOTICE_HASH_MATCH_SOURCE_INPUTS_NOT_RETAINED"
                for item in binary_results
            ):
                status = "GENERATED_NOTICE_HASH_MATCH_SOURCE_INPUTS_NOT_RETAINED"
            else:
                status = "REVIEW_REQUIRED"
            group_result["images"][service] = {
                "status": status,
                "binary_packages": [item["binary_package"] for item in binary_results],
                "installed_copyright_paths": [path for path in present],
                "exact_source_matches": exact,
                "binary_results": binary_results,
            }
        statuses = {item["status"] for item in group_result["images"].values()}
        group_result["status"] = (
            "MATCHED_EXACT_SOURCE_COPYRIGHT"
            if statuses == {"MATCHED_EXACT_SOURCE_COPYRIGHT"}
            else "MATCHED_GENERATED_SOURCE_COMPOSITION"
            if statuses == {"MATCHED_GENERATED_SOURCE_COMPOSITION"}
            else "GENERATED_NOTICE_HASH_MATCH_SOURCE_INPUTS_NOT_RETAINED"
            if statuses == {"GENERATED_NOTICE_HASH_MATCH_SOURCE_INPUTS_NOT_RETAINED"}
            else "TEMPLATE_AND_INSTALLED_COPYRIGHT_PRESENT_REVIEW_GENERATION"
            if statuses == {"TEMPLATE_AND_INSTALLED_COPYRIGHT_PRESENT_REVIEW_GENERATION"}
            else "REVIEW_REQUIRED"
        )
        counts[group_result["status"]] = counts.get(group_result["status"], 0) + 1
        result.append(group_result)
    return {"status": "COMPLETE", "summary": counts, "groups": result}


def generated_notice_status(installed_sha256, installed_path, evidence, compositions):
    """Verify a generated installed notice against pinned source inputs."""
    evidence_by_path = {item.get("path"): item for item in evidence if item.get("path")}
    for composition in compositions:
        if composition.get("installed_path") != installed_path:
            continue
        if composition.get("sha256") != installed_sha256:
            continue
        inputs = composition.get("input_paths", [])
        if not inputs or any(path not in evidence_by_path for path in inputs):
            return None
        source_bytes = []
        missing = False
        for path in inputs:
            source = evidence_by_path[path]
            retained_path = source.get("retained_path")
            candidate = (REPO_ROOT / retained_path).resolve() if retained_path else None
            if candidate is not None and not candidate.is_relative_to(REPO_ROOT.resolve()):
                return "GENERATED_SOURCE_INPUT_PATH_UNSAFE"
            if candidate is None or not candidate.is_file():
                missing = True
                continue
            payload = candidate.read_bytes()
            if hashlib.sha256(payload).hexdigest() != source.get("sha256"):
                return "GENERATED_SOURCE_INPUT_HASH_MISMATCH"
            source_bytes.append(payload)
        if missing:
            return "GENERATED_NOTICE_HASH_MATCH_SOURCE_INPUTS_NOT_RETAINED"
        if hashlib.sha256(b"".join(source_bytes)).hexdigest() == installed_sha256:
            return "MATCHED_GENERATED_SOURCE_COMPOSITION"
        return "GENERATED_SOURCE_COMPOSITION_MISMATCH"
    return None


def annotate_evidence_backed_license_blocks(
    blocked, source_ledger, notice_reconciliation, policy, notice_manifest, python_policy=None
):
    """Keep strict blocks while replacing scanner gaps with exact source evidence."""
    if python_policy is None:
        python_policy = json.loads(PYTHON_LICENSE_POLICY.read_text(encoding="utf-8"))
    source_rows = {}
    for group in source_ledger["groups"]:
        for binary in group["binary_packages"]:
            for service in binary["images"]:
                image_evidence = notice_reconciliation.get("groups", [])
                match = next(
                    (
                        item
                        for item in image_evidence
                        if item["source_package"] == group["source_package"]
                        and item["source_version"] == group["source_version"]
                    ),
                    None,
                )
                service_evidence = match.get("images", {}).get(service, {}) if match else {}
                binary_status = next(
                    (
                        item["status"]
                        for item in service_evidence.get("binary_results", [])
                        if item["binary_package"] == binary["name"]
                    ),
                    None,
                )
                source_rows[(service, binary["name"], binary["version"])] = {
                    "status": binary_status,
                    "provider": group.get("provider"),
                    "source_package": group["source_package"],
                    "dep5_license_field_values": group.get("dep5_license_field_values", []),
                    "non_dep5_source_terms": group.get("non_dep5_source_terms"),
                }

    reviewed_gosu = policy.get("reviewed_gosu", {})
    reviewed_modules = {
        (module["name"], module["version"]) for module in reviewed_gosu.get("modules", [])
    }
    notice_checks = notice_manifest.get("required_notice_checks", {})
    gosu_notices_verified = notice_checks.get("gosu_component_licenses") is True
    python_licenses = {
        (package["name"], package["version"]): package.get("license")
        for package in python_policy.get("packages", [])
        if package.get("license")
    }

    result = []
    for service, name, version, reason in blocked:
        source = source_rows.get((service, name, version))
        source_status = source.get("status") if source else None
        if reason in {
            "missing package identity or detected license coverage",
            "unknown scanner license classification",
            "valid SPDX expression not admitted by policy",
        }:
            if source_status == "MATCHED_EXACT_SOURCE_COPYRIGHT":
                if reason == "missing package identity or detected license coverage":
                    reason = "exact source identity and installed copyright matched; distribution obligations pending"
                elif source["provider"] == "PGDG":
                    reason = (
                        "valid SPDX expression not admitted by strict distribution policy; "
                        if reason == "valid SPDX expression not admitted by policy"
                        else "PGDG source license terms and installed copyright matched; "
                    ) + "per-file terms, signature and commercial-use review pending"
                elif not source["dep5_license_field_values"] and source["non_dep5_source_terms"]:
                    prefix = (
                        "valid SPDX expression not admitted by strict distribution policy; "
                        if reason == "valid SPDX expression not admitted by policy"
                        else ""
                    )
                    reason = prefix + (
                        "exact non-DEP-5 source copyright terms identified and installed notice matched; "
                        "binary file scope and distribution obligations pending"
                    )
                elif not source["dep5_license_field_values"]:
                    prefix = (
                        "valid SPDX expression not admitted by strict distribution policy; "
                        if reason == "valid SPDX expression not admitted by policy"
                        else ""
                    )
                    reason = prefix + (
                        "exact source copyright and installed notice matched; license-term extraction "
                        "is incomplete; source/file-scope review pending"
                    )
                elif reason == "unknown scanner license classification":
                    reason = (
                        "source-level DEP-5 license terms identified and installed copyright matched; "
                        "binary file scope and distribution obligations pending"
                    )
                else:
                    reason = (
                        "valid SPDX expression not admitted by strict distribution policy; exact "
                        "source copyright matched; binary file scope and distribution obligations pending"
                    )
            elif source_status == "TEMPLATE_AND_INSTALLED_COPYRIGHT_PRESENT_REVIEW_GENERATION":
                reason = (
                    "exact source template and installed generated copyright found; "
                    "generation, license-term and file-scope review pending"
                )
            elif source_status in {
                "MATCHED_GENERATED_SOURCE_COMPOSITION",
                "GENERATED_NOTICE_HASH_MATCH_SOURCE_INPUTS_NOT_RETAINED",
            }:
                reason = (
                    "installed generated notice hash matches its reviewed source composition; "
                    "file-scope and distribution obligations pending"
                )
            elif (
                service == "app"
                and name == "psycopg"
                and (name, version) in python_licenses
                and notice_checks.get("psycopg_license") is True
                and notice_checks.get("lgpl_3_text") is True
                and notice_checks.get("libpq_copyright") is True
            ):
                reason = (
                    f"{python_licenses[(name, version)]} verified for Psycopg with installed "
                    "license/libpq notices; conveyance and relinking obligations pending"
                )
            elif service == "db" and name == "usr/local/bin/gosu" and gosu_notices_verified:
                reason = (
                    "reviewed gosu source and retained notices; distribution obligations pending"
                )
            elif service == "db" and (name, version) in reviewed_modules and gosu_notices_verified:
                reason = (
                    "reviewed module license and retained notices; distribution obligations pending"
                )
        result.append((service, name, version, reason))
    return result


def spdx_expression_allowed(expression, allowed):
    """Boolean compatibility wrapper for policy and small unit fixtures."""
    return spdx_expression_status(expression, allowed) == "ALLOWED"


def read_dpkg_source_inventory(path):
    """Read exact binary-to-source fields captured from the scanned image."""
    entries = {}
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source, delimiter="\t")
        expected = {
            "binary_package",
            "binary_version",
            "architecture",
            "source_package",
            "source_version",
        }
        fieldnames = reader.fieldnames or []
        if (
            len(fieldnames) != len(expected)
            or len(set(fieldnames)) != len(expected)
            or set(fieldnames) != expected
        ):
            raise ValueError(f"{path.name}: invalid dpkg source inventory header")
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{path.name}: malformed dpkg source inventory row")
            values = [row[field] for field in expected]
            if not all(values):
                raise ValueError(f"{path.name}: incomplete dpkg source inventory row")
            key = (row["binary_package"].lower(), row["binary_version"], row["architecture"])
            source_identity = (row["source_package"], row["source_version"])
            if key in entries and entries[key] != source_identity:
                raise ValueError(f"{path.name}: ambiguous dpkg source identity")
            entries[key] = source_identity
    return entries


def debian_source_license_proposal(images, source_metadata=None):
    """Group exact Debian binary evidence by source package/version for review."""
    source_metadata = source_metadata or {}
    groups = {}
    for service, (report, sbom) in images.items():
        sbom_by_purl = {}
        for package in sbom["packages"]:
            purls = [
                ref["referenceLocator"]
                for ref in package.get("externalRefs", [])
                if ref.get("referenceType") == "purl"
            ]
            if len(purls) == 1:
                sbom_by_purl[purls[0]] = package
        for result in report["Results"]:
            if result.get("Class") != "os-pkgs" or result.get("Type") != "debian":
                continue
            for package in result.get("Packages", []):
                source_name = package.get("SrcName")
                scanner_source_version = package.get("SrcVersion")
                purl = package.get("Identifier", {}).get("PURL")
                if not all(
                    isinstance(value, str) and value
                    for value in (source_name, scanner_source_version, purl)
                ):
                    raise ValueError(f"{service}: Debian package missing source metadata")
                sbom_package = sbom_by_purl.get(purl)
                if sbom_package is None:
                    raise ValueError(f"{service}: Debian package missing SPDX identity: {purl}")
                full_version = package["Version"]
                if package.get("Release"):
                    full_version += "-" + package["Release"]
                if package.get("Epoch"):
                    full_version = f"{package['Epoch']}:{full_version}"
                exact_source = source_metadata.get(service, {}).get(
                    (package["Name"].lower(), full_version, package.get("Arch", ""))
                )
                if exact_source:
                    source_name, source_version = exact_source
                    version_status = "VERIFIED_FROM_IMAGE_DPKG_SOURCE_FIELDS"
                else:
                    source_version = scanner_source_version
                    version_status = "UNVERIFIED_SCANNER_FIELD_MAY_OMIT_DEBIAN_REVISION"
                key = (source_name, source_version, version_status)
                group = groups.setdefault(
                    key,
                    {
                        "source_name": source_name,
                        "source_version": source_version,
                        "source_version_status": version_status,
                        "scanner_source_versions": set(),
                        "services": set(),
                        "binaries": {},
                        "copyright_paths": set(),
                        "license_expressions": set(),
                    },
                )
                group["services"].add(service)
                group["scanner_source_versions"].add(scanner_source_version)
                group["copyright_paths"].update(
                    path
                    for path in package.get("InstalledFiles", [])
                    if path.endswith("/copyright") and "/usr/share/doc/" in path
                )
                expression = sbom_package.get("licenseDeclared", "NOASSERTION")
                group["license_expressions"].add(expression)
                binary_key = (package["Name"], package["Version"], purl)
                binary = group["binaries"].setdefault(
                    binary_key,
                    {
                        "name": package["Name"],
                        "version": full_version,
                        "purl": purl,
                        "services": set(),
                        "spdx_license_declared_by_service": {},
                        "trivy_license_ids": sorted(set(package.get("Licenses", []))),
                        "copyright_paths": sorted(
                            path
                            for path in package.get("InstalledFiles", [])
                            if path.endswith("/copyright") and "/usr/share/doc/" in path
                        ),
                    },
                )
                binary["services"].add(service)
                observations = binary["spdx_license_declared_by_service"]
                if service in observations and observations[service] != expression:
                    raise ValueError(f"{service}: duplicate SBOM license observation for {purl}")
                observations[service] = expression

    rows = []
    for (source_name, source_version, version_status), group in sorted(groups.items()):
        source_name_path = quote(source_name, safe="")
        source_version_path = quote(source_version, safe="")
        source_archive_name = quote(source_name, safe="")
        source_archive_version = quote(source_version, safe="")
        is_pgdg = source_name.startswith("postgresql") and ".pgdg" in source_version
        if is_pgdg:
            pool = f"https://apt.postgresql.org/pub/repos/apt/pool/main/p/{source_archive_name}"
            source_evidence = {
                "provider": "PostgreSQL Global Development Group (PGDG)",
                "source_package_versions": pool + "/",
                "source_descriptor": (f"{pool}/{source_archive_name}_{source_archive_version}.dsc"),
                "source_package_directory": pool + "/",
                "copyright_file": "Inspect the exact source archive's packaging copyright file",
            }
        else:
            source_evidence = {
                "provider": "Debian Sources candidate",
                "source_package_versions": f"https://sources.debian.org/api/src/{source_name_path}/",
                "source_archive": f"https://sources.debian.org/src/{source_name_path}/{source_version_path}/",
                "copyright_file": (
                    f"https://sources.debian.org/src/{source_name_path}/{source_version_path}/"
                    "debian/copyright/"
                ),
            }
        binaries = []
        for binary in sorted(
            group["binaries"].values(),
            key=lambda item: (item["name"], item["version"], item["purl"]),
        ):
            binaries.append(
                {
                    **binary,
                    "services": sorted(binary["services"]),
                }
            )
        rows.append(
            {
                "source_name": source_name,
                "source_version": source_version,
                "scanner_source_versions": sorted(group["scanner_source_versions"]),
                "source_version_status": version_status,
                "services": sorted(group["services"]),
                "binaries": binaries,
                "shared_source_copyright_paths": sorted(group["copyright_paths"]),
                "spdx_license_expressions_observed": sorted(group["license_expressions"]),
                "primary_evidence_candidate": source_evidence,
                "review_status": (
                    "PENDING_PRIMARY_EVIDENCE_AND_OBLIGATIONS_REVIEW"
                    if version_status == "VERIFIED_FROM_IMAGE_DPKG_SOURCE_FIELDS"
                    else "PENDING_EXACT_SOURCE_VERSION_AND_OBLIGATIONS_REVIEW"
                ),
            }
        )
    return {
        "status": "UNREVIEWED_CANDIDATE",
        "scope": "Image dpkg source fields are exact where present; unmatched Trivy source fields remain provisional",
        "source_group_count": len(rows),
        "verified_source_group_count": sum(
            row["source_version_status"] == "VERIFIED_FROM_IMAGE_DPKG_SOURCE_FIELDS" for row in rows
        ),
        "unresolved_source_group_count": sum(
            row["source_version_status"] != "VERIFIED_FROM_IMAGE_DPKG_SOURCE_FIELDS" for row in rows
        ),
        "binary_package_count": sum(len(row["binaries"]) for row in rows),
        "groups": rows,
    }


def compare_source_license_evidence(proposal, ledger):
    """Show exact source groups whose reusable evidence does or does not match."""
    previous = {(row["source_package"], row["source_version"]): row for row in ledger["groups"]}
    current = {}
    for row in proposal["groups"]:
        if row["source_version_status"] != "VERIFIED_FROM_IMAGE_DPKG_SOURCE_FIELDS":
            continue
        current[(row["source_name"], row["source_version"])] = row
    current_binary_identities = {}
    for row in proposal["groups"]:
        for binary in row["binaries"]:
            key = (binary["name"], binary["version"], binary["purl"])
            current_binary_identities.setdefault(key, []).append(
                (row["source_version_status"], row["source_name"], row["source_version"])
            )

    matched, changed, added = [], [], []
    for key, row in sorted(current.items()):
        prior = previous.get(key)
        if prior is None:
            added.append({"source_package": key[0], "source_version": key[1]})
            continue
        old_binaries = {
            (b["name"], b["version"], b["purl"], service, b["scanner_spdx_expression"])
            for b in prior["binary_packages"]
            for service in b["images"]
        }
        new_binaries = {
            (b["name"], b["version"], b["purl"], service, expression)
            for b in row["binaries"]
            for service, expression in b["spdx_license_declared_by_service"].items()
        }
        target = matched if old_binaries == new_binaries else changed
        target.append({"source_package": key[0], "source_version": key[1]})
    removed, unresolved, remapped = [], [], []
    for key in sorted(previous.keys() - current.keys()):
        prior_binaries = {
            (binary["name"], binary["version"], binary["purl"])
            for binary in previous[key]["binary_packages"]
        }
        observations = [
            observation
            for binary_key in prior_binaries
            for observation in current_binary_identities.get(binary_key, [])
        ]
        identity = {"source_package": key[0], "source_version": key[1]}
        if not observations:
            removed.append(identity)
        elif any(item[0] != "VERIFIED_FROM_IMAGE_DPKG_SOURCE_FIELDS" for item in observations):
            unresolved.append(identity)
        else:
            remapped.append(
                {
                    **identity,
                    "current_source_identities": sorted(
                        {(item[1], item[2]) for item in observations}
                    ),
                }
            )
    return {
        "status": "UNREVIEWED_INCREMENTAL_COMPARISON",
        "note": "An exact match reuses evidence identity only; it is not legal approval or distribution clearance.",
        "matched_source_groups": matched,
        "new_source_groups": added,
        "changed_source_groups": changed,
        "removed_source_groups": removed,
        "unresolved_prior_source_groups": unresolved,
        "remapped_source_groups": remapped,
    }


def classify_licenses(service, report, sbom, policy, *, private_ci=False):
    """Check detected terms and inventory; unknown evidence is not permission."""
    allowed = set(policy["allowed_expressions"])
    exceptions = set()
    for entry in policy["private_exceptions"]:
        if not entry["reference"] or not entry["rationale"]:
            raise ValueError("Missing license exception evidence")
        key = (entry["service"], entry["purl"], entry["version"], entry["license"])
        if key in exceptions or not all(key):
            raise ValueError("Duplicate or incomplete license exception")
        exceptions.add(key)
    index, inventory = license_inventory(report)
    detected = collections.defaultdict(list)
    for result in report["Results"]:
        licenses = result.get("Licenses", [])
        if not isinstance(licenses, list):
            raise ValueError(f"{service}: malformed license list")
        if result.get("Class") != "license" and licenses:
            raise ValueError(f"{service}: unexpected license result class")
        for finding in licenses:
            name = finding["PkgName"]
            license_name = finding["Name"]
            category = finding["Category"]
            if not all(
                isinstance(value, str) and value for value in (name, license_name, category)
            ):
                raise ValueError(f"{service}: malformed license finding")
            candidates = index[(result["Target"], name.lower(), finding.get("FilePath", ""))]
            if len(candidates) != 1:
                raise ValueError(f"{service}: missing or ambiguous license package: {name}")
            detected[candidates[0]].append((license_name, category))

    platform = official_platform_inventory(report, inventory)
    reviewed = policy.get("reviewed_platform", {})
    if reviewed and (not reviewed["reference"] or not reviewed["rationale"]):
        raise ValueError("Missing platform inventory review evidence")
    approved_platform = {
        (item["name"], item["version"], item["purl"])
        for item in reviewed.get("packages", [])
        if service in item["services"]
    }
    gosu = policy.get("reviewed_gosu", {})
    reviewed_modules = {item["purl"]: item for item in gosu.get("modules", [])}
    gosu_results = [
        result
        for result in report["Results"]
        if result.get("Class") == "lang-pkgs"
        and result.get("Type") == "gobinary"
        and result.get("Target") == "usr/local/bin/gosu"
    ]
    gosu_purls = [
        package["Identifier"]["PURL"]
        for result in gosu_results
        for package in result.get("Packages", [])
    ]
    gosu_verified = (
        service == "db"
        and len(gosu_results) == 1
        and bool(reviewed_modules)
        and len(gosu_purls) == len(reviewed_modules)
        and set(gosu_purls) == reviewed_modules.keys()
    )

    deferred = []
    blocked = []
    seen = set()
    gosu_binary_seen = False
    gosu_modules_seen = set()
    for package in sbom["packages"]:
        if package.get("primaryPackagePurpose") in {"CONTAINER", "OPERATING-SYSTEM"}:
            continue
        name = package["name"]
        purls = [
            ref["referenceLocator"]
            for ref in package.get("externalRefs", [])
            if ref.get("referenceType") == "purl"
        ]
        purl = purls[0] if len(purls) == 1 else ""
        version = package.get("versionInfo", "")
        terms = [package.get("licenseDeclared"), package.get("licenseConcluded")]
        package_key = (name.lower(), version, purl)
        rows = detected.get(package_key, [])
        if package_key in seen:
            raise ValueError(f"{service}: duplicate SBOM package identity: {name}")
        seen.add(package_key)
        identity = (service, name, version or "missing-version")
        if private_ci and package_key in platform and package_key in approved_platform:
            deferred.append((*identity, "platform distribution review pending"))
            continue
        if private_ci and gosu_verified:
            if (
                name == "usr/local/bin/gosu"
                and package.get("primaryPackagePurpose") == "APPLICATION"
                and not purl
                and not rows
                and all(term == "NOASSERTION" for term in terms)
            ):
                gosu_binary_seen = True
                deferred.append((*identity, "reviewed gosu binary; distribution review pending"))
                continue
            if purl in reviewed_modules:
                module = reviewed_modules[purl]
                if (
                    name == module["name"]
                    and version == module["version"]
                    and all(term in {"NOASSERTION", module["license"]} for term in terms)
                    and all(
                        license_name == module["license"] and category != "unknown"
                        for license_name, category in rows
                    )
                ):
                    gosu_modules_seen.add(purl)
                    deferred.append(
                        (*identity, "reviewed gosu module; distribution review pending")
                    )
                    continue
        if (
            not purl.startswith("pkg:")
            or not isinstance(version, str)
            or not version
            or package_key not in inventory
            or not rows
        ):
            blocked.append((*identity, "missing package identity or detected license coverage"))
            continue
        known_categories = {"notice", "restricted", "reciprocal", "unencumbered", "permissive"}
        if any(category not in known_categories for _, category in rows):
            blocked.append((*identity, "unknown scanner license classification"))
            continue
        expressions = set(terms + [license_name for license_name, _ in rows])
        declared_refs = {
            entry["licenseId"]
            for entry in sbom.get("hasExtractedLicensingInfos", [])
            if isinstance(entry.get("licenseId"), str)
        }
        statuses = {spdx_expression_status(term, allowed, declared_refs) for term in expressions}
        if statuses == {"ALLOWED"}:
            continue
        key = (service, purl, version, terms[0])
        if private_ci and len(expressions) == 1 and key in exceptions:
            deferred.append((*identity, terms[0]))
            continue
        reason = (
            "invalid SPDX expression syntax"
            if "INVALID_SYNTAX" in statuses
            else "unknown SPDX identifier or undeclared LicenseRef"
            if "UNKNOWN_IDENTIFIER" in statuses
            else "valid SPDX expression not admitted by policy"
        )
        blocked.append((*identity, reason))
    for name, version, purl in sorted(inventory - seen):
        blocked.append((service, name, version, f"scanner package missing from SBOM: {purl}"))
    if (
        private_ci
        and service == "db"
        and gosu
        and (
            not gosu_verified
            or not gosu_binary_seen
            or gosu_modules_seen != reviewed_modules.keys()
        )
    ):
        blocked.append((service, "gosu", "-", "missing or changed reviewed binary/module coverage"))
    if not seen or not detected:
        raise ValueError(f"{service}: missing package license coverage")
    return deferred, blocked


def main(argv=None, *, today=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path)
    parser.add_argument("--private-ci", action="store_true")
    parser.add_argument("--require-notice-archives", action="store_true")
    args = parser.parse_args(argv)
    notice_manifest = inspect_notice_archives(args.reports, required=args.require_notice_archives)
    (args.reports / "notice-files-manifest.json").write_text(
        json.dumps(notice_manifest, indent=2) + "\n", encoding="utf-8"
    )
    policy = json.loads(POLICY.read_text()) if args.private_ci else None
    today = today or datetime.now(UTC).date()
    keys = reviewed_keys(policy, today) if policy is not None else set()
    license_policy = json.loads(LICENSE_POLICY.read_text())
    accepted = []
    blocked = []
    license_deferred = []
    license_blocked = []
    current_platform = {}
    scanned_images = {}
    for service in ("app", "db"):
        report = json.loads((args.reports / f"{service}-audit.json").read_text())
        sbom = json.loads((args.reports / f"{service}.spdx.json").read_text())
        scanned_images[service] = (report, sbom)
        names = validate_sbom(service, sbom)
        _, inventory = license_inventory(report)
        current_platform[service] = official_platform_inventory(report, inventory)
        if service == "app":
            if "libpq5" not in names:
                raise ValueError("app: missing expected libpq5 in SPDX inventory")
            verify_app_inventory(sbom, inventory, json.loads(PYTHON_LICENSE_POLICY.read_text()))
        counts, deferred, failures = classify(service, report, policy, keys)
        print(f"{service}: {len(sbom['packages'])} SPDX package entries")
        print(f"{service}: vulnerability counts {dict(sorted(counts.items()))}")
        accepted.extend(deferred)
        blocked.extend(failures)
        license_pending, license_failures = classify_licenses(
            service, report, sbom, license_policy, private_ci=args.private_ci
        )
        license_deferred.extend(license_pending)
        license_blocked.extend(license_failures)
    proposal = platform_proposal(current_platform, license_policy.get("reviewed_platform", {}))
    (args.reports / "platform-inventory-proposal.json").write_text(
        json.dumps(proposal, indent=2) + "\n", encoding="utf-8"
    )
    source_metadata = {
        service: read_dpkg_source_inventory(path)
        for service in ("app", "db")
        if (path := args.reports / f"{service}-dpkg-sources.tsv").exists()
    }
    if args.require_notice_archives:
        missing_source_metadata = [
            service
            for service in ("app", "db")
            if not (args.reports / f"{service}-dpkg-sources.tsv").is_file()
        ]
        if missing_source_metadata:
            raise ValueError(
                "Missing exact dpkg source identity inventories: "
                + ", ".join(missing_source_metadata)
            )
    source_proposal = debian_source_license_proposal(scanned_images, source_metadata)
    (args.reports / "source-license-review-proposal.json").write_text(
        json.dumps(source_proposal, indent=2) + "\n", encoding="utf-8"
    )
    source_ledger = json.loads(SOURCE_LICENSE_EVIDENCE.read_text(encoding="utf-8"))
    notice_reconciliation = reconcile_source_notice_evidence(
        notice_manifest, source_ledger, source_metadata
    )
    license_blocked = annotate_evidence_backed_license_blocks(
        license_blocked,
        source_ledger,
        notice_reconciliation,
        license_policy,
        notice_manifest,
        json.loads(PYTHON_LICENSE_POLICY.read_text(encoding="utf-8")),
    )
    (args.reports / "source-notice-reconciliation.json").write_text(
        json.dumps(notice_reconciliation, indent=2) + "\n", encoding="utf-8"
    )
    source_delta = compare_source_license_evidence(source_proposal, source_ledger)
    (args.reports / "source-license-evidence-delta.json").write_text(
        json.dumps(source_delta, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"Platform inventory changes: {len(proposal['added'])} added; {len(proposal['removed'])} removed"
    )
    print(
        "Debian source license review groups (provisional): "
        f"{source_proposal['source_group_count']} source-version candidates across "
        f"{source_proposal['binary_package_count']} binary package identities; "
        f"{source_proposal['verified_source_group_count']} exact source versions, "
        f"{source_proposal['unresolved_source_group_count']} unresolved"
    )
    print(
        "Source evidence delta: "
        f"{len(source_delta['matched_source_groups'])} matched; "
        f"{len(source_delta['new_source_groups'])} new; "
        f"{len(source_delta['changed_source_groups'])} changed; "
        f"{len(source_delta['removed_source_groups'])} removed"
    )
    if notice_reconciliation["status"] == "COMPLETE":
        print("Installed/source notice reconciliation:", notice_reconciliation["summary"])
    for key in accepted:
        print("DEFERRED PRIVATE CI ONLY:", *key)
    for key in blocked:
        print("BLOCKING:", *key)
    for key in license_deferred:
        print("LICENSE PRIVATE CI ONLY:", *key)
    for key in license_blocked:
        print("LICENSE BLOCKING:", *key)
    strict_blocked = accepted or blocked or license_deferred or license_blocked
    print(f"Strict release status: {'BLOCKED' if strict_blocked else 'PASS'}")
    print(f"Private CI deferred: {len(accepted)}; blocking: {len(blocked)}")
    print(f"License deferred: {len(license_deferred)}; blocking: {len(license_blocked)}")
    if blocked or license_blocked:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
