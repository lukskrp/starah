"""starah-session: Starah in the human's desktop session (OTK).

Started at every login (a user service after graphical-session.target):
- while the levels have never been chosen, it opens **Starah Setup**;
- afterwards it shows the **Agent Privileges** summary at login (unless turned off);
- it stays running and shows an **Agent Request** window whenever an agent asks for
  something its level does not allow on its own.

`starah-session --show` (the menu entry) opens the summary in the running instance;
`starah-session --compare` shows what each level allows, side by side;
`starah-session --launch [FOLDER]` is **Open With Starah**: pick an installed agent
and start it in FOLDER (the file manager's right-click menu).
"""

from __future__ import annotations

import getpass
import json
import os
import shutil
import subprocess
import sys

import gi

gi.require_version("Otk", "3.0")
from gi.repository import Gio, GLib, Otk as Gtk  # noqa: E402

from .broker import Broker, BrokerError  # noqa: E402
from .i18n import _  # noqa: E402
from .slider import LevelSlider  # noqa: E402
from .model import (  # noqa: E402
    CLASSES,
    LEVELS,
    MEDIA,
    PACKAGING_CHOICES,
    VERDICT_MARK,
    VERDICT_TEXT,
    LearnedRule,
    Policy,
    Request,
    breakdown_markup,
    edit_rules_command,
    folder_problem,
    launch_command,
    launchable,
    level_title,
    load_packaging,
    load_prefs,
    rules_summary,
    save_packaging,
    save_prefs,
    show_at_login,
    tulsi_packaging_available,
    verdict,
)

APP_ID = "org.starah.Session"


def list_height(others: int = 400) -> int:
    """How tall the agents' list may grow before it scrolls: what the screen's work
    area leaves after the rest of the window (OTHERS px: heading, text, warning,
    buttons), so Save stays on screen with many agents (a 768-pixel laptop too)."""
    try:
        gi.require_version("Odk", "3.0")
        from gi.repository import Odk as Gdk

        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        height = monitor.get_workarea().height
    except (ValueError, AttributeError, TypeError):
        return 480
    return max(160, min(480, height - others))


def wrap_label(text: str, css: str | None = None) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0)
    label.set_line_wrap(True)
    label.set_max_width_chars(70)
    if css:
        label.get_style_context().add_class(css)
    return label


class CompareWindow(Gtk.Window):
    """All five levels side by side: what each lets an agent do."""

    def __init__(self, parent: Gtk.Window | None):
        super().__init__(title=_("Compare Levels"), transient_for=parent)
        # Fits a 1024×768 screen; the table scrolls if the screen is smaller.
        self.set_default_size(960, 600)
        self.set_border_width(16)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT if parent
                          else Gtk.WindowPosition.CENTER)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add(box)
        heading = Gtk.Label(xalign=0)
        heading.set_markup("<big><b>{}</b></big>".format(
            GLib.markup_escape_text(_("What each level lets an agent do"))))
        box.pack_start(heading, False, False, 0)
        box.pack_start(wrap_label(
            # Translators: the table's legend; keep {allow}, {ask} and {deny} (the
            # marks ✓, ? and ✗).
            _("{allow} on its own   ·   {ask} asks you first (you approve or reject each "
              "time)   ·   {deny} not allowed").format(
                allow=VERDICT_MARK["allow"], ask=VERDICT_MARK["ask"],
                deny=VERDICT_MARK["deny"])),
            False, False, 0)

        grid = Gtk.Grid(column_spacing=18, row_spacing=10, margin_end=12)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        scroller.add(grid)
        box.pack_start(scroller, True, True, 0)
        for col, (name, _text) in enumerate(LEVELS, start=1):
            head = Gtk.Label()
            head.set_markup(f"<b>{col - 1} · {GLib.markup_escape_text(name)}</b>")
            grid.attach(head, col, 0, 1, 1)
        for row, (klass, title, examples) in enumerate(CLASSES, start=1):
            what = wrap_label("")
            what.set_max_width_chars(48)
            items = "\n".join(f"•  {GLib.markup_escape_text(e)}" for e in examples)
            what.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>\n<small>{items}</small>")
            grid.attach(what, 0, row, 1, 1)
            for col in range(1, len(LEVELS) + 1):
                v = verdict(col - 1, klass)
                cell = Gtk.Label()
                cell.set_markup(f"<big>{VERDICT_MARK[v]}</big>\n<small>{VERDICT_TEXT[v]}</small>")
                cell.set_justify(Gtk.Justification.CENTER)
                # Translators: a table cell's tooltip, e.g. "Routine: Asks you first".
                cell.set_tooltip_text(_("{level}: {verdict}").format(
                    level=LEVELS[col - 1][0], verdict=VERDICT_TEXT[v]))
                grid.attach(cell, col, row, 1, 1)
        box.pack_start(wrap_label(
            # Translators: "Edit Rules…" is the button's name in Agent Privileges.
            _("Starah answers each request from the agent's level. Your own rules (Edit "
              "Rules…) can change the answer for particular agents and actions, but never "
              "allow what the last row forbids.")), False, False, 0)
        close = Gtk.Button.new_with_mnemonic(_("_Close"))
        close.set_halign(Gtk.Align.END)
        close.connect("clicked", lambda _b: self.destroy())
        box.pack_start(close, False, False, 0)


