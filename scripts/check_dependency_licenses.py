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
        candidate[name] = {
            **entry,
            "reviewed_version": entry["version"],
            "version": version,
            "source": f"https://pypi.org/project/{name}/{version}/",
        }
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


def django_authors_additions(original, candidate):
    """Allow only additions to the reviewed Django contributor list."""
    if len(candidate) > 256 * 1024 or len(original) > 256 * 1024:
        return False

    def split_authors(data):
        header, sep, body = data.partition(b"\n\n    ")
        contributors, end, footer = (b"    " + body).partition(
            b"    <Please alphabetize new entries>\n"
        )
        if not sep or not end:
            return None
        return header, contributors.splitlines(keepends=True), footer

    before = split_authors(original)
    after = split_authors(candidate)
    if before is None or after is None:
        return False
    if before[0] != after[0] or before[2] != after[2]:
        return False

    remaining = iter(before[1])
    expected = next(remaining, None)
    seen = set(before[1])
    for line in after[1]:
        if line == expected:
            expected = next(remaining, None)
            continue
        if line in seen:
            return False
        # The contributor section may gain a name and a contact, not prose,
        # removed/reordered attribution, or modified legal terms.
        try:
            entry = line.decode("utf-8")
        except UnicodeDecodeError:
            return False
        match = re.fullmatch(
            r"    ([^<>\r\n]{1,100}) <(https?://[^\s<>]+|[^\s<>@]+@[^\s<>@]+)>\n",
            entry,
        )
        if match is None:
            return False
        name = match[1]
        if not name.strip() or not all(c.isalnum() or c in " .,'’-_()" for c in name):
            return False
        seen.add(line)
    return expected is None


def reviewed_notice_matches(name, entry, filename, content, expected_hash):
    if hashlib.sha256(content).hexdigest() == expected_hash:
        return True
    if (
        name != "django"
        or filename != "AUTHORS"
        or entry["version"] == entry.get("reviewed_version", entry["version"])
        or entry.get("reviewed_version") != "6.1.3"
        or not version_refresh_allowed(entry)
    ):
        return False
    # Anchor to the exact previously reviewed notice, not the candidate's claims.
    baseline = ROOT / "third_party/notices/django/6.1.3/AUTHORS"
    original = baseline.read_bytes()
    require(
        hashlib.sha256(original).hexdigest() == expected_hash,
        "Reviewed Django AUTHORS baseline hash differs",
    )
    return django_authors_additions(original, content)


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
            content = paths[0].read_bytes()
            hashes[filename] = hashlib.sha256(content).hexdigest()
            if "notice_sha256" in entry:
                expected_hash = entry["notice_sha256"][filename]
                require(
                    reviewed_notice_matches(name, entry, filename, content, expected_hash),
                    f"Installed license notice content differs: {name}: {filename}: "
                    f"expected={expected_hash}, actual={hashes[filename]}",
                )
        notices[name] = {"version": dist.version, "notice_sha256": hashes}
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
    print(f"License admission: {args.scope}: {len(expected)} installed distributions verified")


if __name__ == "__main__":
    main()
