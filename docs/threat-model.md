# jail threat model

What the jail sandbox protects, what it does not, and how to operate it safely.

## Scope

- **Deployment:** a single user on macOS running Docker Desktop. The container runs in Docker Desktop's Linux VM.
- **Adversary:** the coding agent itself, pi or Claude Code. It may be misled by prompt injection in the files, web pages or tool output it reads, or a model may simply behave badly. jail assumes the agent can run arbitrary commands inside the container.
- **Secondary adversary:** while `jail console` runs, any web page open in your browser, which can send requests to loopback ports.
- **Out of scope:** a compromised host, a compromised Docker Desktop, malicious base images or agent releases, and kernel or VM escapes.

## Assets

| Asset | Where it lives |
|---|---|
| Files on the Mac outside the mounts | Host filesystem |
| Credentials: SSH keys, cloud credentials, shell startup files, host agent config | `~/.ssh`, `~/.aws`, `~/.config`, `~/.pi`, `~/.claude`, `~/.claude.json`, ... |
| Model provider and MCP server keys | Your shell environment; forwarded into the container per run for variables named in the project's `pass_env` lists, by the endpoints the agent uses, or by the MCP servers it gets |
| Endpoints | `[endpoints]` in `config.toml`, outside every sandbox home |
| Agent sign-ins | The project home: pi's `auth.json` and `mcp-auth.json`, Claude Code's `.claude/.credentials.json` |
| MCP servers | The shared definition in `JAIL_HOME` and each project's own in its project dir, all outside every sandbox home |
| Shared skills | `JAIL_HOME/skills`, mounted read-only in every sandbox |
| Mounted dirs | The start directory of each run, plus the work and reference dirs you configure per project |
| Git repositories in mounted dirs | `.git` inside work dirs |
| Unsloth Studio and other services on the Mac's loopback | `127.0.0.1` ports |
| The jail console, which can change the config, mounts and forwarded keys, and open terminals | A `127.0.0.1` port, while `jail console` runs |

## Trust boundaries

1. **Host to container.** Only the start directory, the project's mounts, the project home, the shared skills dir (read-only), and the uv volume are visible.
2. **Container to network.** Open: the internet, plus the Mac's loopback through `host.docker.internal`.
3. **Sandbox and browser to the console.** While `jail console` runs, every sandbox can reach its port through `host.docker.internal`, and any web page in your browser can send it requests. The API token is the one check that holds against both.

## Controls

