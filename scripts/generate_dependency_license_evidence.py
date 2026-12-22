"""Generate bounded, read-only evidence for exact locked Python wheel changes.

This report is evidence for review only. It never edits the dependency policy,
changes admission decisions, or implies legal approval.
"""

import argparse
import email
import hashlib
import io
import json
import re
import stat
import tomllib
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

try:
    from check_dependency_licenses import closure
except ImportError:
    from scripts.check_dependency_licenses import closure

PYPI = "https://pypi.org/simple"
MAX_WHEEL_BYTES = 64 * 1024 * 1024
MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_WHEEL_UNPACKED = 128 * 1024 * 1024
MAX_WHEEL_ENTRIES = 4096


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_member(wheel, entry, limit, message="wheel member exceeds size limit"):
    with wheel.open(entry) as stream:
        content = stream.read(limit + 1)
    require(len(content) <= limit, message)
    return content


def validate_wheel_url(url):
    parsed = urllib.parse.urlsplit(url)
    require(
        parsed.scheme == "https"
        and parsed.netloc == "files.pythonhosted.org"
        and parsed.path.startswith("/packages/")
        and parsed.path.endswith(".whl")
        and not parsed.query
        and not parsed.fragment,
        "unapproved wheel URL",
    )


class WheelRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        validate_wheel_url(newurl)
        return super().redirect_request(request, fp, code, message, headers, newurl)


def locked_graph(lock):
    packages = {package["name"]: package for package in lock["package"]}
    require(len(packages) == len(lock["package"]), "duplicate locked package names")
    project = packages.pop("shift-manager")
    require(project["source"] == {"virtual": "."}, "unexpected project source")
    groups = project["dev-dependencies"]
    require(set(groups) == {"dev"}, "unreviewed dependency groups")
    runtime = closure(packages, project["dependencies"], linux=False)
    dev = closure(packages, groups["dev"], linux=False) - runtime
    linux_runtime = closure(packages, project["dependencies"], linux=True)
    linux_dev = closure(packages, groups["dev"], linux=True) - linux_runtime
    return packages, runtime, dev, linux_runtime, linux_dev


def selected_wheel(package):
    # main() verifies that this package is byte-for-byte unchanged from the
    # trusted base lock before this dependency is imported.
    from packaging.tags import sys_tags
    from packaging.utils import canonicalize_name, parse_wheel_filename

    priority = {tag: index for index, tag in enumerate(sys_tags())}
    matches = []
    for artifact in package.get("wheels", []):
        url = artifact.get("url")
        validate_wheel_url(url)
        filename = PurePosixPath(urllib.parse.urlsplit(url).path).name
        name, version, _, tags = parse_wheel_filename(filename)
        require(canonicalize_name(name) == canonicalize_name(package["name"]), "wheel name differs")
        require(str(version) == package["version"], "wheel version differs")
        digest = artifact.get("hash", "")
        require(re.fullmatch(r"sha256:[a-f0-9]{64}", digest), "invalid locked wheel hash")
        ranks = [priority[tag] for tag in tags if tag in priority]
        if ranks:
            matches.append((min(ranks), {"url": url, "hash": digest}))
    if not matches:
        return None
    best = min(rank for rank, _ in matches)
    selected = [artifact for rank, artifact in matches if rank == best]
    require(len(selected) == 1, "ambiguous best compatible locked wheel")
    return selected[0]


def download_wheel(artifact, *, opener=None):
    validate_wheel_url(artifact["url"])
    opener = opener or urllib.request.build_opener(WheelRedirects())
    with opener.open(artifact["url"], timeout=60) as response:
        validate_wheel_url(response.geturl())
        data = response.read(MAX_WHEEL_BYTES + 1)
    require(len(data) <= MAX_WHEEL_BYTES, "wheel exceeds size limit")
    require(
        "sha256:" + hashlib.sha256(data).hexdigest() == artifact["hash"],
        "wheel hash differs from uv.lock",
    )
    return data


def notice_name(path):
    name = path.name.lower()
    return name.startswith(
        ("license", "copying", "notice", "authors", "copyright")
    ) or name.startswith("third-party")


