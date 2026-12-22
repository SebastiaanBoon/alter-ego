"""note.py --remember, --open and the new-context commands, and what session_start.py injects at the start.
Run with: python -m pytest -q tests"""
import contextlib
import io
import json
import os
import subprocess
import sys

import pytest

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, TOOLS)
import auto_journal  # noqa: E402
import note  # noqa: E402
import session_start  # noqa: E402
from redact import MASK  # noqa: E402


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for module in (note, session_start, auto_journal):
        monkeypatch.setattr(module, "BASE", str(tmp_path))
    monkeypatch.setattr(note, "MARKER", str(tmp_path / ".current-context"))
    monkeypatch.setattr(note, "SESSION_DIR", str(tmp_path / ".current-context.d"))
    monkeypatch.setattr(note, "ALIASES", str(tmp_path / "aliases.md"))
    monkeypatch.setattr(note, "RECENT", str(tmp_path / ".auto-journal" / "touched"))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    for rel, text in {"preferences.md": "# Rules\n\n- Be brief.\n", "identity.md": "# Who I am\n",
                      "personal.md": "# Personal\n", "clients/acme/README.md": "# acme\n\nA client.\n",
                      "clients/_unsorted/README.md": "# unsorted\n", "projects/app/README.md": "# app\n"}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


def run(*args):
    """note.main with these arguments: (exit code, printed text)."""
    out = io.StringIO()
    old = sys.argv
    sys.argv = ["note.py", *args]
    try:
        with contextlib.redirect_stdout(out):
            code = note.main()
    finally:
        sys.argv = old
    return code, out.getvalue()


def read(repo, rel):
    return (repo / rel).read_text()


def test_remember_defaults_to_the_profile(repo):
    code, out = run("--remember", "I live", "in   Utrecht")
    assert code == 0 and out.strip() == "Saved to identity.md."
    assert read(repo, "identity.md") == "# Who I am\n- I live in Utrecht\n"
    assert read(repo, "preferences.md") == "# Rules\n\n- Be brief.\n"


def test_remember_appends_to_a_file_without_a_final_newline(repo):
    (repo / "identity.md").write_text("# Who I am")
    run("--remember", "one")
    assert read(repo, "identity.md") == "# Who I am\n- one\n"


def test_remember_does_not_add_the_same_line_twice(repo):
    run("--remember", "I prefer   Short answers")
    code, out = run("--remember", "i prefer short ANSWERS")
    assert code == 0 and out.strip() == "Already in identity.md, nothing added."
    assert read(repo, "identity.md").count("Short") == 1
    (repo / "personal.md").write_text("# Personal\n* Walk the dog\n")  # a bullet written by hand counts too
    assert "Already in personal.md" in run("--remember", "walk the dog", "--where", "personal")[1]


def test_remember_refuses_empty_and_oversized_text(repo):
    assert run("--remember", "   ")[0] == 1
    code, out = run("--remember", "x" * 20_001)
    assert code == 1 and "Too long" in out and "Nothing was saved" in out
    assert run("--remember", "y" * 20_000)[0] == 0
    assert read(repo, "identity.md").count("- y") == 1


def test_remember_masks_secrets(repo):
    run("--remember", "the deploy key is sk-ant-api03-" + "Zz09" * 10)
    text = read(repo, "identity.md")
    assert "Zz09" not in text and MASK in text
    run("--remember", "the VNC password is Kx8pQ2zL9")
    assert "Kx8pQ2zL9" not in read(repo, "identity.md")


def test_remember_where_personal_falls_back_to_the_profile(repo):
    assert run("--remember", "Partner is called Sam", "--where", "personal")[1].strip() == "Saved to personal.md."
    assert "Sam" in read(repo, "personal.md") and "Sam" not in read(repo, "identity.md")
    (repo / "personal.md").unlink()
    assert run("--where", "Personal", "--remember", "Likes tea")[1].strip() == "Saved to identity.md."


