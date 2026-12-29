"""Validate full Trivy reports and distinguish private CI findings from release admission."""

import argparse
import collections
import csv
import hashlib
import http.client
import json
import os
import re
import sys
import tarfile
import tomllib
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

if __package__:
    from . import critical_admission
    from .check_dependency_licenses import candidate_inventory
else:
    import critical_admission
    from check_dependency_licenses import candidate_inventory

DOCS = Path(__file__).resolve().parents[1] / "docs"
POLICY = DOCS / "private-ci-vulnerabilities.json"
LICENSE_POLICY = DOCS / "image-license-policy.json"
PYTHON_LICENSE_POLICY = DOCS / "dependency-licenses.json"
PYTHON_LOCK = DOCS.parent / "uv.lock"


def load_python_inventory():
    return candidate_inventory(
        tomllib.loads(PYTHON_LOCK.read_text(encoding="utf-8")),
        json.loads(PYTHON_LICENSE_POLICY.read_text(encoding="utf-8")),
    )


def reviewed_keys(policy, today, *, absent=None):
    """Keep only proven program absences. Temporary D4 matches are historical evidence."""
    approved = date.fromisoformat(policy["approved_on"])
    expires = date.fromisoformat(policy["expires_on"])
    if policy["scope"] != "private-synthetic-ci" or not 0 < (expires - approved).days <= 30:
        raise ValueError("Invalid private CI exception scope or duration")
    keys = set()
    seen = set()
    for entry in policy["entries"]:
        if not entry["rationale"] or not entry["reference"]:
            raise ValueError("Missing individual exception rationale or reference")
        programs = entry.get("requires_absent")
        if "requires_absent" in entry and (
            not isinstance(programs, list)
            or not programs
            or not all(program in PROBED_PROGRAMS for program in programs)
        ):
            raise ValueError("Unknown or empty program absence condition")
        for match in entry["matches"]:
            key = (
                match["service"],
                entry["id"],
                match["package"],
                match["version"],
                match["severity"],
            )
            if key in seen or not all(key):
                raise ValueError("Duplicate or incomplete exception")
            seen.add(key)
            applies = programs is not None and set(programs) <= (absent or {}).get(
                match["service"], set()
            )
            if applies and approved <= today:
                keys.add(key)
    return keys


PROBED_PROGRAMS = {"sqlite3", "krb5kdc", "kadmind"}


def layer_programs(path):
    """Inspect only names in the existing Docker export, including inherited layers."""
    present = set()
    with tarfile.open(path, "r:") as archive:
        (manifest,) = json.load(archive.extractfile("manifest.json"))
        layers = manifest["Layers"]
        if not layers or len(layers) != len(set(layers)):
            raise ValueError("Missing or repeated image layers")
        for layer in layers:
            with tarfile.open(fileobj=archive.extractfile(layer), mode="r:*") as entries:
                for item in entries:
                    if not item.isdir() and Path(item.name).name in PROBED_PROGRAMS:
                        present.add(Path(item.name).name)
    return present


