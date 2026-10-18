# Meridian production workflow

- Production is only https://meridian.jeffy.cc/ on Tencent Cloud, 43.161.252.207.
- Edit code locally, then run scripts/deploy-cloud.ps1. It snapshots source, runs required checks, packages those exact files, and publishes only after validation succeeds.
- Never enable the Windows hourly refresh or WeRSS login startup entry. Local serving is manual and has no automatic refresh by default.
- Never deploy to Vercel, reconnect its Git integration, or upload local radar.db to overwrite production data.
- Cloud scheduler owns production collection and enrichment. Keep runtime databases, WeRSS state, credentials and backups on persistent host volumes.
- The Caddy instance is shared with jeffy.cc and OrgWeave. Preserve its live bind source and other project routes; normal Meridian publication updates only api, web and scheduler.
- Use scripts/security-check.ps1 and git diff --check as required publication gates. Update frontend resource versions for product changes. Validate the public HTTPS homepage, API and security headers after deployment.
- Read docs/tencent-cloud-deployment.md for operation and rollback boundaries. Preserve unrelated working-tree changes; do not commit or push unless requested.
