#!/bin/bash
# Changes the state of this lab server, to test how the app reacts.
# Run from the PC:  docker compose -f lab/docker-compose.yml exec <server> lab-ctl <command>
set -euo pipefail
STATE=/var/lib/lab
SUDO_RULE=/etc/sudoers.d/lab

usage() {
    cat <<'TXT'
Registry login (root's /root/.docker)
  logout            as if the login expired
  login             log in again with the lab registry account

Network (a server restart also puts it back to normal)
  offline           no internet; SSH and the registry still work. Connections are refused
  offline drop      the same, but connections hang until they time out
  online            back to normal
  drop-ssh [SEC]    silently drop all SSH traffic, like a lost VPN; restores itself after
                    SEC seconds (default 60)
  restore-ssh       restore it now
  kill-ssh          cut open SSH connections at once; new logins still work

SSH host key
  new-host-keys     replace the host keys, so the fingerprint changes

Login (kept over a restart)
  add-key           let the user in with a key; reads its public half from standard input
  login-key         only SSH keys
  login-key-more    a key, then what this server normally asks
  login-reset       back to normal, without keys

sudo rights (kept over a restart)
  sudo-deny         the user is not in sudoers at all
  sudo-no-su        the user may use sudo, but not for su
  sudo-tty          sudo refuses to run without a terminal (requiretty)
  sudo-nopasswd     sudo never asks for a password
  sudo-rootpw       sudo wants the password of root, which becomes "root-" and the normal one
  sudo-code         sudo asks for the password, then a one-time code
  sudo-code-first   the same, the code first
  sudo-code-always  like sudo-code, and sudo never remembers the answers (timestamp_timeout=0)
  sudo-reset        back to this server's normal rule

  status            what is running and what was changed
TXT
}

write_sudoers() {
    printf '%s\n' "# Lab rule, see lab-ctl" "$@" > "$STATE/sudoers.new"
    visudo -cqf "$STATE/sudoers.new"
    mv "$STATE/sudoers.new" "$STATE/sudoers"
    install -m 0440 "$STATE/sudoers" "$SUDO_RULE"
}

# Which questions sudo asks. Not kept over a rebuild of the container.
sudo_questions() {
    [ -f /etc/pam.d/sudo.orig ] || cp /etc/pam.d/sudo /etc/pam.d/sudo.orig
    sed "s/^@include common-auth/$1/" /etc/pam.d/sudo.orig > /etc/pam.d/sudo.new
    mv /etc/pam.d/sudo.new /etc/pam.d/sudo
}
PASSWORD='auth required pam_unix.so' CODE='auth required pam_google_authenticator.so'

normal_sudo_rule() {
    case $LAB_SUDO_RULE in
        su) echo "$LAB_SSH_USER ALL=(root) /usr/bin/su" ;;
        su-no-args) echo "$LAB_SSH_USER ALL=(root) /usr/bin/su \"\"" ;;
        *) echo "$LAB_SSH_USER ALL=(ALL) ALL" ;;
    esac
}

unblock() {  # chain name
    iptables -D OUTPUT -j "$1" 2>/dev/null || :
    iptables -D INPUT -j "$1" 2>/dev/null || :
    iptables -F "$1" 2>/dev/null || :
    iptables -X "$1" 2>/dev/null || :
}

# Read before 00-lab.conf, and in sshd the first value counts.
login_mode() {
    printf '%s\n' "$@" > /etc/ssh/sshd_config.d/00-key.conf
    sshd -t
    pkill -HUP -f '^sshd: /usr/sbin/sshd'
}