def private_exposure(reports, policy, service, report):
    """Match the current synthetic test boundary and the exact scanned image."""
    inputs = policy["exposure_inputs"]
    if set(inputs) != {
        ".github/workflows/containers.yml",
        "docker/init-app-role.sql",
        "tests/test_restore_rehearsal.py",
    }:
        raise ValueError("Incomplete synthetic CI exposure inputs")
    for path, digest in inputs.items():
        if hashlib.sha256((DOCS.parent / path).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Synthetic CI exposure changed: {path}")
    revision, digest = (reports / "workflow-identity.txt").read_text().split()
    if (
        not re.fullmatch(r"[a-f0-9]{40}", revision)
        or digest != inputs[".github/workflows/containers.yml"]
    ):
        raise ValueError("Executed workflow differs from reviewed synthetic CI")
    if not any(
        result.get("Class") == "os-pkgs"
        and result.get("Type") == "debian"
        and isinstance(result.get("Packages"), list)
        and result["Packages"]
        for result in report["Results"]
    ):
        raise ValueError(f"{service}: missing Debian package coverage")
    image = (reports / f"{service}-image.txt").read_text().split()
    evidence = (reports / f"{service}-exposure.txt").read_text().splitlines()
    if len(evidence) < 2 or evidence[-1] != "checked":
        raise ValueError(f"{service}: incomplete exposure probe")
    identity, layers = evidence[0].split(maxsplit=1)
    if (
        image[:2] != [identity, "linux/amd64"]
        or not re.fullmatch(OCI_DIGEST, identity)
        or json.loads(layers) != report["Metadata"]["DiffIDs"]
        or report["ArtifactName"] != f"/images/{service}.tar"
        or report["Metadata"]["ImageConfig"]["os"] != "linux"
    ):
        raise ValueError(f"{service}: mismatched private CI exposure evidence")
    present = set(evidence[1:-1])
    if not present <= PROBED_PROGRAMS:
        raise ValueError(f"{service}: unexpected exposure probe result")
    # Cross-check the corresponding native inventory as well as executable paths.
    packages = {
        row[0] for row in read_platform_rows(reports / f"{service}-dpkg-sources.tsv", DPKG_FIELDS)
    }
    if "sqlite3" in packages:
        present.add("sqlite3")
    if packages & {"krb5-kdc", "krb5-admin-server"}:
        present.update({"krb5kdc", "kadmind"})
    return PROBED_PROGRAMS - present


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
    findings = []
    for result in results:
        vulnerabilities = result.get("Vulnerabilities", [])
        if not isinstance(vulnerabilities, list):
            raise ValueError(f"{service}: malformed vulnerability list")
        for vuln in vulnerabilities:
            if any(
                not isinstance(vuln[name], str) or not vuln[name].strip()
                for name in ("VulnerabilityID", "PkgName", "InstalledVersion")
            ):
                raise ValueError(f"{service}: malformed vulnerability identity")
            fixed = vuln.get("FixedVersion", "")
            if not isinstance(fixed, str):
                raise ValueError(f"{service}: malformed fixed version")
            if vuln.get("Status") == "fixed" and not fixed.strip():
                raise ValueError(f"{service}: fixed vulnerability without a patch version")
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
                findings.append(key)
    return counts, accepted, findings


def scanner_identity(service, report):
    meta = report["Metadata"]
    if (
        report["SchemaVersion"] != 2
        or report["ArtifactType"] != "container_image"
        or not re.fullmatch(OCI_DIGEST, meta["ImageID"])
    ):
        raise ValueError(f"{service}: invalid scanner identity")
    return meta


def private_findings(reports, service, report, known):
    """Keep the exact private evidence and a stable fingerprint for comparison across runs."""
    meta = scanner_identity(service, report)
    findings = sorted(
        (
            v["VulnerabilityID"],
            v["PkgName"],
            v["InstalledVersion"],
            v["Severity"],
            v.get("FixedVersion", ""),
            v["VulnerabilityID"] in known if known is not None else None,
        )
        for result in report["Results"]
        for v in result.get("Vulnerabilities", [])
    )
    digest = fingerprint(findings)
    evidence = {
        "service": service,
        "image": meta["ImageID"],
        "fingerprint": digest,
        "findings": findings,
    }
    (reports / f"{service}-findings.json").write_text(json.dumps(evidence, sort_keys=True))
    high = sum(row[3] == "HIGH" for row in findings)
    critical = sum(row[3] == "CRITICAL" for row in findings)
    fixed = sum(bool(row[4]) for row in findings)
    exploited = sum(row[5] for row in findings) if known is not None else "unavailable"
    message = (
        f"{service}: HIGH={high}, CRITICAL={critical}, "
        f"patch available={fixed}, known exploited={exploited}. "
        f"See private audit evidence ({digest})."
    )
    if findings:
        print(f"::warning::{message}")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as handle:
            handle.write(f"- {message}\n")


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


def verify_internal_tools(service, sbom, inventory, python_policy):
    """Return blocking findings for internal-only tools found in either inventory."""
    internal = {
        item["name"]
        for item in python_policy["packages"]
        if item.get("notice_review") == "pr-evidence"
    }
    installed = {
        (package["name"].lower(), package.get("versionInfo"), ref["referenceLocator"])
        for package in sbom["packages"]
        for ref in package.get("externalRefs", [])
        if ref.get("referenceType") == "purl"
    }
    shipped = {
        (name, version or "missing-version")
        for name, version, purl in installed | inventory
        if name in internal and purl.startswith("pkg:pypi/")
    }
    return [
        (service, name, version, "internal-only Python package found")
        for name, version in sorted(shipped)
    ]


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


DPKG_FIELDS = (
    "binary_package",
    "binary_version",
    "architecture",
    "source_package",
    "source_version",
)


def read_platform_rows(path, fields, *, optional_tail=0):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, delimiter="\t")
        if tuple(next(reader, ())) != fields:
            raise ValueError(f"{path.name}: invalid inventory header")
        rows = [tuple(row) for row in reader]
    if not rows or any(
        len(row) != len(fields) or not all(row[: len(fields) - optional_tail]) for row in rows
    ):
        raise ValueError(f"{path.name}: incomplete package inventory")
    if len({(row[0], row[2]) for row in rows}) != len(rows):
        raise ValueError(f"{path.name}: duplicate package identity")
    return set(rows)


