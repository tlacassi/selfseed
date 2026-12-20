#!/bin/sh
# One-command setup: writes .env on first run, starts SelfSeed and prints the admin link.
# Usage: ./install.sh [en|fr]
set -eu
cd "$(dirname "$0")"

docker compose version >/dev/null 2>&1 || { echo "Docker with the compose plugin is required: https://docs.docker.com/engine/install/"; exit 1; }

if [ ! -f .env ]; then
  uid="${SUDO_UID:-$(id -u)}"
  gid="${SUDO_GID:-$(id -g)}"
  [ "$uid" != 0 ] || { uid=1000; gid=1000; }
  zone="$(cat /etc/timezone 2>/dev/null || readlink /etc/localtime 2>/dev/null | sed 's|.*zoneinfo/||' || true)"
  sed -e "s|^UI_LANG=.*|UI_LANG=${1:-en}|" -e "s|^TZ=.*|TZ=${zone:-UTC}|" \
      -e "s|^PUID=.*|PUID=$uid|" -e "s|^PGID=.*|PGID=$gid|" .env.example > .env
  echo "Created .env (edit it to choose storage paths and ports, then run this again)."
fi

docker compose up -d --build

port="$(sed -n 's/^HTTP_PORT=\([0-9]*\).*/\1/p' .env)"
sleep 3
link="$(docker compose logs selfseed 2>/dev/null | grep -o 'http[^ ]*/invite#[A-Za-z0-9_-]*' | tail -1 || true)"
if [ -n "$link" ]; then
  host="$(hostname -I 2>/dev/null | cut -d' ' -f1 || true)"
  echo "Create your admin account (single-use link, valid 24 h):"
  echo "  $link" | sed "s|<server-address>|${host:-localhost}|"
else
  echo "SelfSeed is running on port ${port:-8000}."
fi
