# Changelog

All notable changes to this template are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.10.0] - 2026-12-22

### Added

- `python tools/note.py --remember "<text>" [--where profile|personal|rules|<context>]`, the same as the `remember`
  tool of the Alter Ego connector. The default is the profile (`identity.md`, or `profile/identity.md` in the
  grouped layout), `personal` is `personal.md` when it exists (else the profile), `rules` is `preferences.md`
  and only for a working rule the user asked for, and a context name (also through `aliases.md` and one group
  deep) is the README of that context. The same line (case and spacing ignored) is never added twice, an empty
  text and a text over 20,000 bytes are refused, secrets are masked by `redact.py` before anything is written,
  and rules above 9,000 characters give a warning. Like the connector it writes no journal line.
- `auto_journal.py` commits and pushes `identity.md`, `personal.md`, `preferences.md` and `profile/` with its
  sync, so a remembered line leaves the device like a journal line.
- `note.py --open <slug>`, the local `open_context`: the `RULES.md` of its kind, the README and the recent
  journal lines (without the lines of the hooks), and it makes the context the context of the session.
- `note.py --new-knowledge <slug> "<description>"`, and `--new-client` and `--new-project` take an optional
  description that replaces the placeholder line of the README. A new context gets the journal line
  "Context created.".
- `preferences.md`, `WORKFLOW.md` and `README.md` say when the agent calls `--remember`: "from now on",
  "remember that" or a correction of how it works. Facts about the user go to the profile, ways of working to
  the rules. Never passwords or other secrets.
- `tests/test_remember.py`.

### Changed

- `session_start.py` injects what the connector's `start` gives, as far as it fits: the rules (always whole),
  the profile (not while it is only the template), a navigation file next to the rules (`navigation.md` or
  `navigatie.md`), the contexts per kind (clients, projects, knowledge, one group deep), the playbooks
  (`playbooks/` or `skills/`) and a line with the length budget. An extra that does not fit is replaced by a
  pointer, the rules are never cut. The limit is 9,800 characters because Claude Code cuts a hook text above
  roughly 10,000, and the start text is shorter.
- The sample `preferences.md` is a few lines shorter, so the default start text fits.

### Fixed

- The sync lock holds the pid of the process that took it. A lock left by a process that died is taken over
  after 5 seconds instead of blocking every sync for 10 minutes; a lock of a running process is respected.
- A stale `.git/index.lock` (left by an aborted git: timeout, kill, full disk) is removed when it is older than 2 minutes and no git process
  is active, so it no longer blocks every later sync.

## [0.9.0] - 2026-12-22

### Added

- `auto_journal.py` records the result of every subagent (`SubagentStop` hook, registered by
  `session_start.py` and listed in `install.py`): one line with its task and its result. Internal agents
  without a type are skipped.
- A session file next to the journal, `sessions/YYYY-MM-DD-<session>.md`, with the whole masked text of every
  question, answer and subagent result (20,000 characters per message, 1.5 MB per file). `save_session.py`
  replaces it with the full transcript at the end of the session, also when the session moved to another
  context.
- An answer that starts without a question of the user (a finished background task, a message from another
  session) is always recorded. It goes to the context of a line the agent wrote itself in the last half hour
  when it clearly shares words with it (at least three) and no other context matches as well.
- A line written with `note.py --context <slug>` sets the context of the running turn: its answer goes there,
  with the question, and the next question starts in the context of the session again.
- `note.py` and the hooks read contexts in `knowledge/` (also one group deep, `career/cv` or just `cv`), the
  grouped layout (general journal and `sessions/` in a `journal/` folder at the top, `preferences.md` in
  `profile/`) next to the classic one, and `aliases.md` (lines like `old -> new`) for renamed contexts.
- `tests/test_logging.py` for all of the above.

### Changed

- Automatic journal lines are cut at 400 characters (were 180 for a question and 260 for an answer), and an
  answer is its own line (`A: ...`) instead of `Q: (answer) | A: ...`. Secrets are masked before cutting, and
  injected blocks (`<system-reminder>`, `<task-notification>`, `<cross-session-message>`, `<local-command-*>`)
  are left out of lines and of the readable session `.md`.
- `auto_journal.py` adds `knowledge/`, `journal/` and `sessions/` to the automatic commit, only the folders
  that exist.
- `tools/redact.py` also holds `turn_line()` and `session_text()`.

### Fixed

- `redact.py` masks an Entra ID client secret glued to a word, `csrf_token` values and a password written
  out in a sentence, also in Dutch (`the VNC password is ...`, `het wachtwoord is ...`, `wachtwoord: ...`).
  A sentence like "the password is required" is left alone.
- A prompt with an image (a list of blocks) no longer breaks the hook, and a task notification no longer
  counts as the last question.

## [0.8.1] - 2026-12-22

### Changed

- `README.md` catches up with the Alter Ego connector: SharePoint, Azure Blob Storage and Amazon S3 (and
  S3-compatible storage) as storage options, Mistral among the chats, the history import, the journal hooks
  for Claude Code and Codex, the grouped folder layout and `aliases.md` it reads, and the encrypted outbox.
  The table on concurrent writes lists SharePoint, Azure Blob Storage and Amazon S3.

