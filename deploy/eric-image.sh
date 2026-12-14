#!/usr/bin/env bash
# Pack the ERiC files Hausbuch uses into a private image (docs/phases/phase-12.md §5, D688,
# D701). ERiC is licensed: its files never enter this public repository or a public image. The
# image is `FROM scratch`, files only (no RUN step), so it builds for linux/amd64 on any machine,
# also the aarch64 dev box, although ERiC itself runs only on x86_64.
#
#   deploy/eric-image.sh <ERiC-…-Linux-x86_64.jar> <ERiC-…-Dokumentation.zip> MODE
#
# MODE is one of:
#   --stage DIR     copy the files into DIR/eric and stop (no docker, nothing pushed)
#   --build         docker build the image locally, tagged $REPO/eric:<version> (not pushed)
#   --push          --build, then docker push (refuses a tag that already exists)
#   --cloud-build   build and push with Google Cloud Build (no local docker needed; the build
#                   context goes to the project's private Cloud Build bucket); refuses a tag
#                   that already exists
#
# The image holds, under /eric:
#   lib/libericapi.so libericxerces.so libeSigner.so libotto.so   the base libraries (ERiC's
#                                                                  handbook 3.1.6, table 3-6)
#   lib/plugins/lib<plugin>.so                                     $ERIC_PLUGINS, default
#       commonData (always needed), checkESt_2026, checkESt_2025 (a test send of 2025 until
#       2026 may be sent, from 1 Jan 2027), checkElsterDatenabholung (the Belegabruf, step 4)
#   test/test-softidnr-pse.pfx     the test certificate of ERiC's own sample folders (step 1)
#   samples/est_e10_<year>.xml     ELSTER's example returns 2025 and 2026 (the spike's control)
#   lizenz.pdf                     ERiC's licence
#   MANIFEST                       the release and every file's SHA-256
# deploy/api.Dockerfile copies /eric to /opt/eric when built with ERIC=image (publish-images-gcp
# sets it when the repository variable ERIC_IMAGE names this image).
set -euo pipefail

GCLOUD=${GCLOUD:-$HOME/google-cloud-sdk/bin/gcloud}
PROJECT=hausbuch-bots-prod-2026
REGION=europe-west1
REGISTRY=$REGION-docker.pkg.dev
REPO=$REGISTRY/$PROJECT/hausbuch
PLUGINS=${ERIC_PLUGINS:-commonData checkESt_2026 checkESt_2025 checkElsterDatenabholung}
BASE_LIBS="ericapi ericxerces eSigner otto"
SAMPLE_YEARS="2025 2026"

usage() {
    echo "usage: deploy/eric-image.sh <ERiC-…-Linux-x86_64.jar> <ERiC-…-Dokumentation.zip>" \
        "--stage DIR | --build | --push | --cloud-build" >&2
    exit 2
}

[ $# -ge 3 ] || usage
JAR=$1
DOCS=$2
MODE=$3
STAGE_TO=${4:-}
[ -f "$JAR" ] && [ -f "$DOCS" ] || { echo "eric-image: $JAR or $DOCS not found" >&2; exit 2; }
case "$MODE" in
    --stage) [ -n "$STAGE_TO" ] || usage ;;
    --build | --push | --cloud-build) ;;
    *) usage ;;
esac

base=$(basename "$JAR")
VERSION=$(printf '%s' "$base" | sed -n 's/^ERiC-\([0-9]*\.[0-9]*\.[0-9]*\.[0-9]*\)-Linux-x86_64\.jar$/\1/p')
[ -n "$VERSION" ] || { echo "eric-image: cannot read the release from $base" >&2; exit 2; }
case "$(basename "$DOCS")" in
    "ERiC-$VERSION-Dokumentation.zip") ;;
    *) echo "eric-image: $DOCS is not the documentation of release $VERSION" >&2; exit 2 ;;
esac
TAG=$REPO/eric:$VERSION
SRC=ERiC-$VERSION/Linux-x86_64