class LevelsWindow(Gtk.ApplicationWindow):
    """First-login setup (setup=True) or the login summary."""

    def __init__(self, app: "StarahApp", policy: Policy, setup: bool):
        super().__init__(application=app)
        self.app = app
        self.setup = setup
        self.set_title(_("Starah Setup") if setup else _("Agent Privileges"))
        self.set_default_size(620, -1)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_border_width(20)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add(box)
        heading = Gtk.Label(xalign=0)
        heading.set_markup("<big><b>{}</b></big>".format(GLib.markup_escape_text(
            _("Choose what AI agents may do") if setup else _("AI agents on this computer"))))
        box.pack_start(heading, False, False, 0)
        box.pack_start(wrap_label(
            _("Agents run as their own restricted accounts. When an agent needs a "
              "privilege, Starah answers for you from the level you choose here, and asks "
              "you whenever the level says so. You can change this at any time from "
              "“Agent Privileges”.")
            if setup else
            _("These are the privilege levels you chose. Agents ask you for anything their "
              "level does not allow on its own.")
        ), False, False, 0)

        grid = Gtk.Grid(column_spacing=12, row_spacing=6, margin_end=12)
        # Many agents scroll, so the window (and its Save button) stays on screen.
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      propagate_natural_height=True,
                                      max_content_height=list_height())
        scroller.add(grid)
        box.pack_start(scroller, True, True, 6)

        # Starah covers the agents the system starts through it; say so.
        warning = wrap_label(
            _("⚠ This covers agents your system starts under Starah. An agent you installed "
              "some other way (npm, pip, a script from a website, a downloaded program) "
              "runs as you, with access to all your files."))
        box.pack_start(warning, False, False, 0)
        # (The session service's PATH may not include the system's programs.)
        wiki = shutil.which("tulsi-wiki") or next(
            (p for p in ("/run/current-system/sw/bin/tulsi-wiki",) if os.path.exists(p)), None)
        links = Gtk.Box(spacing=8)
        compare = Gtk.Button(label=_("Compare Levels"))
        compare.set_tooltip_text(_("What each level lets an agent do, side by side"))
        compare.connect("clicked", lambda _b: CompareWindow(self).show_all())
        links.pack_start(compare, False, False, 0)
        if wiki:
            more = Gtk.Button(label=_("Learn More"))
            more.connect("clicked", lambda _b: subprocess.Popen(
                [wiki, "ai-agents"], start_new_session=True))
            links.pack_start(more, False, False, 0)
        # The person's own rules (a Rhai script) refine the levels.
        self.rules_label = None
        edit_cmd = edit_rules_command()
        if not setup and edit_cmd:
            edit = Gtk.Button(label=_("Edit Rules…"))
            edit.set_tooltip_text(
                _("Opens your rules (/etc/starah/rules.rhai) in a terminal editor; they are "
                  "checked before they are used, and saving asks for the administrator "
                  "password."))
            edit.connect("clicked", lambda _b: subprocess.Popen(edit_cmd, start_new_session=True))
            links.pack_start(edit, False, False, 0)
            self.rules_label = wrap_label("")
            self.rules_label.get_style_context().add_class("dim-label")
            self._refresh_rules()
            # After editing in the terminal, the status shows the result.
            self.connect("focus-in-event", lambda *_a: self._refresh_rules())
        # What the agents did, with Undo (TulsiOS' Agent Activity), where installed.
        activity = shutil.which("tulsi-agent-activity") or next(
            (p for p in ("/run/current-system/sw/bin/tulsi-agent-activity",) if os.path.exists(p)), None)
        if not setup and activity:
            seen = Gtk.Button(label=_("Activity…"))
            seen.set_tooltip_text(_("What the agents did on this computer, and undoing it"))
            seen.connect("clicked", lambda _b: subprocess.Popen([activity], start_new_session=True))
            links.pack_start(seen, False, False, 0)
        box.pack_start(links, False, False, 0)
        if self.rules_label is not None:
            box.pack_start(self.rules_label, False, False, 0)
        # Optional: "always" answers become rules, like a personal firewall's.
        if not setup:
            learn_row = Gtk.Box(spacing=8)
            self.learning = Gtk.CheckButton(label=_("Remember my answers (learn rules)"))
            self.learning.set_active(policy.learning)
            self.learning.connect("toggled", self._on_learning_toggled)
            learn_row.pack_start(self.learning, False, False, 0)
            self.learned_button = Gtk.Button(label=_("Learned Rules…"))
            self.learned_button.connect("clicked", lambda _b: LearnedWindow(self.app, self))
            self.learned_button.set_no_show_all(not policy.learning)
            learn_row.pack_start(self.learned_button, False, False, 0)
            box.pack_start(learn_row, False, False, 0)
            learn_note = wrap_label(
                _("On: when an agent asks, you can also answer “Allow Always” or “Deny "
                  "Always”, for just that, for that permission, or for its whole kind. "
                  "Starah remembers it and stops asking, and you can see and forget each "
                  "rule. Off: every answer is for this time only (rules you had are kept, "
                  "but not used)."))
            learn_note.get_style_context().add_class("dim-label")
            box.pack_start(learn_note, False, False, 0)
        self.combos: dict[str, LevelSlider] = {}
        self.initial: dict[str, int] = {}
        row = 0
        for agent in policy.agents:
            # The level: a slider from cool (Observe) up to warm (Delegate); beside it,
            # who the agent is and what its level means.
            combo = LevelSlider(agent.level, agent.name)
            grid.attach(combo, 0, row, 1, 1)
            about = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                            valign=Gtk.Align.CENTER)
            name = Gtk.Label(xalign=0)
            name.set_markup(f"<b>{GLib.markup_escape_text(agent.name)}</b>")
            about.pack_start(name, False, False, 0)
            if agent.description:
                about.pack_start(wrap_label(agent.description), False, False, 0)
            explain = wrap_label(LEVELS[agent.level][1])
            explain.set_max_width_chars(45)
            explain.get_style_context().add_class("dim-label")
            about.pack_start(explain, False, False, 0)
            # What exactly the chosen level lets it do, ask about, and never do.
            details = wrap_label("")
            details.set_margin_start(12)
            details.set_markup(breakdown_markup(agent.level))
            exactly = Gtk.Expander(label=_("What exactly?"))
            exactly.add(details)
            about.pack_start(exactly, False, False, 0)
            combo.connect("changed", self._on_level_changed, explain, details)
            grid.attach(about, 1, row, 1, 1)
            row += 1
            # What an agent started in a terminal may see of the person's files.
            home = Gtk.CheckButton(label=_("May use my whole home folder"))
            home.set_active(getpass.getuser() in agent.home_access)
            home_note = wrap_label(
                _("Off: it sees only the folder you start it in, and has its own logins. "
                  "On: it works as if it were you in your files — your logins and "
                  "settings, your SSH keys (it can push with git), your other projects. Its "
                  "changes to the system still follow its level."))
            home_note.get_style_context().add_class("dim-label")
            home.connect("toggled", self._on_home_toggled, agent.name)
            grid.attach(home, 0, row, 2, 1)
            row += 1
            grid.attach(home_note, 0, row, 2, 1)
            row += 1
            # USB sticks and external drives: a separate permission from the home.
            drives = Gtk.CheckButton(label=_("May use USB sticks and external drives"))
            drives.set_active(getpass.getuser() in agent.drive_access)
            drives_note = wrap_label(
                _("Off: it can't start in a folder on a USB stick or external drive. On: it "
                  "may work in the drive folder you start it in — only that folder, with its "
                  "own logins, even if it may use your whole home. Most USB sticks (FAT) "
                  "and Linux-formatted drives work; a drive formatted as exFAT or NTFS may "
                  "not, and then the agent won't start there."))
            drives_note.get_style_context().add_class("dim-label")
            drives.connect("toggled", self._on_drives_toggled, agent.name)
            grid.attach(drives, 0, row, 2, 1)
            row += 1
            grid.attach(drives_note, 0, row, 2, 1)
            row += 1
            self.combos[agent.name] = combo
            self.initial[agent.name] = agent.level

        # On TulsiOS: packaging software that has no package, with or without an agent.
        if tulsi_packaging_available():
            title = Gtk.Label(xalign=0)
            title.set_markup("<b>{}</b>".format(GLib.markup_escape_text(
                _("When software you install has no TulsiOS package"))))
            box.pack_start(title, False, False, 0)
            packaging = Gtk.ComboBoxText()
            for key, label in PACKAGING_CHOICES:
                packaging.append(key, label)
            packaging.set_active_id(load_packaging())
            packaging.connect(
                "changed", lambda c: save_packaging(c.get_active_id() or "ask"))
            box.pack_start(packaging, False, False, 0)
            box.pack_start(wrap_label(
                _("A recipe packages common downloads (AppImages, .deb and .rpm files, "
                  "programs and source code in archives) from tested templates, without an "
                  "AI model. The Assistant can package almost anything, but needs one. "
                  "Arch Linux's or the AUR's package, when there is one, is installed for "
                  "you alone, in your home folder, and isn't checked by TulsiOS.")
            ), False, False, 0)

        self.message = wrap_label("")
        box.pack_start(self.message, False, False, 0)

        self.show_login = Gtk.CheckButton(label=_("Show this when I log in"))
        self.show_login.set_active(show_at_login(load_prefs()))
        self.show_login.connect("toggled", self._on_show_login)
        if not setup:
            box.pack_start(self.show_login, False, False, 0)

        buttons = Gtk.ButtonBox(layout_style=Gtk.ButtonBoxStyle.END, spacing=8)
        box.pack_end(buttons, False, False, 0)
        if not setup:
            close = Gtk.Button.new_with_mnemonic(_("_Close"))
            close.connect("clicked", lambda _b: self.destroy())
            buttons.add(close)
        # Translators: buttons; the _ marks the access key (Alt+S).
        self.save = Gtk.Button.new_with_mnemonic(
            _("_Save") if not setup else _("_Save and continue"))
        self.save.get_style_context().add_class("suggested-action")
        self.save.connect("clicked", self._on_save)
        self.save.set_sensitive(setup)
        buttons.add(self.save)
        self.show_all()

    def _refresh_rules(self) -> bool:
        if self.rules_label is None:
            return False
        try:
            status = json.loads(self.app.broker.get_rules()).get("status", {})
        except (BrokerError, ValueError):
            status = {}
        self.rules_label.set_text(rules_summary(status))
        return False

    def _on_level_changed(self, combo: LevelSlider, explain: Gtk.Label,
                          details: Gtk.Label) -> None:
        explain.set_text(LEVELS[combo.get_active()][1])
        details.set_markup(breakdown_markup(combo.get_active()))
        changed = any(c.get_active() != self.initial[n] for n, c in self.combos.items())
        self.save.set_sensitive(self.setup or changed)

    def _on_home_toggled(self, check: Gtk.CheckButton, agent: str) -> None:
        allow = check.get_active()

        def done(err: str | None) -> None:
            if err:
                # Translators: {error} is a system message, often in English.
                self.message.set_text(_("Not changed: {error}").format(error=err))
                check.handler_block_by_func(self._on_home_toggled)
                check.set_active(not allow)
                check.handler_unblock_by_func(self._on_home_toggled)
            else:
                self.message.set_text(
                    (_("{agent} may now use your whole home folder.") if allow
                     else _("{agent} no longer uses your whole home folder.")).format(
                        agent=agent))

        self.app.broker.set_home_access(agent, allow, done)

    def _on_drives_toggled(self, check: Gtk.CheckButton, agent: str) -> None:
        allow = check.get_active()

        def done(err: str | None) -> None:
            if err:
                self.message.set_text(_("Not changed: {error}").format(error=err))
                check.handler_block_by_func(self._on_drives_toggled)
                check.set_active(not allow)
                check.handler_unblock_by_func(self._on_drives_toggled)
            else:
                self.message.set_text(
                    (_("{agent} may now use your USB sticks and external drives.") if allow
                     else _("{agent} no longer uses your USB sticks and external drives."))
                    .format(agent=agent))

        self.app.broker.set_drive_access(agent, allow, done)

    def _on_learning_toggled(self, check: Gtk.CheckButton) -> None:
        on = check.get_active()
        self.message.set_text(_("Saving… (you may be asked for your password)"))

        def done(err: str | None) -> None:
            if err:
                self.message.set_text(_("Not changed: {error}").format(error=err))
                check.handler_block_by_func(self._on_learning_toggled)
                check.set_active(not on)
                check.handler_unblock_by_func(self._on_learning_toggled)
                return
            self.message.set_text(
                _("Starah now remembers “always” answers.") if on
                else _("Every answer is now for this time only."))
            self.learned_button.set_no_show_all(not on)
            self.learned_button.set_visible(on)

        self.app.broker.set_learning(on, done)

    def _on_show_login(self, check: Gtk.CheckButton) -> None:
        prefs = load_prefs()
        prefs["show_at_login"] = check.get_active()
        save_prefs(prefs)

    def _on_save(self, _button) -> None:
        levels = {name: c.get_active() for name, c in self.combos.items()}
        self.save.set_sensitive(False)
        self.message.set_text(_("Saving… (you may be asked for your password)"))

        def done(err: str | None) -> None:
            if err:
                self.message.set_text(_("Not saved: {error}").format(error=err))
                self.save.set_sensitive(True)
            else:
                print(f"starah-session: levels saved: {json.dumps(levels)}", flush=True)
                self.destroy()

        self.app.broker.set_policy(json.dumps(levels), done)


