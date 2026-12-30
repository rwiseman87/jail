# jail sandbox image: pi and Claude Code.
#
# Stage 1 installs pi from its official release lockfile (see
# scripts/update-pi-lock.sh). Stage 2 downloads Claude Code's native binary
# pinned by claude-code.json (see scripts/update-claude-lock.sh). Stage 3 is
# plain Debian with only the node binary, the installed pi tree and the
# claude binary copied in: no npm, npx or corepack.
# Debian trixie's own nodejs (20.x) is below pi's >=22.19 requirement.

FROM node:26.15.1-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS build

WORKDIR /opt/pi
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --omit=dev --include=optional \
 && npm cache clean --force


FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS claude

ARG TARGETARCH
# Anthropic's Claude Code release signing key
# (https://downloads.claude.ai/keys/claude-code.asc).
ARG CLAUDE_KEY_FINGERPRINT=31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl gnupg jq \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /claude
COPY claude-code.json ./
# 1. The manifest must carry a valid signature from the pinned key. grep reads
#    all of gpg's output (no -q), so gpg never dies writing to a closed pipe.
# 2. The signed manifest and claude-code.json must agree on the checksum.
# 3. The downloaded binary must match that checksum.
RUN case "${TARGETARCH}" in \
      amd64) platform=linux-x64 ;; \
      arm64) platform=linux-arm64 ;; \
      *) echo "unsupported architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    version=$(jq -er .version claude-code.json); \
    sha=$(jq -er --arg p "${platform}" '.sha256[$p]' claude-code.json); \
    base="https://downloads.claude.ai/claude-code-releases/${version}"; \
    export GNUPGHOME=/claude/gnupg; \
    install -d -m 700 "${GNUPGHOME}"; \
    curl -fsSL https://downloads.claude.ai/keys/claude-code.asc | gpg --batch --quiet --import; \
    curl -fsSL "${base}/manifest.json" -o manifest.json; \
    curl -fsSL "${base}/manifest.json.sig" -o manifest.json.sig; \
    gpg --batch --status-fd 1 --verify manifest.json.sig manifest.json 2>/dev/null \
      | grep -E "^\[GNUPG:\] VALIDSIG .* ${CLAUDE_KEY_FINGERPRINT}\$" >/dev/null \
      || { echo "manifest.json for ${version} is not signed by key ${CLAUDE_KEY_FINGERPRINT}" >&2; exit 1; }; \
    jq -e --arg v "${version}" --arg p "${platform}" --arg sha "${sha}" \
      '.version == $v and .platforms[$p].checksum == $sha' manifest.json >/dev/null \
      || { echo "claude-code.json disagrees with the signed manifest for ${version} ${platform}" >&2; exit 1; }; \
    curl -fsSL "${base}/${platform}/claude" -o claude; \
    echo "${sha}  claude" | sha256sum -c --quiet - \
      || { echo "the downloaded claude binary does not match claude-code.json" >&2; exit 1; }; \
    chmod 755 claude


FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979

ARG UID=1000
ARG GID=1000
# Space-separated Debian package names, validated by jail before the build.
ARG EXTRA_PACKAGES=""

# libatomic1, libgcc-s1 and libstdc++6 are the official node binary's
# non-glibc shared-library dependencies (from `ldd` in the build image).
# EXTRA_PACKAGES is intentionally unquoted so it splits into package names.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      bash ca-certificates curl fd-find git jq less libatomic1 libgcc-s1 libstdc++6 \
      procps ripgrep \
      ${EXTRA_PACKAGES} \
 && rm -rf /var/lib/apt/lists/* \
 && ln -s /usr/bin/fdfind /usr/local/bin/fd

COPY --from=build /usr/local/bin/node /usr/local/bin/node
COPY --from=build /opt/pi /opt/pi
COPY --from=claude /claude/claude /usr/local/bin/claude
# jail's model discovery: a pi extension and the Claude Code launcher.
# Root-owned on the read-only root filesystem, so the agents cannot change them.
COPY pi-discover-models.ts /opt/jail/pi-discover-models.ts
COPY --chmod=755 jail-claude /usr/local/bin/jail-claude
# uv 0.14.0 manages Python versions and packages; there is no system Python.
COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /uvx /usr/local/bin/

# --non-unique: the host gid (20 on macOS) already exists in Debian as "dialout".
# /opt/uv is the mount point for the per-project uv volume; Docker seeds a new
# volume with this dir's ownership, so it starts out writable by the jail user.
RUN ln -s /opt/pi/node_modules/.bin/pi /usr/local/bin/pi \
 && groupadd --non-unique --gid "${GID}" jail \
 && useradd --non-unique --uid "${UID}" --gid "${GID}" \
      --home-dir /home/jail --create-home --shell /bin/bash jail \
 && install -d -o jail -g "${GID}" /opt/uv \
 && install -d -m 0755 /etc/claude-code

# Claude Code's managed settings: no telemetry or nonessential traffic, and no
# attribution block in the system prompt. Managed `env` overrides every other
# settings file, so neither an endpoint's settings nor the agent's own
# ~/.claude/settings.json can turn these back on. The jail user must be able to
# read it: Claude Code skips a managed settings file it is denied access to.
# The dir is made above because COPY --chmod would give a dir it creates 644.
COPY --chmod=644 claude-managed-settings.json /etc/claude-code/managed-settings.json

ENV PI_SELF_UPDATE_COMMAND="echo 'pi is pinned by jail; update the lockfile and run: jail build'"
# Claude Code is pinned by claude-code.json and lives on the read-only root
# filesystem; never let it download or switch versions.
ENV DISABLE_UPDATES=1 \
    DISABLE_AUTOUPDATER=1

# All uv state (managed Pythons, cache, `uv tool` installs and their bin dir)
# lives on the per-project named volume at /opt/uv. It persists across runs and
# is case-sensitive; the APFS-backed project home is not, which breaks the
# managed Python archives.
# UV_PROJECT_ENVIRONMENT is relative, so uv resolves it per Python project root:
# the sandbox uses <python-project>/.venv-jail and never touches the host's .venv.
# UV_LINK_MODE=copy: the cache and project venvs are on different filesystems,
# so hardlinks would fail.
ENV UV_MANAGED_PYTHON=1 \
    UV_PYTHON_INSTALL_DIR=/opt/uv/python \
    UV_PYTHON_BIN_DIR=/opt/uv/bin \
    UV_CACHE_DIR=/opt/uv/cache \
    UV_TOOL_DIR=/opt/uv/tools \
    UV_TOOL_BIN_DIR=/opt/uv/bin \
    UV_PROJECT_ENVIRONMENT=.venv-jail \
    UV_LINK_MODE=copy \
    PATH=/opt/uv/bin:${PATH}

USER jail
WORKDIR /home/jail
RUN pi --version && jail-claude --version && uv --version

CMD ["pi"]
