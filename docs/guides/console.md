# Web console

`jail console` serves a local web page for everything the CLI manages, plus terminals for running agents. Use it when you'd rather click than type, or to keep several agents open in browser tabs.

The console calls the same code as the CLI and edits the same files. You can switch between the two freely.

- [Start the console](#start-the-console)
- [Pages](#pages)
- [Terminals](#terminals)
- [What stays in the CLI](#what-stays-in-the-cli)
- [Security](#security)

## Start the console

```sh
jail console
jail console --port 9000 --no-open
```

jail opens `http://127.0.0.1:8765/#token=...` in your browser and prints the same URL. The token in the URL is what lets the page talk to the console. To open the console in another tab, or after you close it, use the printed URL.

## Pages

| Page | What you can do there |
|---|---|
| Runs | Browse run history and each run's record. This is the start page. |
| Projects | Create projects. For each project: see its endpoints and totals, manage sessions, edit the global and project briefs and notes, view the rendered context bundle, and change mounts, endpoints, forwarded variable names, env values and limits. Delete the project. |
| Endpoints | Add, edit and remove endpoints. |
| MCP | Add, edit, enable and disable shared and project MCP servers. Import an agent's own MCP file. |
| Setup | Check image status and build it, run doctor, set config defaults, see shared skills, running containers and recent jobs. |
| Terminals | Run an agent or a shell for a project, one per tab. |

## Terminals

- A terminal runs `jail pi`, `jail claude` or `jail shell` in a real terminal session, so the agents stay interactive.
- It starts in one of the project's configured mounts.
- Terminals keep running while you switch pages. When you come back, the console replays their recent output.
- Closing a terminal tab ends its process, after you confirm.

## What stays in the CLI

Some things are only available in the CLI, on purpose:

- `--dry-run`, and agent arguments after `--`
- `--mount`, and starting in a directory that isn't one of the project's mounts
- `jail mcp import --from FILE`. The console never reads a host file you name.
- Editing `config.toml` and the MCP files directly, including agent-only endpoint settings such as `[endpoints.NAME.claude]`. The console keeps those settings when it saves an endpoint.

## Security

Every sandbox can reach the host's loopback, and so can any web page in your browser. The console is built to withstand both:

- It listens on `127.0.0.1` only.
- Every API and terminal request needs the token. The token exists only in the URL that `jail console` opens and prints. No page or route serves it, so a sandbox can't fetch it.
- Secret values are write-only. The console shows variable and header names with a set or unset flag, never the values.
- If a file the console edits changed on disk since you loaded the page, the console refuses the edit. Reload the page and try again.

The full list of controls is in [security](../security.md#console).