def inspect_wheel(data, package):
    from packaging.utils import canonicalize_name

    result = {"metadata": None, "notices": {}}
    with zipfile.ZipFile(io.BytesIO(data)) as wheel:
        entries = wheel.infolist()
        require(len(entries) <= MAX_WHEEL_ENTRIES, "wheel has too many entries")
        require(
            sum(entry.file_size for entry in entries) <= MAX_WHEEL_UNPACKED,
            "wheel expands beyond size limit",
        )
        members = {}
        normalized_members = {}
        for entry in entries:
            path = PurePosixPath(entry.filename)
            windows_path = PureWindowsPath(entry.filename)
            require(
                not path.is_absolute()
                and ".." not in path.parts
                and not windows_path.is_absolute()
                and not windows_path.drive
                and "\\" not in entry.filename,
                "unsafe wheel member path",
            )
            require(entry.file_size <= MAX_MEMBER_BYTES, "wheel member exceeds size limit")
            require(not stat.S_ISLNK(entry.external_attr >> 16), "wheel contains a symbolic link")
            if not entry.is_dir():
                require(entry.filename not in members, "wheel contains a duplicate member")
                normalized = path.as_posix()
                require(
                    normalized not in normalized_members,
                    "wheel members share a normalized evidence destination",
                )
                members[entry.filename] = entry
                normalized_members[normalized] = entry.filename
        metadata_paths = [name for name in members if name.endswith(".dist-info/METADATA")]
        require(len(metadata_paths) == 1, "missing or ambiguous wheel metadata")
        metadata_root = PurePosixPath(metadata_paths[0]).parent
        require(len(metadata_root.parts) == 1, "wheel metadata must have a top-level root")
        result["dist_info_root"] = metadata_root.as_posix()
        raw_metadata = read_member(
            wheel,
            members[metadata_paths[0]],
            2 * 1024 * 1024,
            "wheel metadata exceeds size limit",
        )
        total_read = len(raw_metadata)
        message = email.message_from_bytes(raw_metadata)
        require(
            canonicalize_name(message.get("Name", "")) == canonicalize_name(package["name"]),
            "metadata name differs",
        )
        require(message.get("Version") == package["version"], "metadata version differs")
        declared_files = message.get_all("License-File", [])
        declared_paths = set()
        for declared in declared_files:
            path = PurePosixPath(declared)
            windows_path = PureWindowsPath(declared)
            require(
                declared
                and not path.is_absolute()
                and ".." not in path.parts
                and not windows_path.is_absolute()
                and not windows_path.drive
                and "\\" not in declared,
                "unsafe declared license path",
            )
            declared_paths.update(
                (
                    PurePosixPath(metadata_root, "licenses", path).as_posix(),
                    PurePosixPath(metadata_root, path).as_posix(),
                )
            )
        result["metadata"] = {
            "name": message.get("Name"),
            "version": message.get("Version"),
            "expression": message.get("License-Expression"),
            "license": message.get("License"),
            "classifiers": [
                value
                for value in message.get_all("Classifier", [])
                if value.startswith("License ::")
            ],
            "license_files": declared_files,
        }
        for name, entry in sorted(members.items()):
            path = PurePosixPath(name)
            if notice_name(path) or path.as_posix() in declared_paths:
                remaining = MAX_WHEEL_UNPACKED - total_read
                require(remaining >= 0, "wheel unpacked members exceed total size limit")
                content = read_member(
                    wheel,
                    entry,
                    min(MAX_MEMBER_BYTES, remaining),
                    "wheel unpacked members exceed total size limit",
                )
                total_read += len(content)
                result["notices"][name] = {
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "content": content,
                }
        result["missing_declared_files"] = []
        for declared in declared_files:
            path = PurePosixPath(declared)
            locations = (
                PurePosixPath(metadata_root, "licenses", path).as_posix(),
                PurePosixPath(metadata_root, path).as_posix(),
            )
            matches = [name for name in locations if name in normalized_members]
            require(len(matches) <= 1, "ambiguous declared license file")
            if not matches:
                result["missing_declared_files"].append(declared)
    return result


