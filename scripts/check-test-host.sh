#!/usr/bin/env bash
# Read-only host preflight. Run as the intended deployment user.
set -euo pipefail

failed=0
fail() { printf 'FAIL: %s\n' "$1" >&2; failed=1; }

printf '%s\n' '=== Test host preflight (read-only) ==='
printf 'Kernel: %s\n' "$(uname -sr)"
printf 'Architecture: %s\n' "$(uname -m)"
if [[ -r /etc/os-release ]]; then
    grep -E '^(ID|VERSION_ID)=' /etc/os-release || true
fi
if [[ -r /proc/meminfo ]]; then
    awk '/^MemTotal:|^MemAvailable:/ { print }' /proc/meminfo
fi
printf '%s\n' 'Free disk space on current filesystem:'
df -h -- .

if ! command -v docker >/dev/null 2>&1; then
    fail 'Docker CLI is not installed.'
else
    if ! docker --version; then
        fail 'Docker CLI version check failed.'
    fi
    if ! docker compose version; then
        fail 'Docker Compose plugin is unavailable.'
    fi
    # Avoid silently inspecting a remote daemon or using an override endpoint.
    if [[ -n ${DOCKER_HOST:-} || -n ${DOCKER_CONTEXT:-} ]]; then
        fail 'DOCKER_HOST or DOCKER_CONTEXT is set; review and unset overrides before checking the local daemon.'
    elif ! context=$(docker context show); then
        fail 'Cannot determine Docker context.'
    elif [[ "$context" != default ]]; then
        fail 'Non-default Docker context; review local/rootless configuration separately.'
    elif ! endpoint=$(docker context inspect default --format '{{.Endpoints.docker.Host}}'); then
        fail 'Cannot determine Docker endpoint.'
    elif [[ "$endpoint" != unix:///var/run/docker.sock ]]; then
        fail 'Unexpected Docker endpoint; review local daemon configuration separately.'
    elif ! docker version --format 'Engine server version: {{.Server.Version}}'; then
        fail 'Cannot reach local Docker Engine as this user.'
    fi
fi

if (( failed != 0 )); then
    printf '%s\n' 'Preflight incomplete. No changes made.' >&2
    exit 1
fi
printf '%s\n' 'Host checks passed. This does not establish deployment readiness, security or capacity.'
