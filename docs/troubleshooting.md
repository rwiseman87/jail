# Troubleshooting

Each heading below is the text of a jail error or warning. Search this page for the message you see. Run `jail doctor` first: it checks most of these at once.

- [Starting a run](#starting-a-run)
- [Mounts and Docker](#mounts-and-docker)
- [Endpoints and models](#endpoints-and-models)
- [MCP servers](#mcp-servers)
- [Doctor warnings](#doctor-warnings)

## Starting a run

### no config at ...; run `jail init`

jail has no config yet, or `JAIL_HOME` points somewhere unexpected. Run `jail init` to write a starter config.

### cannot reach the Docker daemon; is Docker Desktop running?

Start Docker Desktop and wait until it is running, then try again.

### image not found; run `jail build`

The image named by `image` in the config doesn't exist yet. Run `jail build`.

### image is older than the Dockerfile, lockfiles or extra_packages

Something the image is built from has changed: the Dockerfile, an agent's lockfile, or `extra_packages`. Run `jail build`.

### image was built for uid:gid ..., you are ...

The image was built by another user. Run `jail build` as yourself.

### unset host environment variables (project pass_env): NAME

A variable in the project's `pass_env` list isn't set in the shell you started jail from. Export it, or remove it from the list with `jail project pass-env`.

### unset host environment variables (endpoint NAME): VAR

The endpoint this agent uses needs `VAR` for its key, and it isn't set. Export it in the shell you start jail from.

### project 'NAME' is already in use by another jail run

Only one run per project can be active at a time. Wait for the other run to finish, or use another project. `jail ps` shows what is running.

### --session and --continue cannot be used together

Pass at most one of `--session`, `--new-session`, `--continue` and `--resume`.

## Mounts and Docker

### cannot mount the start directory (...); cd into a work dir or pass --workdir

You started jail in a directory it refuses to mount, such as your home directory. `cd` into a repo, or pass `--workdir PATH`.

### refusing to mount PATH: it overlaps sensitive path ...

The directory is, or contains, something on the denylist: a credential directory, your home directory, or jail's own files. Mount a narrower directory. The denylist is in [security](security.md#filesystem).

### mount path is not an existing directory: PATH

A configured mount no longer exists. Remove it with `jail mount remove PATH`, or recreate the directory.

### mount PATH is outside Docker Desktop's shared dirs

By default, Docker Desktop shares only `/Users`, `/Volumes`, `/private`, `/tmp` and `/var/folders`. Add other locations in Docker Desktop's file sharing settings.

### bind source path does not exist

This comes from Docker, for a directory that does exist. Docker Desktop's file-sharing cache can go stale after a directory, or one of its parents, is deleted and recreated. List the parent from a container to refresh the cache, or restart Docker Desktop:

```sh
docker run --rm --mount type=bind,src=/path/to/grandparent,dst=/m jail:latest ls /m/parent
```

## Endpoints and models

### no endpoint 'NAME' (known: ...)

The project's endpoint for an agent, or `--endpoint`, names an endpoint that isn't in the config. Add it with `jail endpoint add`, or switch with `jail endpoint use account`.

### endpoint 'NAME' is not for pi (its agents: claude)

The endpoint's `agents` list excludes this agent. Pick another endpoint, or change `agents` with `jail config edit`.

### jail: leaving out endpoint NAME: VAR not set

pi gets every endpoint meant for it, and this one's key isn't set. pi starts without that endpoint. Export the variable to get it.

### jail: no loaded model at URL; set ANTHROPIC_MODEL in FILE

Claude Code's launcher asked the endpoint for its loaded model and got none. Load a model on the server, check that the key variable is set (`jail doctor`), or pin a model with the endpoint's `model` field.

### jail: cannot list NAME's models at URL/models

pi couldn't get the model list from the endpoint. Check that the server is running and reachable from the sandbox, and that its key variable is set. `jail doctor` tests both.

### jail: NAME at URL serves no loaded models

The server answered, but has no model loaded. Load one, or pin a model with the endpoint's `model` field.

### pi says "No models available"

No endpoint is available to pi, the server has no model loaded, or a key variable isn't set. Run `jail doctor`.

### /thinking offers no levels

Discovered models have thinking turned on. A model you list yourself in pi's `models.json` needs `"reasoning": true`.

### Claude Code doesn't compact before the server's limit

Claude Code assumes a 1M-token context for a model it doesn't recognize. Set the endpoint's `context_window` to the context length the server uses. See [set the context window](guides/models.md#set-the-context-window).

## MCP servers

### jail: leaving out MCP server NAME: VAR not set

The server uses `${VAR}`, which isn't set in your shell. The run goes ahead without that server. Export the variable to get it.

### ... mcp.json is not managed by jail

The project has a pi `mcp.json` from before jail managed MCP. Run `jail mcp import --agent pi -P NAME` to move its servers into the project's definition. See [import an existing pi mcp.json](guides/mcp.md#import-an-existing-pi-mcpjson).

### ... was changed outside jail

Something edited the MCP file that jail generates, for example `pi mcp add` inside the sandbox. See [fix "changed outside jail"](guides/mcp.md#fix-changed-outside-jail).

## Doctor warnings

### claude: ANTHROPIC_API_KEY is forwarded to Claude Code and overrides its sign-in and endpoint keys

Claude Code uses this variable before its own sign-in. If only pi needs it, move it to pi's list with `jail project pass-env ANTHROPIC_API_KEY --agent pi`. The same applies to `ANTHROPIC_AUTH_TOKEN`. See [keep ANTHROPIC_API_KEY away from Claude Code](guides/models.md#keep-anthropic_api_key-away-from-claude-code).

### claude: not signed in; run /login in `jail claude`

Claude Code uses the `account` endpoint but has no sign-in in this project. Follow [sign in to Claude Code](guides/models.md#sign-in-to-claude-code).

### ... points at the container itself

An endpoint or a provider in pi's `models.json` uses `localhost` or `127.0.0.1`. Inside the container, that is the container. Use `host.docker.internal` for servers on the host.

### key uses $VAR; add VAR to pass_env

A provider in pi's `models.json` reads a key variable that isn't forwarded. Add it with `jail project pass-env VAR --agent pi`.

### models at URL not checked; doctor can't send this key

A provider in pi's `models.json` has a literal `apiKey`. pi sends it at launch, but doctor can't, and the server refused to list models without it. Write the key as `$NAME` and forward `NAME` so doctor can check it.

### URL unreachable from sandbox

The sandbox couldn't connect to the endpoint. Check that the server is running and listening on the port in the URL.

### skill NAME loads in pi only; move it to ...

The skill is in one agent's own skill directory in the project home. Move it to the shared skills directory so both agents load it.

### ... is a directory, not the link to ~/.agents/skills

Claude Code's skills directory in the project home is a real directory, so Claude Code doesn't see the shared skills. Move its skills to the shared directory and delete it. jail recreates the link on the next launch.

### skill NAME in ... is hidden by ...

A skill was left in the project home's `~/.agents/skills`, where the shared directory is mounted over it. Move it to the shared skills directory.
