# How it works

cloud-alter-ego has two layers. The cheap layer costs no model tokens and runs through hooks. The
meaningful layer is one short line per turn that the agent writes itself.

## The hooks

| Event | Script | What it does |
|---|---|---|
| SessionStart | `tools/session_start.py` | Pulls the repo, repairs every Claude config on the machine, injects where the repo is, the active context, the full `preferences.md` and, when they fit the budget, the profile, a navigation file, the contexts per kind and the playbooks |
| UserPromptSubmit | `tools/auto_journal.py` | Writes the question (at most 400 characters) to the journal of the active context and pushes in the background |
| Stop | `tools/auto_journal.py` | Writes the answer (at most 400 characters), also an answer that has no question before it, and pushes; warns when the transcript stops being written |
| SubagentStop | `tools/auto_journal.py` | Writes one line per finished subagent: its task and its result |
| SessionEnd | `tools/save_session.py` | Saves the raw transcript and a readable `.md` in the context's `sessions/`, commits everything, pulls with rebase and pushes |
| PreToolUse (Bash, PowerShell) | `tools/block_ai_attribution.py` | Blocks any command with an AI attribution line |
| PreToolUse (Read, Grep, Glob, Bash, PowerShell, Agent) | `tools/force_delegation.py` | In a session on the largest model, blocks the 13th direct Read or shell call in a row until an agent on Sonnet or Haiku has been started |

`tools/install.py` registers all of them once. After that, `session_start.py` keeps every Claude
Code config on the machine in line by itself (`~/.claude`, any `~/.claude-<name>` and
`CLAUDE_CONFIG_DIR`): same hooks, same pointer block in the global `CLAUDE.md`. An account that is not
set up yet repairs itself as soon as any account on the same machine starts a session. New hooks work
from the next session start.

## What a journal line contains

- One line per question and per answer, at most 400 characters, with secrets masked first (so a secret
  is never cut in half) and injected blocks (`<system-reminder>`, `<task-notification>`,
  `<cross-session-message>`, `<local-command-*>`) left out.
- The whole masked text (20,000 characters per message) goes to a session file next to the journal,
  `sessions/YYYY-MM-DD-<session>.md`, one entry per question, answer and subagent result, up to 1.5 MB.
  When the session ends, `save_session.py` replaces it with the full transcript. The journal keeps the
  short line, the session file keeps the rest.
- An answer that starts without a question (a finished background task, a message from another session)
  is always recorded. It goes to the context of a line the agent wrote itself in the last half hour when
  it clearly shares words with it and no other context matches as well; otherwise to the context of the
  session.
- A line the agent writes with `note.py --context <slug>` makes that context the context of the running
  turn: the answer of that turn goes there too, together with the question. The next question starts in
  the context of the session again. `--set` changes the context of the session itself.
- `redact.py` also masks an Entra ID client secret glued to a word, `csrf_token` values and a password
  written out in a sentence (`the VNC password is ...`, `wachtwoord: ...`).

## Codex

Codex has no session-start hook. `install.py` therefore:

- sets `notify` in `~/.codex/config.toml` to `auto_journal.py --codex`, chaining any notify program you
  already had (it still runs first), so every Codex turn lands in the journal;
- adds a pointer block to `~/.codex/AGENTS.md` telling Codex to read `preferences.md` and write
  journal lines.

## Contexts

A context is a folder in `clients/`, `projects/` or `knowledge/` (one group deep is fine:
`knowledge/career/cv` is `career/cv`, or just `cv`). The active one is set per session in
`.current-context.d/<session id>`, so parallel sessions each keep their own. `.current-context` is the
device default for sessions that did not set one (both local and gitignored). Without either, everything
lands in the general journal: `clients/_unsorted/journal`, or a `journal/` folder at the top of the repo when
you use the grouped layout (`profile/preferences.md`, `playbooks/`, `knowledge/`, `journal/`, `sessions/`).
Both layouts are read and written as they are, nothing is moved. A renamed context keeps answering to its
old name through `aliases.md` at the top (lines like `old-name -> new-name`). The session id comes from `CLAUDE_CODE_SESSION_ID` or `--session <id>`.

```
python tools/note.py --new-client acme        # create from the template and make it active
python tools/note.py --new-project my-app
python tools/note.py --set acme               # switch, for this session
python tools/note.py --set acme --global      # device default
python tools/note.py --list
python tools/note.py "Pipeline failed on a missing config column, fixed by X"
```

Journal lines go to `<context>/journal/<year-month>.md`. `note.py` only writes; `auto_journal.py`
takes the line along in its next commit and push. The agent updates the context README only when
something structural changes (new stack facts, a solved incident, a new preference).

## Remembering what should always apply

When you say "from now on", "remember that" or correct how the agent works, the agent runs
`python tools/note.py --remember "<one short sentence>"`, the same as the `remember` tool of the Alter Ego
connector:

```
python tools/note.py --remember "I live in Utrecht"                     # profile (identity.md), the default
python tools/note.py --remember "My partner's name is Sam" --where personal    # personal.md, else the profile
python tools/note.py --remember "Never deploy on Fridays" --where rules # preferences.md, only when you ask for a rule
python tools/note.py --remember "Invoices go out on the 1st" --where acme      # README.md of that context
```

- Facts about you go to the profile, ways of working to the rules. The rules only grow when you explicitly
  ask for a working rule, never by the agent's own judgment.
- `--where` also takes a context through `aliases.md` and one group deep (`career/cv`). The grouped layout
  (`profile/identity.md`, `profile/preferences.md`) is found by itself.
- The same sentence (case and spacing ignored) is never added twice; an empty text and a text over 20,000
  bytes are refused; secrets are masked by `redact.py` first. Rules above 9,000 characters get a warning,
  because a longer text arrives cut off at the start of a session. Move specific rules to `skills/`.
- `auto_journal.py` commits and pushes the changed file with its next sync, like journal lines.
- Never store passwords, tokens or other secrets.

`python tools/note.py --open acme` is the local `open_context`: it prints the README (and the `RULES.md`
of its kind, if there is one) with the recent journal lines, without the lines of the hooks, and makes it
the context of the session. `--new-client`, `--new-project` and `--new-knowledge` accept a description
after the slug and write the journal line "Context created.".

## Why this split

Saving a transcript is mechanical and can be done for free by a hook. Deciding what is worth
remembering from a conversation can only be done by the agent, and that costs tokens. Limiting that
to one line per turn lets the memory grow without every turn rereading and rewriting half the repo.

The injected preferences are the exception: they go in verbatim on every start, because agents skip
files they are only pointed to. That is also why `preferences.md` must stay short. Claude Code cuts
hook output above roughly 10,000 characters down to a 2 KB preview; `session_start.py` warns when the
injection gets too long.

## Multiple devices

The tools find the repo path from their own location, so the same clone works on any device without
changes. Never hardcode a path in the tools: saving would then only work on the machine where that
path exists. Clone your private repo on every device and run `python tools/install.py` once there.

## Save a session by hand

When the hook did not run:

```
python tools/save_session.py <path-to-transcript.jsonl> <context-slug>
```

Transcripts live in `~/.claude/projects/<project>/<session-id>.jsonl`.

## Limits

- The hooks save the conversation (your text, the agent's text, which tools ran). Files created or
  edited during a session stay where they are; they belong in their own project repo.
- Remote Control sessions rarely end, so SessionEnd rarely fires for them. That is exactly why the
  journal is written per turn by `auto_journal.py`.
