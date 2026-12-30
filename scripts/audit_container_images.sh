#!/usr/bin/env bash
# Scan verified local image IDs, or the actual smoke-tested CI images.
set -euo pipefail

app_image=''
db_image=''
if [[ ${1:-} == --built-images ]]; then
  if [[ ( $# != 3 && $# != 5 ) || ! $2 =~ ^sha256:[0-9a-f]{64}$ || ! $3 =~ ^sha256:[0-9a-f]{64}$ ||
        ( $# == 5 && ( $4 != --critical-decision || ! $5 =~ ^[1-9][0-9]*$ ) ) ]]; then
    printf '%s\n' 'Usage: audit_container_images.sh --built-images APP_IMAGE_ID DB_IMAGE_ID [--critical-decision COMMENT_ID]' >&2
    exit 2
  fi
  app_image=$2
  db_image=$3
  shift 3
  set -- --built-images "$app_image" "$db_image" "$@"
elif [[ $# != 0 && ( $# != 1 || $1 != --private-ci ) ]]; then
  printf '%s\n' 'Expected --private-ci or --built-images APP_IMAGE_ID DB_IMAGE_ID.' >&2
  exit 2
fi

readonly scanner="ghcr.io/aquasecurity/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
readonly root="${RUNNER_TEMP:?}/shift-container-audit"
repo_root="$(git rev-parse --show-toplevel)"
readonly repo_root
# One invocation owns these reports. Reuse requires a fresh private RUNNER_TEMP.
mkdir -m 700 "$root"
mkdir "$root/images" "$root/cache" "$root/reports" "$root/tmp"
trap 'rm -rf -- "$root/images" "$root/cache" "$root/tmp"' EXIT
# License categories in Trivy 0.76 are config-file-only.
printf '%s\n' 'license:' '  permissive:' '    - MIT-0' > "$root/trivy.yaml"

docker pull "$scanner"
docker run --rm --cap-drop ALL --security-opt no-new-privileges \
  --user "$(id -u):$(id -g)" --read-only --mount "type=bind,source=$root/tmp,target=/tmp" \
  --mount "type=bind,source=$root/cache,target=/cache" \
  "$scanner" image --cache-dir /cache --download-db-only --disable-telemetry --skip-version-check

scan() {
  # Keep MIT-0 findings visible and classify the SPDX license as permissive.
  docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges \
    --mount "type=bind,source=$root/trivy.yaml,target=/trivy.yaml,readonly" \
    --user "$(id -u):$(id -g)" --read-only --mount "type=bind,source=$root/tmp,target=/tmp" \
    --mount "type=bind,source=$root/cache,target=/cache" \
    --mount "type=bind,source=$root/images,target=/images,readonly" \
    "$scanner" --config /trivy.yaml image --cache-dir /cache --skip-db-update --skip-java-db-update \
    --skip-check-update --offline-scan --disable-telemetry --skip-version-check "$@"
}

git rev-parse HEAD > "$root/reports/source-commit.txt"
if [[ ${1:-} == --private-ci ]]; then
  if ! curl --disable --proto '=https' --fail --silent --show-error --max-time 60 --max-filesize 10485760 \
    https://raw.githubusercontent.com/cisagov/kev-data/develop/known_exploited_vulnerabilities.json \
    -o "$root/reports/kev.json"; then
    printf '%s\n' '::warning::CISA KEV unavailable. Image scanning and the strict result remain required.'
    rm -f -- "$root/reports/kev.json"
  fi
  # The PR checkout is the head, but the executed workflow can be from the merge ref.
  workflow=.github/workflows/containers.yml
  [[ "${GITHUB_WORKFLOW_REF:-}" == "eXPerience83/shift-manager/$workflow@"* ]]
  [[ "${GITHUB_WORKFLOW_SHA:-}" =~ ^[0-9a-f]{40}$ ]]
  if ! git cat-file -e "$GITHUB_WORKFLOW_SHA:$workflow" 2>/dev/null; then
    git fetch --no-tags --no-recurse-submodules --depth=1 origin "$GITHUB_WORKFLOW_SHA"
  fi
  git show "$GITHUB_WORKFLOW_SHA:$workflow" > "$root/tmp/workflow.yml"
  cmp "$root/tmp/workflow.yml" "$workflow"
  printf '%s %s\n' "$GITHUB_WORKFLOW_SHA" "$(sha256sum "$root/tmp/workflow.yml" | cut -d' ' -f1)" \
    > "$root/reports/workflow-identity.txt"
fi
printf '%s\n' "$scanner" > "$root/reports/scanner.txt"
cp "$root/cache/db/metadata.json" "$root/reports/vulnerability-db.json"

for service in app db; do
  if [[ -n $app_image ]]; then
    image=$app_image
    [[ $service == db ]] && image=$db_image
  else
    container="$(docker compose ps -q "$service")"
    test -n "$container"
    image="$(docker inspect --format '{{.Image}}' "$container")"
  fi
  docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}} {{json .RepoDigests}}' "$image" > "$root/reports/$service-image.txt"
  [[ "$(cut -d' ' -f1 "$root/reports/$service-image.txt")" == "$image" ]]
  if [[ -n $app_image ]]; then
    docker image inspect --format '{{.Id}} {{json .RootFS.Layers}}' "$image" > "$root/reports/$service-layers.txt"
  fi
  if [[ ${1:-} == --private-ci ]]; then
    # Keep only the tested identity, isolation checks and the bounded probe result.
    # Do not export container environment, credentials, mounts or application data.
    docker inspect "$container" | python3 -c '
import json, sys
service, image = sys.argv[1:]
item, = json.load(sys.stdin)
host = item["HostConfig"]
ports = host["PortBindings"]
network = item["NetworkSettings"]["Networks"]
if item["Image"] != image or host["Privileged"] or host["Devices"] or host["DeviceRequests"]:
    raise SystemExit("Unexpected synthetic CI image or device access")
if service == "db":
    if ports or len(network) != 1 or item["Config"]["Cmd"] != ["postgres"]:
        raise SystemExit("Unexpected PostgreSQL exposure")
else:
    if (ports != {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8000"}]}
            or not host["ReadonlyRootfs"] or "ALL" not in host["CapDrop"]
            or "SHIFT_MANAGER_RECOVERY_PROFILE=synthetic" not in item["Config"]["Env"]):
        raise SystemExit("Unexpected app exposure")
' "$service" "$image"
    docker image inspect --format '{{.Id}} {{json .RootFS.Layers}}' "$image" > "$root/reports/$service-exposure.txt"
  fi
  if [[ $service == app ]]; then
    # Verify the exact installed runtime against the same candidate and notice policy.
    docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only \
      --entrypoint /app/.venv/bin/python \
      --mount "type=bind,source=$repo_root/scripts/check_dependency_licenses.py,target=/audit/scripts/check_dependency_licenses.py,readonly" \
      --mount "type=bind,source=$repo_root/uv.lock,target=/audit/uv.lock,readonly" \
      --mount "type=bind,source=$repo_root/docs/dependency-licenses.json,target=/audit/docs/dependency-licenses.json,readonly" \
      "$image" /audit/scripts/check_dependency_licenses.py runtime \
      | tee "$root/reports/app-python-admission.txt"
  else
    # Hash the executable in the tested image, after the inherited gosu was replaced.
    docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only \
      --entrypoint /usr/bin/sha256sum "$image" /usr/local/bin/gosu > "$root/reports/db-gosu.sha256"
  fi
  # Bind the installed bytes to this smoke-tested image. The inherited layers and
  # the final filesystem can differ, even when their package inventories agree.
  if [[ ${1:-} == --private-ci ]]; then
    docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only \
      --entrypoint /bin/sh "$image" -ec '
        service=$1
        set -- /usr/bin/sqv /usr/lib/x86_64-linux-gnu/libpq.so.5
        if [ "$service" = app ]; then
          set -- "$@" /app/.venv/lib/python*/site-packages/cryptography/hazmat/bindings/_rust*.so \
            /app/.venv/lib/python*/site-packages/cryptography-*.dist-info/sboms/sbom.json \
            /app/.venv/lib/python*/site-packages/cryptography-*.dist-info/sboms/cryptography-rust.cyclonedx.json
        else
          set -- "$@" /usr/lib/postgresql/19/bin/postgres /usr/lib/postgresql/19/bin/psql
        fi
        exec /usr/bin/sha256sum "$@"
      ' sh "$service" > "$root/reports/$service-binaries.sha256"
  fi
  # One-off synthetic substitution measurement. Leave the packaged driver untouched.
  if [[ ${1:-} == --private-ci && $service == app ]]; then
    docker compose exec -T app python - <<'PYTHON' > "$root/reports/app-psycopg-substitution.txt"
from pathlib import Path
import hashlib
import importlib.metadata
import shutil
import subprocess
import sys
import tempfile

package = importlib.metadata.distribution("psycopg")
assert package.version == "3.3.10"
original = Path(package.locate_file("psycopg"))
def fingerprint():
    files = sorted(original.rglob("*.py"))
    assert len(files) == 83
    return hashlib.sha256(b"".join(
        str(path.relative_to(original)).encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest()
        for path in files
    )).hexdigest()

expected = "b1dce8ab329e8b3161aaebc27578c7f07c551de828e7632e8093eb645ea5a551"
assert fingerprint() == expected
check = """
from pathlib import Path
import sys
import django
import psycopg.pq
from psycopg.pq import pq_ctypes
from django.db import connection
assert Path(pq_ctypes.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve())
assert psycopg.pq.__impl__ == "python"
assert psycopg.pq.version() == 170012
assert getattr(pq_ctypes, "synthetic_replacement", False) == (sys.argv[2] == "modified")
django.setup()
with connection.cursor() as cursor:
    cursor.execute("SELECT 1")
    assert cursor.fetchone() == (1,)
connection.close()
print(sys.argv[2], "python", psycopg.pq.version(), "SELECT 1")
"""
subprocess.run([sys.executable, "-c", check, str(original), "original"], check=True)
with tempfile.TemporaryDirectory() as temporary:
    copy = Path(temporary) / "psycopg"
    shutil.copytree(original, copy, ignore=shutil.ignore_patterns("__pycache__"))
    module = copy / "pq" / "pq_ctypes.py"
    source = module.read_text()
    marker = "    return impl.PQlibVersion()"
    assert source.count(marker) == 1
    module.write_text(source.replace(marker, "    globals()['synthetic_replacement'] = True\n" + marker))
    subprocess.run([sys.executable, "-c", check, str(copy), "modified"], cwd=temporary, check=True)
assert fingerprint() == expected
print("Original Python files unchanged", expected)
PYTHON
  fi
  # Capture linked-source indicators in the same native package database read.
  # Preserve the five-column input used by the existing strict gate.
  printf 'binary_package\tbinary_version\tarchitecture\tsource_package\tsource_version\tbuilt_using\tstatic_built_using\n' \
    > "$root/reports/$service-native-obligation-evidence.tsv"
  docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only \
    --entrypoint /usr/bin/dpkg-query "$image" -W \
    -f='${db:Status-Status}\t${Package}\t${Version}\t${Architecture}\t${source:Package}\t${source:Version}\t${Built-Using}\t${Static-Built-Using}\n' \
    | awk -F '\t' '$1 == "installed" { if (NF != 8) exit 1; sub(/^[^\t]*\t/, ""); print; count++ } END { if (!count) exit 1 }' \
    >> "$root/reports/$service-native-obligation-evidence.tsv"
  cut -f1-5 "$root/reports/$service-native-obligation-evidence.tsv" > "$root/reports/$service-dpkg-sources.tsv"
  # Capture installed Debian and rebuilt-gosu notices from this exact image.
  # The entrypoint override runs only find/tar; it does not start image services.
  docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only --user 0:0 \
    --entrypoint /bin/sh "$image" -ec \
    '{ /usr/bin/find /usr/share/doc -type f -name copyright -print0; \
       /usr/bin/find /usr/share/common-licenses -type f -print0; \
       if test -d /app/.venv; then \
         /usr/bin/find /app/.venv -type f \
           \( -iname "license*" -o -iname "copying*" -o -iname "notice*" -o -name copyright \) -print0; \
         /usr/bin/find /app -maxdepth 1 -type f \( -name LICENSE.md -o -name NOTICE \) -print0; \
       fi; \
       if test -d /usr/local/share/doc/shift-gosu; then \
         /usr/bin/find /usr/local/share/doc/shift-gosu -type f -print0; \
       fi; \
     }' > "$root/reports/$service-notice-paths.bin"
  test -s "$root/reports/$service-notice-paths.bin"
  docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only \
    --entrypoint /usr/bin/find "$image" /usr/share/doc -type l -xtype d -printf '%p\t%l\n' \
    > "$root/reports/$service-doc-directory-aliases.tsv"
  docker run --rm -i --network none --cap-drop ALL --security-opt no-new-privileges --read-only \
    --entrypoint /usr/bin/tar "$image" --create --file=- --directory=/ --null --files-from=- \
    < "$root/reports/$service-notice-paths.bin" > "$root/reports/$service-copyrights.tar"
  tar -tf "$root/reports/$service-copyrights.tar" > "$root/reports/$service-copyright-paths.txt"
  test -s "$root/reports/$service-copyright-paths.txt"
  (cd "$root/reports" && sha256sum "$service-copyrights.tar") > "$root/reports/$service-copyrights.sha256"
  docker image save -o "$root/images/$service.tar" "$image"
  (cd "$root/images" && sha256sum "$service.tar") > "$root/reports/$service-tar.sha256"
  if [[ ${1:-} == --private-ci ]]; then
    python3 - "$root/images/$service.tar" <<'PYTHON' >> "$root/reports/$service-exposure.txt"
from pathlib import Path
import sys
from scripts.check_image_audit import layer_programs

for name in sorted(layer_programs(Path(sys.argv[1]))):
    print(name)
print("checked")
PYTHON
  fi
  # Findings are collected in full before applying a separate blocking policy.
  scan --input "/images/$service.tar" --scanners vuln,license --format json --exit-code 0 > "$root/reports/$service-audit.json"
  scan --input "/images/$service.tar" --format spdx-json > "$root/reports/$service.spdx.json"
  rm -- "$root/images/$service.tar"
done

# Only changed, recognized final base pins need index metadata. The offline checker
# verifies the raw index against the pin and independently selects Linux AMD64.
python3 - <<'PYTHON' > "$root/tmp/changed-bases"
from scripts.check_image_audit import changed_bases

for service, reference, approved in changed_bases():
    print(service, reference, approved)
PYTHON
while read -r service reference approved; do
  index="$root/reports/$service-base-index.json"
  docker buildx imagetools inspect --raw "$reference" > "$index"
  manifest="$(python3 - "$index" "${reference##*@}" <<'PYTHON'
from pathlib import Path
import sys
from scripts.check_image_audit import amd64_manifest

print(amd64_manifest(Path(sys.argv[1]).read_bytes(), sys.argv[2]))
PYTHON
)"
  if [[ "$manifest" != "$approved" ]]; then
    docker buildx imagetools inspect --raw "${reference%@*}@$manifest" > "$root/reports/$service-base-manifest.json"
  fi
done < "$root/tmp/changed-bases"

python3 scripts/check_image_audit.py "$root/reports" "$@"
