"""Derive exact candidate inventory and check reviewed Linux license evidence."""

import argparse
import hashlib
import json
import re
import sys
import tomllib
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPI = "https://pypi.org/simple"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def closure(packages, roots, *, linux):
    found = set()
    pending = list(roots)
    while pending:
        dep = pending.pop()
        marker = dep.get("marker")
        # The installed environment contract is Linux CPython.
        require(
            marker
            in (
                None,
                "sys_platform == 'win32'",
                "implementation_name != 'PyPy'",
                "platform_python_implementation != 'PyPy'",
            ),
            "Unreviewed dependency marker",
        )
        if linux and marker == "sys_platform == 'win32'":
            continue
        name = dep["name"]
        if name not in found:
            require(name in packages, f"Missing locked dependency: {name}")
            found.add(name)
            pending.extend(packages[name].get("dependencies", []))
    return found


def version_refresh_allowed(entry):
    """Only explicit SPDX evidence with reviewed notice digests permits drift."""
    observed = entry["metadata"]
    hashes = entry.get("notice_sha256")
    return (
        not entry.get("exception")
        and not entry.get("legacy_evidence")
        and observed is not None
        and observed["expression"] == entry["license"]
        and bool(observed["files"])
        and isinstance(hashes, dict)
        and set(hashes) == set(observed["files"])
        and all(
            isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value)
            for value in hashes.values()
        )
    )


def notice_hashes_for_version(entry, version):
    """Select exact, independently reviewed bytes; never classify prose as a name."""
    baseline = entry.get("notice_sha256")
    refreshes = entry.get("reviewed_notice_refreshes", {})
    require(isinstance(refreshes, dict), "Invalid reviewed notice refreshes")
    if refreshes:
        require(version_refresh_allowed(entry), "Notice refresh requires reviewed SPDX evidence")
    for candidate_version, hashes in refreshes.items():
        require(
            isinstance(candidate_version, str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.!+_-]*", candidate_version)
            and candidate_version != entry["version"]
            and isinstance(hashes, dict)
            and set(hashes) == set(baseline)
            and all(
                isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value)
                for value in hashes.values()
            ),
            "Invalid version-scoped notice refresh",
        )
    return refreshes.get(version, baseline)


def check_lock(lock, policy):
    packages = {p["name"]: p for p in lock["package"]}
    require(len(packages) == len(lock["package"]), "Duplicate locked package names")
    project = packages.pop("shift-manager")
    require(project["source"] == {"virtual": "."}, "Unexpected project source")
    groups = project["dev-dependencies"]
    require(set(groups) == {"dev"}, "Unreviewed dependency groups")
    runtime = closure(packages, project["dependencies"], linux=False)
    dev = closure(packages, groups["dev"], linux=False) - runtime
    reviewed = {p["name"]: p for p in policy["packages"]}
    require(len(reviewed) == len(policy["packages"]), "Duplicate reviewed package names")
    added = sorted(set(packages) - set(reviewed))
    removed = sorted(set(reviewed) - set(packages))
    require(
        set(packages) == set(reviewed) == runtime | dev,
        f"Unreviewed or stale package: added={added}, removed={removed}",
    )
    candidate = {}
    for name, package in packages.items():
        entry = reviewed[name]
        version = package["version"]
        require(
            isinstance(version, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.!+_-]*", version),
            f"Invalid locked version: {name}",
        )
        require(
            entry["source"] == f"https://pypi.org/project/{name}/{entry['version']}/",
            f"Unreviewed policy source: {name}",
        )
        require(package["source"] == {"registry": PYPI}, f"Unreviewed source: {name}")
        require(
            entry["scope"] == ("runtime" if name in runtime else "dev"), f"Scope changed: {name}"
        )
        expression = entry["license"]
        exception = (
            name == "psycopg"
            and entry["version"] == "3.3.9"
            and expression == "LGPL-3.0-only"
            and entry.get("exception")
        )
        require(expression in policy["allowed_expressions"] or exception, f"License denied: {name}")
        if "notice_sha256" in entry:
            require(version_refresh_allowed(entry), f"Invalid notice baseline: {name}")
        require(
            version == entry["version"] or version_refresh_allowed(entry),
            f"Unreviewed version: {name}: reviewed={entry['version']}, locked={version}",
        )
        observed = entry["metadata"]
        if observed is not None and observed["expression"] is not None:
            require(observed["expression"] == expression, f"License expression differs: {name}")
        hashes = notice_hashes_for_version(entry, version)
        candidate[name] = {
            **entry,
            "reviewed_version": entry["version"],
            "version": version,
            "source": f"https://pypi.org/project/{name}/{version}/",
        }
        if hashes is not None:
            candidate[name]["notice_sha256"] = hashes
    linux_runtime = closure(packages, project["dependencies"], linux=True)
    linux_dev = closure(packages, groups["dev"], linux=True)
    require(
        {name for name, entry in reviewed.items() if entry["metadata"] is None}
        == set(packages) - (linux_runtime | linux_dev),
        "Missing Linux metadata or unexpected platform dependency",
    )
    return candidate, linux_runtime, linux_runtime | linux_dev


