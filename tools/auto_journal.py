"""
Writes a journal line after every question and every answer, without the agent having to
remember it, and pushes the journals right away.

What a line is: one line of at most 400 characters per question and per answer, secrets masked and
injected blocks (<system-reminder>, <task-notification>, ...) left out. The whole masked text goes to a
session file next to the journal (sessions/YYYY-MM-DD-<session>.md), which save_session.py replaces by
the full transcript when the session ends. An answer that starts without a question of the user (a
finished background task) is always recorded. The result of every subagent is recorded too.

Why: when logging depends on the model calling note.py itself, conversations get lost. And
sessions are only saved at SessionEnd, while Remote Control sessions hardly ever end. This makes
the logging independent of the model.

Calls:
  Claude Code, UserPromptSubmit, Stop and SubagentStop hooks (JSON on stdin):
      python tools/auto_journal.py
  Codex, notify (JSON as the last argument). An existing notify program is chained first, so
  whatever you already had there keeps working:
      python tools/auto_journal.py --codex [original program and arguments...] <json>
  Background sync (the script starts this itself):
      python tools/auto_journal.py --sync

Never fails hard: every error is swallowed and written to .auto-journal/errors.log, so a session
never gets stuck on it.
"""
import contextlib
import datetime
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "tools"))
import note  # noqa: E402
from redact import session_text, turn_line  # noqa: E402

STATE = os.path.join(BASE, ".auto-journal")
SYNC_STAMP = os.path.join(STATE, "last-sync")
LAST_LINE = os.path.join(STATE, "last-line")
LOCK = os.path.join(STATE, "sync.lock")
LOG = os.path.join(STATE, "errors.log")
STATUS = os.path.join(STATE, "sync-status.json")
SESSION_FILE_LIMIT = 1_500_000  # bytes; a session file that is this big stops growing
ORPHAN_WORDS = 3  # words an answer without a question must share with a line the agent wrote
# What a sync commits: contexts, journals and the files that note.py --remember writes to (profile, rules, personal)
SYNC_PATHS = ("clients", "projects", "knowledge", "journal", "sessions", "identity.md", "personal.md",
              "preferences.md", "profile")