def native_source_evidence(reports, service):
    """Keep the original dpkg source and linked-source fields alongside the SPDX observations."""
    path = reports / f"{service}-native-obligation-evidence.tsv"
    if not path.exists():
        return None
    fields = (*DPKG_FIELDS, "built_using", "static_built_using")
    rows = read_platform_rows(path, fields, optional_tail=2)
    if {row[:5] for row in rows} != read_platform_rows(
        reports / f"{service}-dpkg-sources.tsv", DPKG_FIELDS
    ):
        raise ValueError(f"{service}: inconsistent native source evidence")
    return {f"{row[0]}:{row[2]}": dict(zip(fields, row, strict=True)) for row in sorted(rows)}


OCI_DIGEST = r"sha256:[0-9a-f]{64}"
VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"
# Only these slots may vary. Every other byte of the recipe is fingerprinted.
DOCKERFILES = {"app": "Dockerfile", "db": "docker/postgres.Dockerfile"}
BUILD_SLOTS = {
    "app": {
        "base": rf"FROM (python:{VERSION}-slim-trixie@{OCI_DIGEST}) AS base",
        "builder": rf"COPY --from=(ghcr\.io/astral-sh/uv:{VERSION}@{OCI_DIGEST}) /uv /usr/local/bin/uv",
    },
    "db": {
        "base": rf"FROM (postgres:[0-9]+\.[0-9]+-trixie@{OCI_DIGEST})",
        "builder": rf"FROM (golang:{VERSION}-trixie@{OCI_DIGEST}) AS gosu-builder",
    },
}


def platform_recipe(service, content, uv_version=None):
    """Return a stable recipe fingerprint and the original, fully pinned references."""
    text = content.decode("utf-8")
    references = {}
    for role, instruction in BUILD_SLOTS[service].items():
        matches = list(re.finditer(rf"^{instruction}$", text, re.MULTILINE))
        if len(matches) != 1:
            raise ValueError(f"{service}: expected one pinned {role} instruction")
        match = matches[0]
        references[role] = match[1]
        tag = match[1].split("@")[0]
        # The uv version is coordinated by pyproject.toml. Other tag changes need review.
        if service == "app" and role == "builder":
            if uv_version != "==" + tag.split(":")[1]:
                raise ValueError("app: uv builder does not match pyproject.toml")
            tag = "ghcr.io/astral-sh/uv:<version>"
        text = text[: match.start(1)] + tag + "@<digest>" + text[match.end(1) :]
    return hashlib.sha256(text.encode()).hexdigest(), references


def amd64_manifest(raw, index):
    """Check the exact index bytes before selecting the sole Linux AMD64 manifest."""
    if "sha256:" + hashlib.sha256(raw).hexdigest() != index:
        raise ValueError("OCI index digest mismatch")
    data = json.loads(raw)
    manifests = [
        item["digest"]
        for item in data["manifests"]
        if item.get("platform", {}).get("os") == "linux"
        and item["platform"].get("architecture") == "amd64"
    ]
    if (
        data["schemaVersion"] != 2
        or len(manifests) != 1
        or not re.fullmatch(OCI_DIGEST, manifests[0])
    ):
        raise ValueError("Expected one Linux AMD64 manifest")
    return manifests[0]