def candidate_inventory(lock, policy):
    candidate, _, _ = check_lock(lock, policy)
    return {
        "scope": "Exact locked candidate; not human version approval or distribution clearance",
        "packages": [candidate[name] for name in sorted(candidate)],
    }


def dev_notice_review_allowed(entry):
    """Report changed notice bytes only for a new, eligible dev-only version."""
    return (
        entry.get("scope") == "dev"
        and entry["version"] != entry.get("reviewed_version", entry["version"])
        and entry["version"] not in entry.get("reviewed_notice_refreshes", {})
        and version_refresh_allowed(entry)
    )


def check_installed(reviewed, expected, distributions):
    installed = {}
    for dist in distributions:
        name = dist.metadata["Name"].lower().replace("_", "-")
        require(name not in installed, f"Duplicate installed distribution: {name}")
        installed[name] = dist
    require(set(installed) == expected, "Installed distributions differ from reviewed Linux graph")
    notices = {}
    for name, dist in sorted(installed.items()):
        entry = reviewed[name]
        require(dist.version == entry["version"], f"Installed version differs: {name}")
        m = dist.metadata
        observed = {
            "expression": m.get("License-Expression"),
            "license": m.get("License"),
            "classifiers": [v for v in m.get_all("Classifier", []) if v.startswith("License ::")],
            "files": m.get_all("License-File", []),
        }
        require(observed == entry["metadata"], f"Installed license metadata differs: {name}")
        require(observed["files"], f"No declared license files: {name}")
        hashes = {}
        for filename in observed["files"]:
            paths = [
                dist.locate_file(path)
                for path in (dist.files or [])
                if str(path).endswith(("/licenses/" + filename, ".dist-info/" + filename))
                and dist.locate_file(path).is_file()
            ]
            require(
                len(paths) == 1, f"Missing or ambiguous installed license file: {name}: {filename}"
            )
            hashes[filename] = hashlib.sha256(paths[0].read_bytes()).hexdigest()
        notice_changed = "notice_sha256" in entry and hashes != entry["notice_sha256"]
        if notice_changed:
            require(
                dev_notice_review_allowed(entry),
                f"Installed license notice content differs: {name}: expected={entry['notice_sha256']}, "
                f"actual={hashes}",
            )
        notices[name] = {"version": dist.version, "notice_sha256": hashes}
        if notice_changed:
            notices[name]["notice_review_required"] = True
    return notices


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", choices=("runtime", "dev", "inventory"))
    args = parser.parse_args()
    require(sys.platform == "linux", "Only Linux installation is covered by this gate")
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    policy = json.loads((ROOT / "docs/dependency-licenses.json").read_text(encoding="utf-8"))
    if args.scope == "inventory":
        print(json.dumps(candidate_inventory(lock, policy), indent=2, sort_keys=True))
        return
    reviewed, runtime, dev = check_lock(lock, policy)
    expected = runtime if args.scope == "runtime" else dev
    notices = check_installed(reviewed, expected, metadata.distributions())
    print("LOCKED_NOTICE_EVIDENCE:", json.dumps(notices, sort_keys=True))
    for name, entry in sorted(reviewed.items()):
        if entry["version"] != entry["reviewed_version"] and name in expected:
            print(
                f"VERSION REVIEW REQUIRED: {name}: {entry['reviewed_version']} -> {entry['version']}"
            )
    pending = [name for name, notice in notices.items() if notice.get("notice_review_required")]
    for name in pending:
        print(
            f"DEVELOPMENT NOTICE REVIEW REQUIRED: {name}: "
            f"expected={reviewed[name]['notice_sha256']}, "
            f"actual={notices[name]['notice_sha256']}; review or reuse exact prior disposition"
        )
    if pending:
        print(f"License checks: {args.scope}: notice drift reported for {', '.join(pending)}")
    else:
        print(f"License admission: {args.scope}: {len(expected)} installed distributions verified")


if __name__ == "__main__":
    main()
