# Files and state

Where jail keeps its configuration and each project's state, on the host and inside the container. Use this page when you need to find, back up or clean up something.

## On the host

jail's home directory is `~/.config/jail/` unless `JAIL_HOME` points elsewhere. jail refuses to mount it. A sandbox sees only three parts of it: its own project home (read/write), the shared skills and its context bundle (both read-only).

```
~/.config/jail/
  config.toml                  your config
  mcp.json                     shared MCP servers
  skills/                      shared skills
  brief.md                     global brief
  notes/                       global notes
  runs/<id>.json               metadata for each run
  runs/<id>.log                captured output of each run
  projects/<name>/
    mcp.json                   this project's own MCP servers
    brief.md                   project brief
    notes/                     project notes
    context.md                 generated context bundle
    named-sessions.json        session names
    .lock                      held while a run is active
    .pi-mcp.sha256             fingerprint of the pi MCP file jail last wrote
    home/                      the project home, mounted as /home/jail
```

| Path | Written by | Notes |
|---|---|---|
| `config.toml` | you, `jail init`, and the `endpoint`, `mount` and `project` commands | See [configuration](config.md#configtoml). |
| `mcp.json`, `projects/<name>/mcp.json` | you and `jail mcp` | See [mcp.json](config.md#mcpjson). |
| `skills/` | you | Mounted read-only in every sandbox. |
| `brief.md`, `notes/`, `projects/<name>/brief.md`, `projects/<name>/notes/` | `jail brief` and `jail note` | Never mounted directly. They reach the agent through `context.md`. |
| `projects/<name>/context.md` | jail, on every launch | Mounted read-only in the sandbox. Contains no environment values. |
| `runs/` | jail, on every launch | Metadata only: no prompts and no environment values. |
| `projects/<name>/` | jail | Mode `0700`. |

## The project home

Each project has its own home directory, `projects/<name>/home/`. It is mounted read/write at `/home/jail` and is the container's `$HOME`. Everything the agents save between runs lives here.

| Path in the project home | Contents |
|---|---|
| `.pi/agent/` | pi's sessions, settings, per-repo trust and `/login` credentials. |
| `.pi/agent/mcp.json` | Generated from the MCP definitions on every launch. jail stops if something else changed it. |
| `.pi/agent/models.json` | pi's own provider file, for providers jail doesn't manage. Optional. jail never writes it. |
| `.claude/`, `.claude.json` | Claude Code's sessions, settings, per-repo trust, own MCP servers and sign-in. |
| `.claude/skills` | A link to `~/.agents/skills`, so Claude Code sees the shared skills. |
| `.agents/skills/` | The mount point for the shared skills. Anything stored here on the host is hidden in the sandbox. |
| `.jail/pi-endpoints.json` | Generated on every launch: the endpoints pi gets. |
| `.jail/claude-endpoint.json` | Generated on every launch: Claude Code's settings for the run's endpoint. |
| `.jail/claude-mcp.json` | Generated on every launch: Claude Code's MCP servers. |
| `.jail/context.md` | An empty file that the context bundle is mounted over. |

## Inside the container

| Path | What it is |
|---|---|
| Your mounts | Mounted at the same absolute paths as on the host. |
| `/home/jail` | The project home. |
| `/home/jail/.agents/skills` | The shared skills, read-only. |
| `/home/jail/.jail/context.md` | The context bundle, read-only. |
| `/opt/uv` | The project's uv volume: managed Pythons, the uv cache and uv tools. |
| `/tmp` | A 1 GB tmpfs, emptied when the container exits. |
| `/etc/claude-code/managed-settings.json` | Claude Code's managed settings, baked into the image. |

The rest of the filesystem is read-only. Anything written outside the paths above is lost when the container exits.

## Elsewhere

| Location | What it is |
|---|---|
| Docker volume `jail-<hash>-<name>-uv` | The project's uv state, mounted at `/opt/uv`. `<hash>` comes from `JAIL_HOME`, so separate jail homes never share a volume. `jail project delete NAME --purge-state` removes it. |
| `.venv-jail/` in your repos | Linux virtual environments that uv creates inside the sandbox. Add `.venv-jail/` to your global gitignore. |
| Docker image `jail:latest` | Built by `jail build`. The tag comes from `image` in the config. |
