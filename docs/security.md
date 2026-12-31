# Security

What the jail sandbox protects, what it doesn't, and how to use it safely. This page is jail's threat model. Every security control is described here and nowhere else.

- [Using jail safely](#using-jail-safely)
- [Scope](#scope)
- [Assets](#assets)
- [Trust boundaries](#trust-boundaries)
- [Controls](#controls)
- [Residual risks](#residual-risks)

## Using jail safely

1. **Use a separate project for each codebase.** Mount only the directories it needs. Mount anything the agent only reads with `--ro`.
2. **Forward only the keys a project uses.** Put a key only one agent needs in that agent's `pass_env` list. Prefer short-lived or narrowly scoped keys.
3. **Give model servers inference-only keys.** Some servers' admin keys can do far more than chat.
4. **Review changes on the host after each session.** Check `git status`, `git diff`, `.git/hooks` and `.git/config` before you build, test, commit or run anything from the repo.
5. **Rebuild now and then** with `jail build --pull` to pick up Debian security updates.
6. **Don't run unauthenticated services on the host's loopback** while a sandbox is running. The sandbox can reach them.

## Scope

- **Deployment:** one user on a machine with Docker Desktop. Containers run in Docker Desktop's Linux VM.
- **Primary adversary:** the agent and the model driving it. jail assumes the agent can run any command in the container. That may come from prompt injection in files, web pages or tool output, or from the model's own behavior.
- **Secondary adversary:** while `jail console` runs, any web page in your browser. Web pages can send requests to loopback ports.
- **Out of scope:** a compromised host or Docker Desktop, malicious base images or agent releases, and kernel or VM escapes.

## Assets

| Asset | Where it lives |
|---|---|
| Host files outside the mounts | The host filesystem. |
| Host credentials and agent config | `~/.ssh`, `~/.aws`, `~/.config`, `~/.pi`, `~/.claude`, `~/.claude.json`, shell startup files and others. |
| Model provider and MCP server keys | The host environment. Each run gets only the variables it is allowed. |
| Endpoints and MCP definitions | `config.toml`, `mcp.json` and `projects/NAME/mcp.json` in jail's home, outside every project home. |
| Shared skills | `skills/` in jail's home. Read-only in every sandbox. |
| Agent sign-ins | Each agent's files in the project home. |
| Mounted directories, including `.git` | The start directory and the project's work dirs and reference dirs. |
| Services on the host's loopback, such as local model servers | `127.0.0.1` ports. |
| The console, which can change the config, mounts and forwarded keys, and open terminals | A `127.0.0.1` port while `jail console` runs. |

## Trust boundaries

1. **Host to container.** The container sees the start directory, the project's mounts, the project home, the shared skills and context bundle (both read-only), and the uv volume.
2. **Container to network.** Open. The container can reach the internet, and the host's loopback through `host.docker.internal`.
3. **Sandbox and browser to the console.** Both can reach the console's port. The API token is the control that holds against both.

## Controls

### Filesystem

| Control | Prevents |
|---|---|
| Only the start directory and the project's configured directories are mounted, at their host paths. Reference dirs are read-only. | Access to other host files. Writes to directories meant only for reading. |
| A denylist refuses your home directory, `/`, `~/.ssh`, `~/.aws`, `~/.azure`, `~/.gnupg`, `~/.config`, `~/.docker`, `~/.kube`, `~/.pi`, `~/.claude`, `~/.claude.json`, `~/Library`, shell startup files, `~/.gitconfig`, `~/.git-credentials`, `~/.netrc`, `~/.npmrc`, `~/.pypirc`, jail's home and the Docker socket. | Mounting a credential store or jail's config. |
| The denylist check works both ways: a mount can't be inside a denied path or contain one. It ignores case and resolves symlinks first. | Getting around the denylist with a parent directory, different capitalization or a link. |
| The denylist also covers the code jail runs on the host: its package (the checkout, for an editable install), the venv and Python that run it, and the directory of the `jail` command. | An agent editing code that runs on the host at the next `jail` command. |
| Before writing into a project home, jail resolves symlinks and refuses any path that leads outside it. This covers the generated MCP and endpoint files and the skills link. | A symlinked directory in the home redirecting jail's writes to host files. |
| Session commands, in the CLI and the console, skip symlinks in session directories. They check each file again right before reading, copying or deleting it. | A planted link making a fork copy host files into the sandbox, or a prune delete them. |
| jail never reads or changes git state in mounts. | The launcher changing your repositories. |

### Process

| Control | Prevents |
|---|---|
| The container runs as your numeric uid and gid, with `--cap-drop ALL`, `no-new-privileges` and no `sudo`. | Privilege escalation in the container. |
| The root filesystem is read-only. `/tmp` is a 1 GB tmpfs. | Changes to the image's tools, including the agent installs. |
| Memory, CPU and process limits. | Runaway processes starving the host. |
| No Docker socket in the container. | Starting containers with more access. |

### Keys

| Control | Prevents |
|---|---|
| Keys are forwarded by variable name only. They never appear on a command line, in image layers or in files jail writes. Endpoints name them with `key`, MCP definitions with `${NAME}`, and generated agent files refer to the variable. | Keys leaking through `ps`, shell history, image layers or config files. |
| Each agent has its own `pass_env` list. An endpoint's key goes only to the agents that use it, and an MCP server's keys only to the agents that get the server. | A key meant for one agent reaching the other. |
| When Claude Code uses a jail endpoint, its generated settings blank `ANTHROPIC_API_KEY`. `jail doctor` warns when `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` is forwarded to Claude Code. | An Anthropic key being sent to another server, or overriding the intended sign-in. |
| The config has no field for key values. `jail doctor` warns about literal keys in pi's `models.json`. `jail mcp add` warns about header and env values without `${VAR}`. | Keys stored in plaintext files. |

### Configuration integrity

| Control | Prevents |
|---|---|
| Endpoints and MCP definitions live outside every project home. jail regenerates each agent's MCP file on every launch, and stops if pi's file changed since jail wrote it. | An agent adding an MCP server, which is a program that later runs with the project's keys. An agent pointing an endpoint and its key at another server. |
| The shared skills directory and the context bundle are mounted read-only. | An agent changing skills or context that later runs load. |
| Projects are separate: mounts, forwarded keys, each agent's endpoint, project MCP servers, sessions, trust, sign-ins and uv state. A new project gets no sign-ins, unless it reuses the name of a deleted project whose state was kept. jail says so when that happens. | One project's sandbox reaching another's files or sessions. |

### Supply chain

| Control | Prevents |
|---|---|
| Each agent is pinned in the image build. pi is pinned by its official lockfile. Claude Code is pinned by version and sha256, and its release signature is checked against a pinned key. Base images and uv are pinned by digest. | Unreviewed dependency changes between builds. |
| Neither agent can update itself: updates are disabled and the install is read-only. | An agent switching to an unpinned version. |
| Model discovery code is root-owned in the read-only image. It sends the key only to the endpoint already configured for chat, at that endpoint's own `/models` URL. On servers that report it, it offers only loaded models. | An agent changing discovery code. Keys sent to another host. Requests that make the server load a model. |

### Console

| Control | Prevents |
|---|---|
| The API token reaches the browser only in the fragment of the URL that `jail console` opens and prints. No route serves it. | An agent reading the token through `host.docker.internal`, then using the console to add mounts, forward keys or open terminals. |
| The console binds `127.0.0.1`. It refuses any `Host` other than its own loopback address and any other site's `Origin`. Every API route requires the token in a header. The page has a strict CSP and loads no external assets. | A web page driving the console through DNS rebinding or cross-site requests. |
| Every edit carries the state revision it was based on. The console refuses an edit if a file it manages changed on disk since then. | Overwriting changes made in the CLI or by hand. |
| Console terminals and jobs start jail with Python's `-P` option, so their working directory is never on the import path. That directory is a mount root, which the sandbox can write. | A module planted in a mount root running on the host when you open a terminal or start a job. |

## Residual risks

| Risk | Cause | Mitigation |
|---|---|---|
| Data exfiltration over the network | Egress is open so that any provider URL works. | Mount only what a task needs. A future allowlist mode will restrict egress. |
| Access to services on the host's loopback | `host.docker.internal` reaches every `127.0.0.1` port. | Don't run unauthenticated services on loopback while a sandbox runs. A future allowlist mode will restrict this. |
| Vendor traffic during local-model runs | An agent may contact its vendor's API for some checks, even when its endpoint is a local server. Claude Code does this for WebFetch's domain check. | The image turns off each agent's telemetry and nonessential traffic where the agent allows it. For Claude Code, this is in managed settings that no other settings file can override. Checks not classed as nonessential still reach the vendor. |
| Model server misuse | The sandbox can use whatever key it holds. Some servers' admin keys can do more than inference. For example, an Unsloth Studio Full-access key can run tools on the host and delete models. | Give jail inference-only keys. |
| Keys visible to the agent | Forwarded keys are in the container environment. Any process can read them, and `docker inspect` shows them. | Forward only what an agent needs, using the per-agent lists, and `--only` for an MCP server one agent uses. Use scoped, revocable keys. |
| Plaintext sign-ins | Agents store their sign-ins in the project home, where the agent can read them. | The project directory is mode `0700`. Prefer environment keys, or a per-project sign-in you can revoke. |
| Write access to the start directory | Without a terminal, a start directory that no mount covers is mounted read/write. | In a terminal, the launcher asks first and offers read-only or not mounting it. Configure reference dirs with `--ro`. |
| Credential files not on the denylist | The denylist is fixed. For example, `~/.local`, `~/.cargo/credentials.toml` and `~/.vault-token` are not on it. | Mount project directories, never a dot-directory from your home. Your home directory itself can't be mounted. |
| Session files swapped during a run | jail checks a session file, then opens it by path. A running agent that swaps in a symlink between the two steps could make a fork copy a host file into its home. | Fork and prune a project's sessions when no run of it is open. |
| Git used by the agent | An agent can run git in work dirs: commit, push with any credentials it can reach, and write to `.git/hooks` and `.git/config`. | Mount repos read-only when a task only reads them. Review `git status`, `git log`, `.git/hooks` and `.git/config` on the host after a session. |
| Code that later runs on the host | The agent can edit anything in a work dir: build scripts, `.envrc`, editor tasks, CI workflows, and agent config in the repo such as hooks, extensions, `.mcp.json` and instruction files. | Review `git status` and `git diff` on the host after each session, before running anything from the repo or starting an agent there on the host. |
| Shared endpoints, MCP servers and skills | pi gets every endpoint meant for it. Every sandbox gets every shared MCP server, with its keys when they are set, and every shared skill. | Limit endpoints with `agents`. Add project-specific servers with `jail mcp add -P NAME`. Keep codebase-specific skills in that repo's skill directories. |
| Agent config in the project home | The home is writable, so the agent can change its own settings, skills, MCP servers and provider files. The changes persist into later runs. | Keep MCP servers in jail's definitions. If a session behaved unexpectedly, inspect the agent's files in the project home, or recreate the project. |
| Unpinned Debian packages | apt installs the current trixie versions at build time. | The base image digest is pinned. Rebuild deliberately. |