def inherited_layers(metadata, count):
    config = metadata["ImageConfig"]
    diff_ids = metadata["DiffIDs"]
    if (
        config["architecture"] != "amd64"
        or config["os"] != "linux"
        or config["rootfs"]["diff_ids"] != diff_ids
        or [layer["DiffID"] for layer in metadata["Layers"]] != diff_ids
        or not 0 < count < len(diff_ids)
        or not all(re.fullmatch(OCI_DIGEST, item) for item in diff_ids)
    ):
        raise ValueError("Missing or inconsistent Linux AMD64 layer evidence")
    return diff_ids[:count]


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def review_base(service, reports, base, reference, metadata):
    """Reuse the reviewed index or verify the exact bytes captured for a new index."""
    index = reference.rsplit("@", 1)[1]
    manifest = base["amd64"]
    if index != base["index"]:
        path = reports / f"{service}-base-index.json"
        manifest = amd64_manifest(path.read_bytes(), index)
    count = base["layers"]
    if manifest != base["amd64"]:
        raw = (reports / f"{service}-base-manifest.json").read_bytes()
        if "sha256:" + hashlib.sha256(raw).hexdigest() != manifest:
            raise ValueError(f"{service}: AMD64 manifest digest mismatch")
        candidate = json.loads(raw)
        if candidate["schemaVersion"] != 2 or not isinstance(candidate["layers"], list):
            raise ValueError(f"{service}: invalid AMD64 manifest")
        count = len(candidate["layers"])
        # Match the reviewed successor only after authenticating the new index and manifest.
        successor = base.get("successor")
        if successor and index == successor["index"] and manifest == successor["amd64"]:
            if count != successor["layers"]:
                raise ValueError(f"{service}: successor layer count mismatch")
            base = successor
    layers = inherited_layers(metadata, count)
    return {
        "amd64": manifest,
        "inherited_diff_ids": layers,
        "manifest_match": manifest == base["amd64"],
        "layers_match": fingerprint(layers) == base["diff_ids_sha256"],
    }


def review_gosu(reports, reviewed):
    record = (reports / "db-gosu.sha256").read_text(encoding="ascii")
    match = re.fullmatch(r"([0-9a-f]{64})  /usr/local/bin/gosu\n", record)
    if not match:
        raise ValueError("db: invalid gosu executable evidence")
    return {"sha256": match[1], "match": match[1] == reviewed["sha256"]}


def review_inputs(service, policy):
    """Report recipe and configuration separately from the contents of the image."""
    root = DOCS.parent.resolve()
    inputs = policy["build_inputs"][service]
    dockerfile = DOCKERFILES[service]
    if inputs.keys() != {dockerfile, "compose.yaml"}:
        raise ValueError(f"{service}: incomplete build policy")
    result = {"build_inputs": {}, "build_input_mismatches": []}
    for path, digest in sorted(inputs.items()):
        observed = None
        try:
            source = (root / path).resolve(strict=True)
            if not source.is_relative_to(root) or not source.is_file():
                raise ValueError("invalid build input")
            content = source.read_bytes()
            raw = hashlib.sha256(content).hexdigest()
            result["build_inputs"][path] = {"sha256": raw}
            if path == dockerfile:
                uv = None
                if service == "app":
                    project = tomllib.loads((root / "pyproject.toml").read_text())
                    uv = project["tool"]["uv"]["required-version"]
                observed, references = platform_recipe(service, content, uv)
                result["build_inputs"][path].update(recipe_sha256=observed, references=references)
            else:
                observed = raw
        except (OSError, ValueError, KeyError) as exc:
            print(f"{service}: {path}: {exc}", file=sys.stderr)
        if observed != digest:
            mismatch = {"path": path, "expected": digest, "observed": observed}
            result["build_input_mismatches"].append(mismatch)
            print(
                f"Build input mismatch: path={path} expected={digest} observed={observed or 'MISSING'}",
                file=sys.stderr,
            )
    result["build_inputs_match"] = not result["build_input_mismatches"]
    return result


def changed_bases():
    """Supply only recognized, changed base pins to the existing Docker capture step."""
    policy = json.loads(LICENSE_POLICY.read_text())["reviewed_platform"]
    for service in ("app", "db"):
        inputs = review_inputs(service, policy)
        recipe = inputs["build_inputs"].get(DOCKERFILES[service], {})
        if "references" in recipe:
            reference = recipe["references"]["base"]
            if reference.rsplit("@", 1)[1] != policy["bases"][service]["index"]:
                yield service, reference, policy["bases"][service]["amd64"]


