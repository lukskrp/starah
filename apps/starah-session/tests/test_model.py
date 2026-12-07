import json

from starah_session.model import (
    LEVELS,
    Policy,
    Request,
    level_title,
    load_prefs,
    save_prefs,
    show_at_login,
)


def test_tulsios_packaging_choice(tmp_path):
    from starah_session.model import load_packaging, save_packaging

    path = tmp_path / "packaging.json"
    assert load_packaging(path) == "ask"
    path.write_text('{"keep": true}')
    save_packaging("recipe", path)
    assert load_packaging(path) == "recipe"
    assert json.loads(path.read_text()) == {"keep": True, "whenNoPackage": "recipe"}
    path.write_text('{"whenNoPackage": "something"}')
    assert load_packaging(path) == "ask"
    # TulsiOS's home system (its ADR 0064) is a choice too.
    save_packaging("home", path)
    assert load_packaging(path) == "home"


def test_open_with_starah_offers_installed_agents_with_a_command():
    from starah_session.model import Agent, launchable

    agents = [
        Agent("claude", "Claude Code", 1, 1, command="claude"),
        Agent("codex", "Codex CLI", 2, 1, command="codex"),
        Agent("terminal-agent", "Other agents", 1, 1),
    ]
    progs = {"claude": "/run/current-system/sw/bin/claude"}
    found = launchable(agents, which=progs.get, exists=lambda _p: False)
    assert [(a.name, path) for a, path in found] == [
        ("claude", "/run/current-system/sw/bin/claude")]
    policy = Policy.from_json(json.dumps({"agents": [
        {"name": "claude", "level": 1, "command": "claude"},
        {"name": "terminal-agent", "level": 1}]}))
    assert [a.command for a in policy.agents] == ["claude", None]


def test_open_with_starah_folder_rule(tmp_path):
    from starah_session.model import folder_problem

    home = tmp_path / "home"
    project = home / "proj"
    project.mkdir(parents=True)
    (home / ".snapshots" / "1").mkdir(parents=True)
    # Starts like the home's path, but isn't in it.
    (tmp_path / "home2").mkdir()
    assert folder_problem(str(project), str(home), False) is None
    assert folder_problem(str(project) + "/", str(home), False) is None
    text, hint = folder_problem(str(home), str(home), False)
    # The way out is named: the whole-home setting, where it is.
    assert "not your whole home" in text and "May use my whole home folder" in hint
    assert "Change Levels" in hint
    assert folder_problem(str(home), str(home), True) is None
    assert "inside your home" in folder_problem(str(tmp_path / "home2"), str(home), True)[0]
    assert "snapshots" in folder_problem(str(home / ".snapshots" / "1"), str(home), True)[0]
    assert "not a folder" in folder_problem(str(home / "missing"), str(home), False)[0]


def test_open_with_starah_drives_are_a_separate_permission(tmp_path):
    from starah_session.model import folder_problem, on_drive

    home = tmp_path / "home"
    home.mkdir()
    media = tmp_path / "media"
    stick = media / "alice" / "STICK"
    (stick / "proj").mkdir(parents=True)
    (media / "bob" / "STICK").mkdir(parents=True)

    def problem(folder, whole_home=False, drives=False):
        return folder_problem(str(folder), str(home), whole_home, drives, "alice", str(media))

    text, hint = problem(stick)
    assert "USB stick" in text and "May use USB sticks and external drives" in hint
    # Whole-home access isn't drive access.
    assert problem(stick / "proj", whole_home=True) is not None
    assert problem(stick, drives=True) is None
    assert problem(stick / "proj", drives=True) is None
    # Not all of the person's drives at once, nor someone else's.
    assert problem(media / "alice", drives=True) is not None
    assert problem(media / "bob" / "STICK", drives=True) is not None
    assert on_drive(str(stick), "alice", str(media))
    assert not on_drive(str(media / "alice2" / "X"), "alice", str(media))


def test_open_with_starah_command():
    from starah_session.model import launch_command

    progs = {"starah": "/bin/starah", "tulsi-terminal": "/bin/tulsi-terminal"}
    cmd = launch_command("/home/a/proj", "claude", "/bin/claude",
                         which=progs.get, exists=lambda _p: False)
    assert cmd[:3] == ["/bin/tulsi-terminal", "/bin/sh", "-c"]
    assert cmd[4:9] == ["starah-launch", "/home/a/proj", "/bin/starah", "claude", "/bin/claude"]
    assert 'run --interactive --agent "$3" -- "$4"' in cmd[3]
    assert launch_command("/p", "claude", "/bin/claude", which=lambda _n: None,
                          exists=lambda _p: False) is None


