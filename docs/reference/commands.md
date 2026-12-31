# Command reference

Every `jail` command and its options. `jail COMMAND --help` prints the same information.

- [Conventions](#conventions)
- [Start an agent or a shell](#start-an-agent-or-a-shell)
- [Setup and image](#setup-and-image)
- [Projects and mounts](#projects-and-mounts)
- [Endpoints](#endpoints)
- [MCP servers](#mcp-servers)
- [Skills and context](#skills-and-context)
- [Sessions](#sessions)
- [Runs](#runs)
- [Console](#console)

## Conventions

- **Choosing a project.** Commands that act on a project take `-P NAME` / `--project NAME`. Without it, jail uses `$JAIL_PROJECT`, then `default_project` from the config.
- **`jail mcp` is different.** Without `-P`, the `mcp` commands work on the shared servers. With `-P NAME`, they work on that project's own servers.
- **Agent arguments.** Everything after `--` goes to the agent unchanged, for example `jail claude -- --model opus`.
- **Confirmation.** `jail project delete --purge-state` and `jail session prune` ask before deleting anything. `--yes` skips the question.

## Start an agent or a shell

| Command | What it does |
|---|---|
| `jail` | Same as `jail run`. |
| `jail run [OPTIONS] [-- ARGS]` | Starts the config's `default_agent`. |
| `jail pi [OPTIONS] [-- ARGS]` | Starts pi. |
| `jail claude [OPTIONS] [-- ARGS]` | Starts Claude Code. |
| `jail shell [OPTIONS]` | Opens bash in the same sandbox. Asks no questions. Both `pi` and `claude` are on the `PATH`. |

In a terminal, `run`, `pi` and `claude` ask up to three questions: the project, how to handle a start directory that no mount covers, and whether to resume a session. See [the launcher](../guides/projects.md#what-the-launcher-asks).

Options for `run`, `pi` and `claude`:

| Option | Meaning |
|---|---|
| `-P, --project NAME` | Use this project. Skips the project question. |
| `--mount PATH[:ro]` | Mount an extra host directory for this run only. Repeatable. |
| `--workdir PATH` | Start here instead of the current directory. Mounted read/write if no mount covers it. |
| `--endpoint NAME` | Use this endpoint for this run, or `account` for the agent's own sign-in. |
| `--session NAME` | Resume the session with this name. If none exists, the new session gets the name after the run. |
| `--new-session` | Start a new session without asking. |
| `--continue` | Continue the most recent session in the start directory without asking. |
| `--resume ID` | Resume the session with this id (from `jail session list`) without asking. |
| `--dry-run` | Print the `docker run` command and exit. |

Use at most one of `--session`, `--new-session`, `--continue` and `--resume`. `jail shell` takes `-P`, `--mount`, `--workdir` and `--dry-run`.

## Setup and image

| Command | What it does |
|---|---|
| `jail init` | Writes a starter config with a default project and an endpoint named `custom` for Unsloth Studio on port 8888. |
| `jail build [--no-cache] [--pull]` | Builds the image, with every agent, for your uid and gid. `--pull` re-pulls the pinned base images. `--no-cache` skips Docker's layer cache. |
| `jail doctor [-P NAME]` | Checks Docker, the image, mounts, forwarded variables, endpoints, each agent's config, MCP servers and skills. Lists the models each endpoint serves, as seen from inside the sandbox. |
| `jail config path` | Prints the config file's path. |
| `jail config edit` | Opens the config in `$EDITOR`, then validates it. |
| `jail config default [--project NAME] [--agent pi\|claude]` | Shows `default_project` and `default_agent`, or sets them. |

## Projects and mounts

| Command | What it does |
|---|---|
| `jail project list` | Lists projects. |
| `jail project create [NAME]` | Creates a project. In a terminal, asks for its directories and which project to copy endpoint choices and `pass_env` from. |
| `jail project delete NAME [--purge-state] [--yes]` | Removes a project from the config. Its state stays unless you pass `--purge-state`, which also deletes its home directory, sessions, sign-ins and uv volume. |
| `jail project pass-env [NAMES...] [--agent pi\|claude] [--clear]` | Without names, prints the variables the project forwards. With names, replaces the list. `--agent` works on that agent's own list. `--clear` empties it. |
| `jail project env list` | Lists the names of the project's literal env values. |
| `jail project env set NAME VALUE` | Sets a literal, non-secret value for the project's runs. |
| `jail project env remove NAME` | Removes a value. |
| `jail project resources [--memory 8g] [--cpus 4] [--pids 512]` | Shows the project's limits, or changes them. |
| `jail mount list` | Lists the project's mounts and whether each one is valid. |
| `jail mount add PATH [--ro]` | Mounts a host directory on every run. `--ro` makes it a reference dir. |
| `jail mount remove PATH` | Removes a mount. |

All of these except `project list`, `project create` and `project delete` take `-P`.

## Endpoints

| Command | What it does |
|---|---|
| `jail endpoint list [-P NAME]` | Lists endpoints, and which of the project's agents use each one by default. |
| `jail endpoint add NAME --url URL [OPTIONS]` | Adds an endpoint that every project can use. |
| `jail endpoint use NAME [--agent pi\|claude] [-P NAME]` | Makes `NAME` the project's default endpoint. Without `--agent`, it applies to every agent the endpoint is for. `account` switches back to the agent's own sign-in. |
| `jail endpoint remove NAME` | Removes an endpoint. Projects that use it must switch first. |

Options for `endpoint add`:

| Option | Meaning |
|---|---|
| `--url URL` | Required. The server URL without `/v1`. |
| `--key VAR` | The name of the host variable that holds the key. |
| `--model ID` | A fixed model id. Default: whatever the server has loaded. |
| `--context-window TOKENS` | The context length the server runs the model with. |
| `--only pi\|claude` | Make the endpoint available to one agent only. |
| `--replace` | Overwrite an endpoint with the same name. |

## MCP servers

All `mcp` commands work on the shared servers. Add `-P NAME` to work on that project's own servers instead.

| Command | What it does |
|---|---|
| `jail mcp list` | Lists the shared servers. With `-P`, lists every server the project gets, marked shared or project. |
| `jail mcp add NAME [OPTIONS] [-- COMMAND...]` | Adds a server. Give `--url` for an HTTP server, or the command after `--` for a stdio server. |
| `jail mcp remove NAME` | Removes a server. |
| `jail mcp enable NAME` | Turns a disabled server back on. |
| `jail mcp disable NAME` | Turns a server off without removing it. |
| `jail mcp edit` | Opens the definition in `$EDITOR`, then validates it. |
| `jail mcp path` | Prints the definition's path. |
| `jail mcp import [--agent pi] [--from FILE] [--replace]` | Copies an agent's own MCP servers into jail's definition. By default, it reads the agent's MCP file in the `-P` project. `--replace` replaces the existing servers instead of adding to them. |

Options for `mcp add`:

| Option | Meaning |
|---|---|
| `--url URL` | The server URL, for an HTTP server. |
| `--transport http\|sse` | For `--url` servers. Default `http`. `sse` works only with `--only claude`. |
| `--header 'NAME: VALUE'` | An HTTP header. Repeatable. Single-quote `${VAR}` so your shell leaves it alone. |
| `--env KEY=VALUE` | An environment variable for a stdio server. Repeatable. Use `'${VAR}'` for secrets. |
| `--timeout SECONDS` | Per-request timeout. |
| `--only pi\|claude` | Give the server to one agent only. |
| `--disabled` | Store it turned off. |
| `--oauth-client-id ID` | OAuth client id, for `--url` servers. |
| `--oauth-callback-port PORT` | OAuth callback port. |
| `--oauth-metadata-url URL` | OAuth authorization server metadata URL (https). |
| `--oauth-scopes 'A B'` | OAuth scopes, space-separated. |
| `--replace` | Overwrite a server with the same name. |

## Skills and context

| Command | What it does |
|---|---|
| `jail skills path` | Prints the shared skills directory, creating it if needed. |
| `jail skills list` | Lists the shared skills. |
| `jail brief show` | Prints the project brief. |
| `jail brief edit` | Opens the brief in `$EDITOR`, creating it from a template if needed. |
| `jail brief path` | Prints the brief's path. |
| `jail note add TEXT...` | Adds a note. |
| `jail note list [-n 20]` | Lists recent notes, newest first. |
| `jail note path` | Prints the notes directory. |

The `brief` and `note` commands take `-P` for a project, or `-g` / `--global` for the global brief and notes that every project gets.

## Sessions

| Command | What it does |
|---|---|
| `jail session list [--json]` | Lists saved sessions in the project. |
| `jail session search QUERY [--limit 5]` | Searches session transcripts for a string. |
| `jail session name NAME REF [--replace]` | Gives a session a name. |
| `jail session unname NAME` | Removes a name. The session stays. |
| `jail session fork REF [--name NAME]` | Copies a session to a new id. The original is unchanged. |
| `jail session prune [--older-than 30] [--yes]` | Deletes sessions last modified more than the given number of days ago, and any names that point at them. |

`REF` is a session id, an unambiguous id prefix, or a name. Every `session` command takes `-P`. All except `unname` also take `--agent pi|claude`, which limits the command to one agent's sessions.

## Runs

| Command | What it does |
|---|---|
| `jail history [-P NAME] [-n 20] [--json]` | Lists recent runs. |
| `jail logs [RUN_ID] [--docker]` | Prints a run's captured output. Default: the most recent run. While a run is still going there is no captured output yet, so jail asks Docker for the container's logs. `--docker` always asks Docker. |
| `jail ps [--json]` | Lists jail containers that are running now. |

## Console

| Command | What it does |
|---|---|
| `jail console [--port 8765] [--no-open]` | Serves the web console on `127.0.0.1` and opens it in your browser. `--no-open` only prints the URL. |