def review_platform(service, reports, policy, scanner_inventory, metadata):
    baseline = policy["inventories"][service]
    baseline_path = DOCS / baseline["path"]
    if hashlib.sha256(baseline_path.read_bytes()).hexdigest() != baseline["sha256"]:
        raise ValueError(f"{service}: reviewed inventory fingerprint mismatch")
    reviewed = read_platform_rows(baseline_path, (*DPKG_FIELDS, "purl", "reviewed_origin"))
    observed = read_platform_rows(reports / f"{service}-dpkg-sources.tsv", DPKG_FIELDS)
    reviewed_dpkg = {row[:5] for row in reviewed}
    approved = {(row[0], row[1], row[5]) for row in reviewed}
    delta = {
        "status": "UNREVIEWED_CANDIDATE",
        "dpkg_fields": DPKG_FIELDS,
        "added": sorted(observed - reviewed_dpkg),
        "removed": sorted(reviewed_dpkg - observed),
        "scanner_added": sorted(scanner_inventory - approved),
        "scanner_removed": sorted(approved - scanner_inventory),
        **review_inputs(service, policy),
    }
    # New rows carry scanner identity for review. Only exact baseline rows inherit an origin.
    purls = {
        (name, version, parse_qs(urlsplit(purl).query).get("arch", [""])[0]): purl
        for name, version, purl in sorted(scanner_inventory)
    }
    origins = {row[:6]: row[6] for row in reviewed}
    with (reports / f"{service}-platform-candidate.tsv").open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow((*DPKG_FIELDS, "purl", "reviewed_origin"))
        for row in sorted(observed):
            identity = (*row, purls.get(row[:3], ""))
            writer.writerow((*identity, origins.get(identity, "")))
    # Reuse only identities that still match across dpkg, the scanner and the reviewed TSV.
    matched = {
        (row[0], row[1], row[5]) for row in reviewed if row[:5] in observed
    } & scanner_inventory
    problems = []
    if not delta["build_inputs_match"]:
        problems.append("recipe or Compose changed")
    recipe = delta["build_inputs"].get(DOCKERFILES[service], {})
    if "references" in recipe:
        base = review_base(
            service, reports, policy["bases"][service], recipe["references"]["base"], metadata
        )
        delta["base"] = base
        if not base["manifest_match"]:
            problems.append(f"AMD64 base manifest changed: {base['amd64']}")
        if not base["layers_match"]:
            count = len(base["inherited_diff_ids"])
            problems.append(f"Inherited AMD64 layer prefix changed (layer count: {count})")
    if observed != reviewed_dpkg or scanner_inventory != approved:
        problems.append("platform inventory changed")
    delta["matched_packages"] = len(matched)
    delta["review_reasons"] = problems
    (reports / f"{service}-platform-delta.json").write_text(json.dumps(delta, indent=2) + "\n")
    return matched, problems


def verify_notices(path, required, *, evidence=None):
    native = {}
    with tarfile.open(path, "r:") as archive:
        remaining = required.copy()
        for member in archive:
            if member.name not in required and not member.name.startswith("usr/"):
                continue
            if (
                not member.isfile()
                or member.name in native
                or (member.name in required and member.name not in remaining)
            ):
                raise ValueError(f"{path.name}: invalid required notice {member.name}")
            with archive.extractfile(member) as notice:
                digest = hashlib.file_digest(notice, "sha256").hexdigest()
            if member.name.startswith("usr/"):
                native[member.name] = digest
            if member.name in required and digest != remaining.pop(member.name):
                raise ValueError(f"{path.name}: changed required notice {member.name}")
    if remaining:
        raise ValueError(f"{path.name}: missing required notices {sorted(remaining)}")
    if evidence is not None:
        evidence.update(native)
    return fingerprint(native)


def app_license_evidence(python_inventory, site_packages, required):
    """Project the single locked exception into the app's scanner and notice identities."""
    driver = next(item for item in python_inventory["packages"] if item["name"] == "psycopg")
    name, version = driver["name"], driver["version"]
    path = f"{site_packages}/{name}-{version}.dist-info/licenses"
    for filename, digest in driver["notice_sha256"].items():
        required[f"{path}/{filename}"] = digest
    return (name, version, f"pkg:pypi/{name}@{version}", driver["license"])


def classify_licenses(
    service,
    report,
    sbom,
    policy,
    *,
    private_ci=False,
    approved_platform=None,
    app_exception=None,
    evidence=None,
):
    """Check detected terms and inventory; unknown evidence is not permission."""
    allowed = set(policy["allowed_expressions"])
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
    if approved_platform is None:
        approved_platform = set()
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
        if evidence is not None:
            # A policy allowlist is not a previous per-package observation.
            # Preserve the actual findings even for private-only deferrals.
            evidence.append(
                {
                    "name": name,
                    "version": version,
                    "purl": purl,
                    "declared": terms[0],
                    "concluded": terms[1],
                    "scanner": sorted(rows),
                    "checksums": package.get("checksums", []),
                    "reviewed_module_license": reviewed_modules.get(purl, {}).get("license"),
                    "reviewed_platform_identity": package_key in approved_platform,
                }
            )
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
        if app_exception and package_key[0] == app_exception[0]:
            if (
                private_ci
                and service == "app"
                and len(expressions) == 1
                and (*package_key, terms[0]) == app_exception
            ):
                deferred.append((*identity, terms[0]))
                continue
            blocked.append((*identity, "unapproved license expression"))
            continue
        if all(
            isinstance(term, str)
            and (term in allowed or all(part in allowed for part in term.split(" AND ")))
            for term in expressions
        ):
            continue
        blocked.append((*identity, "unapproved license expression"))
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