class RequestWindow(Gtk.ApplicationWindow):
    """One agent request. Reject is the default."""

    def __init__(self, app: "StarahApp", req: Request):
        super().__init__(application=app)
        self.app = app
        self.req = req
        self.set_title(_("Agent Request"))
        self.set_default_size(560, -1)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_keep_above(True)
        self.set_urgency_hint(True)
        self.set_border_width(18)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(box)
        heading = Gtk.Label(xalign=0)
        heading.set_markup(f"<big><b>{GLib.markup_escape_text(req.headline())}</b></big>")
        heading.set_line_wrap(True)
        box.pack_start(heading, False, False, 0)
        for line in req.summary_lines():
            box.pack_start(wrap_label(line), False, False, 0)
        if req.changes:
            box.pack_start(wrap_label(_("Changes:")), False, False, 0)
            for change in req.changes:
                box.pack_start(wrap_label(f"   • {change}"), False, False, 0)
        if req.diff:
            view = Gtk.TextView(editable=False, monospace=True)
            view.get_buffer().set_text(req.diff)
            scroll = Gtk.ScrolledWindow(min_content_height=180)
            scroll.add(view)
            box.pack_start(scroll, True, True, 0)

        self.minutes = Gtk.SpinButton.new_with_range(1, 240, 1)
        self.minutes.set_value(10)
        if req.timed:
            row = Gtk.Box(spacing=6)
            # Translators: "Allow for [10] minutes", around a number field.
            row.pack_start(Gtk.Label(label=_("Allow for")), False, False, 0)
            row.pack_start(self.minutes, False, False, 0)
            row.pack_start(Gtk.Label(label=_("minutes")), False, False, 0)
            box.pack_start(row, False, False, 0)

        # With learning on (Agent Privileges), an answer can be for always.
        self.scope = None
        if app.learning():
            row = Gtk.Box(spacing=6)
            # Translators: before a menu like "Only for cups.service".
            row.pack_start(Gtk.Label(label=_("“Always” means:")), False, False, 0)
            self.scope = Gtk.ComboBoxText()
            for key, label in req.scope_choices():
                self.scope.append(key, label)
            self.scope.set_active(0)
            row.pack_start(self.scope, False, False, 0)
            box.pack_start(row, False, False, 0)

        self.message = wrap_label("")
        box.pack_start(self.message, False, False, 0)
        buttons = Gtk.ButtonBox(layout_style=Gtk.ButtonBoxStyle.END, spacing=8)
        box.pack_end(buttons, False, False, 0)
        reject = Gtk.Button.new_with_mnemonic(_("_Reject"))
        reject.connect("clicked", lambda _b: self._decide(False))
        buttons.add(reject)
        if self.scope is not None:
            deny_always = Gtk.Button.new_with_mnemonic(_("_Deny Always"))
            deny_always.connect("clicked", lambda _b: self._decide_always(False))
            buttons.add(deny_always)
        approve = Gtk.Button.new_with_mnemonic(
            _("Allow _Once") if self.scope is not None else _("_Approve"))
        approve.get_style_context().add_class("suggested-action")
        approve.connect("clicked", lambda _b: self._decide(True))
        buttons.add(approve)
        if self.scope is not None:
            allow_always = Gtk.Button.new_with_mnemonic(_("Allow A_lways"))
            allow_always.connect("clicked", lambda _b: self._decide_always(True))
            buttons.add(allow_always)
        self.show_all()
        reject.grab_focus()

    def _decide_always(self, approve: bool) -> None:
        scope = self.scope.get_active_id() or "action"

        def done(err: str | None) -> None:
            if err:
                self.message.set_text(_("Could not answer: {error}").format(error=err))
            else:
                print(f"starah-session: request {self.req.id} "
                      f"{'allowed' if approve else 'denied'} always ({scope})", flush=True)
                self.destroy()

        self.app.broker.decide_remember(self.req.id, approve, scope, done)

    def _decide(self, approve: bool) -> None:
        minutes = int(self.minutes.get_value()) if self.req.timed else 0

        def done(err: str | None) -> None:
            if err:
                self.message.set_text(_("Could not answer: {error}").format(error=err))
            else:
                print(f"starah-session: request {self.req.id} "
                      f"{'approved' if approve else 'rejected'}", flush=True)
                self.destroy()

        self.app.broker.decide(self.req.id, approve, minutes, done)


