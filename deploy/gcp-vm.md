# Production on a Google VM (since 12 Dec 2026)

Hausbuch moved from Scaleway to one Google Compute Engine VM on 12 Dec 2026. This replaces
`deploy/scaleway.md` for production. The Scaleway containers, database, document bucket,
image registry, secrets and the two unused access apps were deleted on 14 Dec 2026 at Luis's
word, after checking that the VM holds every row (all 5,352 events, Google ≥ Scaleway in every
table) and all 131 originals (same keys and sizes). A last dump of the Scaleway database is in
`gs://hausbuch-backups-hausbuch-bots-prod-2026/archive/scaleway-final-2026-12-14.dump`; the
bucket's lifecycle deletes it after 30 days. (Until 14 Dec 2026 this said they were left
running at the move, frozen at 12 Dec 2026 07:00 UTC, and still billed.) Email still goes
through Scaleway Transactional Email (`HAUSBUCH_TEM_*`, access app `hausbuch-tem`), so the
Scaleway account stays.

## What runs where

- **Project** `hausbuch-bots-prod-2026`, **VM** `hausbuch-eu` (europe-west1-b, **e2-small**:
  2 shared vCPUs, 2 GB RAM, 2 GB swap, 20 GB pd-standard disk). `hausbuch.rcubed.fr` points
  at its reserved address `hausbuch-eu-ip` (35.206.165.83), so a stop/start keeps it.
- **Memory (12 Dec 2026):** the VM was set up as an e2-micro (1 GB). After that day's deploy the
  kernel had moved about 220 MB of the API's memory to swap on the slow standard disk; requests
  took 10–50 s (even GET /api/auth/members 13 s), with IO pressure „full“ at 27 %. Luis chose
  both fixes: `vm.swappiness=10` in `/etc/sysctl.d/99-swap.conf` (it said 20; a file named
  earlier is overridden by it) and the resize to e2-small (about 7 € a month more; stop,
  `set-machine-type`, start: 90 s). Afterwards no swap in use, about 1 GB available, the
  slowest cold request 1.5 s. Watch `free -m` and `/proc/pressure/io` after deploys.
- **IP forwarding (12 Dec 2026 outage, about 14:06–15:25 UTC):** Google's image sets
  `net.ipv4.ip_forward=0` in `/etc/sysctl.d/60-gce-network-security.conf`; Docker turns it on
  when it starts, and the published ports 80/443 only work with it on. Applying the swappiness
  change with `sysctl --system` reloaded every file and switched forwarding off: the site timed
  out from outside while every container stayed healthy and answered inside the VM (SYNs
  arrived on `ens4`, no SYN-ACK). Fixed with `/etc/sysctl.d/99-zz-docker-forward.conf`
  (`net.ipv4.ip_forward=1`, sorts after Google's file). **Never run `sysctl --system`
  without checking `cat /proc/sys/net/ipv4/ip_forward` is 1 afterwards; to change one
  setting, use `sysctl -w name=value` plus its file.** After any VM change, test from
  outside (`curl https://hausbuch.rcubed.fr/api/auth/me` → 401), not just `docker ps`.
- **On the VM**, `/opt/hausbuch/docker-compose.yml`, four containers:
  - `hausbuch-db`: postgres:16-alpine, data in `/opt/hausbuch/pgdata`, no host port. Roles:
    `hausbuch_owner` (schema owner, migrations), `hausbuch_app` (the API; no superuser, no
    RLS bypass).
  - `hausbuch-api`: image `hausbuch-api:prod`, settings in `/opt/hausbuch/.env` (root only),
    the worker inside (`HAUSBUCH_RUN_WORKER=true`).
  - `hausbuch-web`: image `hausbuch-web:prod`, forwards `/api` to `http://api:8080`.
  - `hausbuch-caddy`: TLS for `hausbuch.rcubed.fr`, proxies to `web:8080`.
- **Documents**: Google Cloud Storage through its S3 API (`HAUSBUCH_BLOB_STORE=s3`,
  `storage.googleapis.com`).
- **Backups**: systemd `hausbuch-backup.timer`, daily 03:15 UTC, `/opt/hausbuch/backup-db.sh`
  (pg_dump → `gs://hausbuch-backups-hausbuch-bots-prod-2026`).
- **SSH**: port 22 is open to Google's IAP range only, so every command goes through IAP:
  `gcloud compute ssh hausbuch-eu --zone europe-west1-b --tunnel-through-iap`. Without
  `--tunnel-through-iap` it hangs without a message.

## Images (set up 12 Dec 2026)

- Artifact Registry repository `hausbuch` (Docker, europe-west1):
  `europe-west1-docker.pkg.dev/hausbuch-bots-prod-2026/hausbuch/{api,web}:<commit>`.
- `.github/workflows/publish-images-gcp.yml` builds and pushes both, by hand on main. It logs in
  to Google with no stored secret: the workload identity pool `github`, provider
  `hausbuch-repo` (accepts only `luisalrivas77/property-management-app` on `refs/heads/main`),
  service account `github-images` (Artifact Registry writer on the repository only). Repository
  variables `GCP_WIF_PROVIDER` and `GCP_IMAGES_SA` name them.
- The VM pulls with its own service account (Artifact Registry reader on the repository; its
  `devstorage.read_only` scope covers pulls). No password is stored on the VM.

## Deploying a change

From the repo on the operator's computer, after the change is merged to main and CI is green:

1. `gh workflow run publish-images-gcp.yml --ref main`, then wait for the run
   (`gh run list --workflow publish-images-gcp.yml`). The tag is main's commit, 12 characters:
   `git ls-remote origin refs/heads/main | cut -c1-12` (never local HEAD).
2. `deploy/gcp-deploy.sh <commit>`: copies `deploy/gcp-vm-remote.sh` to the VM and runs it,
   which pulls both images, runs `hausbuch-migrate` (alembic upgrade head as
   `hausbuch_owner`) in the NEW API image, keeps the running images as `:prev`, switches `api`
   and `web` to the new ones and waits until the API reports healthy (up to 5 minutes; the
   API is down for the restart, about a minute on this VM). Each deploy is appended to
   `/opt/hausbuch/DEPLOYED`.
   The owner URL is read from `~/.hausbuch-owner-gcp.env` (`HAUSBUCH_ADMIN_DATABASE_URL`, host
   127.0.0.1:5432), rewritten to `db:5432` and sent on the SSH session's stdin; it is never
   printed or written on the VM.
3. Check the site and, for a migration, the version:
   `deploy/gcp-deploy.sh run <commit> sh -c 'HAUSBUCH_DATABASE_URL=$HAUSBUCH_ADMIN_DATABASE_URL alembic -c /app/alembic.ini current'`.

A migration must keep the running (old) code working, since it runs before the switch.

## One-off commands

`deploy/gcp-deploy.sh run <commit> hausbuch <command> --workspace <uuid> ...` runs a CLI command
in the API image of `<commit>` on the compose network, with `HAUSBUCH_ADMIN_DATABASE_URL` set to
the owner URL. Commands that queue a worker job (e.g. `fill-statement-periods`,
`repair-solana-lamports`) need only the database; the worker in `hausbuch-api` runs the job.

## Rollback

`deploy/gcp-deploy.sh rollback` switches `api` and `web` back to `:prev` (the images before the
last deploy). The database is not migrated back.

## Logs

`gcloud compute ssh hausbuch-eu --zone europe-west1-b --tunnel-through-iap --command 'sudo docker logs --since 1h hausbuch-api'`
(json-file driver, 3 × 10 MB per container). The Cockpit/Loki reader of the Scaleway setup no
longer applies.
