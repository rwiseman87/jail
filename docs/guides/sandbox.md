# Inside the sandbox

What the agents find in the container, and how to adjust it: tools, Python, extra packages and rebuilds. Read this when a command the agent needs is missing or behaves differently than on the host.

- [What's in the image](#whats-in-the-image)
- [Open a shell](#open-a-shell)
- [Python and uv](#python-and-uv)
- [Add Debian packages](#add-debian-packages)
- [Rebuild the image](#rebuild-the-image)
- [Settings jail fixes in Claude Code](#settings-jail-fixes-in-claude-code)
- [Git](#git)

## What's in the image

The image is Debian (trixie) with:

- `pi` and `claude`, pinned to the versions in the repo's lockfiles
- Node, which pi needs to run, but no `npm` or `npx`
- `uv` and `uvx`, but no system Python
- `bash`, `curl`, `git`, `jq`, `less`, `ripgrep`, `fd` and `procps`

The container runs as your user id, with no `sudo`. Its root filesystem is read-only, so nothing can be installed with `apt` while it runs. `/tmp` is a 1 GB scratch space that's emptied when the container exits.

Neither agent can update itself. To get a newer version, update its lockfile and rebuild. See [updating the agents](../development.md#update-the-agents).

## Open a shell

```sh
jail shell
jail shell -P work --mount ~/datasets:ro
```

`jail shell` opens bash in the same sandbox the agents get. It never asks questions. It forwards every agent's `pass_env` list, so you can start `pi` or `claude` by hand.

An agent started by hand doesn't get jail's model discovery or the context bundle in its system prompt. Use `jail pi` or `jail claude` for normal work.

## Python and uv

uv downloads the Python version a project needs the first time it runs.

```sh
uv sync            # inside the sandbox, in a Python repo
uv run pytest
```

- **Separate virtual environments.** Inside the sandbox, uv creates a project's environment in `.venv-jail` instead of `.venv`. The Linux environment never replaces the `.venv` you use on the host. Add `.venv-jail/` to your global gitignore.
- **Kept between runs.** Managed Pythons, the uv cache and `uv tool install` packages live on a Docker volume for each project, mounted at `/opt/uv`. Later runs reuse them.
- **Why a volume.** The project home is on the host's case-insensitive filesystem. uv's Python downloads contain files whose names differ only by case, so they would break there.

`jail project delete NAME --purge-state` removes the volume.

## Add Debian packages

Add packages to `extra_packages` with `jail config edit`, then rebuild:

```toml
[image_build]
extra_packages = ["make", "postgresql-client"]
```

```sh
jail build
```

jail validates the package names before the build. Until you rebuild, launches refuse to start and tell you to run `jail build`.

## Rebuild the image

```sh
jail build           # after changing extra_packages or the lockfiles
jail build --pull    # also pull the pinned base images again
```

The base images are pinned by digest, but Debian packages install at their current versions. Rebuild with `--pull` now and then to pick up Debian security updates.

The image is built for your user id and group id. It contains both agents.

## Settings jail fixes in Claude Code

Every Claude Code run gets these managed settings, whatever its endpoint:

| Setting | Effect |
|---|---|
| `CLAUDE_CODE_ENABLE_TELEMETRY=0` | No telemetry. |
| `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` | No nonessential traffic, including feature-flag fetches. |
| `CLAUDE_CODE_ATTRIBUTION_HEADER=0` | No attribution block in the system prompt. |

Managed settings override every other settings file. Neither an endpoint's settings nor `~/.claude/settings.json` in the project home can change them.

Because feature flags aren't fetched, Claude Code features that need them, such as Remote Control, don't work in the sandbox.

## Git

jail never runs git and never changes anything under `.git`. The agents, though, can run git like any other command in a work dir. They can commit, push with any credentials they can reach, and write to `.git/hooks` and `.git/config`.

- Mount a repo read-only when a task only needs to read it.
- After a session, review `git status`, `git diff`, `.git/hooks` and `.git/config` on the host before you run anything from the repo.

See [security](../security.md) for the reasons.
