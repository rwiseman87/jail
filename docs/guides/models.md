# Models, endpoints and sign-ins

How to connect each agent to a model. Choose one of two ways:

- **The agent's own sign-in** (the `account` endpoint): your Claude account for Claude Code, or pi's built-in providers. This works the same as running the agent outside jail.
- **A jail endpoint:** a model server you define once in jail's config. Examples: Unsloth Studio, llama.cpp or LM Studio on the host, or a hosted API. Every project can use it, and both agents.

Each project picks one of these for each agent, and you can override the choice for a single run.

- [Sign in to Claude Code](#sign-in-to-claude-code)
- [Use pi's built-in providers](#use-pis-built-in-providers)
- [Add a model server](#add-a-model-server)
- [Set the context window](#set-the-context-window)
- [Choose which endpoint an agent uses](#choose-which-endpoint-an-agent-uses)
- [How model discovery works](#how-model-discovery-works)
- [Pin a model](#pin-a-model)
- [Give one agent extra settings](#give-one-agent-extra-settings)
- [Keep ANTHROPIC_API_KEY away from Claude Code](#keep-anthropic_api_key-away-from-claude-code)
- [Unsloth Studio](#unsloth-studio)

## Sign in to Claude Code

```sh
jail endpoint use account --agent claude   # the default for new projects
jail claude
```

Then run `/login` in Claude Code. The browser can't reach the container, so you sign in by hand:

1. Choose the option to copy the sign-in URL.
2. Open the URL in a browser on the host and sign in.
3. Paste the code the browser shows back into Claude Code.

The sign-in is stored in the project home. It is separate from Claude Code on the host and from every other project.

Instead of `/login`, you can forward a token or key:

```sh
jail project pass-env CLAUDE_CODE_OAUTH_TOKEN --agent claude   # from `claude setup-token`
```

For another provider that Claude Code supports, such as Amazon Bedrock, there are two steps. First, put the provider's settings in the project home's `~/.claude/settings.json`. Then forward its credentials with `pass-env --agent claude`.

## Use pi's built-in providers

```sh
jail endpoint use account --agent pi
jail project pass-env OPENAI_API_KEY --agent pi
jail pi
```

pi's built-in providers (Anthropic, OpenAI, OpenRouter and others) read their standard environment variables. Forwarding the variable is enough. You can also run `/login` inside pi.

For a provider jail doesn't manage, edit pi's own file, `~/.pi/agent/models.json` in the project home. jail never writes that file. Write each key as `"apiKey": "$NAME"`, and add `NAME` to pi's `pass_env`. A provider with no `models` list gets its models discovered, like a jail endpoint. A jail endpoint with the same name replaces the provider.

## Add a model server

```sh
export LOCAL_API_KEY=...                     # in your shell profile
jail endpoint add local --url http://host.docker.internal:8888 --key LOCAL_API_KEY
jail endpoint use local                      # make it this project's default
jail claude
```

- **`--url`** is the server's base URL, without `/v1`. Use `host.docker.internal` for a server on the host. Inside the container, `localhost` means the container itself.
- **`--key`** is the name of the variable that holds the key, not the key. jail forwards it by name, only to the agents that use the endpoint. Leave it out for a server that needs no key.

pi talks to the server's OpenAI-style API at `<url>/v1`. Claude Code talks to its Anthropic Messages API at `<url>`. Unsloth Studio, llama.cpp, LM Studio and vLLM serve both on one port, so one endpoint works for both agents. For a server that speaks only one API, add `--only pi` or `--only claude`.

`jail endpoint list` shows every endpoint and which agents of the project use it. `jail doctor` checks that each endpoint is reachable from the sandbox and lists the models it serves.

## Set the context window

```sh
jail endpoint add local --url http://host.docker.internal:8888 --key LOCAL_API_KEY \
  --context-window 65536 --replace
```

Set this to the context length your server loads the model with. Both agents then compact the conversation before they reach the server's limit.

`--replace` rebuilds the endpoint from the options you give. It keeps the [agent-only sub-tables](#give-one-agent-extra-settings), but it drops any other option you leave out. To change a single field, edit `context_window` with `jail config edit` instead.

Without it, pi assumes 128000 tokens. Claude Code assumes 1M for a model it doesn't recognize, so it may never compact and the server will reject long conversations.

## Choose which endpoint an agent uses

```sh
jail endpoint use local                    # every agent the endpoint is for
jail endpoint use local --agent pi         # only pi
jail endpoint use account --agent claude   # Claude Code back on its own sign-in
jail claude --endpoint local               # this run only
```

`jail endpoint use` changes the project's default. Add `-P NAME` for another project. `--endpoint` works with `run`, `pi` and `claude`.

pi gets every endpoint meant for it, so you can switch with `/model` while it runs. A new pi session starts on the project's endpoint for pi. Claude Code gets only the run's endpoint.

If the key of the run's endpoint is unset, the launch stops. If the key of one of pi's other endpoints is unset, pi starts without that endpoint and jail prints a warning.

## How model discovery works

You normally don't name a model. When an agent starts, it asks the endpoint's `GET <url>/v1/models` which models it serves:

- Some servers, such as Unsloth Studio, report which models are loaded. Only loaded models count. For other servers, every listed model counts.
- **pi** adds the models it finds. They have thinking turned on, so `/thinking` offers levels. If the session's model is no longer served because you loaded another one, pi switches to one that is.
- **Claude Code** points every model setting at the loaded model: the main model, the Opus, Sonnet and Haiku aliases, and the subagent model. Background tasks and subagents then never ask for a model the server doesn't have.

Load a different model on the server, start a new run, and both agents use it.

Discovery runs only through jail's launch commands. If you start `pi` by hand in `jail shell`, it doesn't load jail's discovery extension.

## Pin a model

```sh
jail endpoint add local --url http://host.docker.internal:8888 --key LOCAL_API_KEY \
  --model qwen3-coder-30b --replace
```

With `model` set, both agents use that model id and skip discovery.

## Give one agent extra settings

Settings that only one agent understands go in a sub-table of the endpoint. Edit them with `jail config edit`:

```toml
[endpoints.local.pi]
compat = { thinkingFormat = "qwen-chat-template" }

[endpoints.local.claude]
env = { API_TIMEOUT_MS = "600000" }
```

- `[endpoints.NAME.pi]` is merged into pi's provider entry. See [pi's models documentation](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models.md).
- `[endpoints.NAME.claude]` is merged into Claude Code's settings file. Its `env` table is merged one variable at a time. See [Claude Code settings](https://code.claude.com/docs/en/settings).

## Keep ANTHROPIC_API_KEY away from Claude Code

Claude Code uses `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` before its own sign-in. If you forward one of them for pi's Anthropic provider, Claude Code would silently use it too.

Put keys like these in pi's own list:

```sh
jail project pass-env ANTHROPIC_API_KEY --agent pi
```

When Claude Code uses a jail endpoint, jail blanks `ANTHROPIC_API_KEY` in its settings so the key never reaches the endpoint. `jail doctor` warns if one of these variables is forwarded to Claude Code. The exception is `ANTHROPIC_API_KEY` in Claude Code's own list on the `account` endpoint, where that key is how you sign in.

## Unsloth Studio

`jail init` writes an endpoint named `custom` for Unsloth Studio on the host: `http://host.docker.internal:8888`, with its key in `UNSLOTH_API_KEY`. Studio serves both agents' APIs on that port.

- **Use an Inference only key.** A Full-access key can run tools on the host and delete models, and the sandbox can use whatever key you give it.
- **Keyless access.** If Studio's keyless access is on, it accepts requests from the sandbox without a key.
