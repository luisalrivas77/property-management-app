#!/usr/bin/env bash
# Deploy to the Google VM from the operator's computer (deploy/gcp-vm.md).
#
#   deploy/gcp-deploy.sh <commit>                  migrate, then switch api and web to <commit>
#   deploy/gcp-deploy.sh run <commit> <cmd...>     one-off command in the API image of <commit>
#   deploy/gcp-deploy.sh rollback                  back to the images before the last deploy
#
# <commit> is the 12-character tag publish-images-gcp.yml pushed (main's commit). The owner
# URL comes from HAUSBUCH_ADMIN_DATABASE_URL in $HAUSBUCH_OWNER_ENV (default
# ~/.hausbuch-owner-gcp.env, host 127.0.0.1:5432 as written there); it is rewritten to the
# compose network's db:5432 and sent on the SSH session's stdin, never printed and never
# written on the VM.
set -euo pipefail

GCLOUD=${GCLOUD:-$HOME/google-cloud-sdk/bin/gcloud}
PROJECT=hausbuch-bots-prod-2026
ZONE=europe-west1-b
VM=hausbuch-eu
REPO=europe-west1-docker.pkg.dev/$PROJECT/hausbuch
OWNER_ENV=${HAUSBUCH_OWNER_ENV:-$HOME/.hausbuch-owner-gcp.env}
HERE=$(cd "$(dirname "$0")" && pwd)

ssh_vm() {
    "$GCLOUD" compute ssh "$VM" --zone "$ZONE" --project "$PROJECT" --tunnel-through-iap --quiet \
        --command "$1" 2> >(grep -v -e NumPy -e increasing_the_tcp -e '^Using private SSH' -e '^$' >&2)
}

owner_url() {
    local url
    url=$(grep -m1 '^HAUSBUCH_ADMIN_DATABASE_URL=' "$OWNER_ENV" | cut -d= -f2- | tr -d '"'"'")
    url=${url/@127.0.0.1:5432\//@db:5432/}
    url=${url/@localhost:5432\//@db:5432/}
    case "$url" in
        postgresql*://*@db:5432/*) printf '%s\n' "$url" ;;
        *) echo "gcp-deploy: $OWNER_ENV has no HAUSBUCH_ADMIN_DATABASE_URL for 127.0.0.1:5432" >&2; exit 2 ;;
    esac
}

check_images() {
    local i
    for i in api web; do
        if ! "$GCLOUD" artifacts docker images describe "$REPO/$i:$1" --project "$PROJECT" \
            --format='value(image_summary.digest)' > /dev/null 2>&1; then
            echo "gcp-deploy: $REPO/$i:$1 not found; run publish-images-gcp.yml on main first" >&2
            exit 1
        fi
    done
}

copy_remote() {
    "$GCLOUD" compute scp "$HERE/gcp-vm-remote.sh" "$VM:/tmp/gcp-vm-remote.sh" --zone "$ZONE" \
        --project "$PROJECT" --tunnel-through-iap --quiet > /dev/null \
        2> >(grep -v -e NumPy -e increasing_the_tcp -e '^Using private SSH' -e '^$' >&2)
}

case "${1:-}" in
    run)
        commit=${2:?commit}
        shift 2
        check_images "$commit"
        copy_remote
        args=$(printf ' %q' "$@")
        owner_url | ssh_vm "sudo bash /tmp/gcp-vm-remote.sh run $commit$args"
        ;;
    rollback)
        copy_remote
        ssh_vm "sudo bash /tmp/gcp-vm-remote.sh rollback" < /dev/null
        ;;
    [0-9a-f]*)
        commit=$1
        [[ "$commit" =~ ^[0-9a-f]{12}$ ]] || { echo "gcp-deploy: commit must be 12 hex characters" >&2; exit 2; }
        check_images "$commit"
        copy_remote
        owner_url | ssh_vm "sudo bash /tmp/gcp-vm-remote.sh deploy $commit"
        ;;
    *)
        echo "usage: deploy/gcp-deploy.sh <commit> | run <commit> <cmd...> | rollback" >&2
        exit 2
        ;;
esac
