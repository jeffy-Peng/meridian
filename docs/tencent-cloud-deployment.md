# Tencent Cloud production and local development

Production: **https://meridian.jeffy.cc/** on `ubuntu@43.161.252.207`.
The retired `meridian-cloud.jeffy.cc` redirects to this canonical domain. Vercel hosting is paused and disconnected from Git. Vercel remains the DNS provider for the shared jeffy.cc zone; changing unrelated DNS is outside Meridian's deployment.

## Publish code

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\scripts\deploy-cloud.ps1
```

1. Edit the local code. Keep unrelated edits intact; publishing does not commit or push.
2. The script snapshots an explicit source allowlist into `outputs/cloud-releases/`.
3. Validate that snapshot: all unit tests, Python compilation, JavaScript syntax, dependency audit, Bandit and `git diff --check`. Any failure stops before transfer.
4. Package exactly the validated files and verify checksums on the server. Local databases, credentials and logs are not shipped.
5. Build the application image, stop the cloud writer, back up persistent data, initialize schema/config, replace only api/web, check readiness, then resume scheduler.
6. Verify the public HTTPS API. Check the rendered page and company filters when changing frontend behavior. Product changes also require updating resource versions and version history.

SSH uses the existing private key and pinned host fingerprint, under `%USERPROFILE%/.ssh/`. It never puts an API key or SSH password on a command line.

## Ownership

- Local Windows: source editing and manual tests/previews. The hourly refresh task is disabled, and the WeRSS login startup shortcut has been removed from Startup. `app.py --serve` has automatic refresh disabled by default. Do not recreate the old scheduled task.
- Tencent Cloud: persistent SQLite data, hourly refresh/enrichment, WeRSS and daily backups. Production collection continues when the local computer is off.
- Server secrets: `/etc/meridian/meridian.env`, root mode 0600. Normal code publication preserves it.
- Data: `/var/lib/meridian/`; backups: `/var/backups/meridian/`; immutable application images and release manifests: `/opt/meridian/releases/`.
- WeRSS custom image recipe is in `deploy/cloud/werss-login-recovery/`. Normal publication preserves the currently installed immutable image and its login state.

## Shared proxy

Caddy also serves jeffy.cc and OrgWeave. The publisher does not recreate Caddy or WeRSS. It links each release's Caddyfile to the actual existing Caddy bind source, preserving all shared routes. Do not delete a release directory referenced by the Caddy bind source or a later release's configuration symlink.

Normal publication does not deploy a Caddy template. Proxy changes need a separate change to the actual shared configuration, `caddy validate`, a compare against the latest file to detect another project's change, then `caddy reload` and verification of all affected sites.

## Backups and rollback

```sh
sudo /opt/meridian/current/deploy/cloud/ops.sh status
sudo /opt/meridian/current/deploy/cloud/ops.sh backup
sudo /opt/meridian/current/deploy/cloud/ops.sh verify /var/backups/meridian/<archive>
```

The daily backup timer runs at roughly 03:15 Beijing time. Initial encrypted off-host backups and the private recovery key are retained locally under the restricted `outputs/tencent-cloud-trial-20261011/private/` directory. Ongoing off-host copies are not automated.

A failed publication restores the previous application containers; it retains the pre-update database backup. Arbitrary future schema migrations may require a deliberate data restore, so review migrations before publishing. Code rollback alone is not proof of database compatibility.

Manual rollback: read `/var/lib/meridian/state/previous-release`, stop the writer, point `/opt/meridian/current` to that verified directory, and restart **only api, web and scheduler** with that image tag. Preserve shared Caddy and WeRSS. Verify API readiness and data integrity. Do not use the old generic `ops.sh deploy` / `activate-release.sh` path for normal publication, because it manages the entire Compose stack.

## Known external limitations

At cutover, WeChat login/search work, but article-list requests return WeChat `200013 / freq control`; the next native collection is scheduled at 20:00 Beijing time. Feedback SMTP authentication also remains unverified. These are separate from domain and hosting migration. Full-load capacity and whole-host disaster recovery remain untested.