SYNC_EVERY = 0  # right after every question and answer; the lock prevents parallel syncs
# Without this flag Windows opens a console window for every git and python call.
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def clean(text, limit):
    text = re.sub(r"<[^>]+>.*?</[^>]+>", " ", text, flags=re.S)
    text = re.sub(r"\s+", " ", text).strip()
    text = text.replace(chr(0x2014), ",").replace(chr(0x2013), ",")  # em and en dash
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def log_error(msg):
    try:
        os.makedirs(STATE, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(datetime.datetime.now().isoformat() + " " + msg + "\n")
    except Exception:
        pass


def tail_lines(path, max_bytes=3_000_000):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(max(0, size - max_bytes))
        data = f.read().decode("utf-8", "ignore")
    lines = data.splitlines()
    return lines[1:] if size > max_bytes else lines


def texts(content, kind):
    if isinstance(content, str):
        return [content] if kind == "user" else []
    out = []
    for part in content or []:
        if isinstance(part, dict) and part.get("type") == "text":
            out.append(part.get("text", ""))
    return out


SYSTEM_MARKERS = ("<task-notification", "<cross-session-message", "[SYSTEM NOTIFICATION", "<local-command-")


def as_text(value):
    """A prompt is a string, or a list of blocks when an image is attached."""
    return value if isinstance(value, str) else " ".join(texts(value, "assistant"))


def entry_text(e):
    """(kind, text) of an entry that starts a turn: kind "prompt" for a real question, "system" for a task
    notification, a message from another session or local command output; None for anything else. A message
    sent during a running turn is stored as an attachment of type queued_command in the transcript."""
    if e.get("type") == "attachment":
        a = e.get("attachment") or {}
        if a.get("type") != "queued_command":
            return None, ""
        t = as_text(a.get("prompt") or "")
    elif e.get("type") == "user" and not e.get("isMeta"):
        content = e.get("message", {}).get("content")
        if isinstance(content, list) and not texts(content, "assistant"):
            return None, ""  # only tool results
        t = " ".join(texts(content, "user"))
    else:
        return None, ""
    if not t.strip():
        return None, ""
    return ("system" if any(m in t for m in SYSTEM_MARKERS) else "prompt"), t


def prompt_text(e):
    """Text of a real question, or "". Task notifications, messages from other sessions and local
    command output are not questions."""
    kind, text = entry_text(e)
    return text if kind == "prompt" else ""


def from_claude(hook):
    """(who, question, answer) of the turn that just ended. The question is "" when the turn started without one
    (a task notification, a message from another session): the answer is recorded all the same."""
    path = hook.get("transcript_path")
    if not path or not os.path.exists(path):
        return None
    entries = []
    title = None
    for line in tail_lines(path):
        try:
            e = json.loads(line)
        except Exception:
            continue
        if e.get("type") == "custom-title":
            title = e.get("customTitle") or title
        entries.append(e)
    start_idx, kind, text = None, None, ""
    for i in range(len(entries) - 1, -1, -1):
        k, t = entry_text(entries[i])
        if k and (k == "system" or turn_line(t)):
            start_idx, kind, text = i, k, t
            break
    if start_idx is None:
        return None
    answer = []
    for e in entries[start_idx + 1:]:
        if e.get("type") == "assistant":
            answer.extend(texts(e.get("message", {}).get("content"), "assistant"))
    who = "claude " + (title or hook.get("session_id", "")[:8])
    return who, text if kind == "prompt" else "", answer[-1] if answer else ""


def session_name(hook):
    path = hook.get("transcript_path")
    if path and os.path.exists(path):
        for line in reversed(tail_lines(path, 1_000_000)):
            if '"custom-title"' in line:
                try:
                    return json.loads(line).get("customTitle")
                except Exception:
                    pass
    return hook.get("session_id", "")[:8]


def prompt_state(session_id):
    return os.path.join(STATE, "prompt-" + re.sub(r"[^A-Za-z0-9-]", "", session_id or "x") + ".txt")


def on_prompt(hook):
    """UserPromptSubmit: log the question right away, independent of the transcript."""
    prompt = hook.get("prompt") or ""
    if not turn_line(prompt) or any(m in prompt for m in SYSTEM_MARKERS):
        return
    os.makedirs(STATE, exist_ok=True)
    note.clear_touched(hook.get("session_id"))  # a new question: the context of the previous turn is done
    with open(prompt_state(hook.get("session_id")), "w", encoding="utf-8") as f:
        f.write(prompt)
    write("claude " + (session_name(hook) or ""), prompt, "", hook.get("session_id"))
    maybe_start_sync()
    # Stdout of UserPromptSubmit lands in the context, so a stalled sync is noticed every turn.
    warning = health(full=False)
    if warning:
        print(warning)


def on_stop(hook):
    """Stop: log the answer, and warn when the transcript is not being written."""
    session = hook.get("session_id")
    result = from_claude(hook)
    state = prompt_state(session)
    asked = ""
    if os.path.exists(state):
        with open(state, encoding="utf-8") as f:
            asked = f.read()
    if not result:
        return
    who, prompt, answer = result
    if prompt and asked and clean(asked, 180) != clean(prompt, 180):
        with contextlib.redirect_stdout(io.StringIO()):
            note.append(note.current_context(session), "[auto " + who + "] WARNING: the transcript of this session is not "
                        "being written (the last question is missing). Probably two processes run on the same "
                        "session. See skills/remote-control-sessions.md.")
        return
    if prompt:
        write(who, "", answer, session, asked=prompt)
    else:  # an answer without a question of the user: always recorded
        write(who, "", answer, session, asked="", orphan=True)
    note.clear_touched(session)
    maybe_start_sync()


def subagent_transcript(path):
    """(task, model) from the subagent's own transcript: its first user message and first model."""
    prompt, model = "", ""
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            m = e.get("message") or {}
            if not prompt and e.get("type") == "user":
                prompt = as_text(m.get("content"))
            if not model and e.get("type") == "assistant":
                model = m.get("model") or ""
            if prompt and model:
                break
    return prompt, model


def on_subagent(hook):
    """SubagentStop: one line per finished subagent in the journal of the main session. Fields as documented for
    Claude Code hooks: agent_type, agent_transcript_path, last_assistant_message. Claude Code's own internal
    agents (prompt suggestions) have an empty agent_type and are skipped."""
    kind = (hook.get("agent_type") or "").strip()
    if not kind:
        return
    path = hook.get("agent_transcript_path")
    prompt = ""
    if path and os.path.exists(path):
        try:
            prompt = subagent_transcript(path)[0]
        except OSError:
            pass
    answer = as_text(hook.get("last_assistant_message") or "")
    line = ("[auto subagent " + turn_line(kind, 60) + "] task: " + (turn_line(prompt, 200) or "(unknown)")
            + " | result: " + (turn_line(answer) or "(empty)"))
    slug = turn_context(hook.get("session_id"))
    append_line(slug, line)
    write_session(slug, hook.get("session_id"), "claude", "Subagent " + kind,
                  "Task: " + session_text(prompt) + "\n\nResult: " + session_text(answer))
    maybe_start_sync()


def from_codex(payload):
    if payload.get("type") != "agent-turn-complete":
        return None
    inputs = payload.get("input-messages") or payload.get("input_messages") or []
    prompt = inputs[-1] if inputs else ""
    answer = payload.get("last-assistant-message") or payload.get("last_assistant_message") or ""
    thread_id = str(payload.get("thread-id") or payload.get("thread_id") or "")
    thread = (thread_id or str(payload.get("turn-id") or ""))[:8]
    return "codex " + thread, prompt, answer, thread_id or None


def words(text):
    return set(re.findall(r"[a-z0-9]{4,}", (text or "").lower()))


def orphan_context(answer):
    """The context of a line the agent wrote itself a moment ago, when this answer (which has no question
    before it) clearly shares words with it and no other context matches as well. Else ""."""
    try:
        with open(os.path.join(STATE, "recent-notes.json"), encoding="utf-8") as f:
            items = json.load(f)
    except (OSError, ValueError):
        return ""
    mine = words(answer)
    scored = sorted(((len(mine & words(i.get("text"))), i["slug"]) for i in items
                     if time.time() - i.get("time", 0) < note.RECENT_TTL and note.context_dir(i.get("slug"))), reverse=True)
    if not scored or scored[0][0] < ORPHAN_WORDS:
        return ""
    if any(n == scored[0][0] and slug != scored[0][1] for n, slug in scored[1:]):
        return ""  # two contexts match equally well: do not guess
    return scored[0][1]


def turn_context(session, answer=None):
    """Context of this turn: the one the agent wrote to explicitly during the turn (note.py --context), else for
    an answer without a question the one of a matching line it wrote, else the context of the session."""
    return (note.touched(session) or (orphan_context(answer) if answer else "")
            or note.current_context(session))


def append_line(slug, line):
    with contextlib.redirect_stdout(io.StringIO()):
        note.append(slug, line)


def write_session(slug, session, who, role, text):
    """Append the whole masked message to the session file next to the journal. It stays until save_session.py
    replaces it with the full transcript at the end of the session."""
    if not text or not text.strip() or not session:
        return
    key = re.sub(r"[^A-Za-z0-9-]", "", str(session))[:8]
    now = datetime.datetime.now()
    folder = os.path.join(note.journal_parent(slug), "sessions")
    path = os.path.join(folder, now.strftime("%Y-%m-%d") + "-" + key + ".md")
    if os.path.exists(path) and os.path.getsize(path) > SESSION_FILE_LIMIT:
        return
    os.makedirs(folder, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        if f.tell() == 0:
            f.write("# Session " + who + "\n\n")
        f.write("### " + role + " (" + now.strftime("%H:%M") + ")\n\n" + text.strip() + "\n\n")


def write(who, prompt, answer, session=None, asked=None, orphan=False):
    """One journal line and one session file entry. session: session id from the hook, for the context of that
    session (see note.py). asked: the question of this turn when the answer line has to carry it (the turn
    moved to another context than its question). orphan: the answer has no question before it."""
    q = turn_line(prompt)
    a = turn_line(answer)
    if not q and not a:
        return
    slug = turn_context(session, answer if orphan else None)
    if a and asked and slug != note.current_context(session):
        q = turn_line(asked, 150)  # the question stays with its answer in the other context
    line = "[auto " + who.strip() + "] " + ("Q: " + q if q else "") + (" | " if q and a else "") + ("A: " + a if a else "")
    os.makedirs(STATE, exist_ok=True)
    if os.path.exists(LAST_LINE):
        with open(LAST_LINE, encoding="utf-8") as f:
            if f.read() == line:
                return
    with open(LAST_LINE, "w", encoding="utf-8") as f:
        f.write(line)
    append_line(slug, line)
    name = who.split(" ")[0]
    if prompt:
        write_session(slug, session or who, name, "User", session_text(prompt))
    if answer:
        write_session(slug, session or who, name, "Assistant", session_text(answer))


def maybe_start_sync():
    last = os.path.getmtime(SYNC_STAMP) if os.path.exists(SYNC_STAMP) else 0
    if time.time() - last < SYNC_EVERY:
        return
    with open(SYNC_STAMP, "w") as f:
        f.write(str(time.time()))
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "--sync"], cwd=BASE,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, close_fds=True)


