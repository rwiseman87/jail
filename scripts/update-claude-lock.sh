#!/usr/bin/env bash
# Pin a Claude Code release: write its version and the sha256 of its Linux
# binaries (from the release's manifest.json) to the image build context.
# `jail build` downloads the binary, verifies manifest.json's GPG signature
# against the pinned Anthropic key, and checks the binary against this file.
#
# Usage: scripts/update-claude-lock.sh [VERSION]    (default: the stable channel)
set -euo pipefail

readonly BASE="https://downloads.claude.ai/claude-code-releases"

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
readonly lock_file="${script_dir}/../src/jail/image/claude-code.json"

version="${1:-}"
if [[ -z "${version}" ]]; then
  version=$(curl -fsSL "${BASE}/stable")
fi
if [[ ! "${version}" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "invalid Claude Code version: ${version}" >&2
  exit 1
fi

manifest=$(curl -fsSL "${BASE}/${version}/manifest.json")
lock=$(jq -e --arg v "${version}" '
  def sha($p): .platforms[$p].checksum
    | if type == "string" and test("^[0-9a-f]{64}$") then . else error("bad checksum for " + $p) end;
  if .version != $v then error("manifest is for " + (.version | tostring)) else . end
  | {version: $v, sha256: {"linux-arm64": sha("linux-arm64"), "linux-x64": sha("linux-x64")}}
' <<<"${manifest}") || {
  echo "manifest.json for ${version} is not usable" >&2
  exit 1
}

# Write next to the target, then rename, so a failure never leaves a partial file.
tmp=$(mktemp "${lock_file}.XXXXXX")
trap 'rm -f "${tmp}"' EXIT
printf '%s\n' "${lock}" >"${tmp}"
mv "${tmp}" "${lock_file}"
echo "pinned Claude Code ${version}; run \`jail build\` to rebuild the image"