def test_remember_rules_and_the_warning_above_nine_thousand_characters(repo):
    assert run("--remember", "Always use tabs", "--where", "rules")[1].strip() == "Saved to preferences.md."
    assert "- Always use tabs" in read(repo, "preferences.md")
    (repo / "preferences.md").write_text("# Rules\n\n" + "- filler line for the rules\n" * 330)
    code, out = run("--remember", "One more rule", "--where", "rules")
    assert code == 0 and "above 9,000" in out and "Never delete or shorten" in out
    assert read(repo, "preferences.md").endswith("- One more rule\n")  # still saved


def test_remember_to_a_context_through_name_alias_and_group(repo):
    assert run("--remember", "Invoices go out on the 1st", "--where", "ACME")[1].strip() == "Saved to clients/acme/README.md."
    (repo / "aliases.md").write_text("- old-acme -> acme\n")
    assert "clients/acme/README.md" in run("--remember", "Pays in 30 days", "--where", "old-acme")[1]
    (repo / "knowledge" / "career" / "cv").mkdir(parents=True)
    (repo / "knowledge" / "career" / "cv" / "README.md").write_text("# cv\n")
    for where in ("career/cv", "cv"):
        assert run("--remember", "Keep it to two pages " + where, "--where", where)[1].strip() == "Saved to knowledge/career/cv/README.md."
    text = read(repo, "clients/acme/README.md")
    assert "Invoices go out on the 1st" in text and "Pays in 30 days" in text


def test_remember_to_an_unknown_context_writes_nothing(repo):
    code, out = run("--remember", "text", "--where", "nobody")
    assert code == 1 and "No context 'nobody'" in out and "clients/acme" in out
    assert not (repo / "clients" / "nobody").exists() and read(repo, "identity.md") == "# Who I am\n"
    assert run("--remember", "text", "--where")[0] == 1


def test_remember_finds_the_grouped_layout(repo):
    (repo / "preferences.md").unlink()
    (repo / "identity.md").unlink()
    (repo / "personal.md").unlink()
    (repo / "profile").mkdir()
    (repo / "profile" / "preferences.md").write_text("# Rules\n")
    (repo / "profile" / "identity.md").write_text("# Who I am\n")
    (repo / "profile" / "personal.md").write_text("# Personal\n")
    assert run("--remember", "fact")[1].strip() == "Saved to profile/identity.md."
    assert run("--remember", "rule", "--where", "rules")[1].strip() == "Saved to profile/preferences.md."
    assert run("--remember", "private", "--where", "personal")[1].strip() == "Saved to profile/personal.md."
    assert not (repo / "identity.md").exists() and not (repo / "preferences.md").exists()


def test_remember_creates_a_missing_profile(repo):
    (repo / "identity.md").unlink()
    assert run("--remember", "first fact")[0] == 0
    assert read(repo, "identity.md") == "- first fact\n"


def test_remember_writes_no_journal_line_like_the_connector(repo):
    run("--remember", "a fact")
    assert not list(repo.glob("**/journal"))


def test_remembered_files_are_part_of_the_sync(repo):
    for name in ("identity.md", "personal.md", "preferences.md", "profile"):
        assert name in auto_journal.SYNC_PATHS


def test_remember_through_the_command_line_does_not_need_a_session(tmp_path):
    shutil_repo = tmp_path / "copy"
    os.makedirs(shutil_repo / "tools")
    for name in ("note.py", "redact.py"):
        (shutil_repo / "tools" / name).write_text(open(os.path.join(TOOLS, name), encoding="utf-8").read(), encoding="utf-8")
    (shutil_repo / "identity.md").write_text("# Who I am\n")
    done = subprocess.run([sys.executable, str(shutil_repo / "tools" / "note.py"), "--remember", "from the shell"],
                          capture_output=True, text=True, env=dict(os.environ, HOME=str(tmp_path / "home")))
    assert done.returncode == 0 and "Saved to identity.md." in done.stdout
    assert "from the shell" in (shutil_repo / "identity.md").read_text()


