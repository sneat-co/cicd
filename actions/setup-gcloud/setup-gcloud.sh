#!/usr/bin/env bash
# Install the pinned Google Cloud CLI into the job's private temp folder, unless
# the machine already has gcloud. To update, change both lines below together.
set -euo pipefail
version=596.0.2
sha256=afa23b16c3c9fafd20eaab4b538d945584d8d5696adcd4a4183f0cc878ca974b

if command -v gcloud >/dev/null; then
  echo "gcloud is already installed: $(command -v gcloud)"
  exit 0
fi
if [ "$(uname -s)-$(uname -m)" != Linux-x86_64 ]; then
  echo "::error::setup-gcloud supports only Linux x86_64"
  exit 1
fi
dir="$RUNNER_TEMP/gcloud-$version"
mkdir -p "$dir"
archive="$dir/gcloud.tar.gz"
curl -fsSL --retry 3 --retry-all-errors --connect-timeout 20 --max-time 300 -o "$archive" \
  "https://dl.google.com/dl/cloudsdk/channels/rapid/downloads/google-cloud-cli-${version}-linux-x86_64.tar.gz"
echo "$sha256  $archive" | sha256sum --check --quiet
tar -xzf "$archive" -C "$dir"
rm -f "$archive"
"$dir/google-cloud-sdk/bin/gcloud" version
# docker-credential-gcloud, used by `gcloud auth configure-docker`, is here too.
echo "$dir/google-cloud-sdk/bin" >> "$GITHUB_PATH"