def package_order(identity):
    """Keep unknown versions distinct from empty strings without comparing None to text."""
    name, version, purl = identity
    return name, version is not None, version or "", purl


def license_changes(previous, current):
    """Compare two local observations without using either as approval."""

    def index(observation):
        if not isinstance(observation["observations"], list):
            raise ValueError("Expected a list of license observations")
        packages = {}
        for item in observation["observations"]:
            key = (item["name"].lower(), item["version"], item["purl"])
            if key in packages:
                raise ValueError("Duplicate license observation")
            packages[key] = item
        return packages

    if previous["service"] != current["service"]:
        raise ValueError("License comparison requires the same service")
    before, after = index(previous), index(current)
    changes = []
    for key in sorted(before.keys() & after.keys(), key=package_order):
        old, new = before[key], after[key]
        fields = {
            field: [old.get(field), new.get(field)]
            for field in sorted(old.keys() | new.keys())
            if field not in old or field not in new or old[field] != new[field]
        }
        if fields:
            changes.append({"package": key, "fields": fields})
    # Older reports lack these observations. Missing evidence is unknown, not agreement.
    details = {}
    for field in ("native_sources", "notice_hashes"):
        old, new = previous.get(field), current.get(field)
        details[field] = None
        if old is not None and new is not None:
            details[field] = {
                key: [old.get(key), new.get(key)]
                for key in sorted(old.keys() | new.keys())
                if old.get(key) != new.get(key)
            }
    return {
        "previous_image": previous["image_id"],
        "previous_policy": previous["policy_sha256"],
        "policy_changed": previous["policy_sha256"] != current["policy_sha256"],
        "added": sorted(after.keys() - before.keys(), key=package_order),
        "removed": sorted(before.keys() - after.keys(), key=package_order),
        "changed": changes,
        "evidence_changes": details,
        "native_notices_changed": previous["native_notices"] != current["native_notices"],
        "required_notices_changed": previous["required_notices"] != current["required_notices"],
        "private_deferrals_changed": previous["private_deferrals"] != current["private_deferrals"],
        "blocking_changed": previous["blocking"] != current["blocking"],
    }


def built_identity(reports, service, image, report):
    """Trivy scans a saved tar. Its image ID can differ from Docker's local ID."""
    meta = scanner_identity(service, report)
    identity = (reports / f"{service}-image.txt").read_text().split()
    recorded, layers = (reports / f"{service}-layers.txt").read_text().split(maxsplit=1)
    diff_ids = json.loads(layers)
    if (
        not re.fullmatch(OCI_DIGEST, image)
        or identity[:2] != [image, "linux/amd64"]
        or recorded != image
        or not isinstance(diff_ids, list)
        or not diff_ids
        or not all(re.fullmatch(OCI_DIGEST, digest) for digest in diff_ids)
        or diff_ids != meta["DiffIDs"]
        or report["ArtifactName"] != f"/images/{service}.tar"
        or meta["ImageConfig"]["os"] != "linux"
        or meta["ImageConfig"]["architecture"] != "amd64"
    ):
        raise ValueError(f"{service}: expected the exact built AMD64 image and scanner report")


def built_scope(reports, images):
    source = (reports / "source-commit.txt").read_text().strip()
    scanner = (reports / "scanner.txt").read_text().strip()
    if not re.fullmatch("[0-9a-f]{40}", source) or not re.fullmatch(
        r".+@sha256:[0-9a-f]{64}", scanner
    ):
        raise ValueError("Missing source or scanner identity")
    return {
        "repository": "eXPerience83/shift-manager",
        "source": source,
        "scanner": scanner,
        "images": dict(zip(("app", "db"), images, strict=True)),
    }


