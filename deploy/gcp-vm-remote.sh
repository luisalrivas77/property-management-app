#!/usr/bin/env bash
# Runs ON the Google VM as root (deploy/gcp-vm.md), copied there by deploy/gcp-deploy.sh on each
# use, so this file in the repo is the only copy that counts. Never run it by hand on the VM
# unless gcp-vm.md says so.
#
#   gcp-vm-remote.sh deploy <commit>          pull both images of <commit>, migrate with the new
#                                             API image, switch api and web to them, wait healthy
#   gcp-vm-remote.sh run <commit> <cmd...>    run a one-off command in the API image of <commit>
#                                             (e.g. `hausbuch fill-statement-periods ...`)
#   gcp-vm-remote.sh rollback                 switch api and web back to the images before the
#                                             last deploy (the database is NOT migrated back)
#
# deploy and run read the hausbuch_owner URL as the first line of stdin (host db:5432, the
# compose network's name for the database) and hand it to the container through the
# environment, never on a command line, so it shows in no process list and no log.
set -euo pipefail

REGISTRY=europe-west1-docker.pkg.dev
REPO=$REGISTRY/hausbuch-bots-prod-2026/hausbuch
cd /opt/hausbuch

login() {
    # The VM's own service account (artifactregistry.reader on the repository); the token lives
    # an hour and is used for this run only.
    curl -sf -H "Metadata-Flavor: Google" \
        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token" \
        | python3 -c 'import json, sys; print(json.load(sys.stdin)["access_token"])' \
        | docker login -u oauth2accesstoken --password-stdin "https://$REGISTRY" > /dev/null
}

network() {
    docker inspect hausbuch-db --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{end}}'
}

read_owner() {
    IFS= read -r HAUSBUCH_ADMIN_DATABASE_URL || true
    case "$HAUSBUCH_ADMIN_DATABASE_URL" in
        postgresql*://*@db:5432/*) export HAUSBUCH_ADMIN_DATABASE_URL ;;
        *) echo "gcp-vm-remote: no owner URL for db:5432 on stdin" >&2; exit 2 ;;
    esac
}

check_commit() {
    [[ "${1:-}" =~ ^[0-9a-f]{12}$ ]] || { echo "gcp-vm-remote: commit must be 12 hex characters" >&2; exit 2; }
}

wait_healthy() {
    for _ in $(seq 1 60); do
        status=$(docker inspect -f '{{.State.Health.Status}}' hausbuch-api 2> /dev/null || echo missing)
        [ "$status" = healthy ] && { echo "api healthy"; return 0; }
        sleep 5
    done
    echo "gcp-vm-remote: api not healthy after 5 minutes (last status: $status)" >&2
    docker logs --tail 40 hausbuch-api >&2 || true
    return 1
}

case "${1:-}" in
    deploy)
        check_commit "${2:-}"
        commit=$2
        read_owner
        login
        docker pull -q "$REPO/api:$commit"
        docker pull -q "$REPO/web:$commit"
        docker logout "https://$REGISTRY" > /dev/null
        echo "migrating with api:$commit"
        docker run --rm --network "$(network)" -e HAUSBUCH_ADMIN_DATABASE_URL \
            "$REPO/api:$commit" hausbuch-migrate
        docker tag hausbuch-api:prod hausbuch-api:prev
        docker tag hausbuch-web:prod hausbuch-web:prev
        docker tag "$REPO/api:$commit" hausbuch-api:prod
        docker tag "$REPO/web:$commit" hausbuch-web:prod
        docker compose up -d api web
        wait_healthy
        echo "$commit $(date -u +%FT%TZ)" >> /opt/hausbuch/DEPLOYED
        docker image prune -f > /dev/null
        echo "deployed $commit"
        ;;
    run)
        check_commit "${2:-}"
        commit=$2
        shift 2
        read_owner
        login
        docker pull -q "$REPO/api:$commit" > /dev/null
        docker logout "https://$REGISTRY" > /dev/null
        docker run --rm --network "$(network)" -e HAUSBUCH_ADMIN_DATABASE_URL \
            "$REPO/api:$commit" "$@"
        ;;
    rollback)
        docker tag hausbuch-api:prev hausbuch-api:prod
        docker tag hausbuch-web:prev hausbuch-web:prod
        docker compose up -d api web
        wait_healthy
        echo "rollback $(date -u +%FT%TZ)" >> /opt/hausbuch/DEPLOYED
        ;;
    *)
        echo "usage: gcp-vm-remote.sh deploy <commit> | run <commit> <cmd...> | rollback" >&2
        exit 2
        ;;
esac
