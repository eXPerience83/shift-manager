"""Check Opengrep SARIF/JSON parity locally; this is not full schema validation."""

import json
import sys
from collections import Counter
from pathlib import Path, PurePosixPath


def load(path):
    with Path(path).open(encoding="utf-8") as file:
        return json.load(file)


def location(rule, path, line):
    relative = PurePosixPath(path)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts or any(char in path for char in ("\\", ":", "%", "?", "#")):
        raise ValueError("Expected repository-relative scanner result path")
    if type(line) is not int or line < 1:
        raise ValueError("Invalid scanner result line")
    return rule, relative.as_posix(), line


def check_artifact_locations(value, prefix, scanned):
    """Reject result paths outside the scanned scope, including trace locations."""
    if isinstance(value, dict):
        if "artifactLocation" in value:
            artifact = value["artifactLocation"]
            _, path, _ = location("", artifact["uri"], 1)
            if not path.startswith(prefix) or path not in scanned:
                raise ValueError("Unexpected SARIF artifact path")
            if artifact.get("uriBaseId") not in (None, "%SRCROOT%"):
                raise ValueError("Unexpected SARIF artifact URI base")
        for child in value.values():
            check_artifact_locations(child, prefix, scanned)
    elif isinstance(value, list):
        for child in value:
            check_artifact_locations(child, prefix, scanned)


def verify(json_file, sarif_file, prefix, expected_rules=None):
    report = load(json_file)
    sarif = load(sarif_file)
    if report["errors"] or sarif["version"] != "2.1.0" or len(sarif["runs"]) != 1:
        raise ValueError("Unexpected report format or scanner error")
    run = sarif["runs"][0]
    driver = run["tool"]["driver"]
    if driver["name"] != "Opengrep":
        raise ValueError("Unexpected SARIF tool")
    rule_ids = [rule["id"] for rule in driver["rules"]]
    if not rule_ids or len(rule_ids) != len(set(rule_ids)):
        raise ValueError("Missing or duplicate SARIF rule IDs")
    json_hits = Counter(
        location(hit["check_id"], hit["path"], hit["start"]["line"])
        for hit in report["results"]
    )
    if expected_rules is None:
        expected_rules = {rule for rule, _, _ in json_hits}
    if set(rule_ids) != expected_rules:
        raise ValueError("SARIF rule inventory differs from fixture coverage")
    scanned = {location("", path, 1)[1] for path in report["paths"]["scanned"]}
    sarif_hits = Counter()
    for hit in run["results"]:
        check_artifact_locations(hit, prefix, scanned)
        if len(hit["locations"]) != 1 or hit.get("suppressions"):
            raise ValueError("Unexpected SARIF locations or suppressions")
        physical = hit["locations"][0]["physicalLocation"]
        key = location(
            hit["ruleId"],
            physical["artifactLocation"]["uri"],
            physical["region"]["startLine"],
        )
        if key[0] not in expected_rules or not key[1].startswith(prefix):
            raise ValueError("Unexpected SARIF result rule or scope")
        sarif_hits[key] += 1
    if json_hits != sarif_hits:
        raise ValueError("SARIF and JSON findings differ")
    print(f"SARIF parity: {prefix} rules={len(rule_ids)} findings={sum(sarif_hits.values())}")
    return expected_rules


def main():
    directory = Path(sys.argv[1])
    rules = verify(
        directory / "fixtures.json",
        directory / "fixtures.sarif",
        ".github/sast/fixtures/",
    )
    verify(directory / "source.json", directory / "source.sarif", "src/", rules)
    source = load(directory / "source.sarif")
    # The scanner reports repository-relative URIs rooted at %SRCROOT%.
    # Map that base to the host checkout used by GitHub-hosted runners.
    source["runs"][0]["originalUriBaseIds"] = {
        "%SRCROOT%": {"uri": Path.cwd().resolve().as_uri() + "/"}
    }
    with (directory / "source-upload.sarif").open("w", encoding="utf-8") as file:
        json.dump(source, file, ensure_ascii=False)


if __name__ == "__main__":
    main()
