#!/usr/bin/env bash
# Fetch pi's official per-release package.json and package-lock.json (the same
# artifacts pi's own install.sh uses) into the image build context.
#
# Usage: scripts/update-pi-lock.sh [VERSION]    (default: latest release)
set -euo pipefail

readonly API_BASE="https://pi.dev/api/installer/releases"
readonly PI_PACKAGE="@earendil-works/pi-coding-agent"

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
readonly image_dir="${script_dir}/../src/jail/image"

version="${1:-}"
if [[ -z "${version}" ]]; then
  version=$(curl -fsSL "${API_BASE}/latest" | jq -r '.version')
fi
if [[ ! "${version}" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "invalid pi version: ${version}" >&2
  exit 1
fi

# Stage inside the build context dir so a failed download never replaces the
# committed files.
staging=$(mktemp -d "${image_dir}/.staging.XXXXXX")
trap 'rm -rf "${staging}"' EXIT

curl -fsSL "${API_BASE}/${version}/package.json" -o "${staging}/package.json"
curl -fsSL "${API_BASE}/${version}/package-lock.json" -o "${staging}/package-lock.json"

# Same checks as install.sh's validate_managed_install_artifacts.
jq -e --arg pkg "${PI_PACKAGE}" --arg v "${version}" \
  '.version == $v and .dependencies[$pkg] == $v' \
  "${staging}/package.json" >/dev/null || {
  echo "package.json does not describe ${PI_PACKAGE}@${version}" >&2
  exit 1
}
jq -e --arg pkg "${PI_PACKAGE}" --arg v "${version}" \
  '.lockfileVersion == 3
   and .version == $v
   and .packages[""].version == $v
   and .packages[""].dependencies[$pkg] == $v
   and .packages["node_modules/" + $pkg].version == $v' \
  "${staging}/package-lock.json" >/dev/null || {
  echo "package-lock.json does not pin ${PI_PACKAGE}@${version}" >&2
  exit 1
}

mv "${staging}/package.json" "${image_dir}/package.json"
mv "${staging}/package-lock.json" "${image_dir}/package-lock.json"
echo "pinned ${PI_PACKAGE}@${version}; run \`jail build\` to rebuild the image"
