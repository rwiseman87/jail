# Skills, briefs and notes

How to give the agents standing knowledge: skills they can load, and a brief and notes that jail adds to their system prompt. You manage all of these on the host. The agents can read them but can't change them.

- [Share skills with every project](#share-skills-with-every-project)
- [Skills for one codebase](#skills-for-one-codebase)
- [Skills for one agent](#skills-for-one-agent)
- [Write a brief](#write-a-brief)
- [Add notes](#add-notes)
- [How the context reaches the agent](#how-the-context-reaches-the-agent)

## Share skills with every project

```sh
cp -R ~/my-skills/code-review "$(jail skills path)/"
jail skills list
```

A skill is a directory that contains a `SKILL.md`. Every skill in the shared directory, `~/.config/jail/skills/`, is visible to both agents in every project.

The directory is mounted read-only at `~/.agents/skills` in the container. pi reads that directory directly. Claude Code reads `~/.claude/skills`, which jail creates as a link to it.

Read-only has two effects. An agent can't change a skill that every project loads, and it can't save new skills there.

## Skills for one codebase

Keep skills that only one repo needs inside that repo. The agents load them when the repo is mounted:

| Agent | Reads skills from |
|---|---|
| pi | `.pi/skills` and `.agents/skills` in the repo |
| Claude Code | `.claude/skills` in the repo |

## Skills for one agent

A skill in pi's own `~/.pi/agent/skills` in a project home is visible to pi only.

If Claude Code's `~/.claude/skills` in a project home is a real directory instead of jail's link, Claude Code sees only the skills in it, not the shared ones. `jail doctor` warns about this. It also warns about skills left in a project home's own `~/.agents/skills`, which the shared directory hides.

Your host's `~/.pi`, `~/.agents` and `~/.claude` are not visible in the sandbox.

## Write a brief

```sh
jail brief edit                # this project's brief, in $EDITOR
jail brief edit --global       # the brief every project gets
jail brief show
```

A brief is standing instructions: what the project is, how to build and test it, conventions to follow. Use the global brief for instructions you would otherwise copy into every project's `CLAUDE.md` or `AGENTS.md`. Each project home has its own copies of those files, so they aren't shared.

Add `-P NAME` to work on another project's brief. `jail brief path` prints where the file is.

## Add notes

```sh
jail note add "Tests use pytest, not unittest"
jail note add --global "Prefer small, focused commits"
jail note list
```

A note is a short, timestamped fact. The agents see the 20 most recent global notes and the 20 most recent project notes, newest first. `jail note path` prints the notes directory. To edit or delete a note, edit or delete its file there.

## How the context reaches the agent

On every launch, jail renders one file, the **context bundle**, in this order:

1. the global brief
2. recent global notes
3. the project brief
4. recent project notes

Global sections are left out while they're empty. The bundle is mounted read-only at `~/.jail/context.md`. Both agents add it to their system prompt: Claude Code with `--append-system-prompt-file`, pi with `--append-system-prompt`.

Keep in mind:

- **Resumed Claude Code sessions keep their old context.** Claude Code records the system prompt when a session starts. Start a new session to pick up edits to briefs and notes.
- **`jail shell` doesn't add it.** If you start an agent by hand in `jail shell`, the file is there to read, but it isn't in the system prompt.
- **The bundle never contains secrets.** It holds only the text of your briefs and notes.