def test_five_levels_match_the_broker():
    assert [name for name, _ in LEVELS] == [
        "Observe", "Propose", "Routine", "Administer", "Delegate"
    ]
    assert level_title(3) == "3 · Administer"


def test_the_table_matches_the_broker():
    # The same table as starah-policy's `table` test (lib.rs).
    from starah_session.model import verdict

    expect = {
        0: ["allow", "deny", "deny", "deny", "deny"],
        1: ["allow", "ask", "ask", "ask", "deny"],
        2: ["allow", "allow", "ask", "ask", "deny"],
        3: ["allow", "allow", "allow", "ask", "deny"],
        4: ["allow", "allow", "allow", "allow", "deny"],
    }
    classes = ["observe", "routine", "admin", "sensitive", "forbidden"]
    for level, row in expect.items():
        assert [verdict(level, c) for c in classes] == row, level


def test_every_class_is_explained():
    from starah_session.model import CLASS_TEXT, CLASSES

    assert [c for c, _t, _e in CLASSES] == list(CLASS_TEXT)
    assert all(examples for _c, _t, examples in CLASSES)


def test_level_breakdown():
    from starah_session.model import level_breakdown

    routine = dict(level_breakdown(2))
    assert "install and remove software" in routine["allow"]
    assert "start, stop and restart services" in routine["ask"]
    assert "change Starah or its levels" in routine["deny"]
    # Observe: nothing is asked; Delegate: only the forbidden class is refused.
    assert [v for v, _ in level_breakdown(0)] == ["allow", "deny"]
    assert dict(level_breakdown(4))["deny"] == dict(level_breakdown(1))["deny"]


def test_breakdown_markup_is_pango_safe():
    from starah_session.model import breakdown_markup

    text = breakdown_markup(3)
    assert text.startswith("<b>✓  On its own</b>")
    assert "<b>?  Asks you first</b>" in text and "<b>✗  Not allowed</b>" in text
    assert "&" not in text.replace("&amp;", "").replace("&lt;", "").replace("&gt;", "")


def test_policy_from_broker_json():
    text = json.dumps({
        "configured": False,
        "agents": [{"name": "assistant", "description": "Ocimum Assistant", "level": 1,
                    "level_name": "Propose", "default_level": 1, "user": "starah-assistant"}],
        "levels": [],
    })
    p = Policy.from_json(text)
    assert not p.configured
    assert p.agents[0].name == "assistant" and p.agents[0].level == 1


def test_polkit_request_is_timed_and_names_the_action():
    r = Request.from_json(json.dumps({
        "id": 3, "agent": "assistant", "level": 1,
        "action": "org.freedesktop.systemd1.manage-units", "class": "admin",
        "kind": "polkit", "detail": "nginx.service", "created": 0, "status": "pending",
    }))
    assert r.timed
    assert "manage-units (nginx.service)" in r.headline()
    assert "On: nginx.service" in r.summary_lines()


def test_ask_request_shows_the_agents_description():
    r = Request.from_json(json.dumps({
        "id": 4, "agent": "assistant", "level": 2, "action": "org.tulsi.apply",
        "class": "admin", "kind": "ask", "created": 0, "status": "pending",
        "description": {"title": "An AI agent wants to change this system",
                        "reason": "The user asked for cowsay.",
                        "changes": ["+ package cowsay"]},
    }))
    assert not r.timed
    assert r.headline() == "An AI agent wants to change this system"
    assert r.changes == ["+ package cowsay"]
    assert "Reason given: The user asked for cowsay." in r.summary_lines()


def test_prefs_roundtrip_and_default(tmp_path):
    path = tmp_path / "starah" / "session.json"
    assert show_at_login(load_prefs(path))
    save_prefs({"show_at_login": False}, path)
    assert not show_at_login(load_prefs(path))
    path.write_text("not json")
    assert load_prefs(path) == {}


