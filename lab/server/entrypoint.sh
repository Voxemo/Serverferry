#!/bin/bash
# Boots a lab server: users, sudo, sshd, dockerd and, on the first boot, the sample project.
set -uo pipefail
STATE=/var/lib/lab
PROJECT=/srv/acme
SERVICES="AUTH_SERVICE BILLING WEB_APP WORKER NOTIFIER SEARCH_ENGINE ANALYTICS"
log() { echo "[lab] $*"; }

setup_users() {
    local user=$LAB_SSH_USER
    id "$user" >/dev/null 2>&1 || useradd -m -s /bin/bash "$user"
    echo "$user:$LAB_SSH_PASSWORD" | chpasswd
    install -m 0400 -o "$user" -g "$user" /dev/null "/home/$user/.google_authenticator"
    # No DISALLOW_REUSE and no RATE_LIMIT: tests log in many times a minute.
    printf '%s\n" WINDOW_SIZE 3\n" TOTP_AUTH\n' "$LAB_TOTP_SECRET" > "/home/$user/.google_authenticator"
    # Keep a rule that a test changed; "lab-ctl sudo-reset" restores it.
    [ -f "$STATE/sudoers" ] || lab-ctl sudo-reset
    install -m 0440 "$STATE/sudoers" /etc/sudoers.d/lab
}

setup_sshd() {
    local pam='auth required pam_unix.so' otp='auth required pam_google_authenticator.so'
    mkdir -p "$STATE/ssh" /run/sshd
    [ -f "$STATE/ssh/ssh_host_ed25519_key" ] || lab-ctl make-host-keys
    {
        echo "HostKey $STATE/ssh/ssh_host_ed25519_key"
        echo "HostKey $STATE/ssh/ssh_host_ecdsa_key"
        echo "HostKey $STATE/ssh/ssh_host_rsa_key"
        echo "UsePAM yes"
        echo "PermitRootLogin no"
        echo "PubkeyAuthentication no"
        if [ "$LAB_AUTH_MODE" = password ]; then
            echo "PasswordAuthentication yes"
            echo "KbdInteractiveAuthentication no"
        else
            echo "PasswordAuthentication no"
            echo "KbdInteractiveAuthentication yes"
        fi
    } > /etc/ssh/sshd_config.d/00-lab.conf
    case $LAB_AUTH_MODE in
        otp-first) sed "s/^@include common-auth/$otp\n$pam/" /etc/pam.d/sshd.orig > /etc/pam.d/sshd ;;
        otp-last)  sed "s/^@include common-auth/$pam\n$otp/" /etc/pam.d/sshd.orig > /etc/pam.d/sshd ;;
        *)         cp /etc/pam.d/sshd.orig /etc/pam.d/sshd ;;
    esac
    sshd -t
}

