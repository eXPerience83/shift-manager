# Private IONOS pilot runbook

`IONOS_PILOT_VALIDATED` is acceptance of the temporary synthetic laboratory on the contracted VPS. #14 tracks evidence and #9 tracks off-CI admission. The host preparation checkpoint is recorded in #14; do not repeat completed installation or updates. Host isolation, exact-image admission and startup approval remain separate gates. Keep all actual addresses, keys, certificate material, credentials and provider identifiers in the operator's private record.

## 1. Console, access and Ubuntu

The maintainer operates the IONOS panel. Keep its browser console and original administrator session available. Check the installed image in the panel. IONOS offers an Ubuntu 26.04 + Docker image, but an order specifying Ubuntu does not establish that Docker was installed. Do not reinstall an existing host just to obtain Docker. Start with the asset's existing approved console login.

### Existing host: authorized password bootstrap from a separate environment

An authorized operator (including local Codex running on a different computer or container) may use the existing non-root administrator account and its password for the initial SSH connection. A preinstalled client key is not a prerequisite for this bootstrap. Do not copy the maintainer's private key into another environment. Keep the existing administrator session and authenticated provider recovery console available. First establish the authorized client egress address and restrict the provider's SSH ingress to approved sources; do not widen access to accommodate an unknown or changing address.

If credentials must be supplied to the operator, use a temporary private file outside the repository and outside the application's Compose environment, with owner-only permissions (or equivalent Windows ACLs). A possible local file format is:

```dotenv
SSH_HOST=PRIVATE_HOST
SSH_PORT=22
SSH_USER=PRIVATE_ADMIN_USER
SSH_PASSWORD="PRIVATE_PASSWORD"
SSH_HOST_FINGERPRINT="SHA256:VERIFIED_HOST_FINGERPRINT"
```

Read this as data, not executable shell code. Use an existing SSH client with an interactive/secure password input; do not place the password in arguments, commands, logs or tool transcripts. Independently compare the server host key with the previously verified console fingerprint before sending credentials, and keep strict host-key checking enabled for subsequent connections. Do not use root login or disable host verification. If the client cannot consume the password securely or its source cannot be allowlisted, stop and use the maintainer's authorized terminal or console rather than adding an insecure workaround.

Check the administrator's sudo access and effective SSH/firewall settings. If continuing from the separate environment, generate a new dedicated key there, preserve the maintainer's existing authorized keys, and install only the new public key for the approved account. Set an explicit key expiry within the authorized window and revoke the key after handoff. A fresh key-only session should use `BatchMode=yes` and `IdentitiesOnly=yes` with that key and the verified host-key file. Verify a fresh key-only login from that environment, and verify independent maintainer key/sudo access and console recovery before disabling remote root, password and keyboard-interactive authentication. If the new key cannot be established, leave the isolation gate pending and obtain an explicit scoped decision before any deviation; the password bootstrap is not authorization to start the application with password SSH exposed. After these access and recovery checks pass, close the original bootstrap SSH session from the separate environment. At handoff, close any remaining operator sessions when revoking the temporary key. After the transition, remove the temporary credential file and rotate the bootstrap password where applicable. Record only redacted results in #14.

For an already prepared host, skip the following fresh-host provisioning commands unless their specific prerequisites are missing. The dedicated restricted `pilot-ops` path remains available for separately authorized, non-privileged remote operations; it is not required merely to use an existing approved administrator for host preparation.

### Fresh host or dedicated restricted operator

On the authorized Remote Dev computer, generate a dedicated key in persistent, access-controlled storage if available, or inherited `TMPDIR` for the temporary session. Transmit only the public key and its fingerprint to the maintainer via the approved private channel. Never export the private key.

```bash
umask 077
keydir=$(mktemp -d "${TMPDIR:?}/shift-ionos-ssh.XXXXXX")
ssh-keygen -t ed25519 -a 64 -f "$keydir/id_ed25519" -C shift-ionos-lab
ssh-keygen -lf "$keydir/id_ed25519.pub"
cat "$keydir/id_ed25519.pub"
```

As administrator in the console, verify the OS, existing access method and host fingerprint. Run updates with the recovery console available, and schedule a reboot if the updated OS requests one. Recheck console and SSH after the reboot.

```bash
. /etc/os-release
printf '%s %s\n' "$ID" "$VERSION_ID"
uname -m
getent passwd pilot-ops || true
sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
sudo apt update
sudo apt upgrade
test ! -e /run/reboot-required || cat /run/reboot-required
```

