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
    if (
        policy["scope"] != "private-synthetic-ci"
        or not 0 < (expires - approved).days <= 30
    ):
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
        result.get("Class") == "os-pkgs" and result.get("Type") == "debian"
        for result in results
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
        for vuln in result.get("Vulnerabilities") or []:
            severity = vuln["Severity"]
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
                and not vuln.get("FixedVersion")
                and key in keys
            ):
                accepted.append(key)
            else:
                blocked.append(key)
    return counts, accepted, blocked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path)
    parser.add_argument("--private-ci", action="store_true")
    args = parser.parse_args()
    policy = json.loads(POLICY.read_text()) if args.private_ci else None
    today = datetime.now(UTC).date()
    keys = reviewed_keys(policy, today) if policy is not None else set()
    accepted = []
    blocked = []
    for service in ("app", "db"):
        report = json.loads((args.reports / f"{service}-audit.json").read_text())
        sbom = json.loads((args.reports / f"{service}.spdx.json").read_text())
        if not sbom["spdxVersion"].startswith("SPDX-") or not sbom["packages"]:
            raise ValueError(f"{service}: missing SPDX package inventory")
        names = {package["name"].lower() for package in sbom["packages"]}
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
