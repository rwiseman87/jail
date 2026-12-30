# jail

**J**ust **A**nother **I**solated **L**inux. Run the [pi coding agent](https://pi.dev) or [Claude Code](https://code.claude.com) in a hardened Docker container that can only see the host directories you choose.

- **Two agents, one sandbox.** `jail pi` and `jail claude` start either agent in the same container setup and project, with the same mounts, keys, MCP servers and skills.
- **Scoped mounts.** The agent sees the directory you start it in, plus the work dirs (read/write) and reference dirs (read-only) you configure. Nothing else on the host is visible.
- **One endpoint list for both agents.** You define a model server once; pi gets it as a provider and Claude Code as its API endpoint. Each project picks which one each agent uses, or the agent's own sign-in.
- **Model discovery.** You give jail an endpoint, not model ids: both agents use whatever model the server has loaded, and switch when you load another one.
- **Any model endpoint.** Inference servers on your Mac (Unsloth Studio, llama.cpp, LM Studio), third-party APIs, and each agent's own providers, including your Claude account.
- **One MCP list for every project and both agents.** You define MCP servers once; every project gets them, and jail converts them into each agent's format on every launch. A project can add servers of its own.
- **One skills dir.** Every project and both agents load the same skills, read-only.
- **Non-root and locked down.** The container runs as your uid with all capabilities dropped, no privilege escalation, and a read-only root filesystem.
- **Keys stay in your environment.** jail forwards the variables you name, by name, to the agent that needs them. Values never appear on a command line or in a file jail writes.
- **jail never touches git.** It does not look for repositories in your mounts, change anything under `.git`, or run git.
- **uv for Python.** The sandbox has no system Python; uv manages Python versions and packages.

Requirements: macOS with Docker Desktop, and [uv](https://docs.astral.sh/uv/).

See [docs/threat-model.md](docs/threat-model.md) for what the sandbox does and does not protect.

## Contents

- [Install](#install)
- [Quick start](#quick-start)
- [The launcher](#the-launcher)
- [Concepts](#concepts)
- [Configuration](#configuration)
- [Endpoints](#endpoints)
- [MCP servers](#mcp-servers)
- [Skills](#skills)
- [Project context](#project-context)
- [Sessions](#sessions)
- [Runs and observability](#runs-and-observability)
- [Web console](#web-console)
- [Python and uv in the sandbox](#python-and-uv-in-the-sandbox)
- [Commands](#commands)
- [Files and state](#files-and-state)
- [Upgrading](#upgrading)
- [Development](#development)
- [Troubleshooting](#troubleshooting)

## Install

```sh
uv tool install --editable /path/to/project-forge
jail --help
```

`--editable` keeps the installed command pointing at this checkout, including the image build files under `src/jail/image/`.

## Quick start

1. Put the key in your shell environment (for example in `~/.zshrc`). The starter endpoint uses `UNSLOTH_API_KEY`:

   ```sh
   export UNSLOTH_API_KEY=sk-unsloth-...
   ```

2. Start the launcher in a repo. The first time, it offers to create the config:

   ```sh
   cd ~/code/my-repo
   jail
   ```

3. Build the image (once, and after upgrades). It is built for your uid/gid and contains both agents:

   ```sh
   jail build
   ```

4. Load a model in Unsloth Studio, then start an agent. The starter endpoint, `custom`, points at Studio on port 8888; both agents use whichever model it has loaded, so there are no model ids to fill in:

   ```sh
   jail pi
   jail claude --endpoint custom     # Claude Code on Unsloth Studio
   jail claude                       # Claude Code on your Claude account; /login on first use
   ```

`jail doctor` checks the whole setup. From inside a sandbox container, it asks each endpoint which models it serves.

## The launcher

`jail pi` and `jail claude` start that agent. `jail` and `jail run` start the config's `default_agent` (pi unless you change it). In a terminal, each asks a few questions; Enter accepts the highlighted default each time.

1. **Project.** Pick one; the default project is preselected. Or pick "Create a new project" (see below).
2. **Start directory** (only if no mount of the project covers it): mount it read/write for this run (default), read-only for this run, add it to the project as a work dir, or start in the project's first mount without mounting it.
3. **Session** (only if the agent has sessions for this directory in this project): start a new session (default), continue the most recent one, or pick an earlier one in the agent's session picker.

Questions are skipped when they're already answered: `-P NAME` (or `JAIL_PROJECT`) skips the project question, and agent arguments after `--` skip the session question. Without a terminal (scripts, pipes), nothing is asked and the defaults apply.

### Creating a project

"Create a new project" in the launcher, or `jail project create [NAME]` in a terminal, asks for:

1. **Name:** lowercase letters, digits, dashes and underscores, up to 40 characters. A name given as `jail project create NAME` is checked before any other question.
2. **Directories**, one at a time, each with its access: read/write (work dir) or read-only (reference dir). Press Enter on an empty line to finish. The denylist applies.
3. **Endpoints:** copy each agent's endpoint and the `pass_env` lists from an existing project (default: the default project), or start fresh with each agent's own sign-in.

The new project gets the shared [endpoints](#endpoints), [MCP servers](#mcp-servers) and [skills](#skills) like every other project. Sign-ins (pi's `mcp-auth.json` and `/login`, Claude Code's credentials) are not copied; each project signs in on its own. Without a terminal, `jail project create NAME` makes a project where each agent uses its own sign-in; pi can still pick any endpoint with `/model`.

## Concepts

### Projects

A project is a named sandbox setup: its mounts, the environment variables it forwards, any MCP servers of its own, and its own state for both agents (models and endpoints, sessions, settings, sign-ins, uv cache). The shared MCP servers and skills are the same in every project. Choose one with `-P NAME`, the `JAIL_PROJECT` environment variable, or `default_project` in the config, in that order.

### Start directory, work and reference dirs

- **Start directory:** the agent starts in the directory you run jail from (or `--workdir`). If no configured mount covers it, the launcher asks how to handle it; without a terminal, jail mounts it read/write for that run only.
- **Work dirs:** mounted read/write on every run of the project. Add with `jail mount add PATH`.
- **Reference dirs:** mounted read-only on every run. Add with `jail mount add PATH --ro`.
- **One run only:** `jail pi --mount PATH` or `--mount PATH:ro` (the same for `claude`, `run` and `shell`).

A configured mount that covers the start directory wins, so starting inside a reference dir keeps it read-only.

Every dir is mounted at the same absolute path inside the container as on your Mac. Paths in the agent's output match your host paths, and sessions (keyed by directory) line up so `jail pi -- -c` or `jail claude -- -c` continues where you left off.

jail refuses to mount your home dir, `/`, or anything that overlaps sensitive locations such as `~/.ssh`, `~/.aws`, `~/.config`, `~/.docker`, `~/.pi`, `~/.claude`, `~/.claude.json`, `~/Library`, shell startup files, or the jail config dir itself. That includes the start directory: `jail pi` from `~` is refused.

### How a run works

```mermaid
flowchart TD
  A[jail pi / jail claude / jail run] --> B[Pick or create the project; asks in a terminal]
  B --> C[Validate mounts against the denylist]
  C --> D[Handle an unmounted start directory; asks in a terminal]
  D --> E[Offer to resume a session if this directory has any]
  E --> F[Read the agent's pass_env variables from the shell]
  F --> G[Check Docker and that the image is current]
  G --> H[Write both agents' MCP files: shared servers plus the project's, without any whose keys are unset]
  H --> I[Replace jail with docker run]
```

The `docker run` command names the forwarded variables (`--env UNSLOTH_API_KEY`) but never contains their values. `jail pi --dry-run` and `jail claude --dry-run` print the full command. pi gets jail's endpoints through its extension; Claude Code gets its endpoint's settings with `--settings`.

Every Claude Code run, whatever its endpoint, also gets the image's managed settings (`/etc/claude-code/managed-settings.json`). They turn off telemetry and nonessential traffic (`CLAUDE_CODE_ENABLE_TELEMETRY=0`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`) and leave the attribution block out of the system prompt (`CLAUDE_CODE_ATTRIBUTION_HEADER=0`). Managed settings override every other settings file, so neither an endpoint's `claude.env` nor the project home's `~/.claude/settings.json` can change these. Nonessential traffic includes feature-flag fetching, so Claude Code features that need it, such as Remote Control, are unavailable in the sandbox.

## Configuration

`~/.config/jail/config.toml` (or `$JAIL_HOME/config.toml`). `jail init` writes a commented starter file. The endpoint, mount and project commands edit it without losing your comments.

```toml
version = 2
image = "jail:latest"
default_project = "default"
default_agent = "pi"                # what `jail` and `jail run` start: "pi" or "claude"

[network]
mode = "open"                       # the only mode today

[image_build]
extra_packages = ["make"]           # extra Debian packages; run `jail build` after changing

[endpoints.custom]                  # a model server for every project and both agents
url = "http://host.docker.internal:8888"
key = "UNSLOTH_API_KEY"             # the variable's name, never the key

[projects.default]
mounts = [
  { path = "/Users/me/code/shared-lib", mode = "ro" },
]
pass_env = []                       # forwarded to both agents
env = { GIT_AUTHOR_NAME = "Me", GIT_AUTHOR_EMAIL = "me@example.com" }
resources = { memory = "8g", cpus = 4, pids = 512 }

[projects.default.pi]
endpoint = "custom"                 # what pi starts on
pass_env = ["ANTHROPIC_API_KEY"]    # forwarded to pi only

[projects.default.claude]
endpoint = "account"                # your Claude sign-in
pass_env = []                       # forwarded to Claude Code only
```

| Field | Meaning |
|---|---|
| `image` | Image tag that `jail build` creates and the launch commands use. |
| `default_project` | Project used when neither `-P` nor `JAIL_PROJECT` is set. |
| `default_agent` | Agent that `jail` and `jail run` start: `pi` (default) or `claude`. |
| `network.mode` | `open`: the sandbox can reach the internet and services on your Mac's loopback. |
| `image_build.extra_packages` | Debian package names baked into the image. Validated before the build. |
| `endpoints.<name>` | A model server; see [Endpoints](#endpoints). |
| `projects.<name>.mounts` | Dirs added on every run: `path` plus `mode` (`rw` default, or `ro`). |
| `projects.<name>.pass_env` | Host environment variable names forwarded to both agents, for keys nothing else names (for example pi's built-in providers). A launch stops if one is unset. Endpoint and MCP server keys don't go here; jail forwards those itself. |
| `projects.<name>.pi.endpoint`, `projects.<name>.claude.endpoint` | The endpoint each agent uses by default: a name under `[endpoints]`, or `account` (the default) for the agent's own sign-in. |
| `projects.<name>.pi.pass_env` | Forwarded only when the project runs pi. |
| `projects.<name>.claude.pass_env` | Forwarded only when the project runs Claude Code. |
| `projects.<name>.env` | Non-secret environment variables set in the container. |
| `projects.<name>.resources` | Docker memory limit, CPU count, and process limit. |

`jail shell` forwards all three `pass_env` lists, so you can start either agent by hand.

**Why per-agent lists.** Claude Code uses `ANTHROPIC_API_KEY` (and `ANTHROPIC_AUTH_TOKEN`) before your Claude sign-in or an endpoint's key. A key you forward for pi's built-in Anthropic provider belongs in `[projects.NAME.pi]`, so Claude Code runs never see it. `jail doctor` warns when one of them reaches Claude Code, except `ANTHROPIC_API_KEY` in `claude.pass_env` with the `account` endpoint and no `/login`, where that key is how you sign in.

## Endpoints

An endpoint is a model server, defined once under `[endpoints]` in the config and usable by every project and both agents. jail converts it for each agent on every launch:

- **pi** gets it as a provider at `<url>/v1` (an OpenAI-style API), through jail's extension. pi gets every endpoint, so `/model` can switch between them; a new session starts on the project's endpoint for pi.
- **Claude Code** gets the one it uses for the run as its API endpoint at `<url>` (Anthropic's Messages API), in a generated settings file passed with `claude --settings`.

Servers that speak both APIs on one port (Unsloth Studio, llama.cpp, LM Studio, vLLM) serve both agents from one endpoint. `agents = ["pi"]` or `["claude"]` limits an endpoint to one.

```sh
jail endpoint add lab --url http://host.docker.internal:8080 --key LAB_KEY
jail endpoint use lab                    # this project's default for every agent the endpoint is for
jail endpoint use account --agent claude # Claude Code back on your own sign-in
jail claude --endpoint lab               # one run only; also `jail pi` and `jail run`
jail endpoint list
```

| Field | Meaning |
|---|---|
| `url` | The server, without `/v1`. Servers on your Mac use `host.docker.internal`; inside the container, `localhost` is the container itself. |
| `key` | The host variable that holds the key: its name, never the key. jail forwards it by name to the agents that use the endpoint. A launch stops if the endpoint an agent uses has its key unset; pi's other endpoints are left out with a warning. Without `key`, jail sends a dummy key. |
| `model` | A model id to use. Without it, both agents use whatever model the server has loaded. |
| `agents` | `["pi", "claude"]` by default. |
| `[endpoints.<name>.pi]` | Settings only pi has, merged into its provider entry, for example `compat = { thinkingFormat = "qwen-chat-template" }` for how pi sends the thinking level, or `modelOverrides`. See [pi's models documentation](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models.md). |
| `[endpoints.<name>.claude]` | Settings only Claude Code has, merged into its settings file; `env` is merged variable by variable. See [Claude Code settings](https://code.claude.com/docs/en/settings). |

### Model discovery

Without `model`, both agents ask the endpoint's `GET <url>/v1/models` when they start:

- **Loaded models only** on servers that say which models are loaded (Unsloth Studio). Other servers contribute every model they list.
- **pi** adds what the server serves; discovered models get `reasoning: true`, so `/thinking` and `--thinking` offer levels. If the session's model is no longer served (you loaded another one), pi switches to one that is.
- **Claude Code**'s launcher points every model setting at the loaded model: `ANTHROPIC_MODEL`, `ANTHROPIC_DEFAULT_OPUS_MODEL`, `ANTHROPIC_DEFAULT_SONNET_MODEL`, `ANTHROPIC_DEFAULT_HAIKU_MODEL` and `CLAUDE_CODE_SUBAGENT_MODEL`, so background tasks and subagents don't ask for a model the server doesn't serve. (Claude Code's own gateway discovery keeps only model ids containing "claude", so it can't do this.)
- `pi` started by hand in `jail shell` does not load the extension.

### Unsloth Studio

The starter config's `custom` endpoint is Unsloth Studio on this Mac (`url = "http://host.docker.internal:8888"`, `key = "UNSLOTH_API_KEY"`). Studio serves both APIs on that port.

- **Key scope matters.** Unsloth's Full-access keys can run tools on your Mac and delete models, so whatever key you give jail, the sandbox gets that power. An Inference only key limits it to chat and model listing.
- **Keyless access.** If Studio's keyless access is on, sandbox requests are accepted without a key.

### The agents' own sign-ins and providers

`account` means the agent's own setup instead of a jail endpoint:

- **Claude Code:** its own sign-in. Run `/login` in `jail claude` the first time. The browser can't reach the container, so choose the option to copy the URL, sign in on your Mac, and paste the code the browser shows back into Claude Code. The sign-in is stored in the project (`~/.claude/.credentials.json`), separately from Claude Code on your Mac. `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) or `ANTHROPIC_API_KEY` in `claude.pass_env` work too. For other providers Claude Code supports (for example Amazon Bedrock), put their variables in the project home's `~/.claude/settings.json` and their credentials in `claude.pass_env`.
- **pi:** its `/login` and built-in providers (Anthropic, OpenAI, OpenRouter, and others), which read their standard variables, so `pass_env = ["OPENAI_API_KEY"]` is all they need. Providers jail doesn't manage can still go in the project home's `~/.pi/agent/models.json`, pi's own file, which jail never writes; write their keys as `"apiKey": "$NAME"` and add `NAME` to `pi.pass_env`. A provider there with no `models` list gets its models discovered too. An endpoint with the same name replaces it.

## MCP servers

MCP servers are defined once, in `~/.config/jail/mcp.json`, and every project gets them. A project can add servers only it gets in `~/.config/jail/projects/<name>/mcp.json`; on a name clash, the project's server wins. Both files are outside every sandbox, so the agents can't change them. On every launch, jail converts the servers into:

- pi's `~/.pi/agent/mcp.json` in the project home, and
- a Claude Code config at `~/.jail/claude-mcp.json`, passed with `claude --mcp-config`.

### Adding servers

```sh
# A local program (stdio), for every project. Everything after -- is the command.
jail mcp add fetch -- uvx mcp-server-fetch

# An HTTP server with a key from your environment. Single-quote ${VAR} so your shell leaves it alone.
jail mcp add docs --url https://example.com/mcp --header 'Authorization: Bearer ${DOCS_TOKEN}'

# Only for one agent
jail mcp add legacy --url https://example.com/sse --transport sse --only claude

# Only for one project
jail mcp add internal --url https://wiki.example.com/mcp -P work
```

Without `-P`, the `jail mcp` commands work on the shared servers; `-P NAME` works on that project's own. `jail mcp list -P NAME` shows everything the project gets, marked `(shared)` or `(project)`. Other options: `--env KEY=VALUE` for stdio servers, `--timeout SECONDS`, `--replace`. `jail mcp remove NAME` and `jail mcp edit` manage the rest.

### Keys

A server's `${VAR}`s are forwarded by name at launch, to the agents that get that server, with no `pass_env` entry needed. If one isn't set in your shell, jail leaves that server out of the launch and says so (`jail: leaving out MCP server docs: DOCS_TOKEN not set`); `jail doctor` warns about it too. A missing token never blocks a project that doesn't need it.

### The definition

```json
{
  "mcpServers": {
    "fetch": { "type": "stdio", "command": "uvx", "args": ["mcp-server-fetch"] },
    "docs": {
      "type": "http",
      "url": "https://example.com/mcp",
      "headers": { "Authorization": "Bearer ${DOCS_TOKEN}" },
      "timeout": 30,
      "pi": { "exposure": "direct" },
      "claude": { "alwaysLoad": true }
    }
  }
}
```

| Field | Meaning |
|---|---|
| `type` | Required: `stdio`, `http`, or `sse` (Claude Code only). |
| `command`, `args`, `env` | stdio servers. |
| `url`, `headers`, `oauth` | `http` and `sse` servers. `oauth` takes `clientId`, `callbackPort`, `authServerMetadataUrl` and `scopes` (space-separated). |
| `timeout` | Seconds. jail converts it to milliseconds for Claude Code. |
| `enabled` | `false` keeps the entry without giving it to either agent. |
| `agents` | `["pi", "claude"]` by default. |
| `pi`, `claude` | Agent-only options, copied into that agent's entry as written (for example pi's `exposure`, Claude Code's `alwaysLoad` or `headersHelper`). |

The two agents read MCP settings differently, so the definition accepts only what both read the same way:

- **Variables** are `${NAME}`, only in `env` and `headers`. `$NAME`, `${NAME:-default}` and pi's `!command` are refused, because one of the agents would treat them as literal text.
- **`command`, `args` and `url`** are literal.

### Where servers run

- **stdio servers run inside the container.** `uvx` servers work (uv is in the image). `npx` servers do not (the image has no npm). Docker-based servers do not (no Docker socket).
- **HTTP servers** work over the network. Servers on your Mac need `host.docker.internal`.
- **OAuth sign-in:** the callback goes to `127.0.0.1` inside the container, which your browser cannot reach. Paste the redirected URL into the agent's sign-in screen instead. Each agent, in each project, signs in on its own.

### Existing pi MCP setups

jail owns each project's pi `mcp.json` once it has written it. It stops a launch rather than overwrite changes made outside it (for example `pi mcp add` inside the sandbox):

- A project with a pi `mcp.json` from before jail managed MCP: the launcher offers to import it into that project's own servers, or run `jail mcp import -P NAME`. The servers are added to any the project already has (a name in both stops the import; `--replace` replaces the project's servers instead). pi-only options move into each server's `pi` block, and `$NAME` becomes `${NAME}`. Servers that can't be converted, and names other than letters, digits, dashes and underscores, are listed and nothing is written. To share them with every project instead, `jail mcp import --from FILE`. jail refuses to import a file in a project home that is a link to somewhere else, since the sandbox could have planted it.
- A changed generated file: copy the change into `jail mcp edit` (shared) or `jail mcp edit -P NAME`, or take the file as the project's servers with `jail mcp import -P NAME --replace`.

Claude Code still reads its own MCP sources too: servers you add with `claude mcp add` (stored in the project's `~/.claude.json`) and a repo's `.mcp.json` after you approve it.

## Skills

One skills dir, `~/.config/jail/skills/<skill>/SKILL.md` (`jail skills path`), is mounted read-only at `~/.agents/skills` in every project's sandbox. pi reads that directory natively; Claude Code reads `~/.claude/skills`, which jail creates as a link to it. Copy skill directories there; `jail skills list` shows them. Read-only means an agent can't change skills that every project loads, and also that it can't save new skills there.

- **Repo skills:** in a mounted repo, pi reads `.pi/skills` and `.agents/skills`; Claude Code reads `.claude/skills`. Use these for skills only one codebase needs.
- **Agent-only skills:** pi's `~/.pi/agent/skills` in a project home stays pi-only. If `~/.claude/skills` is a real directory instead of the link, its skills are Claude Code-only and the shared ones are not visible to Claude Code. `jail doctor` lists both cases, and skills left in a project home's own `.agents/skills`, which the shared dir now hides.
- Your host's `~/.pi`, `~/.agents` and `~/.claude` are not visible in the sandbox.

## Project context

Each project can have a brief and timestamped notes, managed on the host. A
global brief and global notes reach every project. On every launch jail renders
the global brief and notes, then the project's, into one file outside the
project home and mounts it read-only at `~/.jail/context.md`. Claude Code
gets it through `--append-system-prompt-file` and pi through
`--append-system-prompt`, so both agents start with it in their system prompt.
An agent can read the file but not change it.

Claude Code records a session's system prompt when the session starts, so a
resumed Claude Code session keeps the brief and notes it started with. Start a
new session to pick up later edits. Running an agent by hand in `jail shell`
skips the flag, but the file is still there to read.

```sh
jail brief edit -P work      # create/edit brief.md in $EDITOR
jail brief show -P work
jail note add -P work "Tests use pytest, not unittest"
jail note list -P work

jail brief edit --global     # instructions for every project
jail note add --global "Prefer small, focused commits"
jail note list --global
```

The context bundle holds the global brief, up to 20 recent global notes, the
project brief, and up to 20 recent project notes, newest first. The global
sections are left out while they're empty. Use the global brief for standing
instructions you'd otherwise put in every project's `~/.claude/CLAUDE.md` or
pi's `AGENTS.md`; each project home has its own copies of those, so they aren't
shared.
It is written inside the project lock just before each real run, so it never
contains secrets or environment values. `jail brief path` and `jail note path`
(with or without `--global`) print the host locations.

## Sessions

jail can list, search, name, fork and prune the sessions each agent saves in the
project home. Session names are stored per project in the jail home, outside the
sandbox.

```sh
jail session list
jail session search "failing test"
jail session name auth pi:abcd1234
jail session fork auth --name auth-alt
jail session prune --older-than 30
jail pi --session auth
```

`jail pi --session NAME` (and `jail claude` / `jail run`) resumes the named
session if it exists; otherwise the name is bound to the new session after the
run. References may be a session id, an unambiguous id prefix, or a name. Use
`--agent pi|claude` to disambiguate sessions from both agents.

`--resume ID` resumes the saved session with that exact id (from `jail session
list`), and `--continue` continues the most recent session in the start dir.
Both skip the launcher's session question; use only one of `--session`,
`--new-session`, `--resume` and `--continue`. The console's terminals launch
through the same options.

A project home is shared by its runs, so only one run per project can be active
at a time. A second run fails with a clear message instead of corrupting the
project's session and settings files.

## Runs and observability

Every real launch writes a metadata-only record under
`$JAIL_HOME/runs/<id>.json` (project, agent, endpoint, mounts, env variable names,
image, exit code and timestamps; never env values or prompts) and captures the
container output to `<id>.log` when it exits.

```sh
jail history [--json] [-n 20]
jail logs [RUN_ID]
jail ps
```

`jail history` lists recent runs; `jail logs` prints the latest run's captured
output or the run with the given id/prefix. `jail ps` lists currently running
jail containers from their Docker labels.

## Web console

`jail console [--port 8765] [--no-open]` serves a local console at
`http://127.0.0.1:8765/`. It manages the same state as the CLI, through the
same code (`src/jail/ops/`): projects, mounts, `pass_env`, project env values,
resources, routing, endpoints, shared and project MCP servers (including
enable/disable and importing an agent's own MCP file), context briefs and notes,
sessions, the starter config, shared skills, running containers, and
image/doctor jobs.

A few things stay in the CLI on purpose: `--dry-run`, agent arguments after
`--`, ad-hoc `--mount` and an arbitrary start dir (console terminals start in
one of the project's configured mounts), `mcp import --from FILE` (the console
reads no host file you name), and editing the raw config or MCP files. The terminal workspace opens
`jail pi`, `jail claude` or `jail shell` in a real PTY, so the agents stay
interactive; terminals keep running while you navigate and replay buffered
output when you come back. Closing a terminal tab ends its process, after
confirmation.

The server binds `127.0.0.1` only. API and terminal routes require a token
sent in a header. The token is in the fragment of the URL `jail console` opens
and prints (`http://127.0.0.1:8765/#token=...`), never in a page the server
serves: every sandbox can reach the Mac's loopback, so it could read such a
page. The page keeps the token for its tab only; to open the console in another
tab or after closing it, use the printed URL. The routes also reject
non-loopback `Host` headers and foreign `Origin`s, and send no CORS headers; the page loads no external assets. Secret
values are write-only: the snapshot lists variable, key and MCP header names
with set/unset flags, never values, and entered values are not echoed back.

The embedded terminal uses a vendored, pinned `xterm.js` and fit addon under
`src/jail/console/assets/vendor/`. Output and input travel over fetch-based SSE
and POST, so no WebSocket server or extra Python dependency is needed.

## Python and uv in the sandbox

The image has uv and no system Python. uv downloads the Python version a Python project needs on first use.

- **Separate venvs.** Inside the sandbox, uv puts a Python project's environment in `<repo>/.venv-jail` instead of `.venv`, so it never replaces the macOS `.venv` you use on the host. Add `.venv-jail/` to your global gitignore.
- **Persistent per project.** Managed Pythons, the uv cache and `uv tool install` packages live on a Docker volume per project (mounted at `/opt/uv`), so later runs reuse them. `jail project delete NAME --purge-state` removes the volume.
- **Why a volume.** The project home sits on your Mac's case-insensitive filesystem, which breaks uv's Python downloads (they contain files whose names differ only by case).
- **No npm.** The image has Node for pi itself, but no npm or npx.

## Commands

| Command | Purpose |
|---|---|
| `jail` | The interactive launcher for the default agent. Same as `jail run`. |
| `jail pi [--endpoint NAME] [--session NAME \| --new-session \| --resume ID \| --continue] [--mount PATH[:ro]] [--workdir DIR] [--dry-run] [-- PI_ARGS]` | Start pi in the current dir (or `--workdir`), asking the launcher questions in a terminal. `--endpoint` picks the endpoint (or `account`) for this run; the session options skip the session question. Arguments after `--` go to pi, for example `jail pi -- --thinking high`. |
| `jail claude [run options] [-- CLAUDE_ARGS]` | Start Claude Code the same way. |
| `jail run [run options] [-- ARGS]` | Start the config's `default_agent`. |
| `jail shell [--mount ...] [--dry-run]` | Open bash in the same sandbox (never asks questions). Both `pi` and `claude` are on the `PATH`. |
| `jail init` | Write a starter config, with a `custom` endpoint for Unsloth Studio and the default project. |
| `jail config path` / `config edit` | Show the config path, or open it in `$EDITOR` and validate it. |
| `jail config default [--project NAME] [--agent pi\|claude]` | Show or set `default_project` and `default_agent`. |
| `jail endpoint list` / `add NAME --url URL [--key VAR] [--model ID] [--only AGENT]` / `use NAME [--agent AGENT]` / `remove NAME` | Manage the endpoints, and which one each agent of a project uses by default. |
| `jail mcp add` / `remove NAME` / `list` / `path` / `edit` / `import [--agent pi] [--from FILE] [--replace]` | Manage the shared MCP servers, or a project's own with `-P NAME`. `add` takes `--disabled` and, for `--url` servers, `--oauth-client-id`, `--oauth-callback-port`, `--oauth-metadata-url` and `--oauth-scopes`. |
| `jail mcp enable NAME` / `disable NAME` | Turn a server on or off without removing it (`-P NAME` for a project's own). |
| `jail skills path` / `list` | Locate or list the shared skills dir. |
| `jail brief show` / `edit` / `path` | Show, edit, or locate the project brief, or the global one with `--global`. |
| `jail note add TEXT` / `list` / `path` | Add, list, or locate the notes included in the context bundle: the project's, or with `--global` every project's. |
| `jail session list` / `search QUERY` / `name NAME REF` / `unname NAME` / `fork REF [--name NAME]` / `prune [--older-than DAYS] --yes` | Manage saved sessions and session names. |
| `jail history` / `logs [RUN_ID]` / `ps` | Show run records, captured logs and running containers. |
| `jail console [--port PORT] [--no-open]` | Serve the local web console on loopback for managing jail state and running sandbox terminals. |
| `jail project list` / `create [NAME]` / `delete NAME [--purge-state]` | Manage projects. In a terminal, `create` runs the guided setup. Without `--purge-state`, `delete` keeps the project's state, and creating a project of that name again reuses it (its sessions, sign-ins and project-only MCP servers); jail says so when it does. `--purge-state` also deletes the project's home dir and uv volume. |
| `jail project pass-env [NAMES...] [--agent pi\|claude] [--clear]` | Show or set the host variables a project forwards by name; `--agent` sets that agent's own list. |
| `jail project env list` / `set NAME VALUE` / `remove NAME` | Literal, non-secret environment values for the project's runs. |
| `jail project resources [--memory 8g] [--cpus 4] [--pids 512]` | Show or change the project's limits. |
| `jail mount list` / `add PATH [--ro]` / `remove PATH` | Manage the dirs a project mounts on every run. |
| `jail build [--no-cache] [--pull]` | Build the image (pi and Claude Code) for your uid/gid. |
| `jail doctor` | Check Docker, the image, mounts, `pass_env`, the endpoints, pi's own `models.json`, the MCP definitions and skills; list the models each endpoint serves, as seen from the sandbox. |

`models`, `endpoint`, `mount`, `pi`, `claude`, `run`, `shell` and `doctor` accept `-P/--project` (default: `$JAIL_PROJECT`, then `default_project`). For `mcp`, only an explicit `-P` picks a project; without it, the commands work on the shared servers.

## Files and state

| Location | Contents |
|---|---|
| `~/.config/jail/config.toml` | Your config. Override the directory with `JAIL_HOME`. |
| `~/.config/jail/mcp.json` | The MCP servers every project gets. |
| `~/.config/jail/skills/` | The skills every project gets, mounted read-only at `~/.agents/skills`. |
| `~/.config/jail/brief.md` | Global brief, at the top of every project's context bundle. |
| `~/.config/jail/notes/` | Global notes, in every project's context bundle. |
| `~/.config/jail/projects/<name>/mcp.json` | MCP servers only this project gets (optional). |
| `~/.config/jail/projects/<name>/brief.md` | Project brief shown to agents through the context bundle. |
| `~/.config/jail/projects/<name>/notes/` | Project notes shown to agents through the context bundle. |
| `~/.config/jail/projects/<name>/context.md` | Generated context bundle: briefs and recent notes. Mounted read-only at `~/.jail/context.md`. |
| `~/.config/jail/projects/<name>/home/` | Mounted as `/home/jail`. Mode `0700`. |
| `.../home/.pi/agent/models.json` | pi's own provider file, for providers jail doesn't manage (optional). jail never writes it. |
| `.../home/.pi/agent/mcp.json` | Generated from the MCP definitions on every launch. |
| `.../home/.pi/agent/` (other files) | pi's sessions, settings, per-repo trust and `/login` credentials. |
| `.../home/.claude/`, `.../home/.claude.json` | Claude Code's sessions, settings, per-repo trust, own MCP servers and sign-in. |
| `.../home/.jail/claude-mcp.json` | Generated from the MCP definitions on every launch. |
| `.../home/.jail/context.md` | Empty file the context bundle is mounted over. |
| `.../home/.agents/skills/` | Where the shared skills dir is mounted; `.claude/skills` links to it. Anything left in it on the host is hidden in the sandbox. |
| `~/.config/jail/runs/<id>.json` and `.log` | Metadata for each run, and its captured output. |
| `~/.config/jail/projects/<name>/named-sessions.json` | Names bound to sessions in that project. |
| `~/.config/jail/projects/<name>/.lock` | Per-project lock held while a run is active. |
| Docker volume `jail-<hash>-<name>-uv` | Mounted at `/opt/uv`: managed Pythons, uv cache, uv tools. |
| `.venv-jail/` in your repos | Linux venvs created by uv in the sandbox. |

Everything else in the container is discarded when it exits.

## Upgrading

- **pi:** fetch the official lockfile for a release, then rebuild:

  ```sh
  scripts/update-pi-lock.sh 1.13.0    # no argument = latest release
  jail build
  ```

- **Claude Code:** pin a release's version and Linux checksums, then rebuild. The build checks the release manifest's GPG signature against Anthropic's pinned key, and the downloaded binary against the pinned checksum:

  ```sh
  scripts/update-claude-lock.sh 2.1.358    # no argument = the stable channel
  jail build
  ```

- **Node, Debian or uv:** update the version and `sha256` digest in `src/jail/image/Dockerfile`, then `jail build`.

The launch commands refuse to start when the image is older than the Dockerfile, lockfiles or `extra_packages`, and tell you to run `jail build`. Neither agent can update itself inside the sandbox.

## Development

```sh
uv sync
uv run ruff format --check && uv run ruff check && uv run mypy
uv run pytest                 # unit tests
uv run pytest -m docker       # integration tests; needs Docker Desktop running
```

- Point `JAIL_HOME` at a gitignored dir such as `.jail-dev/` so manual testing never uses your real config.
- Integration tests build `jail:integration` and use one fake server on a random port for pi's OpenAI-style API, Claude Code's Anthropic Messages API, and an MCP server. They keep their files in `.jail-scratch/`, remove their Docker volume afterwards, never run git, and never contact Unsloth.

### Code layout

| Path | Contents |
|---|---|
| `src/jail/agents/` | One module per agent (`pi.py`, `claude.py`) implementing `AgentSpec` (`base.py`), and the `REGISTRY` (`__init__.py`). |
| `src/jail/cli/` | The commands: `launch.py` (one command per agent, `run`, `shell`), `manage.py`, `endpoints.py`, `mcp.py`, `skills.py`, `doctor.py`. |
| `src/jail/mcp.py` | The agent-neutral MCP definition, merging the shared one with a project's, leaving out servers whose keys are unset, and the helpers agents use to write their MCP files. |
| `src/jail/ops/` | Operations the CLI and the console share: projects and mounts, endpoints, MCP servers, sessions, image status and run lookup. Each returns what to tell the user; the CLI prints it, the console shows it. Nothing here imports `jail.cli`. |
| `src/jail/console/` | The local web console: sanitized state snapshot, actions built on `jail.ops`, PTY terminals, build/doctor jobs, the loopback HTTP/SSE server, and the no-build frontend under `assets/`. |
| `src/jail/image/` | The Dockerfile, the agents' lock files, and the in-image model discovery: `pi-discover-models.ts` (a pi extension) and `jail-claude` (Claude Code's launcher). `claude-managed-settings.json` is Claude Code's managed settings. |
| `src/jail/config.py`, `mounts.py`, `docker.py`, `catalog.py`, `interactive.py` | Config schema, mount validation, docker argv, finding skills, the launcher's prompts. None of these branch on agent names. |

### Adding a harness

Each agent lives in one module; generic code loops over `jail.agents.REGISTRY`. To add one:

1. **Image:** add a build stage to `src/jail/image/Dockerfile` that installs a pinned, verified build onto the `PATH` (`/usr/local/bin/<name>`) and turns off self-updating. Add its lock file and an update script under `scripts/`.
2. **Agent module:** write `src/jail/agents/<name>.py` with an `AgentSpec` subclass. It must know where the agent reads config under `HOME`, how to write the MCP definition in its own format (`write_mcp`), where sessions live and how to resume one, which skills dir to link to `~/.agents/skills`, its command line, and its `doctor` checks. If the agent cannot discover models from an endpoint itself, ship a small discovery step in the image (as pi and Claude Code do) so users never type model ids.
3. **Static registration points**, needed for typing:
   - the name in `config.Agent` and `config.AGENTS`, and an `AgentSettings` field on `config.Project`;
   - a passthrough field on `mcp.Server` and an entry in `mcp.MCP_TRANSPORTS`;
   - the spec in `agents.REGISTRY`;
   - its host config dirs in `mounts.SENSITIVE_HOME_PATHS`.
4. **Endpoints:** implement `write_endpoints`, turning jail's endpoints into whatever the agent reads, and set `switches_endpoints` if it can change endpoints while it runs.
5. **Tests:** its own cases in `tests/test_agents.py`, and a fake-server API for it in `tests/test_integration.py`.

`test_agent_is_registered_everywhere` in `tests/test_agents.py` fails with the name of any registration point that was missed.

## Troubleshooting

**"bind source path does not exist" for a directory that exists.** Docker Desktop's file-sharing cache can go stale after a directory (or one of its parents) is deleted and recreated at the same path. List the parent from a container to refresh it, or restart Docker Desktop:

```sh
docker run --rm --mount type=bind,src=/path/to/grandparent,dst=/m jail:latest ls /m/parent
```

**"image is older than the Dockerfile, lockfiles or extra_packages".** Run `jail build`.

**"unset host environment variables (project pass_env): NAME".** Export the variable in the shell you launch jail from, or remove it from the `pass_env` list.

**"cannot mount the start directory".** You ran jail from a directory it refuses to mount, such as `~`. `cd` into a repo, or pass `--workdir`.

**"... mcp.json is not managed by jail".** The project has a pi `mcp.json` from before jail managed MCP. Run `jail mcp import -P NAME`.

**"... mcp.json was changed outside jail".** Something (for example `pi mcp add`) edited the generated file. Copy the change into `jail mcp edit` (shared) or `jail mcp edit -P NAME`, or run `jail mcp import -P NAME --replace` to take the file as the project's servers.

**"no endpoint 'NAME'".** The project's `pi.endpoint` or `claude.endpoint` (or `--endpoint`) names an endpoint that isn't under `[endpoints]`. Add it with `jail endpoint add`, or use `account`.

**"unset host environment variables (endpoint NAME): VAR".** The endpoint this agent uses needs `VAR` for its key. Export it in the shell you launch jail from.

**"jail: leaving out endpoint NAME: VAR not set".** pi gets every endpoint, and this one's key isn't set; pi starts without it. Export the variable to get it.

**`jail doctor`: "ANTHROPIC_API_KEY is forwarded to Claude Code".** Claude Code uses it before your sign-in and before an endpoint's `apiKeyHelper`. Move it to `[projects.NAME.pi] pass_env` if only pi needs it. Doctor doesn't warn when the `account` endpoint has no `/login` and uses this key to sign in.

**"jail: leaving out MCP server NAME: VAR not set".** That server references `${VAR}`, which isn't set in the shell you launched from. The run goes ahead without the server. Export the variable to get it.

**`jail doctor`: "models at ... not checked; doctor can't send this key".** A provider in pi's `models.json` has a literal `apiKey`. pi sends it at launch, but doctor can only list models without it, and the server refused. Use `$NAME` to let doctor check it.

**`/thinking` offers no levels.** Discovered models have it on. For a model listed in `models.json`, add `"reasoning": true` to it.

**`jail doctor`: "baseUrl ... points at the container itself".** Replace `localhost` or `127.0.0.1` with `host.docker.internal`.

**`jail doctor`: "key uses $NAME; add NAME to pass_env".** The key variable isn't forwarded to that agent.

**A mount outside `/Users` fails.** Docker Desktop only shares `/Users`, `/Volumes`, `/private`, `/tmp` and `/var/folders` by default. Add other paths in Docker Desktop's file sharing settings.

**pi says "No models available".** No endpoint is for pi, the server has no model loaded, or a key variable is not set. Check `jail doctor`.

**"jail: no loaded model at .../v1/models" (Claude Code) or "jail: cannot list ... models" (pi).** The endpoint did not answer the model listing from the sandbox: load a model in Studio, check the key variable is set (`jail doctor`), or pin one with the endpoint's `model`.
