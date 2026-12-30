#!/usr/bin/env bash
set -euo pipefail
repo_root="$(cd "$(dirname "$0")/.." && pwd)"
script="$repo_root/actions/setup-pnpm-node/resolve-version.sh"
fx="$(mktemp -d)"; trap 'rm -rf "$fx"' EXIT
fail=0
check() { # name expected actual
  if [[ "$2" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: want $2 got $3"; fail=1; fi
}
mkdir -p "$fx/a/frontend" "$fx/b/frontend" "$fx/c/frontend"
echo '{"packageManager":"pnpm@10.1.0+sha512.abc"}' > "$fx/a/package.json"
echo '{"packageManager":"pnpm@9.0.0"}' > "$fx/a/frontend/package.json"
echo '{"packageManager":"pnpm@9.2.0"}' > "$fx/b/frontend/package.json"
echo '{"name":"x"}' > "$fx/c/frontend/package.json"
check "root wins" 10.1.0 "$(cd "$fx/a" && "$script" 11.20.0 frontend)"
check "subdir pin, no root package.json" 9.2.0 "$(cd "$fx/b" && "$script" 11.20.0 frontend)"
check "default when none declared" 11.20.0 "$(cd "$fx/c" && "$script" 11.20.0 frontend)"
check "non-pnpm packageManager ignored" 11.20.0 "$(echo '{"packageManager":"yarn@4.0.0"}' > "$fx/c/frontend/package.json"; cd "$fx/c" && "$script" 11.20.0 frontend)"

# native-cache.sh: a private folder for SWC's native addon on self-hosted runners.
native="$(cd "$(dirname "$script")" && pwd)"
mkdir -p "$fx/base"; base="$(cd "$fx/base" && pwd -P)"
env -u SWC_NATIVE_BINDING_CACHE NATIVE_CACHE_BASE="$fx/base" GITHUB_ENV="$fx/env" "$native/native-cache.sh"
folder="$(sed -n 's/^SWC_NATIVE_BINDING_CACHE=//p' "$fx/env")"
check "native cache: one folder, by its real path" "1 $base" "$(wc -l < "$fx/env" | tr -d ' ') $(dirname "$folder")"
check "native cache: private folder" drwx------ "$(ls -ld "$folder" | cut -c1-10)"
: > "$fx/env"
SWC_NATIVE_BINDING_CACHE=/already/set GITHUB_ENV="$fx/env" "$native/native-cache.sh"
check "native cache: a folder that is set is kept" "" "$(cat "$fx/env")"
rc=0; env -u SWC_NATIVE_BINDING_CACHE NATIVE_CACHE_BASE="$fx/missing" GITHUB_ENV="$fx/env" "$native/native-cache.sh" 2>/dev/null || rc=$?
check "native cache: a failure stops the job and sets nothing" "1 " "$rc $(cat "$fx/env")"
check "native cache: /var/tmp unless told otherwise" 1 "$(grep -cF '${NATIVE_CACHE_BASE:-/var/tmp}' "$native/native-cache.sh")"
check "native cache: the step, before the install" "$(cat <<'STEP'
    - name: Private cache for native addons
      if: ${{ runner.environment == 'self-hosted' && runner.os != 'Windows' }}
      shell: bash
      run: '"$GITHUB_ACTION_PATH/native-cache.sh"'

    - name: Install dependencies
STEP
)" "$(sed -n '/name: Private cache for native addons/,/name: Install dependencies/p' "$native/action.yml")"

exit $fail