def git(*args, timeout=120):
    return subprocess.run(["git", "-C", BASE, *args], capture_output=True, text=True, timeout=timeout,
                          creationflags=NO_WINDOW)


def pid_alive(pid):
    if os.name == "nt":
        return True  # cannot be checked here, then only the age of the lock counts
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def take_lock():
    """True when this process holds the sync lock. The lock holds the pid of its owner, so a lock left by a
    process that died is taken over after 5 seconds instead of blocking every sync for 10 minutes."""
    os.makedirs(STATE, exist_ok=True)
    for _ in range(3):
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = time.time() - os.path.getmtime(LOCK)
                try:
                    pid = int(open(LOCK).read().strip() or 0)
                except (OSError, ValueError):
                    pid = 0
                if age > 600 or (pid and age > 5 and not pid_alive(pid)):
                    os.remove(LOCK)
                    continue
            except OSError:
                continue
            return False
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    return False


def git_active():
    try:
        if os.name == "nt":
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq git.exe", "/NH"], capture_output=True, text=True,
                                 timeout=15, creationflags=NO_WINDOW).stdout
            return "git.exe" in out
        return subprocess.run(["pgrep", "-x", "git"], capture_output=True, timeout=15).returncode == 0
    except Exception:
        return True  # in doubt: do not clean up


