FROM --platform=linux/amd64 busybox:1.37-musl AS busybox-amd64
FROM --platform=linux/arm64 busybox:1.37-musl AS busybox-arm64

# The database image is part of this image, so seeding needs no internet access.
FROM alpine:3.22 AS postgres
ARG CRANE_VERSION=0.22.1
ARG CRANE_SHA256=0ab7a1d6932a213aed964ce97666c3077fe691c8606413674a8b3e0b9ec4cda0
ARG POSTGRES_TAG=17.12-alpine
# curl tries every address of the host; busybox wget gives up after the first.
RUN apk add --no-cache curl \
    && curl -fsSL --retry 3 --retry-all-errors -o /tmp/crane.tgz "https://github.com/google/go-containerregistry/releases/download/v${CRANE_VERSION}/go-containerregistry_Linux_x86_64.tar.gz" \
    && echo "${CRANE_SHA256}  /tmp/crane.tgz" | sha256sum -c - \
    && tar -xzf /tmp/crane.tgz -C /usr/local/bin crane \
    && crane pull --platform linux/amd64 "postgres:${POSTGRES_TAG}" /postgres.tar

FROM python:3.12-alpine
RUN apk add --no-cache openssl apache2-utils
COPY --from=busybox-amd64 /bin/busybox /opt/lab/busybox/amd64
COPY --from=busybox-arm64 /bin/busybox /opt/lab/busybox/arm64
COPY --from=postgres /usr/local/bin/crane /usr/local/bin/crane
COPY --from=postgres /postgres.tar /opt/lab/postgres.tar
COPY certs.sh seed.py run.sh chatter.awk /opt/lab/
RUN printf '#!/bin/sh\nexec python /opt/lab/seed.py "$@"\n' > /usr/local/bin/lab-seed && chmod 755 /usr/local/bin/lab-seed
