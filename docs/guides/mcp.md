# MCP servers

How to give the agents MCP servers. You define each server once. jail converts it into each agent's own format every time an agent starts.

There are two kinds of server:

- **Shared** servers, which every project gets. They live in `~/.config/jail/mcp.json`.
- **Project** servers, which only one project gets. They live in `~/.config/jail/projects/NAME/mcp.json`. On a name clash, the project's server wins.

Both files are outside every sandbox, so an agent can't add a server to them.

- [Add a server](#add-a-server)
- [Give a server a key](#give-a-server-a-key)
- [List, edit, disable and remove servers](#list-edit-disable-and-remove-servers)
- [What can run in the sandbox](#what-can-run-in-the-sandbox)
- [Sign in to an OAuth server](#sign-in-to-an-oauth-server)
- [Import an existing pi mcp.json](#import-an-existing-pi-mcpjson)
- [Fix "changed outside jail"](#fix-changed-outside-jail)
- [Claude Code's own MCP servers](#claude-codes-own-mcp-servers)

## Add a server

```sh
# A local program (stdio). Everything after -- is the command.
jail mcp add fetch -- uvx mcp-server-fetch

# An HTTP server
jail mcp add docs --url https://example.com/mcp

# Only for Claude Code
jail mcp add legacy --url https://example.com/sse --transport sse --only claude

# Only for the project "work"
jail mcp add wiki --url https://wiki.example.com/mcp -P work
```

The next launch picks up the change. Other options include `--env KEY=VALUE` for stdio servers, `--timeout SECONDS`, `--disabled` and `--replace`. See the [command reference](../reference/commands.md#mcp-servers) for all of them.

## Give a server a key

Write the variable as `${NAME}` in a header or env value. Use single quotes so your shell doesn't expand it:

```sh
jail mcp add docs --url https://example.com/mcp --header 'Authorization: Bearer ${DOCS_TOKEN}'
jail mcp add search --env 'SEARCH_KEY=${SEARCH_KEY}' -- uvx search-mcp
```

At launch, jail forwards `DOCS_TOKEN` by name to the agents that get the server. You don't need to add it to `pass_env`.

If the variable is unset in your shell, jail leaves the server out of that run and says so:

```
jail: leaving out MCP server docs: DOCS_TOKEN not set
```

The run still starts. A missing token never blocks a project that doesn't need the server. `jail doctor` warns about it too.

`jail mcp add` warns if you store a header or env value as plain text instead of `${NAME}`. Variables work only in headers and env values, and only in the `${NAME}` form. See [variables](../reference/config.md#variables) for why.

## List, edit, disable and remove servers

```sh
jail mcp list                # shared servers
jail mcp list -P work        # everything "work" gets, marked shared or project
jail mcp disable docs        # keep it, but give it to no agent
jail mcp enable docs
jail mcp remove docs
jail mcp edit                # open the shared file in $EDITOR
jail mcp edit -P work        # open the project's file
```

`jail mcp edit` validates the file when you close the editor. The file format is in the [configuration reference](../reference/config.md#mcpjson).

## What can run in the sandbox

- **stdio servers run inside the container.** `uvx` servers work, because uv is in the image. `npx` servers don't, because the image has no npm. Servers that need Docker don't either: the container has no Docker socket.
- **HTTP servers** are reached over the network. For a server on the host, use `host.docker.internal` instead of `localhost`.
- **`sse` servers** work only in Claude Code. pi doesn't support that transport.

## Sign in to an OAuth server

```sh
jail mcp add tracker --url https://tracker.example.com/mcp \
  --oauth-client-id my-client --oauth-callback-port 8976
```

The sign-in redirects your browser to `127.0.0.1` inside the container, which the browser can't reach. When the redirect fails, copy the URL from the browser's address bar. Paste it into the agent's sign-in screen.

Each agent signs in separately, in each project.

## Import an existing pi mcp.json

jail takes over pi's `mcp.json` in each project home. If a project already had one before jail managed MCP, the launcher offers to import it. You can also import it yourself:

```sh
jail mcp import -P work               # into the project's own servers
jail mcp import --from ~/pi-mcp.json  # into the shared servers
```

- The imported servers are added to the ones the project already has. If a name exists in both, the import stops. Add `--replace` to replace the project's servers instead.
- pi-only options move into each server's `pi` block. `$NAME` becomes `${NAME}`.
- If a server can't be converted, or its name uses characters other than letters, digits, dashes and underscores, jail lists the problems and writes nothing.
- jail refuses to import a file in a project home that is a link to somewhere else. The sandbox could have planted it.

## Fix "changed outside jail"

jail regenerates each agent's MCP file on every launch. It stops instead of overwriting pi's file if something else changed it, for example `pi mcp add` inside the sandbox.

To keep the change, do one of these:

- Copy it into jail's definition with `jail mcp edit` (shared) or `jail mcp edit -P NAME` (project).
- Make the changed file the project's server list with `jail mcp import -P NAME --replace`.

## Claude Code's own MCP servers

Claude Code also reads MCP servers from its own sources:

- servers added with `claude mcp add` inside the sandbox, stored in the project home's `~/.claude.json`
- a repo's `.mcp.json`, after you approve it

jail doesn't manage these. Prefer jail's definitions, which the agent can't change.
