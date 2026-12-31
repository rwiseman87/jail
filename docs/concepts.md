# Concepts

The ideas you need to use jail. Read this once after the [quick start](../README.md#quick-start). The guides assume you know these terms.

- [The sandbox](#the-sandbox)
- [Projects](#projects)
- [Start directory, work dirs and reference dirs](#start-directory-work-dirs-and-reference-dirs)
- [Endpoints](#endpoints)
- [Shared, project and run settings](#shared-project-and-run-settings)
- [Example: what one run gets](#example-what-one-run-gets)
- [What happens when you start an agent](#what-happens-when-you-start-an-agent)
- [Glossary](#glossary)

## The sandbox

jail runs a coding agent (pi or Claude Code) in a Docker container on your machine. The agent can run any command it likes in that container. jail controls what the container can see.

The agent sees:

- the directories you choose, at the same paths as on the host
- the project's home directory, where the agent keeps its sessions and settings
- the shared skills and the project's context, both read-only
- the environment variables you name, and no others

The rest of the host is invisible: your home directory, `~/.ssh`, cloud credentials and other repositories.

The network is open. The agent can reach the internet, and services on the host through `host.docker.internal`. See [security](security.md) for exactly what jail protects and what it doesn't.

## Projects

A project is a named sandbox setup. It decides which directories are mounted, which environment variables are forwarded, and which endpoint each agent uses.

Each project has its own **project home**, a directory on the host that becomes `$HOME` in the container. Each agent's sessions, settings and sign-ins live there. Projects never share them. If you sign in to Claude Code in one project, the other projects stay signed out.

jail picks the project for a run in this order:

1. `-P NAME` on the command line
2. the `JAIL_PROJECT` environment variable
3. the launcher's question, when you run jail in a terminal
4. `default_project` in the config

Create and manage projects as described in the [projects guide](guides/projects.md).

## Start directory, work dirs and reference dirs

- **Start directory:** the directory you run jail from, or the one you pass with `--workdir`. The agent starts there.
- **Work dir:** a directory mounted read/write on every run of the project.
- **Reference dir:** a directory mounted read-only on every run.

If no work dir or reference dir contains the start directory, the launcher asks how to mount it. Without a terminal, jail mounts it read/write for that run only.

Every directory is mounted at the same absolute path as on the host. Paths in the agent's output match your host paths, so you can click them or paste them into your editor.

jail refuses to mount your home directory, `/`, credential directories such as `~/.ssh` and `~/.aws`, and jail's own files. The full list is in [security](security.md#filesystem).

## Endpoints

An endpoint is a model server you define once and use from any project. Examples: Unsloth Studio, llama.cpp or LM Studio on the host, or a hosted API.

jail converts each endpoint into the format each agent expects:

- **pi** gets every endpoint meant for it, so you can switch between them with `/model`. A new session starts on the project's endpoint for pi.
- **Claude Code** gets only the endpoint chosen for the run.

The special endpoint `account` means "no jail endpoint". The agent uses its own sign-in or built-in providers, exactly as it would outside jail.

You usually don't name a model. Both agents ask the server which model is loaded and use that one. See the [models guide](guides/models.md).

## Shared, project and run settings

Some settings apply to every project, some to one project, and some to one run. This table shows where each kind of setting lives:

| | Shared (every project) | Project | One run |
|---|---|---|---|
| Endpoints | `[endpoints.NAME]` in `config.toml` | which endpoint each agent uses | `--endpoint` |
| MCP servers | `mcp.json` | `projects/NAME/mcp.json` | |
| Skills | `skills/` | skill dirs inside mounted repos | |
| Context | `brief.md`, `notes/` | the project's `brief.md` and `notes/` | |
| Environment | | `pass_env`, `env`, and each agent's `pass_env` | |
| Mounts | | `mounts` | the start directory, `--mount` |
| Agent state | | the project home | `--session`, `--resume`, `--continue` |

Each run gets the shared settings plus the project's. Where both define the same name, such as an MCP server, the project's wins. Options on the command line affect only that run. The exact rules are in the [configuration reference](reference/config.md#how-settings-combine).

## Example: what one run gets

This config has one endpoint and one project:

```toml
# ~/.config/jail/config.toml
[endpoints.local]
url = "http://host.docker.internal:8888"
key = "LOCAL_API_KEY"

[projects.work]
mounts = [{ path = "~/code/shared-lib", mode = "ro" }]
pass_env = ["GITHUB_TOKEN"]

[projects.work.claude]
endpoint = "local"

[projects.work.pi]
pass_env = ["OPENAI_API_KEY"]
```

The shared `mcp.json` defines one server, `docs`, whose header uses `${DOCS_TOKEN}`. You start Claude Code from a repo:

```sh
cd ~/code/api
jail claude -P work
```

`~/code/api` isn't one of the project's mounts, so the launcher asks how to mount it. Press Enter to accept the default, read/write for this run only. The run then gets:

| | This run gets | Because of |
|---|---|---|
| Mounts | `~/code/api` read/write, `~/code/shared-lib` read-only | the start directory, the project's `mounts` |
| Starts in | `~/code/api`, at the same path as on the host | the start directory |
| Endpoint | `local`, as Claude Code's API endpoint | `[projects.work.claude]` |
| Environment | `GITHUB_TOKEN`, `LOCAL_API_KEY`, `DOCS_TOKEN`, forwarded by name | the project's `pass_env`, the endpoint's `key`, the MCP server's header |
| MCP servers | `docs` | the shared `mcp.json` |
| Skills | the shared skills, plus any in `~/code/api/.claude/skills` | the shared `skills/` dir, the mounted repo |
| Context | the global brief and notes, then the `work` brief and notes | the context files |
| Home | `projects/work/home/`, with Claude Code's sessions and sign-in | the project |

It does **not** get `OPENAI_API_KEY`, which is forwarded only to pi. If `DOCS_TOKEN` is unset in your shell, jail leaves out the `docs` server and prints a warning. The run still starts.

## What happens when you start an agent

```mermaid
flowchart TD
  A["jail claude / jail pi / jail run"] --> B["Pick the project<br/>(asks in a terminal)"]
  B --> C["Load MCP servers<br/>leave out any whose keys are unset"]
  C --> D["Check mounts against the denylist<br/>(asks about an unmounted start directory)"]
  D --> E["Pick the endpoint<br/>stop if its key is unset"]
  E --> F["Offer to resume a session<br/>(in a terminal, if this directory has any)"]
  F --> G["Check Docker and that the image is current"]
  G --> H["Lock the project and write the generated files:<br/>MCP config, endpoint settings, context bundle"]
  H --> I["docker run<br/>record the run, save its output when it exits"]
```

The `docker run` command names forwarded variables, such as `--env LOCAL_API_KEY`, but never contains their values. Add `--dry-run` to print the command without running it.

Only one run per project can be active at a time, because runs share the project home. A second run fails with a message instead of corrupting the agent's files.

## Glossary

| Term | Meaning |
|---|---|
| agent | A coding agent that jail runs: pi or Claude Code. |
| host | Your machine, outside the container. |
| sandbox | The container plus jail's rules about what it can see. |
| container | The Docker container a run uses. A new one starts for every run. |
| project | A named setup: mounts, forwarded variables, endpoint choices and a project home. |
| project home | The project's directory on the host that becomes `$HOME` in the container. |
| start directory | Where the agent starts: the current directory, or `--workdir`. |
| work dir | A directory the project mounts read/write. |
| reference dir | A directory the project mounts read-only. |
| endpoint | A model server defined in jail's config. |
| `account` | The agent's own sign-in or providers, instead of a jail endpoint. |
| shared | Applies to every project: endpoints, MCP servers in `mcp.json`, skills, the global brief and notes. |
| context bundle | The briefs and notes jail adds to the agent's system prompt. |