class LearnedWindow(Gtk.Window):
    """The "always" answers Starah remembers, per agent, each with Forget."""

    def __init__(self, app: "StarahApp", parent: Gtk.Window | None):
        super().__init__(title=_("Learned Rules"))
        self.app = app
        if parent is not None:
            self.set_transient_for(parent)
        self.set_default_size(640, 420)
        self.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        self.set_border_width(18)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(outer)
        outer.pack_start(wrap_label(
            _("What you answered “always”. Starah decides these without asking; forget one, "
              "and the agent is asked again next time.")), False, False, 0)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroller.add(self.list)
        outer.pack_start(scroller, True, True, 0)
        self.message = wrap_label("")
        outer.pack_start(self.message, False, False, 0)
        buttons = Gtk.ButtonBox(layout_style=Gtk.ButtonBoxStyle.END)
        close = Gtk.Button.new_with_mnemonic(_("_Close"))
        close.connect("clicked", lambda _b: self.destroy())
        buttons.add(close)
        outer.pack_end(buttons, False, False, 0)
        self._fill()
        self.show_all()

    def _fill(self) -> None:
        for child in self.list.get_children():
            self.list.remove(child)
        try:
            rules = LearnedRule.list_from_json(self.app.broker.learned_rules())
        except (BrokerError, ValueError) as e:
            self.message.set_text(_("Could not read the rules: {error}").format(error=e))
            rules = []
        if not rules:
            self.list.pack_start(wrap_label(_("Nothing learned yet.")), False, False, 0)
        agent = None
        for rule in rules:
            if rule.agent != agent:
                agent = rule.agent
                head = Gtk.Box(spacing=8, margin_top=6)
                name = Gtk.Label(xalign=0)
                name.set_markup(f"<b>{GLib.markup_escape_text(agent)}</b>")
                head.pack_start(name, True, True, 0)
                forget_all = Gtk.Button(label=_("Forget All"))
                forget_all.connect("clicked", self._forget_agent, agent)
                head.pack_end(forget_all, False, False, 0)
                self.list.pack_start(head, False, False, 0)
            row = Gtk.Box(spacing=8, margin_start=12)
            text = wrap_label("")
            text.set_markup("{}  <tt>{}</tt>\n<small>{}</small>".format(
                GLib.markup_escape_text(rule.verdict_text()),
                GLib.markup_escape_text(rule.what()),
                GLib.markup_escape_text(rule.used_text())))
            row.pack_start(text, True, True, 0)
            forget = Gtk.Button(label=_("Forget"))
            forget.connect("clicked", self._forget, rule.id)
            row.pack_end(forget, False, False, 0)
            self.list.pack_start(row, False, False, 0)
        self.list.show_all()

    def _done(self, err: str | None) -> None:
        if err:
            self.message.set_text(_("Not changed: {error}").format(error=err))
        self._fill()

    def _forget(self, _button, rule_id: int) -> None:
        self.app.broker.forget_rule(rule_id, self._done)

    def _forget_agent(self, _button, agent: str) -> None:
        self.app.broker.forget_agent(agent, self._done)


