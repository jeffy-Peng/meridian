#!/bin/sh
set -eu
[ "$#" -eq 2 ] || { echo 'Usage: publish-release.sh <release-id> <sha256>' >&2; exit 2; }
RELEASE=$1
CHECKSUM=$2
case "$RELEASE" in r[0-9]*-[0-9a-f]*) ;; *) echo 'Invalid release ID' >&2; exit 2 ;; esac
case "$RELEASE" in *[!a-zA-Z0-9-]*) exit 2 ;; esac
[ "${#CHECKSUM}" -eq 64 ] || exit 2
case "$CHECKSUM" in *[!0-9a-f]*) exit 2 ;; esac
exec 9>/var/lock/meridian-release.lock
flock -n 9 || { echo 'Another Meridian release is in progress' >&2; exit 1; }
PREVIOUS=$(readlink -f /opt/meridian/current)
DESTINATION=/opt/meridian/releases/$RELEASE
ARCHIVE=/home/ubuntu/meridian-upload/$RELEASE.tar.gz
[ ! -e "$DESTINATION" ] || { echo 'Release already exists' >&2; exit 1; }
printf '%s  %s\n' "$CHECKSUM" "$ARCHIVE" | sha256sum -c -
install -d -m 0750 "$DESTINATION"
python3 - "$ARCHIVE" "$DESTINATION" <<'PY'
import hashlib, json, pathlib, sys, tarfile
archive, destination = sys.argv[1], pathlib.Path(sys.argv[2])
with tarfile.open(archive) as tar:
    for member in tar.getmembers():
        path = pathlib.PurePosixPath(member.name)
        assert not path.is_absolute() and '..' not in path.parts
        assert member.isfile(), 'Release contains a non-file member'
        assert not member.name.endswith(('.db', '.env.ps1')), 'Runtime data must not be deployed'
    tar.extractall(destination, filter='data')
manifest = json.loads((destination / 'release-manifest.json').read_text())
assert json.loads((destination / 'validation.json').read_text(encoding='utf-8-sig'))['passed'] is True
for name, expected in manifest.items():
    assert hashlib.sha256((destination / name).read_bytes()).hexdigest() == expected, name
print('Validated source-only release verified')
PY
# Keep the actual shared Caddy bind source, including other project routes.
SHARED_CADDY=$(docker inspect meridian-caddy-1 --format '{{range .Mounts}}{{if eq .Destination "/etc/caddy/Caddyfile"}}{{.Source}}{{end}}{{end}}')
SHARED_CADDY=$(readlink -f "$SHARED_CADDY")
[ -f "$SHARED_CADDY" ] || { echo 'Shared Caddy config missing' >&2; exit 1; }
mv "$DESTINATION/deploy/cloud/Caddyfile" "$DESTINATION/deploy/cloud/Caddyfile.template"
ln -s "$SHARED_CADDY" "$DESTINATION/deploy/cloud/Caddyfile"
export MERIDIAN_IMAGE_TAG=$RELEASE
compose() {
  docker compose --env-file /etc/meridian/meridian.env -f "$DESTINATION/compose.yaml" -f "$DESTINATION/deploy/cloud/compose.wechat.yaml" "$@"
}
compose config --quiet
compose build api
docker stop -t 30 meridian-scheduler-1 >/dev/null
rollback() {
  result=$?
  if [ "$result" -ne 0 ]; then
    echo 'Release failed; restoring previous application containers. Database backup retained.' >&2
    ln -sfn "$PREVIOUS" /opt/meridian/current
    MERIDIAN_IMAGE_TAG=$(basename "$PREVIOUS") docker compose --env-file /etc/meridian/meridian.env -f "$PREVIOUS/compose.yaml" -f "$PREVIOUS/deploy/cloud/compose.wechat.yaml" up -d --no-deps api web scheduler || true
  fi
}
trap rollback EXIT
MERIDIAN_IMAGE_TAG=$(basename "$PREVIOUS") "$PREVIOUS/deploy/cloud/ops.sh" backup
compose run --rm --no-deps init
compose up -d --no-deps --wait --wait-timeout 90 api web
compose exec -T api python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=5).read()"
ln -sfn "$DESTINATION" /opt/meridian/current
compose up -d --no-deps scheduler
printf '%s\n' "$RELEASE" > /var/lib/meridian/state/current-release
printf '%s\n' "$PREVIOUS" > /var/lib/meridian/state/previous-release
trap - EXIT
echo "Published $RELEASE; shared Caddy and WeRSS were not recreated; persistent data retained"
