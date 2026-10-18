#!/bin/sh
set -eu

[ "$#" -eq 1 ] || { echo "Usage: $0 <absolute-release-directory>" >&2; exit 2; }
RELEASE_DIR=$1
CURRENT_LINK=/opt/meridian/current
STATE_DIR=/var/lib/meridian/state

case "$RELEASE_DIR" in
  /opt/meridian/releases/*) ;;
  *) echo "Release must be under /opt/meridian/releases" >&2; exit 1 ;;
esac

[ -d "$RELEASE_DIR" ] || { echo "Release directory is missing: $RELEASE_DIR" >&2; exit 1; }
PREVIOUS=$(readlink -f "$CURRENT_LINK" 2>/dev/null || true)
install -d -m 0750 "$STATE_DIR"
ln -sfn "$RELEASE_DIR" "$CURRENT_LINK"

if MERIDIAN_RELEASE=$(basename "$RELEASE_DIR") "$CURRENT_LINK/deploy/cloud/ops.sh" deploy; then
  printf '%s\n' "$(basename "$RELEASE_DIR")" > "$STATE_DIR/current-release"
  if [ -n "$PREVIOUS" ]; then
    printf '%s\n' "$PREVIOUS" > "$STATE_DIR/previous-release"
  fi
  exit 0
fi

echo "New release failed health checks; rolling back." >&2
if [ -z "$PREVIOUS" ] || [ ! -d "$PREVIOUS" ]; then
  echo "No previous release is available." >&2
  exit 1
fi

ln -sfn "$PREVIOUS" "$CURRENT_LINK"
MERIDIAN_RELEASE=$(basename "$PREVIOUS") "$CURRENT_LINK/deploy/cloud/ops.sh" deploy
exit 1