class LaunchWindow(Gtk.ApplicationWindow):
    """Open With Starah: start an installed agent in a folder, at the level the person
    chose for it (`starah-session --launch FOLDER`, the file manager's right-click
    menu)."""

    def __init__(self, app: "StarahApp", folder: str | None):
        super().__init__(application=app)
        self.app = app
        self.folder = folder
        self.set_title(_("Open With Starah"))
        self.set_default_size(560, -1)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_border_width(20)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add(box)
        heading = Gtk.Label(xalign=0)
        heading.set_markup("<big><b>{}</b></big>".format(GLib.markup_escape_text(
            _("Open an AI agent in this folder"))))
        box.pack_start(heading, False, False, 0)
        box.pack_start(wrap_label(
            _("The agent starts in a terminal as its own restricted account. It works on "
              "the files in this folder, and anything else it does follows the level you "
              "chose for it.")), False, False, 0)

        where = Gtk.Box(spacing=8)
        self.folder_label = Gtk.Label(xalign=0, selectable=True)
        self.folder_label.set_ellipsize(3)  # Pango.EllipsizeMode.END
        where.pack_start(self.folder_label, True, True, 0)
        choose = Gtk.Button(label=_("Choose Another Folder…"))
        choose.connect("clicked", lambda _b: self._choose_folder())
        where.pack_start(choose, False, False, 0)
        box.pack_start(where, False, False, 0)

        self.agents = Gtk.ListBox()
        self.agents.set_selection_mode(Gtk.SelectionMode.BROWSE)
        self.agents.connect("row-selected", lambda *_a: self._check())
        self.agents.connect("row-activated", lambda *_a: self._on_open(None))
        frame = Gtk.Frame()
        frame.add(self.agents)
        box.pack_start(frame, True, True, 0)

        self.message = wrap_label("")
        box.pack_start(self.message, False, False, 0)

        buttons = Gtk.Box(spacing=8)
        # Levels are changed in Agent Privileges (the administrator password).
        change = Gtk.Button(label=_("Change Levels…"))
        change.set_tooltip_text(_("Choose what each agent may do (Agent Privileges)"))
        change.connect("clicked", lambda _b: self.app.show_levels(force=True))
        buttons.pack_start(change, False, False, 0)
        self.open = Gtk.Button.new_with_mnemonic(_("_Open"))
        self.open.get_style_context().add_class("suggested-action")
        self.open.set_can_default(True)
        self.open.connect("clicked", self._on_open)
        buttons.pack_end(self.open, False, False, 0)
        cancel = Gtk.Button.new_with_mnemonic(_("_Cancel"))
        cancel.connect("clicked", lambda _b: self.destroy())
        buttons.pack_end(cancel, False, False, 0)
        box.pack_end(buttons, False, False, 0)

        self.whole_home: dict[str, bool] = {}
        self.drives: dict[str, bool] = {}
        self.last_problem: str | None = None
        self._fill()
        # Levels changed in Agent Privileges show here when the person comes back.
        self.connect("focus-in-event", lambda *_a: self._fill())
        self.show_all()
        self.open.grab_default()
        if folder is None:
            GLib.idle_add(self._choose_folder)

    def _fill(self) -> bool:
        selected = self._selected()
        selected = selected[0].name if selected else load_prefs().get("last_agent")
        for child in self.agents.get_children():
            self.agents.remove(child)
        try:
            policy = Policy.from_json(self.app.broker.get_policy())
        except BrokerError as e:
            self.message.set_text(str(e))
            policy = Policy(configured=False, agents=[])
        me = getpass.getuser()
        found = launchable(policy.agents)
        for agent, path in found:
            self.whole_home[agent.name] = me in agent.home_access
            self.drives[agent.name] = me in agent.drive_access
            row = Gtk.ListBoxRow()
            row.agent = (agent, path)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin=10)
            name = Gtk.Label(xalign=0)
            name.set_markup("<b>{}</b>".format(GLib.markup_escape_text(
                agent.description or agent.name)))
            text.pack_start(name, False, False, 0)
            # Translators: {level} is like "2 · Routine", then what that level means.
            level = wrap_label(_("Level {level}: {meaning}").format(
                level=level_title(agent.level), meaning=LEVELS[agent.level][1]), "dim-label")
            text.pack_start(level, False, False, 0)
            if self.whole_home[agent.name]:
                text.pack_start(wrap_label(_("May use your whole home folder."), "dim-label"),
                                False, False, 0)
            if self.drives[agent.name]:
                text.pack_start(wrap_label(_("May use your USB sticks and external drives."),
                                           "dim-label"), False, False, 0)
            row.add(text)
            self.agents.add(row)
            if agent.name == selected:
                self.agents.select_row(row)
        if found and self.agents.get_selected_row() is None:
            self.agents.select_row(self.agents.get_row_at_index(0))
        if not found:
            empty = Gtk.ListBoxRow(selectable=False, activatable=False)
            empty.add(wrap_label(
                _("No AI agent that Starah can start is installed. On TulsiOS, install one "
                  "from the Software Center's AI Agents page."), None))
            empty.get_child().set_margin_top(12)
            empty.get_child().set_margin_bottom(12)
            empty.get_child().set_margin_start(12)
            self.agents.add(empty)
        self.agents.show_all()
        self._check()
        return False

    def _selected(self):
        row = self.agents.get_selected_row()
        return getattr(row, "agent", None) if row is not None else None

    def _check(self) -> None:
        """Shows the folder, and why the agent can't start there (if it can't)."""
        self.folder_label.set_text(self.folder or _("No folder chosen"))
        # Translators: a window title; {folder} is a folder's name, e.g. "my-project".
        self.set_title(_("Open With Starah — {folder}").format(
            folder=os.path.basename(self.folder.rstrip("/")) or self.folder)
            if self.folder else _("Open With Starah"))
        selected = self._selected()
        problem = None
        if self.folder is None:
            problem = (_("Choose the folder the agent should work in."), "")
        elif selected:
            name = selected[0].name
            problem = folder_problem(self.folder, os.path.expanduser("~"),
                                     self.whole_home.get(name, False),
                                     self.drives.get(name, False), getpass.getuser())
        text, hint = problem or ("", "")
        self.message.set_text(f"{text} {hint}".strip())
        # What would let it start here, on the greyed-out Open button too.
        self.open.set_tooltip_text(hint or text or None)
        self.open.set_sensitive(selected is not None and problem is None)
        if problem and text != self.last_problem:
            print(f"starah-session: cannot open here: {text} {hint}".strip(), flush=True)
        self.last_problem = text if problem else None

    def _choose_folder(self) -> bool:
        dialog = Gtk.FileChooserDialog(
            title=_("Choose a Folder for the Agent"), transient_for=self,
            action=Gtk.FileChooserAction.SELECT_FOLDER)
        dialog.add_buttons(_("_Cancel"), Gtk.ResponseType.CANCEL,
                           _("_Select"), Gtk.ResponseType.ACCEPT)
        dialog.set_current_folder(self.folder or os.path.expanduser("~"))
        # The person's USB sticks and external drives, one click away.
        media = os.path.join(MEDIA, getpass.getuser())
        if os.path.isdir(media):
            try:
                dialog.add_shortcut_folder(media)
            except GLib.Error:
                pass
        if dialog.run() == Gtk.ResponseType.ACCEPT:
            self.folder = dialog.get_filename()
        dialog.destroy()
        self._check()
        return False

    def _on_open(self, _button) -> None:
        selected = self._selected()
        if selected is None or self.folder is None or not self.open.get_sensitive():
            return
        agent, program = selected
        cmd = launch_command(self.folder, agent.name, program)
        if cmd is None:
            self.message.set_text(_("No terminal program was found to start the agent in."))
            return
        prefs = load_prefs()
        prefs["last_agent"] = agent.name
        save_prefs(prefs)
        print(f"starah-session: opening {agent.name} in {self.folder}", flush=True)
        subprocess.Popen(cmd, cwd=self.folder, start_new_session=True)
        self.destroy()