def clear_stale_index_lock():
    """An aborted git (timeout, kill, full disk) leaves .git/index.lock behind and then every add, commit
    and merge fails. Older than 2 minutes and no git process running: remove it."""
    path = os.path.join(git_dir(), "index.lock")
    try:
        if os.path.exists(path) and time.time() - os.path.getmtime(path) > 120 and not git_active():
            os.remove(path)
            log_error("removed a stale .git/index.lock")
    except OSError:
        pass


def git_dir():
    return git("rev-parse", "--absolute-git-dir").stdout.strip() or os.path.join(BASE, ".git")


def set_status(error):
    """Records whether the last sync worked. health() reads this, so a silent failure gets noticed."""
    try:
        old = json.load(open(STATUS, encoding="utf-8")) if os.path.exists(STATUS) else {}
    except ValueError:
        old = {}
    now = time.time()
    status = {"ok": not error, "time": now, "error": error,
              "failing_since": (old.get("failing_since") or now) if error else None}
    with open(STATUS, "w", encoding="utf-8") as f:
        json.dump(status, f)
    if error:
        log_error(error)


def repair():
    """Cleans up a rebase or merge left behind by an earlier sync, without throwing work away.

    A stuck .git/rebase-merge once made every sync fail silently for a week. An autostash goes back
    into the stash list, nothing is reset."""
    clear_stale_index_lock()
    gd = git_dir()
    on_branch = git("symbolic-ref", "-q", "HEAD").returncode == 0
    for name in ("rebase-merge", "rebase-apply"):
        path = os.path.join(gd, name)
        if not os.path.isdir(path) or time.time() - os.path.getmtime(path) < 600:
            continue
        if not on_branch:
            return "rebase is stuck with a detached HEAD (.git/" + name + "), finish it by hand"
        autostash = os.path.join(path, "autostash")
        if os.path.exists(autostash):
            sha = open(autostash).read().strip()
            git("stash", "store", "-m", "autostash from a stuck rebase " + time.strftime("%Y-%m-%d"), sha)
        shutil.rmtree(path)
        log_error("cleaned up a stuck .git/" + name + ", autostash is in git stash list")
    merge_head = os.path.join(gd, "MERGE_HEAD")
    if os.path.exists(merge_head) and time.time() - os.path.getmtime(merge_head) > 600:
        return "a merge is stuck (.git/MERGE_HEAD), resolve the conflict and commit"
    return ""


