"""Check reviewed locked dependencies and installed Linux environments."""

import argparse
import json
import sys
import tomllib
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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
    require(set(packages) == set(reviewed) == runtime | dev, "Unreviewed or stale package")
    for name, package in packages.items():
        entry = reviewed[name]
        require(package["version"] == entry["version"], f"Unreviewed version: {name}")
        require(package["source"] == {"registry": "https://pypi.org/simple"}, "Unreviewed source")
        require(entry["scope"] == ("runtime" if name in runtime else "dev"), "Scope changed")
        expression = entry["license"]
        exception = (
            name == "psycopg"
            and entry["version"] == "3.3.9"
            and expression == "LGPL-3.0-only"
            and entry.get("exception")
        )
        require(expression in policy["allowed_expressions"] or exception, f"License denied: {name}")
        observed = entry["metadata"]
        if observed is not None and observed["expression"] is not None:
            require(observed["expression"] == expression, f"License expression differs: {name}")
    linux_runtime = closure(packages, project["dependencies"], linux=True)
    linux_dev = closure(packages, groups["dev"], linux=True)
    require(
        {name for name, entry in reviewed.items() if entry["metadata"] is None}
        == set(packages) - (linux_runtime | linux_dev),
        "Missing Linux metadata or unexpected platform dependency",
    )
    return reviewed, linux_runtime, linux_runtime | linux_dev


def check_installed(reviewed, expected, distributions):
    installed = {}
    for dist in distributions:
        name = dist.metadata["Name"].lower().replace("_", "-")
        require(name not in installed, f"Duplicate installed distribution: {name}")
        installed[name] = dist
    require(set(installed) == expected, "Installed distributions differ from reviewed Linux graph")
    for name, dist in installed.items():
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
        for filename in observed["files"]:
            require(
                any(
                    str(path).endswith(("/licenses/" + filename, ".dist-info/" + filename))
                    and dist.locate_file(path).is_file()
                    for path in (dist.files or [])
                ),
                f"Missing installed license file: {name}: {filename}",
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", choices=("runtime", "dev"))
    args = parser.parse_args()
    require(sys.platform == "linux", "Only Linux installation is covered by this gate")
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    policy = json.loads((ROOT / "docs/dependency-licenses.json").read_text(encoding="utf-8"))
    reviewed, runtime, dev = check_lock(lock, policy)
    expected = runtime if args.scope == "runtime" else dev
    check_installed(reviewed, expected, metadata.distributions())
    print(f"License admission: {args.scope}: {len(expected)} installed distributions verified")


if __name__ == "__main__":
    main()