setup_trust() {
    cp /mnt/lab-certs/ca.crt /usr/local/share/ca-certificates/serverferry-lab-ca.crt
    cp /mnt/extra-ca/*.crt /usr/local/share/ca-certificates/ 2>/dev/null
    update-ca-certificates >/dev/null 2>&1
}

# Docker inside a container needs its own cgroup subtree (same steps as the docker:dind image).
setup_cgroups() {
    mount --make-rshared /
    mkdir -p /sys/fs/cgroup/init
    while ! {
        xargs -rn1 < /sys/fs/cgroup/cgroup.procs > /sys/fs/cgroup/init/cgroup.procs 2>/dev/null || :
        sed -e 's/ / +/g' -e 's/^/+/' < /sys/fs/cgroup/cgroup.controllers > /sys/fs/cgroup/cgroup.subtree_control
    } 2>/dev/null; do sleep 0.1; done
}

setup_docker() {
    local snapshotter=true
    [ "$LAB_IMAGE_STORE" = overlay2 ] && snapshotter=false
    mkdir -p /etc/docker
    # Address ranges that cannot clash with the network this container is on.
    cat > /etc/docker/daemon.json <<JSON
{
  "features": {"containerd-snapshotter": $snapshotter},
  "bip": "10.213.0.1/24",
  "default-address-pools": [{"base": "10.214.0.0/16", "size": 24}],
  "log-driver": "json-file",
  "log-opts": {"max-size": "5m", "max-file": "2"}
}
JSON
}

wait_for_docker() {
    for _ in $(seq 60); do
        docker info >/dev/null 2>&1 && return 0
        sleep 1
    done
    log "dockerd did not start"
    return 1
}

# Fills the placeholders. A service with an empty repo is left out.
render() {
    local source=$1 target=$2 mode=$3 key var value
    cp "$source" "$target.tmp"
    for key in $SERVICES; do
        var=SVC_${key}_REPO
        if [ -z "${!var}" ]; then
            sed -i -e "/^ *#@begin $key\$/,/^ *#@end $key\$/d" -e "/@${key}_VAR@/d" "$target.tmp"
            continue
        fi
        for value in REPO VAR TAG; do
            var=SVC_${key}_$value
            [ "$value" = TAG ] && [ -z "${!var}" ] && continue
            [ "$value" = TAG ] && sed -i "s|@${key}_TAG:[^@]*@|${!var}|g" "$target.tmp"
            sed -i "s|@${key}_${value}@|${!var}|g" "$target.tmp"
        done
        # No own start tag: use the sample one written in the template.
        sed -i "s|@${key}_TAG:\([^@]*\)@|\1|g" "$target.tmp"
    done
    [ "$LAB_REGISTRY_HOST" = registry.lab.test ] ||
        sed -i '/^ *#@begin SAMPLE$/,/^ *#@end SAMPLE$/d' "$target.tmp"
    [ "$LAB_DB_PASSWORD_ALWAYS" = true ] ||
        sed -i '/^ *#@begin DB_PASSWORD_ALWAYS$/,/^ *#@end DB_PASSWORD_ALWAYS$/d' "$target.tmp"
    sed -i -e '/^ *#@/d' \
        -e "s|@REGISTRY@|$LAB_REGISTRY_HOST${LAB_REPO_PREFIX:+/$LAB_REPO_PREFIX}|g" "$target.tmp"
    install -m "$mode" -o root -g root "$target.tmp" "$target"
    rm "$target.tmp"
}

create_project() {
    local image pin
    log "first boot: creating $PROJECT"
    mkdir -p "$PROJECT"
    render /opt/lab/sample-stack/docker-compose.yml "$PROJECT/docker-compose.yml" 0644
    render "/opt/lab/sample-stack/env/$(hostname).env" "$PROJECT/.env" 0600
    install -D -m 0644 /opt/lab/sample-stack/db/init.sql "$PROJECT/db/init.sql"
    cd "$PROJECT" || return 1
    if [ "$LAB_REGISTRY_HOST" != registry.lab.test ]; then
        log "own registry $LAB_REGISTRY_HOST: trying without a login"
        docker compose up -d --quiet-pull || log "not started. Log in as root (docker login $LAB_REGISTRY_HOST), then deploy."
        return 0
    fi
    lab-ctl login || return 1
    for image in $(docker compose config --images | sort -u); do
        # A pinned image was replaced or deleted in the registry since "we" pulled it.
        pin=$(sed -n "s|^$image ||p" /mnt/lab-seed/pins)
        if [ -n "$pin" ]; then
            docker pull -q "$pin" && docker tag "$pin" "$image"
        else
            docker pull -q "$image"
        fi || return 1
    done
    docker compose up -d --quiet-pull || return 1
    if [ "$LAB_LOGGED_OUT" = true ]; then lab-ctl logout; fi
}

shutdown() {
    log "stopping"
    trap - TERM INT
    kill "$SSHD" 2>/dev/null
    kill "$DOCKERD" 2>/dev/null
    wait "$DOCKERD"
    exit 0
}

first_boot() {
    lab-repos || log "sample repositories failed"
    [ ! -f "$STATE/initialized" ] || return 0
    # Not marked as done on failure, so the next start tries again.
    create_project || { log "sample project failed"; return 1; }
    touch "$STATE/initialized"
}

mkdir -p "$STATE"
if [ "${1:-}" = project ]; then  # lab-ready.service, on the server with systemd
    wait_for_docker && first_boot && touch /run/lab-ready
    exit
fi
if [ "${LAB_SYSTEMD:-}" = true ]; then
    setup_trust
    setup_users
    setup_sshd || exit 1
    setup_docker
    env | grep -E '^(LAB_|SVC_|HOME=)' | sed "s/=\\(.*\\)/='\\1'/" > /etc/lab.env
    exec /usr/lib/systemd/systemd
fi
setup_cgroups
setup_trust
setup_users
setup_sshd || exit 1
setup_docker
dockerd > "$STATE/dockerd.log" 2>&1 &
DOCKERD=$!
SSHD=""
trap shutdown TERM INT
wait_for_docker || { tail -20 "$STATE/dockerd.log"; exit 1; }
first_boot || exit 1
/usr/sbin/sshd -D -e &
SSHD=$!
touch /run/lab-ready
log "$(hostname) is ready"
# Stop when either daemon ends; Compose then restarts the server.
wait -n "$DOCKERD" "$SSHD"
log "a daemon ended unexpectedly"
tail -20 "$STATE/dockerd.log"
exit 1