### Fixed

- `tools/run_routine.sh` compares the allowed hours as numbers, so an hour below 10 written as `8` matches
  `08` and the documented crontab example runs (#7).

## [0.8.0] - 2026-11-13

### Added

- `tools/force_delegation.py`, a PreToolUse hook: in a session on the largest model it blocks the 13th
  direct Read or shell call in a row until an agent on Sonnet or Haiku has been started. Grep, Glob,
  calls inside a subagent and `note.py` do not count. `CLOUD_ALTER_EGO_MAX_DIRECT` changes the limit.
  `session_start.py` registers it on every config of the machine, `install.py` and `WORKFLOW.md` list it.
- Tests for the delegation hook (limit, reset by a cheap agent, what is not counted).
- `tools/redact.py` also masks long hex API keys (`key_` followed by 64 or more hex characters).

### Changed

- `tools/firefox_profile.py` gives every call its own profile copy (`<profile>-<pid>-<random>`), so
  parallel sessions no longer break each other, removes the copy on quit and cleans copies of dead
  processes. `token()` caches the token until 10 minutes before it expires, written atomically.
- `skills/token-economy.md`: delegating small steps is the fifth big cost, with the rule to hand an agent
  a block of work and let it report only the end result. Explained in `preferences-background.md`.
- `skills/timesheet-proposal.md`: journals are not complete, so search the chats of the day too; give net
  hours for overlapping parallel chats straight away, with gross hours in a separate column.
- `skills/writing-style.md`: say missing data concretely in the first person, and no exact clock times.
- `skills/when-it-fails.md`: a subsession without a start tool goes through a spawn-task chip.
- `preferences.md`: never guess which file, mail, ticket or pipeline is meant, nothing unrequested, done
  means visible where the user looks, and delegate blocks of work.

## [0.7.0] - 2026-10-29

### Added

- `tools/redact.py` masks tokens (GitHub, Anthropic, OpenAI, Slack, AWS, Google, Entra ID secrets, JWTs, bearer
  tokens), private keys and `password=`-style values. `note.py` runs every journal line through it and
  `save_session.py` masks both the saved transcript and its Markdown copy, so a secret in a question, an
  answer or a tool output no longer reaches Git.
- `tests/` pins the behaviour of the hooks: masking, the journal format and the attribution block.
- `techniques/client-environments.md` with the rules for work inside a client environment.

### Changed

- `preferences.md` is about 800 characters shorter, leaving room for your own rules under the 9,000
  character limit. The client environment rules moved to `techniques/client-environments.md`, with a pointer.
- README splits the core (hooks, `note.py`, `redact.py`, tests) from the optional parts, says which tools are
  Windows or Linux only and explains how this repo and the Alter Ego connector work together.
- `skills/README.md` splits core skills from examples from real work.

## [0.6.0] - 2026-10-29

### Added

- `tools/firefox_profile.py` opens a page or gets a Microsoft token through a copy of a signed-in Firefox
  profile (one profile per client), without touching the user's own Firefox and without a login.
- Routines keep one fixed session each, so a routine shows up once in Remote Control. `run_routine.sh`
  gains `--idle`, `--codex`, secrets from a key vault per routine (`tools/routines/<name>.secrets`) and a
  hand-off to the systemd unit of `tools/server`, which picks up the prompt and continues after an outage.
- `run_routine.ps1` runs in a hidden worker that owns the lock for the whole run, schedules a retry just
  after the reset when Claude or Codex hits its usage limit, and supports `-Codex`.
  `tools/test_routine_recovery.ps1` checks that logic offline.
- `start_agents.ps1` starts a session with Claude in Chrome when `chrome` is true in `sessions.json`.
- `tools/start_chatgpt.ps1` starts the ChatGPT desktop app at logon when it is not running.
- Skills `devices`, `writing-style`, `pipeline-incident`, `ticket-analysis`, `morning-routine`,
  `timesheet-proposal`, `ai-usage-indicators`, `stock-analysis` and `loop-page-editing`.
- `remote-control-sessions`: Claude in Chrome at start and what to do on a git sync warning. `routines`:
  dispatch from a claude.ai routine to a server, and a routine closes its own session at the end.

### Changed

- Routines run on Sonnet: executing a runbook needs no top model.
- Routine runners pull with merge instead of rebase.

## [0.5.0] - 2026-10-29

### Added

- Skills `when-it-fails` (the ladder to walk before writing "cannot"), `model-routing` (who does what,
  bulk work with the smallest model), `token-economy` (measure and reduce what sessions cost) and
  `signing-in` (the order to try before any login).
- `tools/token_usage.py` shows token use per session, subagent and routine for a time window.
- `tools/session_start.py` sets `autoCompactWindow` and the idle-compact and subagent-model environment
  variables when they are missing.
- Sync health: `tools/auto_journal.py` writes `.auto-journal/sync-status.json`, repairs a stuck rebase or
  merge, and prints a warning at the next prompt and at session start when the sync is stuck.
- Working rules with background: fix the cause, build with the environment, a ticket means only that,
  changing a client item makes you its owner, done means saved and synced, no draft while the
  investigation runs, one session per ticket, and offer a phone route when the user is away.

### Changed

- `tools/auto_journal.py` pulls with fetch and merge instead of rebase and autostash, and pushes to the
  named branch.
- `preferences.md` is shorter, so it stays under the 9,000 character limit.

### Fixed

- `tools/server/session-state`: a notification arriving during a turn now clears finished background
  tasks instead of being skipped.

## [0.4.0] - 2026-10-15

### Added

- The journal context is per session (`.current-context.d/<session id>`, `note.py --session`, and
  `--global` for the device default), so parallel sessions no longer write into each other's journal.
- `tools/watch_sessions.ps1` resumes dropped Remote Control sessions from `tools/sessions.json` on their
  own id, and `tools/type_into_session.ps1` types into a running session, for example `/rename`.
- A scheduled-routine runner (`tools/run_routine.sh`, `tools/run_routine.ps1`, `tools/routines/`) and
  the self-learning pattern: a routine reads `skills/learnings/<routine>.md` at start and appends its
  lessons after every run (`skills/routines.md`).
- A Linux server kit (`tools/server/`): a systemd unit per Remote Control session that continues after
  an outage, a `batch` wrapper that throttles heavy jobs, and a load guard, explained in
  `techniques/linux-server-sessions.md`.
- Skills `client-message-writing` and `devops-board-update`. Skills follow one structure: when to use,
  the steps, a check step and, for recurring work, a self-learning step.
- Working rules with background: the answer in the first sentence, do it yourself, what was switched
  off stays off, no sign-in popups, continue another agent's work, done only after the real result
  through the real route, report the real error, a broad search before "nothing found", check where
  something runs, split long tasks in parallel, and installer tests only with an isolated `HOME`.

### Changed

- `remote-control-sessions`: rename a running session with `/rename`, one process per session, how to
  prove Remote Control is active, and an offline checklist. `client-presentation` and
  `whatsapp-web-reading` start with when to use them and end with a check.

### Fixed

- A question sent during a running turn now counts as the prompt, and task notifications,
  cross-session messages and local command output are no longer logged as questions. This removes a
  false "transcript not written" warning.
- `save_session.py` keeps one copy per session and skips transcripts over 50 MB.

## [0.3.0] - 2026-10-08

### Added

- Working rules with background: client builds and deploys through the client's own CI with containers
  built in the pipeline, the Git Bash path conversion for az, visible agent work, no offers the user
  did not make, tone in documents the reader reads, updating existing client documents, and mail
  drafts through Graph as HTML.
- Technique `entra-id-and-oauth`: an MCP server behind Entra ID (client credentials for Claude, the
  AADSTS9010010 resource rule, access through Assignment required and app roles, a role for a group
  of key users, on-behalf-of).
- Technique `azure-app-service`: persistent data under `/home`, the Kudu VFS API, a quiet log stream,
  and syncing app data to git through the pipeline instead of a token in the app.
- Skill `client-presentation`: one message per slide, and only what is asked when updating a deck.
- Skill `whatsapp-web-reading`: pairing with a phone number, background tabs and reading poll votes.

## [0.2.0] - 2026-09-30

### Added

- `.gitattributes` with a union merge for journals (`**/journal/*.md`). Parallel sessions and devices
  append to the same journal; a pull with rebase now keeps both sides instead of stopping on a conflict.
- Skill `client-presentation`: co-branded slide decks for a client, reusing an existing format first,
  with slide copy rules and three checks when no visual render is available.
- Skill `context-doctor`: periodic check-up of the repo covering git state, unmerged branches, indexes,
  duplicate facts, local agent memory files and agent instruction files.
- Technique `microsoft-365-groups-and-guests`: device-code sign-in to a second tenant, inviting guests,
  finding dead addresses from bounces and automatic replies, and moving leavers to an archive group.
- Working rules with background: work in the user's own folder, keep solutions simple, "push" means
  all pending work, permission to run applies once, rebuild every field of an export, only real
  changes from tool exports, report done only after a full check, never use a pasted password, write
  messages in the user's voice, and move knowledge out of local agent memory files.
- Project template section for project-specific skills and tools.

### Fixed

- `save_session.py` aborts a failed `pull --rebase` instead of leaving the repo halfway through a
  rebase, which blocked every later hook. The local commit goes out with the next successful save.

## [0.1.0] - 2026-09-25

### Added

- First release: session hooks (auto journal, session save, session start), installer with uninstall,
  attribution block hook, Codex notify chaining, default working rules, skills and techniques.

[0.6.0]: https://github.com/SebastiaanBoon/alter-ego/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/SebastiaanBoon/alter-ego/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/SebastiaanBoon/alter-ego/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/SebastiaanBoon/alter-ego/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/SebastiaanBoon/alter-ego/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/SebastiaanBoon/alter-ego/releases/tag/v0.1.0
