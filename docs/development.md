# Development

How to work on jail itself: set up, run the checks, find your way around the code, add an agent, update pinned versions, and write docs.

- [Set up](#set-up)
- [Run the checks](#run-the-checks)
- [Code layout](#code-layout)
- [How the pieces fit](#how-the-pieces-fit)
- [Add an agent](#add-an-agent)
- [Update the agents](#update-the-agents)
- [Write docs](#write-docs)

## Set up

```sh
uv sync
uv run pre-commit install
uv tool install --editable .      # the `jail` command, pointing at this checkout
export JAIL_HOME="$PWD/.jail-dev" # keep manual testing away from your real config
```

`.jail-dev/` is gitignored. With `JAIL_HOME` set, `jail init` writes a fresh config there.

The editable install means the `jail` command runs this checkout, including the image files under `src/jail/image/`. jail refuses to mount the checkout, so an agent can't edit the code that launches it.

## Run the checks

```sh
uv run ruff format --check && uv run ruff check && uv run mypy
uv run pytest                     # unit tests
uv run pytest -m docker           # integration tests; needs Docker Desktop running
```

The pre-commit hooks run ruff, mypy, shellcheck, gitleaks and file hygiene checks on each commit.

The integration tests build `jail:integration`. They run one fake server on a random port that serves pi's OpenAI-style API, Claude Code's Anthropic Messages API and an MCP server. They keep their files in `.jail-scratch/`, remove their Docker volume afterwards, and never run git or contact a real model server.

## Code layout

| Path | Contents |
|---|---|
| `src/jail/cli/` | The commands. `launch.py` holds the agent commands, `run` and `shell`. The rest are grouped by topic: `manage.py`, `endpoints.py`, `mcp.py`, `context.py`, `sessions.py`, `observability.py`, `skills.py`, `doctor.py`, `console.py`. |
| `src/jail/ops/` | Operations shared by the CLI and the console. Each returns what to tell the user. Nothing here imports `jail.cli`. |
| `src/jail/agents/` | One module per agent (`pi.py`, `claude.py`) implementing `AgentSpec` from `base.py`. `REGISTRY` in `__init__.py` lists them. |
| `src/jail/console/` | The web console: state snapshot, actions built on `jail.ops`, terminals, build and doctor jobs, the loopback HTTP server, and the no-build frontend in `assets/`. |
| `src/jail/image/` | The Dockerfile, the agents' lockfiles, Claude Code's managed settings, and in-image model discovery: `pi-discover-models.ts` (a pi extension) and `jail-claude` (Claude Code's launcher). |
| `src/jail/config.py` | The config schema and comment-preserving edits. |
| `src/jail/mcp.py` | The agent-neutral MCP definition, merging shared and project servers, and leaving out servers with unset keys. |
| `src/jail/mounts.py` | Mount validation and the denylist. |
| `src/jail/docker.py` | The `docker run` and `docker build` command lines, and image checks. |
| `src/jail/paths.py` | Where everything lives. The only module that reads environment variables. |
| `src/jail/context.py`, `sessions.py`, `runs.py` | Briefs and notes, sessions, run records. |
| `src/jail/interactive.py` | The launcher's questions. |
| `scripts/` | Scripts that update the agents' pinned versions. |

## How the pieces fit

- **The CLI and the console share one implementation.** Both call `jail.ops`. A change there shows up in both.
- **Generic code never names an agent.** Launching, doctor, the project wizard, MCP files and skills loop over `jail.agents.REGISTRY`. Everything specific to pi or Claude Code lives in its module.
- **Secrets never pass through jail's files.** A `RunPlan` (in `docker.py`) holds variable names, never values. Docker reads the values from its own environment.
- **Generated files are rewritten on every launch.** An agent's MCP file, endpoint settings and the context bundle are written inside the project lock, just before `docker run`.

## Add an agent

Each agent lives in one module, and generic code loops over the registry. To add one:

1. **Image.** Add a build stage to `src/jail/image/Dockerfile` that installs a pinned, verified build at `/usr/local/bin/<name>` and turns off self-updating. Add its lockfile, and an update script under `scripts/`.
2. **Agent module.** Write `src/jail/agents/<name>.py` with an `AgentSpec` subclass. It defines:
   - where the agent reads config under `HOME`
   - how to write the MCP definition in the agent's format (`write_mcp`)
   - how to turn jail's endpoints into what the agent reads (`write_endpoints`), and `switches_endpoints` if it can change endpoints while it runs
   - where sessions live and how to resume one
   - which skills directory to link to `~/.agents/skills`
   - its command line and its `doctor` checks

   If the agent can't discover models from an endpoint itself, ship a small discovery step in the image, as pi and Claude Code do. Users should never have to type model ids.
3. **Static registration points**, needed for typing:
   - the name in `config.Agent` and `config.AGENTS`, and an `AgentSettings` field on `config.Project`
   - a passthrough field on `mcp.Server`, and an entry in `mcp.MCP_TRANSPORTS`
   - the spec in `agents.REGISTRY`
   - its host config directories in `mounts.SENSITIVE_HOME_PATHS`
4. **Tests.** Add its cases to `tests/test_agents.py`, and a fake-server API for it in `tests/test_integration.py`.

`test_agent_is_registered_everywhere` in `tests/test_agents.py` fails with the name of any registration point you missed.

## Update the agents

Each agent is pinned. Launches refuse to start when the image is older than the Dockerfile or lockfiles.

**pi:** fetch the official lockfile for a release, then rebuild:

```sh
scripts/update-pi-lock.sh 1.13.0     # no argument: the latest release
jail build
```

**Claude Code:** pin a release's version and Linux checksums, then rebuild. The build checks the release manifest's GPG signature against Anthropic's pinned key, and the downloaded binary against the pinned checksum.

```sh
scripts/update-claude-lock.sh 2.1.358   # no argument: the stable channel
jail build
```

**Node, Debian or uv:** update the version and `sha256` digest in `src/jail/image/Dockerfile`, then run `jail build`.

## Write docs

The docs are plain Markdown, rendered by GitHub:

| Page | Holds |
|---|---|
| `README.md` | What jail is, the quick start, and the documentation map. |
| `docs/concepts.md` | The ideas every other page assumes. |
| `docs/guides/` | Task-oriented pages, one per area. |
| `docs/reference/` | Complete lookups: config fields, commands, files. |
| `docs/troubleshooting.md` | Error messages and their fixes. |
| `docs/security.md` | The threat model and every security control. |

`tests/test_docs.py` checks that every relative link and anchor resolves, that every command appears in `docs/reference/commands.md`, and that every config and MCP field appears in `docs/reference/config.md`.

Follow these rules when you write:

1. **Open each page with one or two sentences** on what it covers and when you need it.
2. **Lead guides with the command, then explain.** Write headings as tasks: "Add an MCP server that needs a token", not "MCP authentication".
3. **One idea per sentence.** Aim for 25 words or fewer. Use the active voice, with "you" or "jail" as the subject. Give a reason in its own sentence, not in a trailing clause.
4. **Use tables only for lookups:** fields, commands, files, errors. Explain in prose or lists.
5. **Give each fact one home.** Other pages link to it. Security controls live only in `security.md`. When a fact changes, update its home, and the link targets stay correct.
6. **Use the same terms everywhere:**
   - **agent**: pi or Claude Code
   - **host**: your machine
   - **sandbox**: the concept; **container**: when Docker details matter
   - **project home**, **work dir**, **reference dir**, **endpoint**, **shared**
7. **Use the same example names:** project `work`, repo `~/code/api`, endpoint `local`.
8. **Keep diagrams few and plain.** Mermaid flowcharts only, without styling. No emojis.
9. **Check every claim** against the code or `jail COMMAND --help` before you commit. When you change a command, an option, a config field or an error message, update the page that owns it.
