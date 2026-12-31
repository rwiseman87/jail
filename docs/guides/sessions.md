# Sessions and run history

How to resume, name and clean up the agents' saved sessions, and how to look back at past runs. Sessions are stored in the project home, so each project has its own.

- [Resume a session](#resume-a-session)
- [Name a session](#name-a-session)
- [Find a session](#find-a-session)
- [Fork a session](#fork-a-session)
- [Delete old sessions](#delete-old-sessions)
- [One run per project](#one-run-per-project)
- [See past runs](#see-past-runs)

## Resume a session

In a terminal, the launcher offers to resume when the agent has saved sessions for the current directory. To decide up front, pass one of these options:

```sh
jail claude --continue          # the most recent session in this directory
jail claude --resume ID         # a specific session, by its full id from `jail session list`
jail claude --new-session       # a new session, without asking
jail claude --session auth      # the session named "auth"
```

The same options work with `jail pi` and `jail run`. Use only one of them at a time. `--resume` needs the exact id. Use `--session` with a name for something easier to type.

## Name a session

```sh
jail claude --session auth      # first time: start a new session called "auth"
jail claude --session auth      # later: resume it
```

If no session has the name yet, jail starts a new session and gives it the name when the run ends.

You can also name an existing session:

```sh
jail session list
jail session name auth 3f9a2c1e
jail session unname auth        # the session itself stays
```

Wherever a command takes a session reference, you can give a session id, an unambiguous id prefix, or a name. If both agents have a match, add `--agent pi` or `--agent claude`.

Names are stored on the host in `~/.config/jail/projects/NAME/named-sessions.json`, outside the sandbox.

## Find a session

```sh
jail session list               # every session in the project
jail session list --agent pi
jail session search "failing test"
```

`search` looks for the text in session transcripts and shows the first 5 matches. Use `--limit` for more.

## Fork a session

```sh
jail session fork auth --name auth-alt
```

A fork copies the session to a new id and leaves the original unchanged. Use it to try a different approach from the same starting point.

## Delete old sessions

```sh
jail session prune                  # older than 30 days, after asking
jail session prune --older-than 7 --yes
```

Pruning also removes any names that point at the deleted sessions.

Fork and prune a project's sessions while no run of that project is open. See [session files swapped during a run](../security.md#residual-risks).

## One run per project

Only one run per project can be active at a time, because runs share the project home. A second run fails with this message instead of corrupting the agent's files:

```
project 'work' is already in use by another jail run; wait for it to finish or use another project
```

To work on two things at once, use two projects.

## See past runs

```sh
jail history               # recent runs
jail history -P work -n 50
jail logs                  # output of the most recent run
jail logs 7c1e             # output of a run, by id or id prefix
jail ps                    # jail containers running now
```

Every real launch writes a record to `~/.config/jail/runs/<id>.json`. The record holds the project, agent, endpoint, session name, start directory, mounts, the names of the forwarded variables, the image, the container name, the command, the start and end times, and the exit code. It never holds environment values or prompts.

When the container exits, jail saves its output to `~/.config/jail/runs/<id>.log`. `jail logs` prints it. While a run is still going, `jail logs` asks Docker for the container's output instead.