def review_critical(scope, findings, comment_id):
    """Bind the owner decision to the inspected pair and the exact critical findings."""
    repo = scope["repository"]
    digest = critical_admission.fingerprint({**scope, "critical": sorted(findings)})
    print(f"Critical decision fingerprint: {digest}")
    if not comment_id:
        return False
    comment = critical_admission.read_comments(repo, f"comments/{comment_id}")
    if (
        comment["id"] != int(comment_id)
        or comment["issue_url"] != f"https://api.github.com/repos/{repo}/issues/171"
    ):
        raise ValueError("Expected the original decision on issue #171")
    expires = critical_admission.decision(comment, digest, datetime.now(UTC))
    print(
        f"Owner decision {comment_id} verified until {expires.isoformat()} for the exact built pair"
    )
    return True


def main(argv=None, *, today=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path)
    parser.add_argument("--private-ci", action="store_true")
    parser.add_argument(
        "--compare-reports",
        type=Path,
        help="Compare with a previous local audit directory for review only",
    )
    parser.add_argument("--built-images", nargs=2)
    parser.add_argument("--critical-decision")
    args = parser.parse_args(argv)
    if args.private_ci and args.built_images:
        parser.error("Private CI and exact built image admission are separate")
    if args.critical_decision is not None and (
        not args.built_images or not re.fullmatch("[1-9][0-9]*", args.critical_decision)
    ):
        parser.error("An explicit comment ID requires --built-images")
    if args.compare_reports and args.compare_reports.resolve() == args.reports.resolve():
        parser.error("Use separate previous and current audit directories")
    policy = json.loads(POLICY.read_text()) if args.private_ci else None
    today = today or datetime.now(UTC).date()
    keys = set()
    used = set()
    conditional = (
        {e["id"] for e in policy["entries"] if "requires_absent" in e} if policy else set()
    )
    license_policy = json.loads(LICENSE_POLICY.read_text())
    inapplicable = []
    findings = []
    license_deferred = []
    license_blocked = []
    content_blocked = []
    critical = []
    reviewed = license_policy.get("reviewed_platform", {})
    python_inventory = load_python_inventory()
    scope = built_scope(args.reports, args.built_images) if args.built_images else None
    known = None
    if policy and "exposure_inputs" in policy:
        try:
            catalog = json.loads((args.reports / "kev.json").read_text())
            entries = catalog["vulnerabilities"]
            ids = {item["cveID"] for item in entries}
            if (
                not isinstance(entries, list)
                or not ids
                or catalog["count"] != len(entries)
                or len(ids) != len(entries)
                or not all(re.fullmatch(r"CVE-[0-9]{4}-[0-9]{4,}", cve) for cve in ids)
            ):
                raise ValueError("Invalid or incomplete CISA KEV catalog")
            known = ids
        except (OSError, KeyError, TypeError, ValueError) as error:
            print(
                f"::warning::CISA KEV coverage unavailable ({type(error).__name__}). "
                "Exploitation status is unknown."
            )
    for service in ("app", "db"):
        report = json.loads((args.reports / f"{service}-audit.json").read_text())
        if scope:
            built_identity(args.reports, service, scope["images"][service], report)
        sbom = json.loads((args.reports / f"{service}.spdx.json").read_text())
        names = validate_sbom(service, sbom)
        _, inventory = license_inventory(report)
        internal_failures = verify_internal_tools(service, sbom, inventory, python_inventory)
        approved_platform = set()
        if reviewed:
            approved_platform, problems = review_platform(
                service,
                args.reports,
                reviewed,
                official_platform_inventory(report, inventory),
                report["Metadata"],
            )
            content_blocked.extend((service, problem) for problem in problems)
        if service == "db" and "reviewed_gosu" in license_policy:
            gosu = review_gosu(args.reports, license_policy["reviewed_gosu"])
            if not gosu["match"]:
                content_blocked.append((service, "gosu SHA-256 changed", gosu["sha256"]))
        required = license_policy["required_notices"][service].copy()
        app_exception = None
        if service == "app":
            if "libpq5" not in names:
                raise ValueError("app: missing expected libpq5 in SPDX inventory")
            verify_app_inventory(sbom, inventory, python_inventory)
            app_exception = app_license_evidence(
                python_inventory, license_policy["app_site_packages"], required
            )
            (args.reports / "python-dependency-inventory.json").write_text(
                json.dumps(python_inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        notice_hashes = {}
        native = verify_notices(
            args.reports / f"{service}-copyrights.tar", required, evidence=notice_hashes
        )
        if reviewed and native != reviewed["inventories"][service]["notices_sha256"]:
            content_blocked.append((service, "native notices changed", native))
        if policy:
            absent = {}
            if "exposure_inputs" in policy or conditional:
                absent[service] = private_exposure(args.reports, policy, service, report)
            keys.update(reviewed_keys(policy, today, absent=absent))
        counts, absent_matches, reported = classify(service, report, policy, keys)
        if policy and "exposure_inputs" in policy:
            private_findings(args.reports, service, report, known)
        used.update(absent_matches)
        print(f"{service}: {len(sbom['packages'])} SPDX package entries")
        print(f"{service}: vulnerability counts {dict(sorted(counts.items()))}")
        inapplicable.extend(absent_matches)
        findings.extend(reported)
        if args.built_images:
            critical.extend(
                (
                    service,
                    v["VulnerabilityID"],
                    v["PkgName"],
                    v["InstalledVersion"],
                    v.get("FixedVersion", ""),
                )
                for result in report["Results"]
                for v in result.get("Vulnerabilities", [])
                if v["Severity"] == "CRITICAL"
            )
        observations = []
        license_pending, license_failures = classify_licenses(
            service,
            report,
            sbom,
            license_policy,
            private_ci=args.private_ci,
            approved_platform=approved_platform,
            app_exception=app_exception,
            evidence=observations,
        )
        baseline = reviewed["inventories"][service]["notices_sha256"] if reviewed else None
        license_delta = {
            "status": "UNREVIEWED_CANDIDATE",
            "service": service,
            "image_id": report["Metadata"].get("ImageID"),
            "policy_sha256": fingerprint(license_policy),
            "native_notices": {
                "reviewed": baseline,
                "observed": native,
                "matches": baseline == native if baseline else None,
            },
            "required_notices": required,
            "notice_hashes": notice_hashes,
            "native_sources": native_source_evidence(args.reports, service),
            "observations": sorted(
                observations, key=lambda x: package_order((x["name"], x["version"], x["purl"]))
            ),
            "private_deferrals": sorted(license_pending),
            "blocking": sorted(internal_failures + license_failures),
        }
        report_name = f"{service}-license-delta.json"
        try:
            if args.compare_reports:
                current = json.loads(json.dumps(license_delta))
                prior = (args.compare_reports / report_name).read_bytes()
                comparison = license_changes(json.loads(prior), current)
                comparison["previous_sha256"] = hashlib.sha256(prior).hexdigest()
                license_delta["comparison"] = comparison
            payload = json.dumps(license_delta, indent=2, sort_keys=True)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
            if not args.compare_reports:
                raise
            print(f"::warning::{service}: previous license comparison unavailable")
            license_delta["comparison"] = {"status": "UNAVAILABLE", "reason": type(error).__name__}
            payload = json.dumps(license_delta, indent=2, sort_keys=True)
        (args.reports / report_name).write_text(payload + "\n", encoding="utf-8")
        license_deferred.extend(license_pending)
        license_blocked.extend(internal_failures)
        license_blocked.extend(license_failures)
    for key in inapplicable:
        print("PROGRAM ABSENT IN PRIVATE CI:", *key)
    for key in sorted(keys - used):
        print("UNUSED PRIVATE CI DECISION (review for removal):", *key)
    if policy and today >= date.fromisoformat(policy["expires_on"]):
        print("Temporary private CI decisions expired:", policy["expires_on"])
    approved = False
    if critical:
        try:
            approved = review_critical(scope, critical, args.critical_decision)
        except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException) as error:
            print(
                f"Critical decision unavailable or invalid ({type(error).__name__}). "
                "All critical findings remain blocked."
            )
    blocked = []
    for key in findings:
        if key[-1] == "HIGH":
            print("HIGH REVIEW:", *key)
        elif approved:
            print("EXPLICIT CRITICAL DECISION:", *key)
        else:
            blocked.append(key)
            print("PUBLICATION BLOCKER:" if args.private_ci else "BLOCKING:", *key)
    for key in content_blocked:
        print("CONTENT BLOCKING:", *key)
    for key in license_deferred:
        print("LICENSE PRIVATE CI ONLY:", *key)
    for key in license_blocked:
        print("LICENSE BLOCKING:", *key)
    strict_blocked = blocked or license_deferred or license_blocked or content_blocked
    print(f"Strict release status: {'BLOCKED' if strict_blocked else 'PASS'}")
    print(f"Private CI program absent: {len(inapplicable)}; unresolved critical: {len(blocked)}")
    print(f"License deferred: {len(license_deferred)}; blocking: {len(license_blocked)}")
    print(f"Content and build blockers: {len(content_blocked)}")
    if (blocked and not args.private_ci) or license_blocked or content_blocked:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
