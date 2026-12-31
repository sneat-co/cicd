#!/usr/bin/env bash
# Offline tests for actions/setup-gcloud: a fake curl serves a small archive.
set -euo pipefail
script="$(cd "$(dirname "$0")/.." && pwd)/actions/setup-gcloud/setup-gcloud.sh"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fail() { echo "FAIL: $1" >&2; cat "$work/out" >&2; exit 1; }

mkdir -p "$work/bin" "$work/src/google-cloud-sdk/bin"
printf '#!/bin/sh\necho fake gcloud\n' > "$work/src/google-cloud-sdk/bin/gcloud"
chmod +x "$work/src/google-cloud-sdk/bin/gcloud"
tar -czf "$work/good.tar.gz" -C "$work/src" google-cloud-sdk
for tool in bash env mkdir tar gzip rm cat; do ln -s "$(command -v "$tool")" "$work/bin/$tool"; done
cat > "$work/bin/curl" <<'FAKE'
#!/usr/bin/env bash
[ -z "${FAKE_CURL_FAIL:-}" ] || exit 22
while [ "$1" != -o ]; do shift; done
cat "$FAKE_ARCHIVE" > "$2"
FAKE
# macOS sha256sum knows only -c; the real tool still does the comparing.
cat > "$work/bin/sha256sum" <<FAKE
#!/usr/bin/env bash
[ "\$*" = "--check --quiet" ] || exit 64
exec "$(command -v sha256sum)" -c -
FAKE
# shellcheck disable=SC2016
printf '#!/usr/bin/env bash\n[ "$1" = -s ] && echo "${FAKE_OS:-Linux}" || echo x86_64\n' > "$work/bin/uname"
chmod +x "$work/bin/curl" "$work/bin/uname" "$work/bin/sha256sum"

good="$(sha256sum "$work/good.tar.gz" | cut -d' ' -f1)"
sed "s/^sha256=.*/sha256=$good/" "$script" > "$work/pinned.sh"
run() { # run <script> [VAR=value ...]; fresh temp folder and PATH file each time
  local file="$1"; shift
  rm -rf "$work/rt"; mkdir "$work/rt"; : > "$work/path"
  env -i PATH="$work/bin" RUNNER_TEMP="$work/rt" GITHUB_PATH="$work/path" FAKE_ARCHIVE="$work/good.tar.gz" "$@" \
    bash "$file" > "$work/out" 2>&1
}

run "$work/pinned.sh" || fail "a matching archive installs"
grep -q '/google-cloud-sdk/bin$' "$work/path" || fail "gcloud is put on PATH"
grep -q 'fake gcloud' "$work/out" || fail "the installed gcloud runs"
if run "$script"; then fail "a wrong checksum must stop"; fi
[ ! -s "$work/path" ] && [ -z "$(find "$work/rt" -name google-cloud-sdk)" ] || fail "a wrong checksum must install nothing"
if run "$work/pinned.sh" FAKE_CURL_FAIL=1; then fail "a failed download must stop"; fi
[ ! -s "$work/path" ] || fail "a failed download must not change PATH"
if run "$work/pinned.sh" FAKE_OS=Darwin; then fail "an unsupported system must stop"; fi
ln -s /bin/echo "$work/bin/gcloud"
run "$work/pinned.sh" FAKE_CURL_FAIL=1 || fail "an existing gcloud is kept"
[ ! -s "$work/path" ] || fail "an existing gcloud leaves PATH alone"
echo "setup-gcloud: ok"