class StarahApp(Gtk.Application):
    def __init__(self, first: str):
        super().__init__(application_id=APP_ID)
        self.first = first
        self.started = False
        self.broker: Broker | None = None
        self.request_windows: dict[int, RequestWindow] = {}
        self.levels_window: LevelsWindow | None = None
        # `--launch FOLDER` ("" without one): Open With Starah, in this or the
        # running instance.
        self.launch_folder = ""
        launch = Gio.SimpleAction.new("launch", GLib.VariantType.new("s"))
        launch.connect("activate", lambda _a, folder: self.show_launch(folder.get_string()))
        self.add_action(launch)

    def show_launch(self, folder: str) -> None:
        if self.broker is None:
            print("starah-session: Starah's broker is not available", file=sys.stderr)
            return
        # The same folder again: that window, brought up to date (a permission given
        # since, say), not a second one.
        for window in self.get_windows():
            if isinstance(window, LaunchWindow) and folder and window.folder == folder:
                window._fill()
                window.present()
                return
        LaunchWindow(self, folder or None).present()

    def do_activate(self) -> None:
        if self.started:
            self.show_levels(force=True)
            return
        self.started = True
        # Starah's own icon (the balance) for every window, in the window list too.
        Gtk.Window.set_default_icon_name(APP_ID)
        self.hold()  # keep running as the request notifier without windows
        try:
            self.broker = Broker()
            self.broker.on_request_added(lambda rid, text: self.show_request(text))
            self.broker.on_decided(self._on_decided)
        except Exception as e:  # no system bus / no starahd: nothing to do
            print(f"starah-session: {e}", file=sys.stderr)
            self.release()
            return
        if self.first == "launch":
            self.show_launch(self.launch_folder)
        else:
            self.show_levels(force=self.first == "show")
        try:
            for r in json.loads(self.broker.requests()):
                self.show_request(json.dumps(r))
        except (BrokerError, ValueError) as e:
            print(f"starah-session: {e}", file=sys.stderr)

    def show_levels(self, force: bool) -> None:
        try:
            policy = Policy.from_json(self.broker.get_policy())
        except BrokerError as e:
            print(f"starah-session: {e}", file=sys.stderr)
            return
        if self.levels_window is not None:
            self.levels_window.present()
            return
        if not policy.configured:
            window = LevelsWindow(self, policy, setup=True)
        elif force or show_at_login(load_prefs()):
            window = LevelsWindow(self, policy, setup=False)
        else:
            return
        self.levels_window = window
        window.connect("destroy", lambda _w: setattr(self, "levels_window", None))
        window.present()

    def learning(self) -> bool:
        """Whether "always" answers are remembered (Agent Privileges' switch)."""
        try:
            return Policy.from_json(self.broker.get_policy()).learning
        except (BrokerError, ValueError):
            return False

    def show_request(self, text: str) -> None:
        req = Request.from_json(text)
        if req.id in self.request_windows:
            return
        window = RequestWindow(self, req)
        self.request_windows[req.id] = window
        window.connect("destroy", lambda _w: self.request_windows.pop(req.id, None))
        window.present()

    def _on_decided(self, rid: int, _approved: bool, _status: str) -> None:
        # Decided elsewhere (CLI, another window) or expired: close our window.
        window = self.request_windows.get(rid)
        if window is not None:
            window.destroy()


