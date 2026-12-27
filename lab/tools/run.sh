#!/bin/sh
# Entry point of every sample image.
name=$(cat /app/NAME); version=$(cat /app/VERSION); behaviour=$(cat /app/BEHAVIOUR)
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) level=$1 service=$name version=$version $2"; }

log info "msg=\"starting\""
if [ "$behaviour" = broken ]; then
    log info "msg=\"loading configuration\""
    log error "msg=\"fatal: required setting PAYMENT_PROVIDER_URL is not set\"" >&2
    exit 1
fi
trap 'log info "msg=\"stopping\""; exit 0' TERM INT
httpd -p 80 -h /www
[ "$behaviour" = unhealthy ] || touch /tmp/healthy
log info "msg=\"listening\" port=80"
if [ -f /app/chatter.awk ] && [ "$ROLE" != scheduler ]; then
    awk -v service="$name" -v version="$version" -v now="$(date +%s)" -f /app/chatter.awk &
    wait $!
fi
n=0
while :; do
    sleep 15 &
    wait $!
    n=$((n + 1))
    if [ "$behaviour" = unhealthy ]; then
        log error "msg=\"database migration is still pending, not ready\"" >&2
    else
        log info "msg=\"heartbeat\" count=$n"
    fi
done