def test_open_prints_readme_domain_rules_and_recent_journal(repo):
    (repo / "clients" / "RULES.md").write_text("Always invoice monthly.\n")
    lines = ["# Journal acme 2026-12", "", "## 2026-12-01", ""] + ["- 09:%02d line %d" % (i, i) for i in range(45)]
    lines.insert(5, "- 08:00 [auto Claude Code] Q: skipped")
    (repo / "clients" / "acme" / "journal").mkdir()
    (repo / "clients" / "acme" / "journal" / "2026-12.md").write_text("\n".join(lines) + "\n")
    code, out = run("--open", "acme", "--session", "s1")
    assert code == 0
    assert out.index("Always invoice monthly.") < out.index("# Context clients/acme") < out.index("A client.") < out.index("## Recent journal")
    assert "line 44" in out and "line 4\n" not in out and "line 5\n" in out  # the newest 40 lines
    assert "[auto" not in out
    (repo / "projects" / "app" / "journal").mkdir()
    (repo / "projects" / "app" / "journal" / "2026-12.md").write_text("# J\n\n## 2026-12-02\n\n- 10:00 short\n")
    assert "## 2026-12-02\n\n" not in run("--open", "app")[1] and "## 2026-12-02\n- 10:00 short" in run("--open", "app")[1]
    assert note.current_context("s1") == "acme"


def test_open_an_unknown_context_lists_the_existing_ones(repo):
    code, out = run("--open", "nobody")
    assert code == 1 and "No context 'nobody'" in out and "clients/acme" in out and "projects/app" in out


def test_open_follows_an_alias(repo):
    (repo / "aliases.md").write_text("old-acme -> acme\n")
    assert run("--open", "old-acme")[0] == 0 and note.current_context() == "acme"


def test_new_context_with_a_description_and_a_journal_line(repo):
    for kind in ("clients", "projects"):
        (repo / kind / "_template").mkdir(exist_ok=True)
        (repo / kind / "_template" / "README.md").write_text("# <NAME>\n\n<One line: who the client is.>\n\n## Overview\n")
    assert run("--new-client", "globex", "Sells", "anvils")[0] == 0
    assert read(repo, "clients/globex/README.md") == "# globex\n\nSells anvils\n\n## Overview\n"
    assert "Context created." in "".join(p.read_text() for p in (repo / "clients" / "globex" / "journal").glob("*.md"))
    assert run("--new-project", "tool")[0] == 0
    assert "<One line: who the client is.>" in read(repo, "projects/tool/README.md")


def test_new_knowledge_needs_a_description_and_masks_secrets(repo):
    assert run("--new-knowledge", "cv")[0] == 1 and not (repo / "knowledge").exists()
    assert run("--new-knowledge", "cv", "Notes with sk-ant-api03-" + "Zz09" * 10)[0] == 0
    text = read(repo, "knowledge/cv/README.md")
    assert text.startswith("# cv\n\nNotes with ") and "Zz09" not in text
    assert run("--new-knowledge", "cv", "again")[0] == 1
    assert "knowledge/cv" in run("--list")[1]
    assert run("--new-knowledge", "big", "x" * 20_001)[0] == 1


def hook_text(repo, monkeypatch, session="abcdef123456"):
    monkeypatch.setattr(session_start, "pull_latest", lambda: "")
    monkeypatch.setattr(session_start, "ensure_setup", lambda create_default=False: [])
    monkeypatch.setattr(session_start, "read_hook", lambda: {"session_id": session})
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        session_start.main()
    return json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"]


