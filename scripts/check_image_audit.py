"""Evaluate full Trivy reports; strict by default, bounded private CI exception."""

import argparse
import collections
import json
from datetime import UTC, date, datetime
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
POLICY = DOCS / "private-ci-vulnerabilities.json"
LICENSE_POLICY = DOCS / "image-license-policy.json"
PYTHON_LICENSE_POLICY = DOCS / "dependency-licenses.json"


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
        if all(
            isinstance(term, str)
            and (term in allowed or all(part in allowed for part in term.split(" AND ")))
            for term in expressions
        ):
            continue
        key = (service, purl, version, terms[0])
        if private_ci and len(expressions) == 1 and key in exceptions:
            deferred.append((*identity, terms[0]))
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


def main(argv=None, *, today=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path)
    parser.add_argument("--private-ci", action="store_true")
    args = parser.parse_args(argv)
    policy = json.loads(POLICY.read_text()) if args.private_ci else None
    today = today or datetime.now(UTC).date()
    keys = reviewed_keys(policy, today) if policy is not None else set()
    license_policy = json.loads(LICENSE_POLICY.read_text())
    accepted = []
    blocked = []
    license_deferred = []
    license_blocked = []
    current_platform = {}
    for service in ("app", "db"):
        report = json.loads((args.reports / f"{service}-audit.json").read_text())
        sbom = json.loads((args.reports / f"{service}.spdx.json").read_text())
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
    print(
        f"Platform inventory changes: {len(proposal['added'])} added; {len(proposal['removed'])} removed"
    )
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
