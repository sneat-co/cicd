#!/usr/bin/env bash
# SWC (used by Nx, Vite and others) unpacks its native addon into a cache folder
# and refuses one with a parent that other users may write to, unless that parent
# is root's and sticky. On self-hosted runners the home, work and temp folders are
# often open to all, and every load then fails with "Failed to load native
# binding". /var/tmp is root's and sticky; mktemp makes the folder private (0700).
set -euo pipefail
[ -z "${SWC_NATIVE_BINDING_CACHE:-}" ] || exit 0
base="$(cd "${NATIVE_CACHE_BASE:-/var/tmp}" && pwd -P)" # the real path: on macOS /var is a link
folder="$(mktemp -d "$base/swc-native.XXXXXX")"
printf 'SWC_NATIVE_BINDING_CACHE=%s\n' "$folder" >> "$GITHUB_ENV"