| Control | Protects against |
|---|---|
| Only the start directory and configured dirs are mounted, at their host paths | Reading or changing other host files |
| Denylist: home dir, `/`, `~/.ssh`, `~/.aws`, `~/.azure`, `~/.gnupg`, `~/.config`, `~/.docker`, `~/.kube`, `~/.pi`, `~/.claude`, `~/.claude.json`, `~/Library`, shell startup files, `~/.gitconfig`, `~/.git-credentials`, `~/.netrc`, `~/.npmrc`, `~/.pypirc`, `JAIL_HOME`, the Docker socket. Overlap is checked both ways, case-insensitively, after resolving symlinks. | Mounting a credential store or the jail config by accident |
| The denylist also holds the code jail itself runs on the host: its package (the checkout, with an editable install), the venv and Python that run it, and the dir of the `jail` command | An agent changing jail's code, which would then run on the Mac at the next `jail` command |
| jail's session commands (list, search, fork, prune, also in the console) skip symlinks in the project home's session dirs, and check each file again right before reading, copying or deleting it | An agent planting a session file or dir that links to host files, so a fork copies them into the sandbox or a prune deletes them |
| The console's API token reaches the browser only in the fragment of the URL `jail console` opens and prints; no route serves it | An agent reading the token through `host.docker.internal` and using the console to add mounts, forward keys or open terminals |
| The console binds `127.0.0.1` only, refuses a `Host` other than its own loopback address and an `Origin` from any other site, needs the token in a header on every API route, and serves its page with a strict CSP and no external assets | A web page in your browser driving the console through DNS rebinding or cross-site requests |
| Console terminals and jobs start jail with Python's `-P`, so their working directory, a mount root the sandbox can write, is never on the import path | An agent planting `jail.py`, or a module jail imports, in a mount root, which would then run on the Mac when you open a terminal or start a doctor or build job |
| Reference dirs are mounted read-only | Changes to dirs meant only for reading |
| Container user is your uid/gid; `--cap-drop ALL`; `no-new-privileges`; no sudo | Privilege escalation inside the container |
| Read-only root filesystem; `/tmp` is a size-limited tmpfs | Changing the image's tools, including the pi and Claude Code installs |
| Memory, CPU and process limits | Runaway processes starving the Mac |
| No Docker socket in the container | Starting new containers with more access |
| Keys come from the host environment, are forwarded by name (`pass_env`, plus the keys of the endpoints the agent uses and the `${NAME}`s of the MCP servers it gets), and never appear in argv, image layers or files jail writes. Endpoints name them with `key`; pi's providers reference them as `$NAME`, Claude Code's generated settings through `apiKeyHelper`, the MCP definitions as `${NAME}`. | Keys leaking through `ps`, shell history, image layers or config files |
| Per-agent `pass_env` lists; an endpoint's key goes only to the agents that use it, and an MCP server's keys only to the agents that get the server; the starter endpoint blanks `ANTHROPIC_API_KEY`; `jail doctor` warns when `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` reaches Claude Code, unless `ANTHROPIC_API_KEY` is how the `account` endpoint signs in | A key meant for one agent or provider being sent to another (Claude Code prefers these variables over its sign-in and endpoint keys) |
| jail config has no place for keys; `jail doctor` warns about literal `apiKey` values in `models.json`; `jail mcp add` warns about env and header values without `${VAR}` | Keys stored in plaintext files |
| The endpoints and MCP definitions live outside every project home, so the agents cannot read or change them. jail regenerates each agent's MCP file on every launch and stops if pi's file was changed since it wrote it. | An agent adding an MCP server (a program that later runs with the project's keys) to a definition, or pointing an endpoint and its key at another server |
| The shared skills dir is mounted read-only | An agent changing skills that every project loads |
| Before jail writes into a project home on the host (generated MCP and endpoint files, the skills link), it resolves symlinks and refuses any path that leads outside that home | An agent replacing a dir in its home with a symlink, so the next launch writes host files outside the mounts |
| Projects are separate: mounts, `pass_env` keys, which endpoint each agent uses, project-only MCP servers, sessions, trust, sign-ins and uv state. A new project gets no sign-ins, unless it takes the name of a deleted project whose state was kept (jail says so). | One project's sandbox reaching another's files or sessions |
| pi is pinned by its official lockfile. Claude Code is pinned by version and sha256; the build checks the release manifest's GPG signature against Anthropic's pinned key fingerprint. Base images and uv are pinned by digest. Neither agent can update itself (`DISABLE_UPDATES`, read-only install). | Silent dependency changes between builds |
| Model discovery (the pi extension and the Claude Code launcher) is root-owned in the read-only image. It sends the key only to the endpoint already configured for chat, on that endpoint's own `/models` URL, and, on servers that report it, offers only loaded models. | Discovery code changed by the agent; keys sent to a host other than the endpoint; requests that make the server load a model |
| jail never reads or changes git state in mounts | Surprise changes to your repositories by the launcher |

## Residual risks

| Risk | Why it remains | Mitigation |
|---|---|---|
| Data exfiltration over the network | Egress is open so any provider URL works | Mount only what a task needs. A future allowlist mode will restrict egress. |
| Access to services on the Mac's loopback | `host.docker.internal` reaches every `127.0.0.1` port, not only inference servers | Unauthenticated loopback services are reachable from the sandbox. A future allowlist mode will restrict this. |
| Traffic to Anthropic during local-model runs | Claude Code contacts `api.anthropic.com` for some checks (for example WebFetch's domain check) even when its endpoint is a local server | Telemetry and other nonessential traffic are off in every run: the image's Claude Code managed settings set `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` and `CLAUDE_CODE_ENABLE_TELEMETRY=0`, and no other settings file can override them. Checks that aren't classed as nonessential, such as WebFetch's domain check, still reach Anthropic. |
| Unsloth Studio misuse | Whatever key the sandbox holds, it can use; a Full-access key can run tools on the Mac and delete models. With keyless access on, no key is needed. | Give jail an **Inference only** key. |
| API keys visible to the agent | Keys are in the container environment; any process the agent starts can read them, and `docker inspect` shows them | Forward only the keys an agent needs, using the per-agent lists, and `--only` for an MCP server only one agent uses. Use scoped, revocable keys. |
| Plaintext sign-ins | pi stores `/login` credentials in the project home's `auth.json`, Claude Code in `.claude/.credentials.json`; the agent can read both | The project dir is mode `0700`. Prefer environment keys, or a per-project sign-in you can revoke. |
| Write access to the start directory | Without a terminal, a launch mounts the directory you start in read/write unless a configured mount covers it | In a terminal, the launcher asks first and offers read-only or not mounting it. The denylist still refuses `~` and credential dirs. Configure reference dirs (`--ro`) to keep them read-only. |
| Credential files outside the denylist | The denylist is a fixed list. For example, `~/.local`, `~/.cargo/credentials.toml` and `~/.vault-token` are not on it. | Mount project dirs, never a dot-dir from your home. Your home dir itself can't be mounted. |
| Session files swapped during a run | jail checks a session file, then opens it by path. While the project's container runs, an agent that swaps in a symlink between the two could have a fork copy a host file into its home. | Fork and prune a project's sessions when it has no run open. |
| Git used by the agents | Both agents can run git in work dirs like any other command, including commits, pushes with credentials they can reach, and writes to `.git/hooks` and `.git/config` | Mount repos read-only when a task only needs to read them. Review `git status`, `git log`, `.git/hooks` and `.git/config` on the host after a session. |
| Code that later runs on the host | The agent can edit anything in a work dir: `Makefile`, `package.json` scripts, `.envrc`, `.vscode/` tasks, CI workflows, `.pi/extensions`, `.claude/settings.json` hooks, `.mcp.json`, `AGENTS.md`, `CLAUDE.md` | Review `git status` and `git diff` on the host after each session, before running anything from the repo or starting an agent there on the host. |
| Shared endpoints, MCP servers and skills in every project | Every pi sandbox gets every endpoint for pi, and every sandbox every shared MCP server, with their keys when they are set in your shell, and every shared skill | Limit an endpoint to the agents that need it (`agents`). Add servers only some projects should have with `jail mcp add -P NAME`, and keep codebase-specific skills in that repo's `.agents/skills` or `.claude/skills`. |
| Agent config in the project home | The home is writable, so an agent can change its own settings, agent-only skills, Claude Code's own MCP servers (`~/.claude.json`) and pi's `models.json`, and those changes persist into later runs of the project | Keep MCP servers in jail's definitions. Look at the project home's `.claude/` and `.pi/agent/` if a session behaved unexpectedly, or recreate the project. |
| Unpinned Debian packages | apt installs the current trixie versions at build time | The base image digest is pinned; rebuild deliberately. |

## Operating guidance

1. Use a separate project for each codebase, mounting only the dirs it needs. Use `--ro` for anything that's only for reading.
2. Export only the keys a project uses, put agent-specific keys in that agent's `pass_env` list, and prefer short-lived or scoped keys.
3. Give jail an Inference only Unsloth key.
4. After a session, review changes on the host, including `.git`, before building, testing, or committing.
5. Rebuild with `jail build --pull` periodically to pick up Debian security updates.
