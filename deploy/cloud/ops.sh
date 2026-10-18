#!/bin/sh
set -eu

PROJECT_ROOT=$(CDPATH= cd -P -- "$(dirname -- "$0")/../.." && pwd -P)
ENV_FILE=${MERIDIAN_ENV_FILE:-/etc/meridian/meridian.env}
BASE_COMPOSE="$PROJECT_ROOT/compose.yaml"
WECHAT_COMPOSE="$PROJECT_ROOT/deploy/cloud/compose.wechat.yaml"
case "$PROJECT_ROOT" in
  /opt/meridian/releases/*) DEFAULT_IMAGE_TAG=$(basename "$PROJECT_ROOT") ;;
  *) DEFAULT_IMAGE_TAG=local ;;
esac
export MERIDIAN_IMAGE_TAG=${MERIDIAN_IMAGE_TAG:-${MERIDIAN_RELEASE:-$DEFAULT_IMAGE_TAG}}

if [ ! -f "$ENV_FILE" ]; then
  echo "Missing environment file: $ENV_FILE" >&2
  exit 1
fi

has_wechat() {
  grep -Eq '^WECHAT_WERSS_IMAGE=(.+@)?sha256:[0-9a-fA-F]{64}$' "$ENV_FILE"
}

compose() {
  if has_wechat; then
    docker compose --env-file "$ENV_FILE" -f "$BASE_COMPOSE" -f "$WECHAT_COMPOSE" "$@"
  else
    docker compose --env-file "$ENV_FILE" -f "$BASE_COMPOSE" "$@"
  fi
}

health() {
  compose exec -T api python -c \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=5).read()"
  compose ps
}

backup() {
  if has_wechat && compose ps --status running --services | grep -qx 'werss'; then
    compose exec -T werss python3 -c \
      "import socket; s=socket.create_connection(('127.0.0.1', 6379), 3); s.sendall(b'*1\r\n' + bytes([36]) + b'4\r\nSAVE\r\n'); response=s.recv(1024); assert b'OK' in response, response"
  fi
  compose --profile maintenance run --rm --no-deps maintenance backup
}

database_exists() {
  compose --profile maintenance run --rm --no-deps --entrypoint sh maintenance \
    -c 'test -f /var/lib/meridian/db/radar.db'
}

case "${1:-}" in
  deploy)
    compose build
    if database_exists; then
      backup
    fi
    compose up -d --remove-orphans
    health
    ;;
  backup)
    backup
    ;;
  verify)
    [ "$#" -eq 2 ] || { echo "Usage: $0 verify <archive>" >&2; exit 2; }
    compose --profile maintenance run --rm --no-deps maintenance verify "$2"
    ;;
  restore)
    [ "$#" -eq 2 ] || { echo "Usage: $0 restore <archive>" >&2; exit 2; }
    compose --profile maintenance run --rm --no-deps maintenance verify "$2"
    backup
    compose stop scheduler api
    if has_wechat; then
      compose stop werss
    fi
    if ! compose --profile maintenance run --rm --no-deps maintenance restore "$2" --confirm; then
      compose up -d --remove-orphans
      echo "Restore failed; services were restarted and the pre-restore backup was retained." >&2
      exit 1
    fi
    compose up -d --remove-orphans
    health
    ;;
  status)
    health
    ;;
  *)
    echo "Usage: $0 {deploy|backup|verify <archive>|restore <archive>|status}" >&2
    exit 2
    ;;
esac
