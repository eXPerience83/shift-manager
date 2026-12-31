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
          # Bind the public asset inputs omitted by package scanners to this App.
          set -- "$@" /app/src/shift_manager/pwa/icon-192.png /app/src/shift_manager/pwa/icon-512.png \
            /app/src/shift_manager/pwa/manifest.webmanifest /app/src/shift_manager/pwa/worker.js \
            /app/src/shift_manager/pwa/shell.css /app/src/shift_manager/pwa/shell.js
          set -- "$@" /app/.venv/lib/python*/site-packages/cryptography/hazmat/bindings/_rust*.so \
            /app/.venv/lib/python*/site-packages/cryptography-*.dist-info/sboms/sbom.json \
            /app/.venv/lib/python*/site-packages/cryptography-*.dist-info/sboms/cryptography-rust.cyclonedx.json
        else
          set -- "$@" /usr/lib/postgresql/19/bin/postgres /usr/lib/postgresql/19/bin/psql
        fi
        exec /usr/bin/sha256sum "$@"
      ' sh "$service" > "$root/reports/$service-binaries.sha256"
  fi
  # JIT is a separate PGDG package. Include its bitcode and shared object
  # even when an upstream layer changes without a package version change.
  if [[ $service == db && ${1:-} == --private-ci ]]; then
    docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only \
      --entrypoint /usr/bin/find "$image" /usr/lib/postgresql/19/lib -type f \
      \( -name '*.bc' -o -name llvmjit.so \) -exec /usr/bin/sha256sum '{}' + \
      | LC_ALL=C sort -k2 > "$root/reports/db-jit.sha256"
    test -s "$root/reports/db-jit.sha256"
    # #9: paths omitted by the package scanner. Read only the reviewed PGDG members.
    docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only \
      --entrypoint /bin/sh "$image" -ec '
        for path do
          if test -L "$path"; then
            printf "%s\t%s\n" "$path" "$(readlink "$path")"
          else
            printf "%s\t%s\n" "$path" NOT_LINK
          fi
        done
      ' sh \
        /usr/bin/clusterdb /usr/bin/createdb /usr/bin/createlang /usr/bin/createuser \
        /usr/bin/dropdb /usr/bin/droplang /usr/bin/dropuser /usr/bin/pg_archivecleanup \
        /usr/bin/pg_basebackup /usr/bin/pg_dump /usr/bin/pg_dumpall /usr/bin/pg_isready \
        /usr/bin/pg_receivewal /usr/bin/pg_receivexlog /usr/bin/pg_recvlogical \
        /usr/bin/pg_restore /usr/bin/pgbench /usr/bin/psql /usr/bin/reindexdb \
        /usr/bin/vacuumdb /usr/bin/vacuumlo /usr/lib/x86_64-linux-gnu/libpq.so.5 \
        /usr/share/doc/postgresql-19/README.Debian.gz /usr/share/man/man7/postgresql-common.7.gz \
      > "$root/reports/db-pgdg-links.tsv"
    docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only \
      --entrypoint /bin/sh "$image" -ec '
        for path do
          if test -f "$path" && ! test -L "$path"; then
            /usr/bin/sha256sum "$path"
          else
            printf "%s  %s\n" NOT_REGULAR "$path"
          fi
        done
      ' sh /etc/init.d/postgresql /etc/logrotate.d/postgresql-common \
        /etc/postgresql-common/pg_upgradecluster.d/analyze /etc/postgresql-common/user_clusters \
        /usr/share/postgresql-common/pg_wrapper > "$root/reports/db-pgdg-wrapper.sha256"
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
