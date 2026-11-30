#!/usr/bin/env bash
# Scan only the actual smoke-tested images; never expose Docker socket or repository to Trivy.
set -euo pipefail

readonly scanner="ghcr.io/aquasecurity/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb"
readonly root="${RUNNER_TEMP:?}/shift-container-audit"
mkdir -p "$root/images" "$root/cache" "$root/reports" "$root/tmp"
trap 'rm -rf -- "$root/images" "$root/cache" "$root/tmp"' EXIT

docker pull "$scanner"
docker run --rm --cap-drop ALL --security-opt no-new-privileges \
  --user "$(id -u):$(id -g)" --read-only --mount "type=bind,source=$root/tmp,target=/tmp" \
  --mount "type=bind,source=$root/cache,target=/cache" \
  "$scanner" image --cache-dir /cache --download-db-only --disable-telemetry --skip-version-check

scan() {
  docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges \
    --user "$(id -u):$(id -g)" --read-only --mount "type=bind,source=$root/tmp,target=/tmp" \
    --mount "type=bind,source=$root/cache,target=/cache" \
    --mount "type=bind,source=$root/images,target=/images,readonly" \
    "$scanner" image --cache-dir /cache --skip-db-update --skip-java-db-update \
    --skip-check-update --offline-scan --disable-telemetry --skip-version-check "$@"
}

git rev-parse HEAD > "$root/reports/source-commit.txt"
printf '%s\n' "$scanner" > "$root/reports/scanner.txt"
cp "$root/cache/db/metadata.json" "$root/reports/vulnerability-db.json"

for service in app db; do
  container="$(docker compose ps -q "$service")"
  test -n "$container"
  image="$(docker inspect --format '{{.Image}}' "$container")"
  docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}} {{json .RepoDigests}}' "$image" > "$root/reports/$service-image.txt"
  docker image save -o "$root/images/$service.tar" "$image"
  (cd "$root/images" && sha256sum "$service.tar") > "$root/reports/$service-tar.sha256"
  # Findings are collected in full before applying a separate blocking policy.
  scan --input "/images/$service.tar" --scanners vuln,license --format json --exit-code 0 > "$root/reports/$service-audit.json"
  scan --input "/images/$service.tar" --format spdx-json > "$root/reports/$service.spdx.json"
done

python3 - "$root/reports" <<'PY'
import collections
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
blocking = 0
for service in ("app", "db"):
    report = json.loads((root / f"{service}-audit.json").read_text())
    sbom = json.loads((root / f"{service}.spdx.json").read_text())
    if not sbom["spdxVersion"].startswith("SPDX-") or not sbom["packages"]:
        raise SystemExit(f"{service}: missing SPDX package inventory")
    results = report["Results"]
    if not any(result.get("Class") == "os-pkgs" for result in results):
        raise SystemExit(f"{service}: missing OS coverage")
    names = {package["name"].lower() for package in sbom["packages"]}
    if service == "app" and not {"django", "asgiref", "gunicorn", "psycopg", "sqlparse", "libpq5"} <= names:
        raise SystemExit("app: missing expected runtime packages in SPDX inventory")
    counts = collections.Counter()
    print(f"{service}: {len(sbom['packages'])} SPDX package entries")
    for result in results:
        for vuln in result.get("Vulnerabilities") or []:
            severity = vuln["Severity"]
            counts[severity] += 1
            if severity in {"HIGH", "CRITICAL"}:
                blocking += 1
                print(f"{service}: {severity} {vuln['VulnerabilityID']} {vuln['PkgName']} {vuln['InstalledVersion']} fixed={vuln.get('FixedVersion') or 'not reported'} target={result.get('Target')} class={result.get('Class')}")
    print(f"{service}: vulnerability counts {dict(sorted(counts.items()))}")
if blocking:
    raise SystemExit(f"Review required: {blocking} HIGH/CRITICAL findings (including unfixed)")
PY