On a fresh host, create the dedicated operator without sudo or Docker access. Confirm the username is unused first. Run this in the console with the temporary public key supplied privately. Store it in a root-managed file so the operator cannot extend its validity or add a second key. The key permits an interactive shell and optional loopback HTTPS forwarding. Limit the key to 14 days or the shorter agreed window.

```bash
sudo adduser --disabled-password --gecos '' pilot-ops
sudo install -d -m 0755 -o root -g root /etc/ssh/shift-pilot-keys
sudo install -m 0644 -o root -g root /dev/null /etc/ssh/shift-pilot-keys/pilot-ops
read -r -p 'Paste temporary SSH public key: ' pilot_pubkey
printf '%s\n' "$pilot_pubkey" | ssh-keygen -lf /dev/stdin
expiry=$(date -u -d '+14 days' +%Y%m%d%H%M%SZ)
printf 'restrict,pty,port-forwarding,permitopen="127.0.0.1:8443",expiry-time="%s" %s\n' \
  "$expiry" "$pilot_pubkey" | sudo tee /etc/ssh/shift-pilot-keys/pilot-ops >/dev/null
unset pilot_pubkey
```

Add an account-specific OpenSSH snippet. Check effective settings with `sshd -T -C` using the privately authorized source address. Reload only after syntax validation. Keep the existing administrator/console session open throughout.

```bash
sudo tee /etc/ssh/sshd_config.d/20-shift-pilot.conf >/dev/null <<'SSH_CONFIG'
Match User pilot-ops
    AuthenticationMethods publickey
    AuthorizedKeysFile /etc/ssh/shift-pilot-keys/%u
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    AllowTcpForwarding local
    AllowStreamLocalForwarding no
    PermitOpen 127.0.0.1:8443
    AllowAgentForwarding no
    X11Forwarding no
Match all
SSH_CONFIG
sudo sshd -t
read -r -p 'Authorized Remote Dev source IP: ' ssh_source
sudo sshd -T -C "user=pilot-ops,host=localhost,addr=$ssh_source" |
  grep -E '^(authenticationmethods|authorizedkeysfile|passwordauthentication|kbdinteractiveauthentication|allowtcpforwarding|allowstreamlocalforwarding|permitopen) '
# Inspect the effective settings above before reloading:
sudo systemctl reload ssh
```

On first connection compare the displayed server fingerprint against the console value before accepting it. Use a dedicated known-hosts file. Then verify strict checking in a second session. Restrict global root/password SSH only after a separate permanent maintainer account has been verified with its own key and sudo, and console access is confirmed. On a key-only lab, use a global drop-in with `PermitRootLogin no`, `PasswordAuthentication no` and `KbdInteractiveAuthentication no`, then `sshd -t`, review the effective configuration, reload and retest. Recover via the panel console by correcting the drop-in, validating and reloading again. Do not rely on a remote session as the only recovery path.

```bash
read -r -p 'Authorized lab SSH host: ' lab_ssh_host
ssh -i "$keydir/id_ed25519" -o IdentitiesOnly=yes \
  -o UserKnownHostsFile="$keydir/known_hosts" -o StrictHostKeyChecking=ask \
  "pilot-ops@$lab_ssh_host" 'id'
ssh -i "$keydir/id_ed25519" -o IdentitiesOnly=yes \
  -o UserKnownHostsFile="$keydir/known_hosts" -o StrictHostKeyChecking=yes \
  "pilot-ops@$lab_ssh_host" 'id'
```

Docker socket access and membership in the `docker` group are effectively root access, even if sudo is absent. Default to the maintainer executing Docker and OS commands when privileged operation is needed. If the maintainer separately approves delegating Docker to `pilot-ops`, record the duration and use `sudo usermod -aG docker pilot-ops` and a new SSH login. Confirm effective privileges with `id` and remove membership and terminate its sessions at the end. Do not expose the Docker API over TCP.

