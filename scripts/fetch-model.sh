#!/bin/sh
# Download and SHA-256 verify the pinned mili-tts v0.3.1 assets.
#
# Usage: scripts/fetch-model.sh [output-dir]
#
# Environment:
#   MILI_VOICES        comma-separated voices to fetch (default suqing,linxi,luchuan)
#   MODEL_ENDPOINT     Hugging Face endpoint or compatible mirror
#
# Only POSIX sh plus curl and a SHA-256 tool (sha256sum or shasum) are needed, so
# the same script runs in the Docker build stage and on a development host.
set -eu

REPOSITORY="kevinzhow/mili-tts"
REVISION="0ec52ade9702862e980d4bb3e08169532c56e899"

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
list="$here/../model-files.sha256"
endpoint=${MODEL_ENDPOINT:-https://huggingface.co}
voices=${MILI_VOICES:-suqing,linxi,luchuan}
output=${1:-"$here/../.cache/model"}

if [ ! -f "$list" ]; then
    echo "missing manifest: $list" >&2
    exit 1
fi

hash_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | cut -d' ' -f1
    else
        shasum -a 256 "$1" | cut -d' ' -f1
    fi
}

mkdir -p "$output"
selection="$output/.selection"
wanted=$(printf '%s' "$voices" | tr ',' ' ')

# Keep the common files plus the requested voices; nothing else is downloaded.
awk -v wanted="$wanted" '
    BEGIN { n = split(wanted, parts, " "); for (i = 1; i <= n; i++) keep[parts[i]] = 1 }
    /^[[:space:]]*(#|$)/ { next }
    { if ($3 == "common" || ($3 in keep)) print $1, $2 }
' "$list" > "$selection"

if [ ! -s "$selection" ]; then
    echo "no files selected for MILI_VOICES=$voices" >&2
    exit 1
fi

verified=0
downloaded=0
while read -r expected path; do
    destination="$output/$path"
    if [ -f "$destination" ] && [ "$(hash_of "$destination")" = "$expected" ]; then
        verified=$((verified + 1))
        continue
    fi
    mkdir -p "$(dirname -- "$destination")"
    rm -f "$destination"
    curl -fsSL --retry 3 --max-time 300 \
        "$endpoint/$REPOSITORY/resolve/$REVISION/$path" -o "$destination"
    actual=$(hash_of "$destination")
    if [ "$actual" != "$expected" ]; then
        rm -f "$destination"
        echo "SHA-256 mismatch for $path: got $actual, expected $expected" >&2
        exit 1
    fi
    downloaded=$((downloaded + 1))
    echo "downloaded $path"
done < "$selection"

rm -f "$selection"
echo "model assets ready in $output: $((verified + downloaded)) files verified ($verified cached), $downloaded downloaded"
