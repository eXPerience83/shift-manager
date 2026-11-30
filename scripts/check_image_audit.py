"""Evaluate full Trivy reports; strict by default, bounded private CI exception."""

import argparse
import collections
import json
from datetime import UTC, date, datetime
from pathlib import Path

POLICY = Path(__file__).resolve().parents[1] / "docs" / "private-ci-vulnerabilities.json"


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
        or not all(isinstance(sbom[key], str) and sbom[key] for key in ("name", "documentNamespace"))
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


def main(argv=None, *, today=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path)
    parser.add_argument("--private-ci", action="store_true")
    args = parser.parse_args(argv)
    policy = json.loads(POLICY.read_text()) if args.private_ci else None
    today = today or datetime.now(UTC).date()
    keys = reviewed_keys(policy, today) if policy is not None else set()
    accepted = []
    blocked = []
    for service in ("app", "db"):
        report = json.loads((args.reports / f"{service}-audit.json").read_text())
        sbom = json.loads((args.reports / f"{service}.spdx.json").read_text())
        names = validate_sbom(service, sbom)
        expected = {"django", "asgiref", "gunicorn", "psycopg", "sqlparse", "libpq5"}
        if service == "app" and not expected <= names:
            raise ValueError("app: missing expected runtime packages in SPDX inventory")
        counts, deferred, failures = classify(service, report, policy, keys)
        print(f"{service}: {len(sbom['packages'])} SPDX package entries")
        print(f"{service}: vulnerability counts {dict(sorted(counts.items()))}")
        accepted.extend(deferred)
        blocked.extend(failures)
    for key in accepted:
        print("DEFERRED PRIVATE CI ONLY:", *key)
    for key in blocked:
        print("BLOCKING:", *key)
    print(f"Strict release status: {'BLOCKED' if accepted or blocked else 'PASS'}")
    print(f"Private CI deferred: {len(accepted)}; blocking: {len(blocked)}")
    if blocked:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