def test_start_gives_rules_profile_contexts_playbooks_and_budget(repo, monkeypatch):
    (repo / "identity.md").write_text("# Who I am\n\n- Data engineer\n")
    (repo / "navigation.md").write_text("Go to clients/ first.\n")
    (repo / "skills").mkdir()
    (repo / "skills" / "README.md").write_text("index")
    (repo / "skills" / "timesheet.md").write_text("x")
    (repo / "skills" / "group").mkdir()
    (repo / "skills" / "group" / "wine.md").write_text("x")
    (repo / "knowledge" / "career" / "cv").mkdir(parents=True)
    (repo / "knowledge" / "career" / "cv" / "README.md").write_text("# cv\n")
    (repo / "knowledge" / "recipes").mkdir()
    (repo / "knowledge" / "recipes" / "README.md").write_text("# r\n")
    text = hook_text(repo, monkeypatch)
    assert "- Be brief." in text
    assert "## Navigation\nGo to clients/ first." in text
    assert "## Profile (identity.md)\n# Who I am\n\n- Data engineer" in text
    assert "- clients: acme" in text and "- projects: app" in text and "- knowledge: career/cv, recipes" in text
    assert "_unsorted" not in text.split("## Contexts")[1]
    assert "group/wine, timesheet" in text and "README" not in text.split("## Playbooks")[1]
    assert "Budget: the rules are" in text and "of 9000 characters" in text
    assert "--remember" in text and "--open <slug>" in text
    assert text.index("- Be brief.") < text.index("## Navigation") < text.index("## Profile")


def test_start_skips_the_unfilled_profile_template(repo, monkeypatch):
    (repo / "identity.md").write_text("# Who I am\n\nFill in.\n\n- Role: <ROLE> at <COMPANY>\n")
    text = hook_text(repo, monkeypatch)
    assert "## Profile" not in text and "<ROLE>" not in text
    assert "## Navigation" not in text and "## Playbooks" not in text


def test_start_reads_the_navigation_next_to_grouped_rules(repo, monkeypatch):
    (repo / "preferences.md").unlink()
    (repo / "profile").mkdir()
    (repo / "profile" / "preferences.md").write_text("- Grouped rule\n")
    (repo / "profile" / "navigatie.md").write_text("Begin bij klanten.\n")
    (repo / "navigation.md").write_text("wrong place\n")
    text = hook_text(repo, monkeypatch)
    assert "- Grouped rule" in text and "Begin bij klanten." in text and "wrong place" not in text


def test_start_keeps_the_rules_whole_and_turns_extras_into_pointers_when_over_budget(repo, monkeypatch):
    rules = "# Rules\n\n" + "- filler line for the rules\n" * 250
    (repo / "preferences.md").write_text(rules)
    (repo / "navigation.md").write_text("n" * 5000)
    (repo / "identity.md").write_text("# Who I am\n\n- Data engineer\n")
    text = hook_text(repo, monkeypatch)
    assert rules.strip() in text and "n" * 100 not in text
    assert "Navigation: read the navigation file" in text and "## Profile" in text or "Profile: read identity.md." in text
    assert len(text) <= session_start.MAX_CHARS


def test_start_warns_when_the_rules_alone_are_too_long(repo, monkeypatch):
    (repo / "preferences.md").write_text("- filler line for the rules\n" * 400)
    text = hook_text(repo, monkeypatch)
    assert text.startswith("WARNING: the start text is too long")


def test_the_instructions_tell_the_model_when_to_remember():
    root = os.path.dirname(TOOLS)
    for name in ("preferences.md", "WORKFLOW.md", "README.md"):
        text = open(os.path.join(root, name), encoding="utf-8").read()
        assert "note.py --remember" in text and "from now on" in text.lower(), name
    assert "secrets" in open(os.path.join(root, "preferences.md"), encoding="utf-8").read().split("--remember")[1][:300]


def test_the_shipped_rules_are_injected_whole_with_the_remember_instruction(monkeypatch):
    """The real template files, read in place; nothing is pulled, written or installed."""
    root = os.path.dirname(TOOLS)
    rules = open(os.path.join(root, "preferences.md"), encoding="utf-8").read().strip()
    assert len(rules) < note.RULES_LIMIT
    text = hook_text(None, monkeypatch)
    assert rules in text and "note.py --remember" in text and "Budget: the rules are" in text