[Ubuntu OpenSSH](https://documentation.ubuntu.com/server/how-to/security/openssh-server/) · [OpenSSH key options](https://man.openbsd.org/sshd.8) · [Docker privilege warning](https://docs.docker.com/engine/install/linux-postinstall/)

## 2. Docker and ingress

Inspect first with `command -v docker`, `sudo docker version`, `sudo docker compose version`, `sudo docker info --format '{{.DockerRootDir}}'` and `dpkg-query -W docker-ce docker.io docker-compose-plugin containerd.io 2>/dev/null`. Use a maintained Docker Engine with loopback-publish fixes (28 or newer) and its Compose CLI plugin. An existing newer Compose major can be retained once the preflight and resolved configuration succeed. If absent, install using the official signed Docker APT repository for Ubuntu 26.04. Resolve conflicting packages only after reviewing the actual image and installed workloads. Do not mix package sources when upgrading an existing Engine.

```bash
sudo apt install ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
. /etc/os-release
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<DOCKER_APT
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
DOCKER_APT
sudo apt update
sudo apt install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl is-active docker
sudo docker version
sudo docker compose version
```

The maintainer sets the IONOS external firewall to deny unneeded ingress. Allow TCP 22 only from the approved administrator and Remote Dev egress addresses. Open TCP 443 only to the approved device egress CIDRs and only when starting the approved HTTPS test. Apply equivalent IPv4 and IPv6 rules, or leave IPv6 without ingress if unused. Keep 80, 8000, 5432, 2375 and 2376 closed externally. Confirm rules and the assigned interfaces in the panel. Enforce the same inbound allowlist in Ubuntu with UFW if it is the active host firewall. Review existing rules and verify `IPV6=yes` before using it. In the console, replace each example source with the approved CIDR, apply per-family allow rules before enabling, and test a second SSH session.

```bash
sudo ufw status verbose
sudo ufw default deny incoming
sudo ufw allow from 192.0.2.10/32 to any port 22 proto tcp
sudo ufw enable
sudo ufw status numbered
sudo ss -ltn
```

Keep 443 closed during preparation. When the approved device test is ready, add the device CIDRs in both firewalls before enabling the assigned-address HTTPS listener. For example, use `sudo ufw allow from 192.0.2.20/32 to any port 443 proto tcp` for one approved IPv4 source.

Keep PostgreSQL unpublished and Docker's backend publication on IPv4 loopback only. Docker's forwarding can bypass UFW for published ports. Retain Docker firewall rules, inspect actual Compose port bindings, and verify egress/ingress from the authorized client over each assigned IP family. IONOS documents DDoS filtering at layers 3/4 for VPS, which does not replace the allowlist or application rate limits. Use source-restricted key-only SSH and the existing password/MFA throttles. No extra security daemon is required at baseline.

[Docker Ubuntu installation](https://docs.docker.com/engine/install/ubuntu/) · [Published ports](https://docs.docker.com/engine/network/port-publishing/) · [Docker and UFW](https://docs.docker.com/engine/network/packet-filtering-firewalls/) · [IONOS firewall](https://www.ionos.es/ayuda/server-cloud-infrastructure/erste-schritte-migrierte-cloud-server-und-vps/vps-primeros-pasos/) · [IONOS DDoS](https://www.ionos.es/ayuda/infraestructuras-servidores-cloud/acordeon-de-servidor-cloud/informacion-general/proteccion-contra-ataques-ddos-de-ionos/) · [IONOS image choices](https://www.ionos.es/ayuda/server-cloud-infrastructure/images-vps/reinstalar-imagen-vps/)

## 3. HTTPS for Android and desktop

Use Ubuntu's maintained Nginx package with the existing [permissioned Unix socket configuration](CONTAINERS.md#staff-accounts-and-second-factors). Bind the proxy to loopback during setup. For physical Android without a tunnel, bind only the approved VPS address on TCP 443 and apply the external and host allowlists before enabling it. An approved test CA and an IP SAN certificate make a domain optional. Generate the dedicated short-lived CA key on the maintainer workstation and keep it there. Copy only the leaf certificate and the leaf private key to the server through the approved private channel. Install only the CA certificate on disposable test clients. Confirm its fingerprint independently, and check a successful browser TLS load with no warning. Remove the CA from test clients afterwards. If a device policy rejects private CA trust, use an existing approved hostname and a trusted certificate or record the device test as blocked. No domain purchase or DNS change is needed for the IP SAN route.

On the maintainer workstation, with the approved IPv4 literal entered privately:

```bash
umask 077
read -r -p 'Approved lab IPv4 address: ' lab_address
openssl req -x509 -newkey rsa:3072 -sha256 -days 14 \
  -keyout lab-ca.key -out lab-ca.pem -subj '/CN=Shift Lab Temporary CA' \
  -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
  -addext 'keyUsage=critical,keyCertSign,cRLSign'
openssl req -new -newkey rsa:2048 -noenc -keyout lab-tls.key -out lab-tls.csr \
  -subj '/CN=Shift Lab'
printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:%s\n' \
  "$lab_address" > lab-tls.ext
openssl x509 -req -in lab-tls.csr -CA lab-ca.pem -CAkey lab-ca.key -CAcreateserial \
  -out lab-tls.pem -days 7 -sha256 -extfile lab-tls.ext
openssl verify -CAfile lab-ca.pem -verify_ip "$lab_address" lab-tls.pem
openssl x509 -in lab-ca.pem -noout -fingerprint -sha256
```

The Python application accepts the HTTPS scheme through its Unix socket only. If Nginx is absent, prevent the package from starting its default HTTP listener during installation. Keep an existing proxy configuration under its own change procedure. Inspect any existing GID 10001 before assigning it. Only use the existing group if it is dedicated to this socket. On a new installation disable the default HTTP site after checking it is the stock symlink. Stage the leaf PEM and key through the maintainer's private channel, under root-only key permissions.

```bash
# For a fresh Nginx installation on the Ubuntu pilot.
sudo systemctl mask --runtime nginx
sudo apt install --no-install-recommends nginx
getent group 10001 || sudo groupadd --gid 10001 shift-pilot-socket
# After confirming GID 10001 is dedicated and the worker user is www-data:
sudo usermod -aG "$(getent group 10001 | cut -d: -f1)" www-data
sudo install -d -m 2750 -o 10001 -g 10001 /var/lib/shift-lab-socket
sudo install -d -m 0700 /etc/nginx/shift-lab
# From the maintainer's privately transferred files:
sudo install -o root -g root -m 0644 lab-tls.pem /etc/nginx/shift-lab/leaf.pem
sudo install -o root -g root -m 0600 lab-tls.key /etc/nginx/shift-lab/leaf.key
```

Set `SHIFT_MANAGER_PROXY_SOCKET_DIR=/var/lib/shift-lab-socket` and include `localhost,127.0.0.1,LAB_IPV4` in the protected `SHIFT_MANAGER_ALLOWED_HOSTS` value. Install this file at `/etc/nginx/sites-available/shift-lab` after replacing the three uppercase placeholders privately. Start with `listen 127.0.0.1:8443 ssl;` and `allow 127.0.0.1;` for the tunnel. To test real devices, switch to the assigned IPv4 listener and device allowlist only after both firewalls are in place. Add further approved CIDRs as explicit `allow` lines.

```nginx
limit_req_zone $binary_remote_addr zone=shift_lab:1m rate=20r/s;
upstream shift_lab_upstream {
    server unix:/var/lib/shift-lab-socket/app.sock;
}
server {
    listen LAB_IPV4:443 ssl;
    server_name LAB_IPV4;
    ssl_certificate /etc/nginx/shift-lab/leaf.pem;
    ssl_certificate_key /etc/nginx/shift-lab/leaf.key;
    allow DEVICE_CIDR;
    deny all;
    access_log off;
    location / {
        limit_req zone=shift_lab burst=100 nodelay;
        limit_req_status 429;
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_pass http://shift_lab_upstream;
    }
}
```

```bash
# On the fresh host, after confirming this is the stock symlink:
sudo unlink /etc/nginx/sites-enabled/default
sudo ln -s /etc/nginx/sites-available/shift-lab /etc/nginx/sites-enabled/shift-lab
sudo nginx -t
sudo systemctl unmask --runtime nginx
# Restart once to pick up the worker's new supplementary group.
sudo systemctl restart nginx
sudo ss -ltn
```

During preparation, confirm the only Nginx listener is `127.0.0.1:8443`. With the application stopped, a successful certificate and IP SAN check over the tunnel returns HTTP 502 because the app socket is absent. Record this as proxy verification. Verify application HTTPS and socket permissions after authorized startup.

For the setup tunnel run `ssh -N -L 127.0.0.1:8443:127.0.0.1:8443` with the same identity and strict host verification as above. For a CLI probe with an IP SAN, preserve the URL and direct only the connection to the tunnel using `curl --cacert lab-ca.pem --connect-to "$lab_address:443:127.0.0.1:8443" "https://$lab_address/sign-in/"`. Use the allowlisted IP SAN origin for physical browser tests. Verify the HTTPS chain, secure CSRF cookie and no-store, then confirm normal and forged-scheme HTTP sign-in requests to `127.0.0.1:8000` both return 403. Validate socket ownership and exact loopback publication. Keep the existing authentication limits and record any 429 responses separately in the measured test. Use bounded Ubuntu log rotation for error logs and keep credentials out of evidence.

[NGINX proxy syntax](https://nginx.org/en/docs/http/ngx_http_proxy_module.html) · [NGINX request limiting](https://nginx.org/en/docs/http/ngx_http_limit_req_module.html)

## 4. Build, audit and only then start

Before checkout, verify that `git`, `gpg` and `openssl` are available, even if Nginx is already installed. Install any missing packages from Ubuntu APT (`git`, `gnupg` and `openssl`, respectively).

After authorized SSH, use the public repository URL below and the exact approved SHA provided in #14. Run the existing `scripts/check-test-host.sh` as the intended Docker operator.

```bash
set -euo pipefail
read -r -p 'Approved candidate SHA: ' candidate_sha
# From an owner-only staging directory. Public source files keep standard modes.
(
  umask 022
  git clone --branch main --single-branch https://github.com/eXPerience83/shift-manager.git
  git -C shift-manager checkout --detach "$candidate_sha"
)
cd shift-manager
bash scripts/check-test-host.sh
```

Confirm Ubuntu 26.04 amd64, DRAM, swap, Docker filesystem capacity, time synchronization and networking. Share only redacted outputs. Use the clean exact reviewed commit and private env file. Keep the staging directory owner-only and the env file mode 0600. The Docker build preserves source file modes, and the audit reads public notices and dependency inputs as a non-root user. If a restrictive checkout umask made those files unreadable, create a fresh checkout with the modes above, rebuild both images and restart the strict audit against the new IDs. Follow [CONTAINERS.md](CONTAINERS.md) for the secrets contract, but stop before its startup commands until the next gate has passed. In a private shell, generate independent values with `openssl rand -hex 32` for the Django secret and each DB password and `openssl rand -base64 32 | tr '+/' '-_'` for the Fernet key. Store them in the mode-0600 env file outside the checkout and preserve the MFA key separately from the retained data backup. For the disposable baseline lab with fictional records set `SHIFT_MANAGER_RECOVERY_PROFILE=synthetic` explicitly. Rehearse the protected profile separately with the same fictional fixtures before any application acceptance for real data.

```bash
set -euo pipefail
umask 077
# From the approved checkout. Set the private env path and a dedicated project name.
compose_lab() {
  docker compose --env-file "$lab_env" -p "$lab_project" \
    -f compose.yaml -f compose.private-https.yaml "$@"
}
test -z "$(git status --porcelain)"
test "$(git rev-parse HEAD)" = "$candidate_sha"
compose_lab config --quiet
config_digest=$(compose_lab config | sha256sum)
printf 'Resolved Compose SHA-256: %s\n' "${config_digest%% *}"
time compose_lab build db
time compose_lab build app
app_id=$(docker image inspect --format '{{.Id}}' "${lab_project}-app")
db_id=$(docker image inspect --format '{{.Id}}' "${lab_project}-db")
audit_root=$(mktemp -d)
audit_rc=0
RUNNER_TEMP="$audit_root" bash scripts/audit_container_images.sh --built-images "$app_id" "$db_id" || audit_rc=$?
printf 'Audit exit: %s\nReports: %s/shift-container-audit/reports\nApp image: %s\nDB image: %s\n' \
  "$audit_rc" "$audit_root" "$app_id" "$db_id"
```

Check the exit code and the final policy summary together. A complete audit with `Audit exit: 1` and `Strict release status: BLOCKED` is evidence for remediation or a scoped risk decision. Confirm the exact source and image IDs, scanner and database versions, both vulnerability JSON files and both SPDX reports. A nonzero exit alone does not distinguish policy findings from a technical failure. A failed, stale or incomplete audit blocks startup even if some reports exist. Keep the exit code, report path, image IDs and host details in the private record. The audit overrides image entrypoints for read-only inventory and notice collection. PostgreSQL and the application server stay stopped. The existing `--private-ci` option applies only to synthetic CI.

Keep both services stopped until the exact images have a complete, current audit and all applicable controls are satisfied. If findings remain, obtain the maintainer's explicit scoped approval in #9 for any residual risk before starting either service.

In a separate shell step after approval, use the same `compose_lab` function and set `approved_candidate_sha`, `approved_config_sha256`, `approved_app_id` and `approved_db_id` from the private approval record. The resolved Compose hash covers the effective settings without printing the secret values. Keep the dedicated project exclusive and its configuration unchanged during startup. Verify the approved checkout and effective settings before creating containers. Verify that both containers are stopped and use the exact approved IDs before starting them. Check the app tag again directly before the one-off migration. An unexpected result stops the sequence.

```bash
set -euo pipefail
test -z "$(git status --porcelain)"
test "$(git rev-parse HEAD)" = "$approved_candidate_sha"
config_digest=$(compose_lab config | sha256sum)
test "${config_digest%% *}" = "$approved_config_sha256"
compose_lab up --no-start --no-build --pull never
app_container=$(compose_lab ps --all -q app)
db_container=$(compose_lab ps --all -q db)
test "$(docker inspect --format '{{.State.Status}}:{{.Image}}' "$app_container")" = "created:$approved_app_id"
test "$(docker inspect --format '{{.State.Status}}:{{.Image}}' "$db_container")" = "created:$approved_db_id"
compose_lab start --wait --wait-timeout 90 db
test "$(docker image inspect --format '{{.Id}}' "${lab_project}-app")" = "$approved_app_id"
compose_lab run --rm --no-deps --pull never app python -m django migrate --noinput
compose_lab start --wait --wait-timeout 90 app
curl -fsS http://127.0.0.1:8000/health/live/
curl -fsS http://127.0.0.1:8000/health/ready/
```

Confirm liveness, DB readiness, proxy HTTPS, mounts and actual container image IDs. Seed only fictional accounts and stores per CONTAINERS.md. Exercise restart with the same volume before encrypted recovery. Keep backup and recovery time separate from startup time.

[Compose up without starting](https://docs.docker.com/reference/cli/docker/compose/up/) · [Compose start with health wait](https://docs.docker.com/reference/cli/docker/compose/start/)

## Recovery rehearsal

Container CI encrypts a synthetic custom-format backup using GnuPG, then restores it twice into fresh databases in an isolated Compose project. After the dump it changes permissions, credentials, export and field settings and privacy rights on the source, and captures the independent current reference. On each restore it verifies migration state and runs the same recovery commands as the operator. It checks refusal before replay and reconciliation, revoked permissions and old MFA material, legitimate staff access, privacy rights and safe retries. Its temporary passphrase, reference, archive and decrypted staging file stay on the disposable runner.

For the IONOS lab use a unique restore project, separate credentials and a new volume. Keep the retained archive encrypted. Store an operator-generated high-entropy passphrase outside Git and separately from the archive and database. Verify the archive identity against the operator's separately retained checksum. The following commands assume the source project is running the approved candidate. Set `source_project`, `source_env`, `restore_project`, `restore_env`, `passphrase_file` and `backup_file` privately. Prepare the restore environment file with its own database passwords and Django session secret, and the separately held MFA encryption key needed by the restored seeds. Clear conflicting Compose variable exports before running the commands. Ensure `restore_project` names a new project with no existing containers or volumes.

```bash
set -euo pipefail
umask 077
source_compose() {
  docker compose --env-file "$source_env" -f compose.yaml -p "$source_project" "$@"
}
source_compose exec -T db sh -ec '
  PGPASSWORD="$SHIFT_MANAGER_DB_PASSWORD" exec pg_dump -h 127.0.0.1 \
    -U shift_app -d "$POSTGRES_DB" --format=custom --no-owner --no-acl
' | gpg --batch --no-symkey-cache --pinentry-mode loopback --passphrase-fd 3 --cipher-algo AES256 \
  --symmetric --output "$backup_file" 3< "$passphrase_file"
sha256sum -- "$backup_file"
```

Record the successful dump and encryption. Before restore, verify the recorded checksum and the fresh target project and volume. Reuse the exact running image IDs through project-local aliases and start only PostgreSQL. Its first startup initializes the new database and owner with the restore environment. Run the following in the same shell as the source helper. The restore database requires a manual start, including after a VPS reboot. The restore application runs temporarily and publishes no ports.

```bash
set -euo pipefail
umask 077
restore_dir="$(mktemp -d)"
trap 'rm -rf -- "$restore_dir"' EXIT
cat > "$restore_dir/compose.restore.yaml" <<'RESTORE_COMPOSE'
services:
  db:
    restart: "no"
RESTORE_COMPOSE
restore_compose() {
  docker compose --env-file "$restore_env" -p "$restore_project" \
    -f compose.yaml -f "$restore_dir/compose.restore.yaml" "$@"
}
restore_compose config --quiet
for service in db app; do
  container="$(source_compose ps -q "$service")"
  candidate="$(docker inspect --format '{{.Image}}' "$container")"
  docker image tag "$candidate" "${restore_project}-${service}"
done
restore_compose up -d --no-build --wait --wait-timeout 90 db
gpg --batch --no-symkey-cache --pinentry-mode loopback --passphrase-fd 3 --output "$restore_dir/db.dump" \
  --decrypt "$backup_file" 3< "$passphrase_file"
restore_compose exec -T db sh -ec '
  PGPASSWORD="$SHIFT_MANAGER_DB_PASSWORD" exec pg_restore -h 127.0.0.1 \
    -U shift_app -d "$POSTGRES_DB" --single-transaction --exit-on-error --no-owner --no-acl
' < "$restore_dir/db.dump"
```

For a same-schema archive, verify migration state with `restore_compose run --rm --no-deps app python -m django migrate --check`. For an approved older archive, apply candidate migrations offline in the isolated restore project before that check. For a protected restore, layer `compose.protected.yaml` into the offline operator commands and follow [protected startup and access recovery](VISIT_PRIVACY.md#protected-startup-and-access-recovery). Use a temporary app container to check synthetic counts and scoped operations on the restored database. Record restore duration and evidence. Keep the original database volume intact. Roll back an app image against its current database only when their schema compatibility was tested. If a rollback requires a backup, restore to a fresh volume, verify the expected data-loss window and confirm the switch with the operator.

## Capture rehearsal measurements

When using the Playwright load mode with a private test CA, configure both the browser and the Node.js request client to trust that CA. Use the approved host CA store or point `NODE_EXTRA_CA_CERTS` to the verified CA PEM before the Node process starts. Keep certificate verification enabled.

Record the build wall time and peak host RAM in a clean checkout. Use `docker stats --no-stream` for app and database CPU and resident memory at idle and during the test, and `docker system df` and `df -h` for images, volumes and host free space before and after the build. Include temporary image and backup storage in sizing. Record the PostgreSQL restore wall time separately.

Test the operator walkthrough on a small synthetic setup first. Then test transactions across 34 fictional operating locations. Record fixture count, concurrent users, completed operations, p95 response latency and errors for each run. Include simultaneous claims at one location and separate activity at other locations. Record expected conflict responses separately from server errors. An S+ sufficiency decision requires the absence of duplicate assignment, cross-site disclosure, OOM or data loss and measured headroom for both serving and building locally. Offer and cost checks belong in the dated final #14 report.

## Browser acceptance

Use only fictional organizations, locations, accounts and customer records. Provide a test URL privately after TLS and access boundary are approved. Use temporary dedicated accounts for each role and separate organizations; no shared production or permanent administrator credentials. Deliver access through an approved secure mechanism; do not commit passwords, MFA seeds, recovery codes or session state. Revoke access and sessions after testing. Automated tests must run only against a clearly identified authorized test target; no real emails, SMS, external integrations or customer contacts.

| Stage | Minimum evidence |
| --- | --- |
| Health-only | HTTPS or private tunnel; app/database health; no external DB/app port; exact revision; restart |
| UI shell | desktop/mobile widths, keyboard navigation, light/dark/system, PWA installation on supported real browsers; no sensitive browser cache |
| Authentication | valid/invalid login, MFA, expiry, logout, revocation; no access without authentication; role-specific and cross-organization denial |
| Queue | synthetic entries including no customer data, FIFO/manual selection, two concurrent claims, transfer/cancel rules once approved |

Use a trusted development environment with Codex and Playwright MCP for interactive smoke checks, if already available. Verify the matched Chromium version, security status and access to the authorized test origin; keep browser automation on synthetic data and avoid untrusted websites. Do not expose agent terminals or add container-engine sockets to agent containers. Actual Docker build and PostgreSQL tests belong in CI or an authorized separate host. Prefer reproducible project-owned browser tests with reviewed Playwright and matched browser versions when justified, plus manual checks on real Android and desktop. MCP smoke checks do not replace automated regression coverage. See #16 for local diagnostics acceptance. Report actual results, not a screenshot as proof of authorization or concurrency. Agents must use available, authorized browser capability; do not assume a chat can control a browser or bypass MFA.

### Device acceptance

Use the approved HTTPS origin and a separate disposable login per device. On Android Chrome and a compatible desktop browser, install from the browser's install control, launch from the OS icon, and record the browser version, OS and whether the app opens in standalone display mode. Verify the default system theme, both explicit themes, keyboard focus on desktop and the complete synthetic queue flow. While signed in, disconnect and revisit the queue. Confirm the generic offline response without private content. Reconnect and confirm the queue returns. Then log out and revisit the queue URL online to confirm the sign-in redirect. Repeat the offline check after logout. Record only outcomes and synthetic counts.

For the PWA update, first install an approved older revision at the same rehearsal origin in the same browser profile. After an authorized switch, open the app online so the browser can discover the worker. Close all app windows and tabs at that origin to release the old worker, then relaunch online. Verify that the shell and manifest refer to the current revision. For each switch, including rollback, compare the new application cache with the exact public list in that revision's worker. Expect shell.css, shell.js and both icons, plus licenses.txt on revisions that include the packaged notice. Check that the old cache is gone and that no private responses were cached. Repeat the signed-in and signed-out offline checks. Where present, open the offline license link and verify the packaged LICENSE.md and NOTICE. The revision is derived from packaged public resources and worker/manifest templates. A page left open across a switch may need to be reopened to load the matching assets.

Rehearse the reverse switch to the exact approved prior candidate in the same installed profile, subject to the schema and recovery checks above. Use the same close-and-relaunch sequence and verify the prior asset revision, removal of the newer application cache, successful online launch and the generic offline response. Keep the profile intact for both transitions. Record automation separately from physical installation, OS launch, update and rollback results in #14.

## First rollout gate

Host preflight, reviewed #5 baseline and applicable security/license gates, exact revision, private boundary or approved HTTPS access, synthetic-only data, and explicit operator approval. No production until #13 privacy/legal and production acceptance gates are met.

## Contracted capacity and lifecycle

The reported lab resources are 1 vCore, 2 GB RAM and 60 GB NVMe on Linux S+ in the EU. Reported costs are €5/month ex VAT (€6.05 incl VAT), €10 setup ex VAT and €18.15 initially, monthly contract, with a 30-day guarantee subject to its terms. Measure sufficiency on this host. Build services sequentially and sample host memory/swap and CPU with `vmstat 2` and Docker filesystem headroom with `df` and `docker system df`. Use a separate terminal for measurements so container output remains concise. Preserve current Gunicorn and PostgreSQL defaults for the baseline. If the sequential build OOMs or leaves too little headroom, inspect host/kernel and BuildKit evidence, measure disk, and consider a bounded temporary 1–2 GB swap file only with host approval. Avoid sizing runtime by swap throughput. If local builds are still unsafe, stop and request a private build/transfer decision with fresh admission of the exact resulting images. No upload, resize, or purchase is implied.

Run 2-store and 34-store profiles in separate projects. The existing load mode uses one authenticated session and can submit simultaneous requests across stores. Record that as one user with concurrent requests. Also run a small representative multi-user exercise with distinct temporary accounts from separate sessions, staggered normal actions and an intentional same-ticket claim race. Record achieved concurrency, p95, 4xx conflicts separately from unexpected responses, CPU, RAM, swap and disk high-water marks; verify no duplicate assignment, cross-scope visibility, loss, or OOM. Record any S+ limitation before proposing changes.

For an update take a verified encrypted backup, retain current approved images and env, and build/scan the new candidate before a separate approval. Compare migrations before applying. Roll back the previous images against the current volume only where tested compatible; otherwise restore to a fresh volume using the backup and record the recovery point. The private HTTPS Compose overlay bounds app and DB logs using the local driver at 5 MB per file and three files per service container. It disables automatic restart. Perform any restart test manually during the approved window and stop the project at expiry. Review OS journal retention and keep only redacted evidence. At teardown stop the named project without deleting its volumes until the verified backup and disposal are approved. Remove only project-owned images, volumes and staging files after that review. Revoke test accounts and sessions, revoke any temporary administrator bootstrap key and remove its local credentials, remove the root-managed `/etc/ssh/shift-pilot-keys/pilot-ops` file, remove any Docker group membership and terminate the account’s active sessions. Key expiry applies to new logins only. Remove temporary firewall access and client CA trust. If a clean reinstall becomes necessary, verify authorized backup/disposal and console access first, then the maintainer selects the intended Ubuntu image in IONOS and verifies the new host fingerprint before reusing any connection.

## Pilot acceptance record

Record these result groups together in #14 for the exact integrated candidate SHA. Keep infrastructure details, certificate material and credentials in the authorized private record.

| Gate | Evidence to record |
| --- | --- |
| Artifact admission | Commit, independent review, checks, both local image IDs, scanner version and database date, SBOM, and the owner decision in #9 for any residual risk on this exact environment. |
| Clean rehearsal | Ubuntu and Docker versions, isolated ingress, HTTPS and socket permissions, migration state, recovery from independent encrypted backup, compatible rollback and observed durations. |
| Browser use | Chromium flow under true HTTPS, installed Android and desktop launch, theme and keyboard behavior, worker update, offline logout and authenticated cache separation. |
| Capacity and cost | Synthetic workload shape, same-store claim conflict, 34-store p95/errors, memory/disk/CPU peaks during build and serving, measured headroom, contracted cost and rationale for S+ sufficiency. |