def test_edit_rules_runs_in_a_terminal():
    from starah_session.model import edit_rules_command

    progs = {"starah": "/bin/starah", "gnome-terminal": "/bin/gnome-terminal"}
    cmd = edit_rules_command(which=progs.get, exists=lambda _p: False)
    assert cmd == ["/bin/gnome-terminal", "--wait", "--", "/bin/starah", "rules", "edit", "--pause-on-error"]
    # TulsiOS's launcher first; the system's programs when PATH lacks them.
    cmd = edit_rules_command(
        which=lambda _n: None,
        exists=lambda p: p in ("/run/current-system/sw/bin/starah",
                               "/run/current-system/sw/bin/tulsi-terminal"),
    )
    assert cmd == ["/run/current-system/sw/bin/tulsi-terminal",
                   "/run/current-system/sw/bin/starah", "rules", "edit",
                   "--pause-on-error"]
    assert edit_rules_command(which=lambda _n: None, exists=lambda _p: False) is None


def test_rules_summary():
    from starah_session.model import rules_summary

    assert "in use" in rules_summary({"state": "ok", "active": True})
    assert "can refine" in rules_summary({"state": "ok", "active": False})
    assert "can refine" in rules_summary({"state": "none"})
    text = rules_summary({"state": "error", "error": {"message": "oops", "line": 12}})
    assert "line 12" in text and "oops" in text and "still in use" in text


def test_a_catalogue_translates_the_window(tmp_path):
    """With a starah.mo for the person's language, the strings are translated;
    without one (or for a string it lacks), they stay English."""
    import os
    import shutil
    import subprocess
    import sys

    import pytest

    if shutil.which("msgfmt") is None:
        pytest.skip("msgfmt (gettext) is not installed")
    po = tmp_path / "xx.po"
    po.write_text(
        'msgid ""\nmsgstr "Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        'msgid "Compare Levels"\nmsgstr "Jämför nivåer"\n\n'
        'msgid "Propose"\nmsgstr "Föreslå"\n',
        encoding="utf-8",
    )
    mo = tmp_path / "locale" / "xx" / "LC_MESSAGES" / "starah.mo"
    mo.parent.mkdir(parents=True)
    subprocess.run(["msgfmt", "-o", str(mo), str(po)], check=True)
    code = (
        "from starah_session.i18n import _; from starah_session.model import LEVELS, VERDICT_TEXT;"
        "print(_('Compare Levels')); print(LEVELS[1][0]); print(VERDICT_TEXT['ask'])"
    )
    env = dict(os.environ, STARAH_LOCALEDIR=str(tmp_path / "locale"), LANGUAGE="xx",
               LC_ALL="", LANG="", PYTHONPATH=os.pathsep.join(sys.path))
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                         text=True, check=True).stdout.splitlines()
    assert out == ["Jämför nivåer", "Föreslå", "Asks you first"], out


def _request(**over):
    r = {"id": 3, "agent": "codex", "level": 1, "action": "org.freedesktop.systemd1.manage-units",
         "class": "admin", "kind": "polkit", "detail": "cups.service"}
    r.update(over)
    return Request.from_json(json.dumps(r))


def test_policy_reads_learning():
    assert Policy.from_json('{"configured": true, "agents": []}').learning is False
    assert Policy.from_json('{"configured": true, "learning": true, "agents": []}').learning


def test_always_scopes_most_specific_first():
    keys = [k for k, _ in _request().scope_choices()]
    assert keys == ["detail", "action", "class"]
    assert "cups.service" in _request().scope_choices()[0][1]
    # A described change (tulsi-mcp's ask) has no detail to remember.
    assert [k for k, _ in _request(kind="ask", detail=None).scope_choices()] == ["action", "class"]
    # Sensitive permissions are only remembered one at a time.
    assert [k for k, _ in _request(**{"class": "sensitive"}).scope_choices()] == ["detail", "action"]


def test_learned_rules_from_starahd():
    from starah_session.model import LearnedRule

    text = json.dumps([
        {"id": 1, "agent": "codex", "verdict": "allow", "created": 10, "by": "alice",
         "last_used": 0, "uses": 0,
         "scope": {"kind": "detail", "action": "org.freedesktop.systemd1.manage-units",
                   "detail": "cups.service"}},
        {"id": 2, "agent": "assistant", "verdict": "deny", "created": 20, "by": "alice",
         "last_used": 1_700_000_000, "uses": 3, "scope": {"kind": "class", "class": "admin"}},
    ])
    rules = LearnedRule.list_from_json(text)
    assert [r.agent for r in rules] == ["assistant", "codex"]
    deny, allow = rules
    assert not deny.allow and allow.allow
    assert allow.what() == "org.freedesktop.systemd1.manage-units (cups.service)"
    assert "admin" in deny.what() or "administration" in deny.what()
    assert allow.used_text() == "Not used yet"
    assert deny.used_text().startswith("Used 3 times")
    assert LearnedRule.list_from_json("") == []