case ${1:-} in
    add-key)
        home=/home/$LAB_SSH_USER
        install -d -m 700 -o "$LAB_SSH_USER" -g "$LAB_SSH_USER" "$home/.ssh"
        cat >> "$home/.ssh/authorized_keys"
        chown "$LAB_SSH_USER:" "$home/.ssh/authorized_keys"
        chmod 600 "$home/.ssh/authorized_keys" ;;
    login-key) login_mode "PubkeyAuthentication yes" "AuthenticationMethods publickey" ;;
    login-key-more)
        method=keyboard-interactive
        if [ "$LAB_AUTH_MODE" = password ]; then method=password; fi
        login_mode "PubkeyAuthentication yes" "AuthenticationMethods publickey,$method" ;;
    login-reset) login_mode ""; rm -f "/home/$LAB_SSH_USER/.ssh/authorized_keys" ;;
    login)
        docker login "$LAB_REGISTRY_HOST" -u "$LAB_REGISTRY_USER" --password-stdin \
            <<< "$LAB_REGISTRY_PASSWORD" 2>/dev/null ;;
    logout)
        docker logout "$LAB_REGISTRY_HOST" ;;
    offline)
        unblock LAB_OFFLINE
        iptables -N LAB_OFFLINE
        for net in 127.0.0.0/8 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16; do
            iptables -A LAB_OFFLINE -d "$net" -j RETURN
        done
        if [ "${2:-}" = drop ]; then
            iptables -A LAB_OFFLINE -j DROP
        else
            iptables -A LAB_OFFLINE -p tcp -j REJECT --reject-with tcp-reset
            iptables -A LAB_OFFLINE -j REJECT
        fi
        iptables -I OUTPUT -j LAB_OFFLINE
        echo "No internet. Private networks still work." ;;
    online)
        unblock LAB_OFFLINE
        echo "Internet is back." ;;
    drop-ssh)
        seconds=${2:-60}
        unblock LAB_SSH_DROP
        iptables -N LAB_SSH_DROP
        iptables -A LAB_SSH_DROP -p tcp --dport 22 -j DROP
        iptables -A LAB_SSH_DROP -p tcp --sport 22 -j DROP
        iptables -I INPUT -j LAB_SSH_DROP
        iptables -I OUTPUT -j LAB_SSH_DROP
        setsid bash -c "sleep $((seconds)); lab-ctl restore-ssh" >/dev/null 2>&1 < /dev/null &
        echo "SSH traffic is dropped for $((seconds)) seconds." ;;
    restore-ssh)
        unblock LAB_SSH_DROP
        echo "SSH traffic is back." ;;
    kill-ssh)
        # The listener is "sshd: /usr/sbin/sshd ..."; the sessions are "sshd: user ...".
        pkill -KILL -f "^sshd: $LAB_SSH_USER" && echo "SSH connections cut." || echo "No open SSH connections." ;;
    make-host-keys)
        mkdir -p "$STATE/ssh"
        rm -f "$STATE"/ssh/ssh_host_*
        for type in ed25519 ecdsa rsa; do
            ssh-keygen -q -t "$type" -N "" -C "root@$(hostname)" -f "$STATE/ssh/ssh_host_${type}_key"
        done ;;
    new-host-keys)
        "$0" make-host-keys
        pkill -HUP -f '^sshd: /usr/sbin/sshd'
        for key in "$STATE"/ssh/*.pub; do ssh-keygen -lf "$key"; done ;;
    sudo-deny) write_sudoers "# no rule for $LAB_SSH_USER" ;;
    sudo-no-su) write_sudoers "$LAB_SSH_USER ALL=(root) /usr/bin/systemctl, /usr/bin/ls" ;;
    sudo-tty) write_sudoers "Defaults:$LAB_SSH_USER requiretty" "$(normal_sudo_rule)" ;;
    sudo-nopasswd) write_sudoers "$(normal_sudo_rule | sed 's/) /) NOPASSWD: /')" ;;
    sudo-rootpw)
        echo "root:root-$LAB_SSH_PASSWORD" | chpasswd
        write_sudoers "Defaults:$LAB_SSH_USER targetpw" "$(normal_sudo_rule)" ;;
    sudo-code) write_sudoers "$(normal_sudo_rule)"; sudo_questions "$PASSWORD\n$CODE" ;;
    sudo-code-first) write_sudoers "$(normal_sudo_rule)"; sudo_questions "$CODE\n$PASSWORD" ;;
    sudo-code-always)
        write_sudoers "Defaults:$LAB_SSH_USER timestamp_timeout=0" "$(normal_sudo_rule)"
        sudo_questions "$PASSWORD\n$CODE" ;;
    sudo-reset) write_sudoers "$(normal_sudo_rule)"; sudo_questions "@include common-auth" ;;
    healthy)
        [ -e /run/lab-ready ] && [ -n "$(ss -Hltn 'sport = :22')" ] && docker info >/dev/null ;;
    status)
        echo "server:     $(hostname) ($LAB_AUTH_MODE, $LAB_IMAGE_STORE image store)"
        echo "sudo:       $(grep -v '^# Lab rule' "$SUDO_RULE" | tr '\n' ';')"
        echo "registry:   $(grep -qs "\"$LAB_REGISTRY_HOST\"" /root/.docker/config.json && echo logged in || echo logged out)"
        echo "internet:   $(iptables -S OUTPUT | grep -q LAB_OFFLINE && echo blocked || echo normal)"
        echo "ssh:        $(iptables -S OUTPUT | grep -q LAB_SSH_DROP && echo dropped || echo normal)"
        echo "crane:      $(command -v crane || echo not installed)"
        ssh-keygen -lf "$STATE/ssh/ssh_host_ed25519_key.pub"
        cd /srv/acme && docker compose ps -a --format 'table {{.Service}}\t{{.Image}}\t{{.Status}}' ;;
    *) usage; [ -z "${1:-}" ] || [ "${1:-}" = help ] ;;
esac
