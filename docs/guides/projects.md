# Projects, mounts and the launcher

How to start an agent, set up projects, and choose what each project can see. If you haven't yet, read [concepts](../concepts.md) for what a project is.

- [Start an agent](#start-an-agent)
- [What the launcher asks](#what-the-launcher-asks)
- [Create a project](#create-a-project)
- [Add work dirs and reference dirs](#add-work-dirs-and-reference-dirs)
- [Mount a directory for one run](#mount-a-directory-for-one-run)
- [Forward environment variables](#forward-environment-variables)
- [Set non-secret environment values](#set-non-secret-environment-values)
- [Change resource limits](#change-resource-limits)
- [Change the default project or agent](#change-the-default-project-or-agent)
- [Delete a project](#delete-a-project)

## Start an agent

```sh
cd ~/code/api
jail claude      # Claude Code
jail pi          # pi
jail             # the default agent (default_agent in the config)
```

The agent starts in the current directory. Pass flags to the agent after `--`:

```sh
jail claude -- --model opus
jail pi -- --thinking high
```

`jail shell` opens bash in the same sandbox instead. Both `pi` and `claude` are on the `PATH` there.

## What the launcher asks

In a terminal, jail asks up to three questions. Press Enter to accept the highlighted default.

1. **Project.** The default project is preselected. Choose "Create a new project" to set one up on the spot.
2. **Start directory.** Asked only if none of the project's mounts contains the current directory. The choices are:
   - Mount it read/write for this run (the default)
   - Mount it read-only for this run
   - Add it to the project as a work dir
   - Don't mount it, and start in the project's first mount
3. **Session.** Asked only if the agent has saved sessions for this directory in this project. The choices are to start a new session (the default), continue the most recent one, or pick an earlier one.

To skip a question:

| Question | Skipped when |
|---|---|
| Project | You pass `-P NAME`, or `JAIL_PROJECT` is set. |
| Start directory | A configured mount contains the directory. |
| Session | You pass `--session`, `--new-session`, `--continue`, `--resume`, or any arguments after `--`. |

Without a terminal, for example in a script, jail asks nothing and uses the defaults.

## Create a project

```sh
jail project create work
```

In a terminal, jail asks for:

1. **Directories**, one at a time. For each, choose read/write (a work dir) or read-only (a reference dir). Press Enter on an empty line to finish.
2. **Endpoints.** Copy each agent's endpoint and `pass_env` lists from an existing project, or start fresh. Starting fresh means each agent uses its own sign-in.

Leave out the name to be asked for it. Names use lowercase letters, digits, dashes and underscores, up to 40 characters.

Without a terminal, `jail project create work` creates an empty project in which each agent uses its own sign-in.

A new project never gets another project's sign-ins. Each agent signs in separately in each project. The one exception: if you reuse the name of a deleted project whose state was kept, the new project takes over that state, and jail tells you so.

## Add work dirs and reference dirs

```sh
jail mount add ~/code/api              # work dir: read/write
jail mount add ~/code/shared-lib --ro  # reference dir: read-only
jail mount list
jail mount remove ~/code/shared-lib
```

Mounts apply to every run of the project. Add `-P NAME` to change a project other than the default.

If you start an agent inside a reference dir, the start directory stays read-only.

jail refuses directories that overlap your home directory, credential stores or jail's own files. `jail mount list` shows whether each mount is still valid. See [security](../security.md#filesystem) for the full denylist.

## Mount a directory for one run

```sh
jail claude --mount ~/code/other-repo
jail claude --mount ~/datasets:ro
```

`--mount` is repeatable and lasts for one run. It works with `run`, `pi`, `claude` and `shell`.

To start somewhere other than the current directory, pass `--workdir PATH`.

## Forward environment variables

Keys stay in your shell environment. jail forwards a variable by name only; its value never appears in a file or on a command line.

```sh
jail project pass-env GITHUB_TOKEN                  # every agent
jail project pass-env OPENAI_API_KEY --agent pi     # pi only
jail project pass-env                               # show the list
jail project pass-env --clear                       # forward nothing
```

Each command replaces the whole list. A launch stops if a listed variable is unset.

You don't need to list endpoint keys or MCP server keys. jail forwards those automatically, and only to the agents that use them.

Use the per-agent list for keys only one agent should see. This matters for `ANTHROPIC_API_KEY`: Claude Code prefers it over its own sign-in. See [keys and Claude Code](models.md#keep-anthropic_api_key-away-from-claude-code).

## Set non-secret environment values

```sh
jail project env set GIT_AUTHOR_NAME "Me"
jail project env list
jail project env remove GIT_AUTHOR_NAME
```

These values are stored in `config.toml` as plain text. Never put secrets here; use `pass-env` instead.

## Change resource limits

```sh
jail project resources                         # show
jail project resources --memory 16g --cpus 8
```

The defaults are 8 GB of memory, 4 CPUs and 512 processes.

## Change the default project or agent

```sh
jail config default                            # show
jail config default --project work --agent claude
```

The default agent is what `jail` and `jail run` start.

## Delete a project

```sh
jail project delete work                 # keep sessions and sign-ins
jail project delete work --purge-state   # delete everything
```

Without `--purge-state`, the project's home directory stays on disk. Creating a project with the same name later reuses it. With `--purge-state`, jail also deletes the home directory, with its sessions and sign-ins, and the project's uv volume. jail refuses to purge a project while a run is using it.

You can't delete the default project. Change `default_project` first.