def pull():
    """Fetches origin with a merge. No rebase and no autostash: those hid the work of other sessions
    in the stash list and left a rebase behind on a conflict. Journals merge with union
    (.gitattributes); if the merge touches a file a session is editing, git refuses up front."""
    r = git("fetch", "-q", "origin", timeout=20)
    if r.returncode != 0:
        return "fetch failed: " + r.stderr[-400:]
    if not git("log", "HEAD..@{u}", "--oneline").stdout.strip():
        return ""
    r = git("merge", "--no-edit", "-q", "@{u}")
    if r.returncode != 0:
        if os.path.exists(os.path.join(git_dir(), "MERGE_HEAD")):
            git("merge", "--abort")
        return "merge with origin failed: " + (r.stderr or r.stdout)[-400:]
    return ""


def health(full=True):
    """A warning for the session when the sync has stalled, otherwise empty. full also runs git."""
    problems = []
    gd = git_dir() if full else os.path.join(BASE, ".git")
    for name in ("rebase-merge", "rebase-apply", "MERGE_HEAD"):
        if os.path.exists(os.path.join(gd, name)):
            problems.append(".git/" + name + " exists (a rebase or merge is stuck)")
    try:
        status = json.load(open(STATUS, encoding="utf-8"))
        if not status.get("ok") and time.time() - status["failing_since"] > 900:
            problems.append("sync failing since " + time.strftime("%Y-%m-%d %H:%M", time.localtime(status["failing_since"]))
                            + ": " + clean(status.get("error") or "", 300))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if full:
        counts = git("rev-list", "--left-right", "--count", "HEAD...@{u}").stdout.split()
        if len(counts) == 2 and counts[0] != "0":
            oldest = git("log", "@{u}..HEAD", "--reverse", "--format=%ct").stdout.split()
            if oldest and time.time() - int(oldest[0]) > 1800:
                problems.append(counts[0] + " commits not pushed (oldest " + time.strftime(
                    "%Y-%m-%d %H:%M", time.localtime(int(oldest[0]))) + "), " + counts[1] + " behind origin")
        stashes = [s for s in git("stash", "list").stdout.splitlines() if "autostash" in s and "checked" not in s]
        if stashes:
            problems.append(str(len(stashes)) + " autostash(es) in git stash list, possibly work of other sessions")
    if not problems:
        return ""
    return ("WARNING cloud-alter-ego sync has stalled: " + "; ".join(problems) + ". Fix this first yourself and report "
            "it in one sentence. Nothing is pushed while this stands.")


def sync():
    if not take_lock():
        return
    try:
        error = repair()
        for _ in range(0 if error else 3):
            # Only the context folders, the general journal and the files note.py --remember writes are committed
            # here; the rest goes with save_session.py.
            git("add", "--", *[d for d in SYNC_PATHS if os.path.exists(os.path.join(BASE, d))])
            if git("diff", "--cached", "--quiet").returncode != 0:
                r = git("commit", "-m", "Auto-journal " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
                if r.returncode != 0:
                    error = "commit failed: " + (r.stderr or r.stdout)[-400:]
                    break
            if not git("remote").stdout.strip():
                return
            error = pull()
            if error or not git("log", "@{u}..HEAD", "--oneline").stdout.strip():
                break
            r = git("push", "origin", "HEAD:" + git("branch", "--show-current").stdout.strip())
            # A push mostly fails when another device pushed a moment ago: merge again next round.
            error = "push failed: " + r.stderr[-400:] if r.returncode != 0 else ""
            if not error:
                break
        set_status(error)
    finally:
        try:
            os.remove(LOCK)
        except OSError:
            pass


def main():
    args = sys.argv[1:]
    try:
        if args and args[0] == "--sync":
            sync()
            return
        if args and args[0] == "--codex":
            payload_raw = args[-1] if len(args) > 1 else "{}"
            chained = args[1:-1]
            if chained:
                try:
                    subprocess.Popen(chained + [payload_raw], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=NO_WINDOW)
                except Exception as e:
                    log_error("chaining the codex notify program failed: " + repr(e))
            result = from_codex(json.loads(payload_raw))
            if result:
                write(*result)
                maybe_start_sync()
            return
        hook = json.load(sys.stdin)
        if hook.get("hook_event_name") == "UserPromptSubmit":
            on_prompt(hook)
        elif hook.get("hook_event_name") == "SubagentStop":
            on_subagent(hook)
        else:
            on_stop(hook)
    except Exception as e:
        log_error(repr(e))


if __name__ == "__main__":
    main()
