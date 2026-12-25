"""Derive exact candidate inventory and check reviewed Linux license evidence."""

import argparse
import hashlib
import json
import re
import sys
import tomllib
from importlib import metadata
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
PYPI = "https://pypi.org/simple"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_wheel_url(url):
    parsed = urlsplit(url)
    require(
        parsed.scheme == "https"
        and parsed.netloc == "files.pythonhosted.org"
        and parsed.path.startswith("/packages/")
        and parsed.path.endswith(".whl")
        and not parsed.query
        and not parsed.fragment,
        "unapproved wheel URL",
    )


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
        require(name != "psycopg" or not dep.get("extra"), "Unreviewed psycopg extras")
        if name not in found:
            require(name in packages, f"Missing locked dependency: {name}")
            found.add(name)
            pending.extend(packages[name].get("dependencies", []))
    return found


def exact_notice_baseline(entry):
    hashes = entry.get("notice_sha256")
    return (
        isinstance(hashes, dict)
        and set(hashes) == set(entry["metadata"]["files"])
        and all(
            isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value)
            for value in hashes.values()
        )
    )


def version_refresh_allowed(entry):
    """Require reviewed metadata and an applicable notice policy for unpinned entries."""
    observed = entry["metadata"]
    if "exception" in entry or "legacy_evidence" in entry or not observed:
        return False
    files = observed["files"]
    if not files or len(files) != len(set(files)):
        return False
    hashes = entry.get("notice_sha256")
    if entry["name"] == "asgiref":
        if not (
            entry["scope"] == "runtime"
            and entry["license"] == "BSD-3-Clause"
            and observed
            == {
                "expression": None,
                "license": "BSD-3-Clause",
                "classifiers": [],
                "files": ["LICENSE"],
            }
        ):
            return False
    elif observed["expression"] != entry["license"] or observed["license"] is not None:
        return False
    if entry.get("notice_review") == "pr-evidence":
        return entry["scope"] == "dev" and hashes is None
    return entry.get("notice_review") is None and exact_notice_baseline(entry)


def check_psycopg(package, entry):
    """Select one reviewed pure wheel for the locked version, including during transition."""
    exception = entry.get("exception")
    require(
        isinstance(exception, dict)
        and exception.keys() == {"scope", "wheels"}
        and exception["scope"] == "development-and-private-test"
        and isinstance(exception["wheels"], dict)
        and entry["scope"] == "runtime"
        and entry["license"] == "LGPL-3.0-only"
        and "version" not in entry,
        "License denied: psycopg",
    )
    expected_metadata = {
        "expression": entry["license"],
        "license": None,
        "classifiers": [],
        "files": ["LICENSE.txt"],
    }
    require(
        "notice_review" not in entry
        and entry["metadata"] == expected_metadata
        and exact_notice_baseline(entry),
        "Invalid notice baseline: psycopg",
    )
    version = package["version"]
    reviewed = exception["wheels"].get(version)
    require(reviewed is not None, f"Unreviewed version: psycopg: locked={version}")
    wheels = package["wheels"]
    require(
        len(wheels) == 1
        and wheels[0]["url"].endswith(f"/psycopg-{version}-py3-none-any.whl")
        and reviewed == {"url": wheels[0]["url"], "hash": wheels[0]["hash"]},
        "Unreviewed pure Python wheel: psycopg",
    )
    return {"scope": exception["scope"], "wheel": reviewed}


def license_metadata(message):
    """Reject duplicate singleton headers before comparing the reviewed fields."""
    for field in ("License-Expression", "License"):
        require(len(message.get_all(field, [])) <= 1, f"Ambiguous {field} metadata")
    return {
        "expression": message.get("License-Expression"),
        "license": message.get("License"),
        "classifiers": [v for v in message.get_all("Classifier", []) if v.startswith("License ::")],
        "files": message.get_all("License-File", []),
    }


def check_lock(lock, policy):
    packages = {p["name"]: p for p in lock["package"]}
    require(len(packages) == len(lock["package"]), "Duplicate locked package names")
    project = packages.pop("shift-manager")
    require(project["source"] == {"virtual": "."}, "Unexpected project source")
    require(
        not any(
            dep["name"] == "psycopg" and dep.get("extras")
            for dep in project["metadata"]["requires-dist"]
        ),
        "Unreviewed psycopg extras",
    )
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
        pin = entry.get("version")
        project_url = f"https://pypi.org/project/{name}/"
        require(
            entry["source"] == (project_url if pin is None else f"{project_url}{pin}/"),
            f"Unreviewed policy source: {name}",
        )
        require(package["source"] == {"registry": PYPI}, f"Unreviewed source: {name}")
        require(package.get("wheels"), f"Missing locked wheels: {name}")
        for wheel in package["wheels"]:
            validate_wheel_url(wheel["url"])
            require(
                re.fullmatch(r"sha256:[a-f0-9]{64}", wheel["hash"]), f"Invalid wheel hash: {name}"
            )
        require(
            entry["scope"] == ("runtime" if name in runtime else "dev"), f"Scope changed: {name}"
        )
        expression = entry["license"]
        require("reviewed_notice_refreshes" not in entry, f"Obsolete notice policy: {name}")
        if name == "psycopg":
            entry = {**entry, "exception": check_psycopg(package, entry)}
        elif expression not in policy["allowed_expressions"]:
            raise ValueError(f"License denied: {name}")
        elif "version" not in entry:
            require(version_refresh_allowed(entry), f"Invalid notice baseline: {name}")
        else:
            require(
                "notice_review" not in entry and "notice_sha256" not in entry,
                f"Invalid notice baseline: {name}",
            )
            require(version == pin, f"Unreviewed version: {name}: reviewed={pin}, locked={version}")
        observed = entry["metadata"]
        if observed is not None and observed["expression"] is not None:
            require(observed["expression"] == expression, f"License expression differs: {name}")
        candidate[name] = {**entry, "version": version, "source": f"{project_url}{version}/"}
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
        observed = license_metadata(dist.metadata)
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
        if "notice_sha256" in entry:
            require(
                hashes == entry["notice_sha256"],
                f"Installed license notice content differs: {name}: expected={entry['notice_sha256']}, "
                f"actual={hashes}",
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
    print(f"License admission: {args.scope}: {len(expected)} installed distributions verified")


if __name__ == "__main__":
    main()
