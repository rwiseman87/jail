# Configuration reference

Every field in jail's two configuration files: `config.toml` and the MCP definitions (`mcp.json`). Use this page to look up a field. For how to use them, see the [guides](../../README.md#documentation).

Both files live in jail's home directory, `~/.config/jail/` by default. Set `JAIL_HOME` to use another directory.

- [config.toml](#configtoml)
- [mcp.json](#mcpjson)
- [How settings combine](#how-settings-combine)
- [Environment variables jail reads](#environment-variables-jail-reads)
- [Names](#names)

## config.toml

`jail init` writes a commented starter file. The `endpoint`, `mount` and `project` commands edit it without losing your comments. `jail config edit` opens it in `$EDITOR` and validates it when you close the editor.

```toml
version = 2
image = "jail:latest"
default_project = "work"
default_agent = "claude"

[network]
mode = "open"

[image_build]
extra_packages = ["make"]

[endpoints.local]
url = "http://host.docker.internal:8888"
key = "LOCAL_API_KEY"               # the variable's name, never the key
context_window = 65536

[endpoints.local.claude]            # only Claude Code gets these
env = { API_TIMEOUT_MS = "600000" }

[projects.work]
mounts = [{ path = "~/code/shared-lib", mode = "ro" }]
pass_env = ["GITHUB_TOKEN"]         # forwarded to every agent
env = { GIT_AUTHOR_NAME = "Me" }    # literal, non-secret values
resources = { memory = "8g", cpus = 4, pids = 512 }

[projects.work.pi]
endpoint = "local"
pass_env = ["OPENAI_API_KEY"]       # forwarded to pi only

[projects.work.claude]
endpoint = "account"                # Claude Code's own sign-in
```

### Top level

| Field | Default | Meaning |
|---|---|---|
| `version` | required | Must be `2`. |
| `image` | `"jail:latest"` | The image tag that `jail build` creates and every launch uses. A tag, not a digest. |
| `default_project` | `"default"` | The project used when you pass no `-P` and `JAIL_PROJECT` is unset. Must exist under `[projects]`. |
| `default_agent` | `"pi"` | The agent that `jail` and `jail run` start: `"pi"` or `"claude"`. |

### `[network]`

| Field | Default | Meaning |
|---|---|---|
| `mode` | `"open"` | The only mode. The sandbox can reach the internet and every port on the host's loopback through `host.docker.internal`. |

### `[image_build]`

| Field | Default | Meaning |
|---|---|---|
| `extra_packages` | `[]` | Debian package names to add to the image, optionally pinned as `name=version`. Run `jail build` after changing it. Launches refuse to start until you do. |

### `[endpoints.NAME]`

An endpoint is a model server that every project can use. `NAME` follows the [name rules](#names). `account` is reserved: it means the agent's own sign-in.

| Field | Default | Meaning |
|---|---|---|
| `url` | required | The server's base URL, without `/v1`. Use `host.docker.internal` for servers on the host. pi gets `<url>/v1`; Claude Code gets `<url>`. |
| `key` | none | The name of the host environment variable that holds the key. jail forwards it by name. Without it, jail sends the placeholder key `none`. |
| `model` | none | A model id. Without it, both agents use whatever model the server has loaded. |
| `context_window` | none | The context length, in tokens, that the server runs the model with. Without it, pi assumes 128000 and Claude Code assumes 1M for a model it doesn't recognize. |
| `agents` | `["pi", "claude"]` | The agents that may use this endpoint. |
| `pi` | `{}` | The `[endpoints.NAME.pi]` table. Merged into pi's provider entry as written. See [pi's models documentation](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models.md). |
| `claude` | `{}` | The `[endpoints.NAME.claude]` table. Merged into Claude Code's settings file. Its `env` table is merged one variable at a time. See [Claude Code settings](https://code.claude.com/docs/en/settings). |

### `[projects.NAME]`

A project is a named sandbox setup. `NAME` follows the [name rules](#names).

| Field | Default | Meaning |
|---|---|---|
| `mounts` | `[]` | Host directories mounted on every run. Each is `{ path = "...", mode = "rw" }`. `path` is absolute or starts with `~/`. `mode` is `"rw"` (a work dir) or `"ro"` (a reference dir). |
| `pass_env` | `[]` | Host environment variable names forwarded to every agent. A launch stops if one is unset. Endpoint and MCP keys don't go here; jail forwards those itself. |
| `env` | `{}` | Literal environment values set in the container. For non-secret values only. |
| `resources` | see below | Container limits. |

`resources` fields:

| Field | Default | Meaning |
|---|---|---|
| `memory` | `"8g"` | Memory limit: a number followed by `b`, `k`, `m` or `g`. |
| `cpus` | `4` | CPU limit. Fractions are allowed. |
| `pids` | `512` | Process limit. At least 64. |

### `[projects.NAME.pi]` and `[projects.NAME.claude]`

Settings that apply only when the project runs that agent.

| Field | Default | Meaning |
|---|---|---|
| `endpoint` | `"account"` | The endpoint this agent uses by default: a name under `[endpoints]`, or `"account"` for the agent's own sign-in. `--endpoint` overrides it for one run. |
| `pass_env` | `[]` | Variable names forwarded only when the project runs this agent. `jail shell` forwards every agent's list. |

## mcp.json

MCP servers are defined in two files, both outside every sandbox:

- `~/.config/jail/mcp.json`: the shared servers, which every project gets.
- `~/.config/jail/projects/NAME/mcp.json`: servers only that project gets. On a name clash, the project's server wins.

`jail mcp add` writes these files. `jail mcp edit` opens one in `$EDITOR` and validates it. Each file is a JSON object whose `mcpServers` maps server names to their settings.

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

### Server fields

A server name uses letters, digits, dashes and underscores.

| Field | Default | Meaning |
|---|---|---|
| `type` | required | `stdio`, `http` or `sse`. pi doesn't support `sse`, so an `sse` server needs `"agents": ["claude"]`. |
| `command` | none | The program to run. Required for `stdio`, not allowed otherwise. |
| `args` | `[]` | Arguments for `command`. |
| `env` | `{}` | Environment for a `stdio` server. |
| `url` | none | The server URL. Required for `http` and `sse`, not allowed for `stdio`. |
| `headers` | `{}` | HTTP headers for an `http` or `sse` server. |
| `oauth` | none | OAuth client settings for an `http` or `sse` server: `clientId`, `callbackPort`, `authServerMetadataUrl` (https only) and `scopes` (space-separated). |
| `timeout` | none | Per-request timeout in seconds. jail converts it to milliseconds for Claude Code. |
| `enabled` | `true` | `false` keeps the entry but gives it to no agent. |
| `agents` | `["pi", "claude"]` | The agents that get this server. |
| `pi`, `claude` | `{}` | Options only one agent understands, copied into that agent's entry as written. Examples: pi's `exposure`, Claude Code's `alwaysLoad` or `headersHelper`. |

The top level can also hold a `pi` object, for options pi reads at the top of its own `mcp.json`, such as `autoEnableCodemode`.

### Variables

The two agents expand variables differently, so jail accepts only the forms both read the same way:

- Write variables as `${NAME}`. They work only in `env` and `headers`.
- `command`, `args` and `url` are literal. A `${` there is refused.
- `$NAME`, `$$`, `${NAME:-default}` and a leading `!` are refused. One of the agents would read them as literal text.

At launch, jail forwards each `${NAME}` by name to the agents that get the server. If a variable is unset, jail leaves that server out of the run and prints a warning.

## How settings combine

| Setting | What a run gets |
|---|---|
| Mounts | The project's `mounts`, plus the start directory and any `--mount` for this run. A configured mount that covers the start directory keeps its mode. |
| Environment | The project's `pass_env`, then the running agent's `pass_env`, then the keys of the endpoints and MCP servers that agent uses. `env` adds literal values. |
| Endpoint | `--endpoint` if given. Otherwise the agent's `endpoint` in the project. |
| MCP servers | The shared servers plus the project's. A project server replaces a shared one with the same name. Servers with an unset `${VAR}` are left out. |
| Skills | The shared skills directory, plus skill directories in mounted repos, plus the agent's own skill directory in the project home. |
| Context | The global brief, up to 20 global notes, the project brief and up to 20 project notes, in that order. |

## Environment variables jail reads

| Variable | Effect |
|---|---|
| `JAIL_HOME` | jail's home directory. Default: `~/.config/jail`. |
| `JAIL_PROJECT` | The project to use when you pass no `-P`. |
| `EDITOR` | The editor that `config edit`, `mcp edit` and `brief edit` open. |

Projects can't set or forward variables that start with `JAIL_`, or `HOME`, `PATH`, `USER`, `TERM` and `COLORTERM`. jail sets those itself.

## Names

Project and endpoint names use lowercase letters, digits, dashes and underscores. They start with a letter or digit and have at most 40 characters. Environment variable names use letters, digits and underscores, and don't start with a digit.
