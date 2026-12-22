"""Logging behaviour of the hooks: what a journal line contains, which context it goes to, the session
files, subagents, both folder layouts and aliases. Run with: python -m pytest -q tests"""
import contextlib
import io
import json
import os
import re
import sys

import pytest

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, TOOLS)
import auto_journal  # noqa: E402
import note  # noqa: E402
import save_session  # noqa: E402
import session_start  # noqa: E402
from redact import MASK, redact, session_text, turn_line  # noqa: E402


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A scratch repo with two contexts and every path of the tools pointed at it."""
    for name in ("note", "save_session", "session_start"):
        monkeypatch.setattr(sys.modules[name], "BASE", str(tmp_path))
    monkeypatch.setattr(note, "MARKER", str(tmp_path / ".current-context"))
    monkeypatch.setattr(note, "SESSION_DIR", str(tmp_path / ".current-context.d"))
    monkeypatch.setattr(note, "ALIASES", str(tmp_path / "aliases.md"))
    monkeypatch.setattr(note, "RECENT", str(tmp_path / ".auto-journal" / "touched"))
    state = tmp_path / ".auto-journal"
    monkeypatch.setattr(auto_journal, "BASE", str(tmp_path))
    monkeypatch.setattr(auto_journal, "STATE", str(state))
    monkeypatch.setattr(auto_journal, "LAST_LINE", str(state / "last-line"))
    monkeypatch.setattr(auto_journal, "LOG", str(state / "errors.log"))
    monkeypatch.setattr(auto_journal, "maybe_start_sync", lambda: None)
    for kind, name in (("clients", "acme"), ("projects", "app"), ("clients", "_unsorted")):
        (tmp_path / kind / name).mkdir(parents=True)
        (tmp_path / kind / name / "README.md").write_text("# " + name + "\n")
    return tmp_path


def journal(repo, rel="clients/acme"):
    folder = repo / rel / "journal"
    return "".join(p.read_text() for p in sorted(folder.glob("*.md"))) if folder.is_dir() else ""


def sessions(repo, rel="clients/acme"):
    folder = repo / rel / "sessions"
    return {p.name: p.read_text() for p in folder.glob("*.md")} if folder.is_dir() else {}


def transcript(repo, entries):
    path = repo / "t.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
    return str(path)


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def assistant(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def notification(text):
    return {"type": "attachment", "attachment": {"type": "queued_command", "prompt":
            "<task-notification>" + text + "</task-notification>"}}


def stop(repo, entries, session="abcdef12-session"):
    auto_journal.on_stop({"session_id": session, "transcript_path": transcript(repo, entries)})


# redact ---------------------------------------------------------------------------------------------

def test_entra_secret_glued_to_a_word_and_csrf_token_are_masked():
    secret = "abc8Q~" + "d" * 34
    assert secret not in redact("CLIENTSECRET" + secret)
    assert "abcd1234efgh" not in redact("/cb?CsrfToken=abcd1234efgh&a=1")


@pytest.mark.parametrize("text,leaked", [
    ("the VNC password is Kx8pQ2zL", "Kx8pQ2zL"),
    ("het wachtwoord is Zomer2026x", "Zomer2026x"),
    ("het wachtwoord van admin is Pw!x2026ab", "Pw!x2026ab"),
    ("wachtwoord: Zomer2026!x", "Zomer2026!x"),
])
def test_a_password_written_in_a_sentence_is_masked(text, leaked):
    assert leaked not in redact(text)


def test_a_sentence_about_passwords_is_left_alone():
    assert redact("het wachtwoord is vernieuwd") == "het wachtwoord is vernieuwd"
    assert redact("the password is required") == "the password is required"


def test_turn_line_drops_injected_blocks_masks_and_cuts():
    text = "<system-reminder>skip me</system-reminder> deploy with ghp_" + "a1B2" * 9 + " now " + "word " * 200
    line = turn_line(text)
    assert "skip me" not in line and "ghp_" not in line and MASK in line
    assert 370 < len(line) <= 400 and line.endswith("...")
    assert turn_line("<task-notification>x</task-notification>") == ""
    assert turn_line("<local-command-stdout>out</local-command-stdout> hi") == "hi"


def test_session_text_keeps_line_breaks_and_masks_before_cutting():
    text = "first\n\nsecond password=hunter2hunter2\n" + "x" * 30000
    out = session_text(text)
    assert out.startswith("first\n\nsecond password=" + MASK) and len(out) == 20000 and "hunter2" not in out


# journal lines --------------------------------------------------------------------------------------

def test_lines_are_cut_at_400_characters_and_secrets_never_reach_the_journal(repo):
    note.set_context("acme", "s1")
    with contextlib.redirect_stdout(io.StringIO()):
        auto_journal.on_prompt({"session_id": "s1", "prompt": "question " + "q" * 600 + " sk-ant-api03-" + "Zz09" * 10})
    text = journal(repo)
    line = [l for l in text.splitlines() if "Q: " in l][0]
    assert len(line.split("Q: ", 1)[1]) <= 400 and "Zz09Zz09" not in text


def test_injected_blocks_do_not_become_a_question(repo):
    note.set_context("acme", "s1")
    auto_journal.on_prompt({"session_id": "s1", "prompt": "<task-notification>done</task-notification>"})
    auto_journal.on_prompt({"session_id": "s1", "prompt": "<system-reminder>only this</system-reminder>"})
    assert journal(repo) == ""


def test_answer_line_and_full_text_in_the_session_file(repo):
    note.set_context("acme", "abcdef12-session")
    long_answer = "line one\nline two " + "a" * 700
    entries = [user("what is up?"), assistant(long_answer)]
    with contextlib.redirect_stdout(io.StringIO()):
        auto_journal.on_prompt({"session_id": "abcdef12-session", "prompt": "what is up?"})
    stop(repo, entries)
    text = journal(repo)
    assert "Q: what is up?" in text and "A: line one line two" in text
    assert max(len(l) for l in text.splitlines()) < 460
    (name, body), = sessions(repo).items()
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}-abcdef12\.md", name)
    assert "### User" in body and "what is up?" in body and "line one\nline two " + "a" * 700 in body


def test_an_answer_without_a_question_is_recorded(repo):
    note.set_context("acme", "abcdef12-session")
    stop(repo, [user("start the job"), assistant("started"), notification("job 7 finished"), assistant("The job finished fine.")])
    text = journal(repo)
    assert "A: The job finished fine." in text and "Q: " not in text


def test_an_answer_without_a_question_follows_the_line_the_agent_wrote(repo):
    note.set_context("acme", "abcdef12-session")
    note.append("app", "Started the nightly export of the invoices database in the background")
    stop(repo, [user("start it"), assistant("ok"), notification("done"),
                assistant("The nightly export of the invoices database finished without errors.")])
    assert "nightly export of the invoices database finished" in journal(repo, "projects/app")
    assert "finished without errors" not in journal(repo)


def test_an_unrelated_answer_without_a_question_stays_in_the_session_context(repo):
    note.set_context("acme", "abcdef12-session")
    note.append("app", "Started the nightly export of the invoices database in the background")
    stop(repo, [notification("done"), assistant("Weather looks fine, nothing else to report today.")])
    assert "Weather looks fine" in journal(repo)


def test_two_equally_good_matches_bind_nothing(repo):
    note.set_context("acme", "abcdef12-session")
    note.append("app", "Started the nightly export of the invoices database")
    note.append("acme", "Started the nightly export of the invoices database")
    assert auto_journal.orphan_context("The nightly export of the invoices database finished") == ""


def test_the_turn_follows_a_context_named_in_that_turn(repo):
    note.set_context("acme", "abcdef12-session")
    with contextlib.redirect_stdout(io.StringIO()):
        auto_journal.on_prompt({"session_id": "abcdef12-session", "prompt": "fix the login of the app"})
    note.touched("abcdef12-session", "app")  # what note.py --context app does
    stop(repo, [user("fix the login of the app"), assistant("Fixed the login.")])
    assert "Q: fix the login of the app | A: Fixed the login." in journal(repo, "projects/app")
    # the next question starts in the context of the session again
    with contextlib.redirect_stdout(io.StringIO()):
        auto_journal.on_prompt({"session_id": "abcdef12-session", "prompt": "and now something else"})
    assert "something else" in journal(repo)


def test_a_session_does_not_pull_in_the_context_of_another_session(repo):
    note.set_context("acme", "s1")
    note.set_context("app", "s2")
    note.touched("s1", "app")
    assert note.touched("s2") is None and note.current_context("s2") == "app"


def test_codex_turn_is_one_line_with_both_parts(repo):
    note.set_context("acme", "thr12345")
    who, prompt, answer, thread = auto_journal.from_codex(
        {"type": "agent-turn-complete", "thread-id": "thr12345", "input-messages": ["do it"], "last-assistant-message": "done"})
    auto_journal.write(who, prompt, answer, thread)
    assert "[auto codex thr12345] Q: do it | A: done" in journal(repo)


# subagents ------------------------------------------------------------------------------------------

def test_a_subagent_result_is_recorded_with_its_task(repo, tmp_path):
    note.set_context("acme", "abcdef12-session")
    sub = tmp_path / "sub.jsonl"
    sub.write_text(json.dumps(user("Check the backups of the server")) + "\n")
    auto_journal.on_subagent({"session_id": "abcdef12-session", "agent_type": "general-purpose", "agent_transcript_path": str(sub),
                              "last_assistant_message": "All backups are fresh. password=hunter2hunter2"})
    text = journal(repo)
    assert "[auto subagent general-purpose] task: Check the backups of the server | result: All backups are fresh." in text
    assert "hunter2" not in text
    assert "Result: All backups are fresh." in list(sessions(repo).values())[0]


def test_internal_agents_without_a_type_are_skipped(repo):
    auto_journal.on_subagent({"session_id": "abcdef12-session", "agent_type": "", "last_assistant_message": "x"})
    assert journal(repo, "clients/_unsorted") == "" and not sessions(repo, "clients/_unsorted")


def test_the_subagent_hook_is_registered_for_every_config():
    assert ("SubagentStop", None, "auto_journal.py", 30) in session_start.REQUIRED_HOOKS


# layouts and aliases --------------------------------------------------------------------------------

def test_general_journal_is_in_clients_unsorted_in_the_classic_layout(repo):
    note.append("_unsorted", "loose line")
    assert "loose line" in journal(repo, "clients/_unsorted")


def test_general_journal_is_at_the_top_in_the_grouped_layout(repo):
    (repo / "journal").mkdir()
    note.append("_unsorted", "loose line")
    assert "loose line" in (repo / "journal" / (note.datetime.datetime.now().strftime("%Y-%m") + ".md")).read_text()
    assert journal(repo, "clients/_unsorted") == ""
    note.set_context("_unsorted", "s9")
    auto_journal.write("claude x", "hello", "", "s9")
    assert list((repo / "sessions").glob("*-s9.md"))


def test_contexts_in_knowledge_are_found_by_group_or_by_name(repo):
    (repo / "knowledge" / "career" / "cv").mkdir(parents=True)
    (repo / "knowledge" / "career" / "cv" / "README.md").write_text("# cv\n")
    assert note.context_dir("career/cv") and note.context_dir("cv") == note.context_dir("career/cv")
    assert ("knowledge", "career/cv") in note.all_contexts()
    note.append("cv", "a line")
    assert "a line" in journal(repo, "knowledge/career/cv")


def test_a_renamed_context_answers_to_its_old_name(repo):
    (repo / "aliases.md").write_text("# Renamed\n\n- old-app -> app\nnot a rule\n* older -> projects/app\n")
    assert note.parse_aliases((repo / "aliases.md").read_text()) == {"old-app": "app", "older": "app"}
    assert note.context_dir("old-app") == note.context_dir("app")
    note.append("old-app", "still works")
    assert "still works" in journal(repo, "projects/app") and "# Journal app" in journal(repo, "projects/app")
    note.set_context("old-app", "s3")
    assert note.current_context("s3") == "app"


def test_new_contexts_are_single_slugs(repo):
    (repo / "clients" / "_template").mkdir()
    (repo / "clients" / "_template" / "README.md").write_text("# <NAME>\n")
    assert note.new_context("clients", "group/name") == 1


def test_preferences_are_read_from_the_top_or_from_profile(repo):
    assert session_start.preferences() == ""
    (repo / "profile").mkdir()
    (repo / "profile" / "preferences.md").write_text("rules in profile\n")
    assert session_start.preferences() == "rules in profile"
    (repo / "preferences.md").write_text("rules at the top\n")
    assert session_start.preferences() == "rules at the top"


# saving a session ------------------------------------------------------------------------------------

def test_saving_a_session_replaces_the_live_files_and_drops_injected_blocks(repo):
    note.set_context("acme", "abcdef12-session")
    auto_journal.write("claude x", "hello", "hi there", "abcdef12-session")
    assert len(sessions(repo)) == 1
    path = transcript(repo, [user("<system-reminder>hidden</system-reminder> real question"), assistant("an answer")])
    md = save_session.jsonl_to_md(path)
    assert "hidden" not in md and "real question" in md
    save_session.drop_live_files("abcdef12-session")
    assert sessions(repo) == {}


def test_sync_lock_of_a_dead_process_is_taken_over(tmp_path, monkeypatch):
    import os
    import time
    import auto_journal
    monkeypatch.setattr(auto_journal, "STATE", str(tmp_path))
    lock = str(tmp_path / "sync.lock")
    monkeypatch.setattr(auto_journal, "LOCK", lock)
    with open(lock, "w") as f:
        f.write("999999999")
    old = time.time() - 30
    os.utime(lock, (old, old))
    monkeypatch.setattr(auto_journal, "pid_alive", lambda pid: False)
    assert auto_journal.take_lock()
    assert open(lock).read() == str(os.getpid())


def test_sync_lock_of_a_live_process_is_respected(tmp_path, monkeypatch):
    import os
    import auto_journal
    monkeypatch.setattr(auto_journal, "STATE", str(tmp_path))
    lock = str(tmp_path / "sync.lock")
    monkeypatch.setattr(auto_journal, "LOCK", lock)
    with open(lock, "w") as f:
        f.write(str(os.getpid()))
    assert not auto_journal.take_lock()
