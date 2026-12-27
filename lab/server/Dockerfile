FROM alpine:3.22 AS crane
ARG CRANE_VERSION=0.22.1
ARG CRANE_SHA256=0ab7a1d6932a213aed964ce97666c3077fe691c8606413674a8b3e0b9ec4cda0
# curl tries every address of the host; busybox wget gives up after the first.
RUN apk add --no-cache curl \
    && curl -fsSL --retry 3 --retry-all-errors -o /tmp/crane.tgz "https://github.com/google/go-containerregistry/releases/download/v${CRANE_VERSION}/go-containerregistry_Linux_x86_64.tar.gz" \
    && echo "${CRANE_SHA256}  /tmp/crane.tgz" | sha256sum -c - \
    && tar -xzf /tmp/crane.tgz -C /usr/local/bin crane

FROM ubuntu:24.04 AS server-no-crane
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        acl attr ca-certificates curl docker-buildx docker-compose-v2 docker.io e2fsprogs git iproute2 iptables less \
        libpam-google-authenticator nano openssh-server procps sudo \
    && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_* \
    && userdel -r ubuntu 2>/dev/null \
    # pam_loginuid cannot write its file in some container setups.
    && sed -i 's/^\(session *\)required\( *pam_loginuid.so\)/\1optional\2/' /etc/pam.d/sshd \
    && cp /etc/pam.d/sshd /etc/pam.d/sshd.orig
COPY sample-stack /opt/lab/sample-stack
COPY server/entrypoint.sh /usr/local/sbin/lab-entrypoint
COPY server/lab-ctl.sh /usr/local/sbin/lab-ctl
COPY server/lab-repos.sh /usr/local/sbin/lab-repos
RUN chmod 755 /usr/local/sbin/lab-*
EXPOSE 22
ENTRYPOINT ["/usr/local/sbin/lab-entrypoint"]

FROM server-no-crane AS server
COPY --from=crane /usr/local/bin/crane /usr/local/bin/crane

# systemd as the first process, as on a real server. ssh and Docker are normal units here.
FROM server AS server-systemd
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends cron dbus nginx-light systemd systemd-sysv \
    && rm -rf /var/lib/apt/lists/* \
    # They need hardware or a console that a container does not have.
    && systemctl mask systemd-udevd.service systemd-modules-load.service getty@tty1.service console-getty.service
COPY systemd/bin/ /usr/local/bin/
COPY systemd/units/ /etc/systemd/system/
COPY systemd/lab-ready.service /usr/lib/systemd/system/
RUN chmod 755 /usr/local/bin/lab-app && chmod 644 /etc/systemd/system/acme-* /usr/lib/systemd/system/lab-ready.service \
    && systemctl enable lab-ready acme-api acme-broken acme-crashloop acme-stubborn acme-cleanup.timer acme-web \
        acme-shard@1 acme-shard@2 acme-legacy
STOPSIGNAL SIGRTMIN+3
