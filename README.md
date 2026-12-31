# jail

jail runs coding agents ([pi](https://pi.dev) and [Claude Code](https://code.claude.com)) in a locked-down Docker container that can see only the directories you choose.

A coding agent runs whatever commands it decides on. A command may come from your instructions, from prompt injection in a file or web page it read, or from a model mistake. On your machine, those commands could read your SSH keys, your cloud credentials and every other repository. jail runs the agent in a container that sees only the project you're working on, plus the keys you choose to give it.

- **You choose what the agent sees.** jail mounts only the directory you start in and the directories you configure, at the same paths as on the host.
- **Keys stay in your shell.** You name the environment variables to forward. jail passes them by name, only to the agent that needs them.
- **Two agents, one setup.** `jail pi` and `jail claude` share projects, mounts, MCP servers and skills.
- **Local or hosted models.** Define a model server once, and both agents use whatever model it has loaded. Or use each agent's own sign-in.
- **Define it once.** You set up MCP servers, skills, briefs and notes once. jail converts them into each agent's format on every launch.
- **CLI and web console.** Everything works from the command line or from a local web page.

Requirements: Docker Desktop on macOS, and [uv](https://docs.astral.sh/uv/).

## Install

```sh
uv tool install --editable /path/to/jail
jail --help
```

`--editable` keeps the `jail` command pointing at your checkout, including the image build files.

## Quick start

Write a starter config and build the image. The build takes a few minutes the first time.

```sh
jail init
jail build
```

**Claude Code on your Claude account:**

```sh
cd ~/code/api
jail claude
```

The first time, run `/login` inside Claude Code. The browser can't reach the container, so choose the option to copy the sign-in URL. Sign in on the host, then paste the code back. See [sign in to Claude Code](docs/guides/models.md#sign-in-to-claude-code).

**Either agent on a local model server:** the starter config includes an endpoint named `custom` for Unsloth Studio on port 8888. Load a model in Studio, then:

```sh
export UNSLOTH_API_KEY=...       # put this in your shell profile
cd ~/code/api
jail pi                          # pi uses `custom` by default
jail claude --endpoint custom    # Claude Code on the same server
```

Both agents use whichever model the server has loaded. To use another server, see [add a model server](docs/guides/models.md#add-a-model-server).

If anything goes wrong, run `jail doctor`. It checks Docker, the image, your mounts, keys, endpoints and MCP servers.

## What jail protects

It protects:

- **Host files outside your mounts**, including `~/.ssh`, `~/.aws` and other credential directories, which jail refuses to mount.
- **Keys you didn't forward.** The container gets only the variables you name.
- **jail's own setup.** The agent can't change your endpoints, MCP servers or shared skills.

It doesn't protect:

- **Anything leaving over the network.** Outbound access is open. That includes services on the host's loopback.
- **Anything in a read/write mount.** The agent can change any file there, including scripts that later run on the host.
- **Keys you forward.** The agent can read every key it receives.

See [security](docs/security.md) for the full threat model.

## Documentation

| To... | Read |
|---|---|
| Understand projects, mounts and endpoints | [Concepts](docs/concepts.md) |
| Start agents, create projects, add mounts | [Projects, mounts and the launcher](docs/guides/projects.md) |
| Sign in or connect a model server | [Models, endpoints and sign-ins](docs/guides/models.md) |
| Give the agents MCP servers | [MCP servers](docs/guides/mcp.md) |
| Share skills, briefs and notes | [Skills, briefs and notes](docs/guides/context.md) |
| Resume sessions and see past runs | [Sessions and run history](docs/guides/sessions.md) |
| Use Python, add packages, rebuild the image | [Inside the sandbox](docs/guides/sandbox.md) |
| Use the web console | [Web console](docs/guides/console.md) |
| Look up a config field | [Configuration reference](docs/reference/config.md) |
| Look up a command | [Command reference](docs/reference/commands.md) |
| Find where something is stored | [Files and state](docs/reference/files.md) |
| Fix an error | [Troubleshooting](docs/troubleshooting.md) |
| Understand what is and isn't protected | [Security](docs/security.md) |
| Work on jail itself | [Development](docs/development.md) |
