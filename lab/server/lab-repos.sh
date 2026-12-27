#!/bin/bash
# Sample git repositories for the Git tab. Their origin is a folder on this server, so nothing needs the internet.
set -euo pipefail
ORIGIN=/var/lib/lab/origin
[ ! -e /srv/shop/.git ] || exit 0
rm -rf "$ORIGIN" /srv/shop /srv/site /srv/tools /srv/private-app
export HOME=/root GIT_AUTHOR_NAME="Mira Lab" GIT_AUTHOR_EMAIL=mira@lab.test
export GIT_COMMITTER_NAME=$GIT_AUTHOR_NAME GIT_COMMITTER_EMAIL=$GIT_AUTHOR_EMAIL GIT_CONFIG_GLOBAL=/dev/null
git() { command git -c init.defaultBranch=main -c safe.directory='*' -c advice.detachedHead=false "$@"; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
hour=200

commit() {  # message; an hour after the one before
    hour=$((hour - 6))
    GIT_AUTHOR_DATE="$(date -d "$hour hours ago" -Iseconds)" GIT_COMMITTER_DATE="$(date -d "$hour hours ago" -Iseconds)" \
        git commit -qam "$1"
}

new_origin() {  # name
    git init -q --bare "$ORIGIN/$1.git"
    git clone -q "$ORIGIN/$1.git" "$work/$1" 2>/dev/null
    cd "$work/$1"
}

mkdir -p "$ORIGIN"

# shop: a Docker project, two commits behind, with a branch that is only at origin.
new_origin shop
mkdir nginx
printf 'services:\n  shop:\n    image: registry.lab.test/acme/web-app:${SHOP_TAG}\n    ports:\n      - "8088:80"\n' > docker-compose.yml
printf 'SHOP_TAG=v1.4.0\n' > .env.example
printf 'server {\n    listen 80;\n    location / {\n        root /usr/share/nginx/html;\n    }\n}\n' > nginx/site.conf
printf '# Shop\n\nThe web shop of Acme.\n' > README.md
printf '.env\n' > .gitignore
git add -A; commit "Add the shop"; git tag v1.0
printf '\nStart it with `docker compose up -d`.\n' >> README.md; commit "Explain how to start it"; git tag v1.1
git push -q origin main --tags
git clone -q "$ORIGIN/shop.git" /srv/shop
sed -i 's/8088:80/8089:80/' docker-compose.yml; commit "Move the shop to port 8089"
sed -i 's|location / {|client_max_body_size 20m;\n    location / {|' nginx/site.conf
printf 'User-agent: *\n' > robots.txt; git add -A; commit "Allow larger uploads, add robots.txt"
git checkout -qb feature/new-cart; echo "new cart" > cart.txt; git add -A; commit "Start the new cart"
git push -q origin main feature/new-cart
cp /srv/shop/.env.example /srv/shop/.env
chown -R "$LAB_SSH_USER:$LAB_SSH_USER" /srv/shop

# site: both sides have commits of their own.
new_origin site
echo "<h1>Acme</h1>" > index.html; git add -A; commit "First page"; git push -q origin main
git clone -q "$ORIGIN/site.git" /srv/site
echo "<p>From the office</p>" >> index.html; commit "Add a line at the office"; git push -q origin main
cd /srv/site; echo "body { color: black }" > style.css; git add -A; commit "Add a style on the server"
chown -R "$LAB_SSH_USER:$LAB_SSH_USER" /srv/site

# tools: owned by root, with a change on the server that the next pull would overwrite, and a new file.
new_origin tools
printf 'KEEP_DAYS=7\nTARGET=/backup\n' > backup.conf; printf '#!/bin/sh\necho backup\n' > backup.sh
git add -A; commit "Add the backup"; git push -q origin main
git clone -q "$ORIGIN/tools.git" /srv/tools
sed -i 's/7/30/' backup.conf; commit "Keep backups for a month"; git push -q origin main
sed -i 's/7/14/' /srv/tools/backup.conf; echo "call the hosting company" > /srv/tools/notes.txt

# private-app: the server has no access to its origin.
git clone -q "$ORIGIN/site.git" /srv/private-app
cd /srv/private-app; git remote set-url origin ssh://git@127.0.0.1/acme/private-app.git
chown -R "$LAB_SSH_USER:$LAB_SSH_USER" /srv/private-app
chmod -R a+rX "$ORIGIN"; chown -R "$LAB_SSH_USER" "$ORIGIN"/{shop,site}.git
