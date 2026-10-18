#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root: sudo $0" >&2
  exit 1
fi

command -v docker >/dev/null 2>&1 || { echo "Docker is not installed" >&2; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "Docker Compose v2 is not installed" >&2; exit 1; }

install -d -o 10001 -g 10001 -m 0750 \
  /var/lib/meridian \
  /var/lib/meridian/db \
  /var/lib/meridian/state \
  /var/lib/meridian/werss \
  /var/lib/meridian/caddy \
  /var/lib/meridian/caddy/data \
  /var/lib/meridian/caddy/config \
  /var/backups/meridian
install -d -o root -g root -m 0750 /etc/meridian /opt/meridian

if [ ! -f /etc/meridian/meridian.env ]; then
  install -o root -g root -m 0600 \
    "$(dirname "$0")/meridian.env.example" \
    /etc/meridian/meridian.env
  echo "Created /etc/meridian/meridian.env; replace every placeholder before deployment."
fi

echo "Meridian storage layout is ready."