def compare_main() -> int:
    """`starah-session --compare`: the levels table on its own (no broker needed)."""
    app = Gtk.Application(application_id=APP_ID + ".Compare",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(a: Gtk.Application) -> None:
        window = CompareWindow(None)
        a.add_window(window)
        window.show_all()
        window.present()

    app.connect("activate", activate)
    return app.run([sys.argv[0]])


def learned_main() -> int:
    """`starah-session --learned`: the learned rules on their own."""
    app = Gtk.Application(application_id=APP_ID + ".Learned",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(a: Gtk.Application) -> None:
        a.broker = Broker()
        window = LearnedWindow(a, None)
        a.add_window(window)
        window.present()

    app.connect("activate", activate)
    return app.run([sys.argv[0]])


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--compare" in argv:
        return compare_main()
    if "--learned" in argv:
        return learned_main()
    if "--launch" in argv:
        # Open With Starah: FOLDER (optional) as a full path, handed to the running
        # instance when there is one.
        i = argv.index("--launch")
        folder = argv[i + 1] if i + 1 < len(argv) and not argv[i + 1].startswith("--") else ""
        if folder.startswith("file://"):
            folder = Gio.File.new_for_uri(folder).get_path() or ""
        folder = os.path.abspath(folder) if folder else ""
        app = StarahApp("launch")
        app.launch_folder = folder
        app.register(None)
        if app.get_is_remote():
            app.activate_action("launch", GLib.Variant("s", folder))
            connection = app.get_dbus_connection()
            if connection is not None:
                connection.flush_sync(None)
            return 0
        return app.run([sys.argv[0]])
    first = "show" if "--show" in argv else "login"
    app = StarahApp(first)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
