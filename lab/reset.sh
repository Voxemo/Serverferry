#!/usr/bin/env bash
# Rebuild the lab from scratch. Deletes only the containers and volumes of the
# Compose project "serverferry-lab" (test servers, sample projects, registry content).
#   bash lab/reset.sh
set -euo pipefail
cd "$(dirname "$0")"

if ! docker network inspect serverferry >/dev/null 2>&1; then
    echo "The network serverferry does not exist yet. Start the app first: docker compose up -d" >&2
    exit 1
fi

docker compose -f docker-compose.yml down --volumes --remove-orphans
docker compose -f docker-compose.yml up -d --build
echo "Waiting for the servers (about a minute)..."
docker compose -f docker-compose.yml up -d --wait lab-password lab-otp-first lab-otp-last lab-systemd
docker compose -f docker-compose.yml ps