def package_record(name, package, scope, linux_scope, policy, output_dir, side, cache):
    if package is None:
        return None
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name), "invalid package name")
    wheels = package.get("wheels", [])
    if package.get("source") != {"registry": PYPI}:
        return {
            "name": name,
            "version": package.get("version"),
            "scope": scope,
            "linux_installation_scope": linux_scope,
            "source": package.get("source"),
            "locked_wheels": wheels,
            "reviewed_policy": policy,
            "evidence_status": "blocked_unapproved_source",
            "notice_files": {},
            "missing_declared_files": [],
        }
    if linux_scope is None:
        return {
            "name": name,
            "version": package.get("version"),
            "scope": scope,
            "linux_installation_scope": None,
            "source": package.get("source"),
            "locked_wheels": wheels,
            "reviewed_policy": policy,
            "evidence_status": "not_installed_in_linux_graph",
            "notice_files": {},
            "missing_declared_files": [],
        }
    wheel_ref = selected_wheel(package)
    if wheel_ref is None:
        return {
            "name": name,
            "version": package.get("version"),
            "scope": scope,
            "linux_installation_scope": linux_scope,
            "source": package.get("source"),
            "locked_wheels": wheels,
            "reviewed_policy": policy,
            "evidence_status": "no_compatible_locked_wheel",
            "notice_files": {},
            "missing_declared_files": [],
        }
    cache_key = (wheel_ref["url"], wheel_ref["hash"])
    inspected = cache.get(cache_key)
    if inspected is None:
        inspected = inspect_wheel(download_wheel(wheel_ref), package)
        cache[cache_key] = inspected
    output_files = {}
    for wheel_path, item in sorted(inspected["notices"].items()):
        rel = PurePosixPath("packages", name, package["version"], side, wheel_path)
        require(not rel.is_absolute() and ".." not in rel.parts, "unsafe evidence path")
        target = output_dir.joinpath(*rel.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(item["content"])
        output_files[wheel_path] = {"sha256": item["sha256"], "artifact_path": rel.as_posix()}
    return {
        "name": name,
        "version": package["version"],
        "scope": scope,
        "linux_installation_scope": linux_scope,
        "source": package["source"],
        "wheel": wheel_ref,
        "wheel_metadata": inspected["metadata"],
        "dist_info_root": inspected["dist_info_root"],
        "reviewed_policy": policy,
        "notice_files": output_files,
        "missing_declared_files": inspected["missing_declared_files"],
        "evidence_status": "wheel_inspected",
    }


def changed_packages(base_lock, candidate_lock, base_policy, candidate_policy):
    base_packages, base_runtime, base_dev, base_linux_runtime, base_linux_dev = locked_graph(
        base_lock
    )
    (
        candidate_packages,
        candidate_runtime,
        candidate_dev,
        candidate_linux_runtime,
        candidate_linux_dev,
    ) = locked_graph(candidate_lock)
    base_scopes = {name: "runtime" for name in base_runtime} | {name: "dev" for name in base_dev}
    candidate_scopes = {name: "runtime" for name in candidate_runtime} | {
        name: "dev" for name in candidate_dev
    }
    base_linux_scopes = {name: "runtime" for name in base_linux_runtime} | {
        name: "dev" for name in base_linux_dev
    }
    candidate_linux_scopes = {name: "runtime" for name in candidate_linux_runtime} | {
        name: "dev" for name in candidate_linux_dev
    }
    base_reviewed = {item["name"]: item for item in base_policy["packages"]}
    candidate_reviewed = {item["name"]: item for item in candidate_policy["packages"]}
    require(
        len(base_reviewed) == len(base_policy["packages"])
        and len(candidate_reviewed) == len(candidate_policy["packages"]),
        "duplicate reviewed package names",
    )
    names = sorted(
        set(base_packages) | set(candidate_packages) | set(base_reviewed) | set(candidate_reviewed)
    )
    changed = []
    for name in names:
        before, after = base_packages.get(name), candidate_packages.get(name)
        before_policy, after_policy = base_reviewed.get(name), candidate_reviewed.get(name)
        before_scope, after_scope = base_scopes.get(name), candidate_scopes.get(name)
        before_linux_scope, after_linux_scope = (
            base_linux_scopes.get(name),
            candidate_linux_scopes.get(name),
        )
        if (before, before_scope, before_linux_scope, before_policy) != (
            after,
            after_scope,
            after_linux_scope,
            after_policy,
        ):
            changed.append(
                (
                    name,
                    before,
                    after,
                    before_scope,
                    after_scope,
                    before_linux_scope,
                    after_linux_scope,
                    before_policy,
                    after_policy,
                )
            )
    return changed


def notice_index(record):
    if not record:
        return {}
    root = record.get("dist_info_root")
    result = {}
    for path, evidence in record["notice_files"].items():
        # Keep raw paths and bytes in each record. Compare the stable path
        # inside the verified metadata root, not its versioned directory name.
        normalized = PurePosixPath(path).as_posix()
        normalized_root = PurePosixPath(root).as_posix() if root else None
        if normalized_root and normalized.startswith(normalized_root + "/"):
            key = ".dist-info/" + normalized.removeprefix(normalized_root + "/")
        else:
            key = normalized
        require(key not in result, "ambiguous normalized notice path")
        result[key] = evidence
    return result


def license_metadata(record):
    metadata = (record or {}).get("wheel_metadata")
    if metadata is None:
        return None
    return {key: value for key, value in metadata.items() if key not in {"name", "version"}}


def compare_notices(before, after):
    old = notice_index(before)
    new = notice_index(after)
    added, removed, modified = [], [], []
    for path in sorted(set(old) | set(new)):
        if path not in old:
            added.append(path)
        elif path not in new:
            removed.append(path)
        elif old[path]["sha256"] != new[path]["sha256"]:
            modified.append(path)
    return {"added": added, "removed": removed, "modified": modified}


def notice_comparison(before, after):
    """Describe byte evidence only; legal significance requires a reviewer."""
    for record in (before, after):
        if (
            not record
            or record.get("evidence_status") != "wheel_inspected"
            or record.get("missing_declared_files")
            or not record.get("wheel_metadata", {}).get("license_files")
            or not record.get("notice_files")
        ):
            return "insufficient"
    diff = compare_notices(before, after)
    return "different" if any(diff.values()) else "identical"


def create_report(
    base_lock, candidate_lock, base_policy, candidate_policy, output_dir, base_sha, head_sha
):
    cache = {}
    changes = []
    for (
        name,
        old_pkg,
        new_pkg,
        old_scope,
        new_scope,
        old_linux_scope,
        new_linux_scope,
        old_policy,
        new_policy,
    ) in changed_packages(base_lock, candidate_lock, base_policy, candidate_policy):
        old_record = package_record(
            name, old_pkg, old_scope, old_linux_scope, old_policy, output_dir, "base", cache
        )
        if (
            old_pkg == new_pkg
            and old_scope == new_scope
            and old_linux_scope == new_linux_scope
            and old_policy == new_policy
        ):
            new_record = old_record
        else:
            new_record = package_record(
                name,
                new_pkg,
                new_scope,
                new_linux_scope,
                new_policy,
                output_dir,
                "candidate",
                cache,
            )
        changes.append(
            {
                "name": name,
                "base": old_record,
                "candidate": new_record,
                "base_policy": old_policy,
                "candidate_policy": new_policy,
                "scope_changed": old_scope != new_scope,
                "linux_installation_scope_changed": old_linux_scope != new_linux_scope,
                "policy_changed": old_policy != new_policy,
                "version_changed": (old_pkg or {}).get("version") != (new_pkg or {}).get("version"),
                "source_changed": (old_pkg or {}).get("source") != (new_pkg or {}).get("source"),
                "metadata_changed": license_metadata(old_record) != license_metadata(new_record),
                "notice_diff": compare_notices(old_record, new_record),
                "notice_comparison": notice_comparison(old_record, new_record),
                "human_review_required": True,
            }
        )
    policy_delta = {
        "allowed_expressions_changed": base_policy.get("allowed_expressions")
        != candidate_policy.get("allowed_expressions"),
        "other_policy_fields_changed": {
            key: {"base": base_policy.get(key), "candidate": candidate_policy.get(key)}
            for key in sorted(set(base_policy) | set(candidate_policy))
            if key != "packages"
            and (
                key not in base_policy
                or key not in candidate_policy
                or base_policy[key] != candidate_policy[key]
            )
        },
    }
    has_policy_delta = policy_delta["allowed_expressions_changed"] or bool(
        policy_delta["other_policy_fields_changed"]
    )
    if not changes and not has_policy_delta:
        return None
    report = {
        "schema_version": 1,
        "base_sha": base_sha,
        "candidate_sha": head_sha,
        "evidence_only": True,
        "legal_approval": False,
        "policy_delta": policy_delta,
        "changes": changes,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "evidence.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report_path


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_lock(path):
    return tomllib.loads(Path(path).read_text(encoding="utf-8"))


def verify_wheel_selector(base_lock):
    """Use only the trusted base lock's packaging version for wheel selection."""
    base = {item["name"]: item for item in base_lock["package"]}.get("packaging")
    require(base is not None, "trusted packaging selector is missing")
    from importlib import metadata

    require(
        metadata.version("packaging") == base["version"],
        "installed packaging selector differs from base lock",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-lock", required=True, type=Path)
    parser.add_argument("--candidate-lock", required=True, type=Path)
    parser.add_argument("--base-policy", required=True, type=Path)
    parser.add_argument("--candidate-policy", required=True, type=Path)
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    for value in (args.base_sha, args.head_sha):
        require(re.fullmatch(r"[a-f0-9]{40}", value), "invalid commit SHA")
    base_lock = read_lock(args.base_lock)
    candidate_lock = read_lock(args.candidate_lock)
    verify_wheel_selector(base_lock)
    report = create_report(
        base_lock,
        candidate_lock,
        read_json(args.base_policy),
        read_json(args.candidate_policy),
        args.output_dir,
        args.base_sha,
        args.head_sha,
    )
    if report is None:
        print("No dependency or license policy changes; no evidence artifact generated")
    else:
        print(f"Read-only dependency license evidence: {report}")


if __name__ == "__main__":
    main()
