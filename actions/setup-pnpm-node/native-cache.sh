#!/usr/bin/env bash
# SWC (used by Nx, Vite and others) unpacks its native addon into a cache folder
# and refuses one with a parent that other users may write to. On self-hosted
# runners the home, work and temp folders are often open like that, and every
# load then fails with "Failed to load native binding". /var/tmp is owned by root
# and sticky, which SWC accepts; mktemp makes the folder private (0700).
set -euo pipefail
[ -z "${SWC_NATIVE_BINDING_CACHE:-}" ] || exit 0
echo "SWC_NATIVE_BINDING_CACHE=$(mktemp -d /var/tmp/swc-native.XXXXXX)" >> "$GITHUB_ENV"