# Everything is unpacked into a private temporary directory and removed at the end.
work=$(mktemp -d "${TMPDIR:-/tmp}/eric-image.XXXXXX")
trap 'rm -rf "$work"' EXIT
raw=$work/raw
ctx=$work/ctx
mkdir -p "$raw" "$ctx/eric/lib/plugins" "$ctx/eric/test" "$ctx/eric/samples"

members=("$SRC/lizenz.pdf" "$SRC/Beispiel/ericdemo-python/test-softidnr-pse.pfx")
for lib in $BASE_LIBS; do members+=("$SRC/lib/lib$lib.so"); done
for plugin in $PLUGINS; do members+=("$SRC/lib/plugins/lib$plugin.so"); done
unzip -q -o "$JAR" "${members[@]}" -d "$raw"
samples=()
for year in $SAMPLE_YEARS; do
    samples+=("ERiC-$VERSION/Dokumentation/Datenarten/ElsterErklaerung/ESt/Beispiele/est_e10_$year.xml")
done
unzip -q -o "$DOCS" "${samples[@]}" -d "$raw"

for lib in $BASE_LIBS; do
    install -m 0755 "$raw/$SRC/lib/lib$lib.so" "$ctx/eric/lib/"
done
for plugin in $PLUGINS; do
    install -m 0755 "$raw/$SRC/lib/plugins/lib$plugin.so" "$ctx/eric/lib/plugins/"
done
install -m 0644 "$raw/$SRC/Beispiel/ericdemo-python/test-softidnr-pse.pfx" "$ctx/eric/test/"
install -m 0644 "$raw/$SRC/lizenz.pdf" "$ctx/eric/"
for year in $SAMPLE_YEARS; do
    install -m 0644 \
        "$raw/ERiC-$VERSION/Dokumentation/Datenarten/ElsterErklaerung/ESt/Beispiele/est_e10_$year.xml" \
        "$ctx/eric/samples/"
done
{
    echo "ERiC $VERSION, packed $(date -u +%FT%TZ) from $base"
    (cd "$ctx/eric" && find . -type f ! -name MANIFEST | LC_ALL=C sort | xargs sha256sum)
} > "$ctx/eric/MANIFEST"
chmod 0644 "$ctx/eric/MANIFEST"
printf 'FROM scratch\nCOPY eric /eric\n' > "$ctx/Dockerfile"

echo "eric-image: ERiC $VERSION, $(find "$ctx/eric" -type f | wc -l) files," \
    "$(du -sm "$ctx/eric" | cut -f1) MB"

tag_exists() {
    "$GCLOUD" artifacts docker images describe "$TAG" --project "$PROJECT" \
        --format='value(image_summary.digest)' > /dev/null 2>&1
}

case "$MODE" in
    --stage)
        mkdir -p "$STAGE_TO"
        rm -rf "$STAGE_TO/eric"
        cp -a "$ctx/eric" "$STAGE_TO/eric"
        echo "eric-image: staged in $STAGE_TO/eric (nothing built or pushed)"
        ;;
    --build | --push)
        docker build --platform linux/amd64 -t "$TAG" "$ctx"
        echo "eric-image: built $TAG"
        if [ "$MODE" = --push ]; then
            if tag_exists; then
                echo "eric-image: $TAG already exists; nothing was pushed" >&2
                exit 1
            fi
            "$GCLOUD" auth print-access-token \
                | docker login -u oauth2accesstoken --password-stdin "https://$REGISTRY" > /dev/null
            docker push "$TAG"
            docker logout "https://$REGISTRY" > /dev/null
            echo "eric-image: pushed $TAG"
        fi
        ;;
    --cloud-build)
        if tag_exists; then
            echo "eric-image: $TAG already exists; nothing was pushed" >&2
            exit 1
        fi
        "$GCLOUD" builds submit "$ctx" --project "$PROJECT" --region "$REGION" --tag "$TAG" \
            --quiet
        echo "eric-image: pushed $TAG"
        ;;
esac
echo "Set the repository variable ERIC_IMAGE=$TAG for publish-images-gcp.yml and backend.yml."
