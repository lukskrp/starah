"""LevelSlider: an agent's privilege level, chosen on a vertical slider (OTK).

Drag the knob up for more privilege, down for less: it grows while held, follows the
pointer, and when let go springs to the nearest level and shrinks back. The scale runs
from cool (blue, Observe) to warm (red, Delegate), and the knob takes the colour of
where it is. Up/Down (and Page Up/Down, Home/End) change the level from the keyboard.

A drop-in for the Gtk.ComboBoxText it replaces: get_active(), set_active() and a
"changed" signal (once the knob settles on a new level).
"""

from __future__ import annotations

import math
import os

import cairo
import gi

gi.require_version("Otk", "3.0")
gi.require_version("Odk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import GLib, GObject, Odk as Gdk, Otk as Gtk, PangoCairo  # noqa: E402

from . import levelscale as ls  # noqa: E402
from .i18n import _  # noqa: E402
from .model import level_title  # noqa: E402

PAD = 20  # above the top stop and below the bottom one (room for the big knob)
STEP = 30  # between two stops
TRACK_X = 20
TRACK_W = 6
LABEL_X = 44
RADIUS = 9.0
RADIUS_HELD = 14.0
WARN_GAP = 6  # between the Delegate label and its warning sign
WARN_W = 16  # the warning sign's width (an equilateral-ish triangle)
WARN_H = 14


class LevelSlider(Gtk.DrawingArea):
    __gtype_name__ = "StarahLevelSlider"
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, level: int, agent: str = ""):
        super().__init__(can_focus=True)
        self.level = int(level)
        self.pos = float(level)  # where the knob is drawn
        self.vel = 0.0
        self.radius = RADIUS
        self.radius_vel = 0.0
        self.held = False
        self.agent = agent
        self._tick_id: int | None = None
        self._last_frame: int | None = None
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.BUTTON_MOTION_MASK | Gdk.EventMask.KEY_PRESS_MASK)
        width = LABEL_X + 8 + max(
            self._label(n, bold=True).get_pixel_size()[0]
            + (WARN_GAP + WARN_W if n == ls.TOP_LEVEL else 0)
            for n in range(ls.TOP_LEVEL + 1))
        self.set_size_request(width, 2 * PAD + ls.TOP_LEVEL * STEP)
        self.set_valign(Gtk.Align.START)
        self.drag = Gtk.GestureDrag.new(self)
        self.drag.set_button(Gdk.BUTTON_PRIMARY)
        self.drag.connect("drag-begin", self._on_drag_begin)
        self.drag.connect("drag-update", self._on_drag_update)
        self.drag.connect("drag-end", self._on_drag_end)
        self.connect("draw", self._on_draw)
        self.connect("key-press-event", self._on_key)
        self.connect("focus-in-event", lambda *_a: self.queue_draw())
        self.connect("focus-out-event", lambda *_a: self.queue_draw())
        self._describe()
        if os.environ.get("STARAH_SLIDER_GEOMETRY"):
            # For tests that drag the knob: where it is, in its window.
            self.connect("size-allocate", self._log_geometry)
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self._on_query_tooltip)

    # ------------------------------------------------------------------ the API

    def get_active(self) -> int:
        return self.level

    def set_active(self, level: int) -> None:
        """Sets the level at once (no animation)."""
        level = ls.nearest(level)
        changed = level != self.level
        self.level, self.pos, self.vel = level, float(level), 0.0
        self._describe()
        self.queue_draw()
        if changed:
            self.emit("changed")

    # ------------------------------------------------------------------ input

    def _height(self) -> float:
        return self.get_allocated_height()

    def _on_drag_begin(self, _gesture, _x: float, y: float) -> None:
        self.grab_focus()
        self.held = True
        self.set_has_tooltip(False)  # not over the knob while it's dragged
        self.pos = ls.position_at(y, PAD, self._height())
        self.vel = 0.0
        self._animate()

    def _on_drag_update(self, gesture, _dx: float, dy: float) -> None:
        ok, _sx, sy = gesture.get_start_point()
        if ok:
            self.pos = ls.position_at(sy + dy, PAD, self._height())
            self.vel = 0.0
            self.queue_draw()

    def _on_drag_end(self, _gesture, _dx: float, _dy: float) -> None:
        self.held = False
        self.set_has_tooltip(True)
        self._settle_on(ls.nearest(self.pos))

    def _on_key(self, _widget, event: Gdk.EventKey) -> bool:
        keys = {
            Gdk.KEY_Up: self.level + 1, Gdk.KEY_KP_Up: self.level + 1,
            Gdk.KEY_Right: self.level + 1, Gdk.KEY_Page_Up: ls.TOP_LEVEL,
            Gdk.KEY_Down: self.level - 1, Gdk.KEY_KP_Down: self.level - 1,
            Gdk.KEY_Left: self.level - 1, Gdk.KEY_Page_Down: 0,
            Gdk.KEY_Home: 0, Gdk.KEY_End: ls.TOP_LEVEL,
        }
        if event.keyval not in keys:
            return False
        self._settle_on(ls.nearest(keys[event.keyval]))
        return True

    def _settle_on(self, level: int) -> None:
        changed = level != self.level
        self.level = level
        self._describe()
        self._animate()
        if changed:
            self.emit("changed")

    # ------------------------------------------------------------------ motion

    def _animations(self) -> bool:
        settings = Gtk.Settings.get_default()
        return settings is None or bool(settings.props.gtk_enable_animations)

    def _animate(self) -> None:
        if not self._animations() or not self.get_mapped():
            self.pos, self.vel = (self.pos if self.held else float(self.level)), 0.0
            self.radius, self.radius_vel = (RADIUS_HELD if self.held else RADIUS), 0.0
            self.queue_draw()
            return
        if self._tick_id is None:
            self._last_frame = None
            self._tick_id = self.add_tick_callback(self._tick)
        self.queue_draw()

    def _tick(self, _widget, clock) -> bool:
        now = clock.get_frame_time()
        dt = 0.0 if self._last_frame is None else (now - self._last_frame) / 1e6
        self._last_frame = now
        target_r = RADIUS_HELD if self.held else RADIUS
        self.radius, self.radius_vel = ls.spring_step(self.radius, self.radius_vel, target_r, dt)
        if not self.held:
            self.pos, self.vel = ls.spring_step(self.pos, self.vel, float(self.level), dt)
        self.queue_draw()
        done = (not self.held
                and ls.settled(self.pos, self.vel, float(self.level))
                and ls.settled(self.radius, self.radius_vel, target_r, eps=0.05))
        if done:
            self.pos, self.vel = float(self.level), 0.0
            self.radius, self.radius_vel = RADIUS, 0.0
            self._tick_id = None
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    # ------------------------------------------------------------------ drawing

    def _label(self, n: int, bold: bool = False):
        layout = self.create_pango_layout("")
        text = GLib.markup_escape_text(level_title(n))
        layout.set_markup(f"<b>{text}</b>" if bold else text, -1)
        return layout

    def _on_draw(self, _widget, cr: cairo.Context) -> bool:
        height = self._height()
        style = self.get_style_context()
        fg = style.get_color(self.get_state_flags())
        bottom, top = ls.y_of(0, PAD, height), ls.y_of(ls.TOP_LEVEL, PAD, height)
        knob_y = ls.y_of(ls.clamp(self.pos), PAD, height)

        def scale(alpha: float) -> cairo.LinearGradient:
            grad = cairo.LinearGradient(0, bottom, 0, top)
            for i, (r, g, b) in enumerate(ls.COLOURS):
                grad.add_color_stop_rgba(i / ls.TOP_LEVEL, r / 255, g / 255, b / 255, alpha)
            return grad

        def track(y0: float, y1: float) -> None:
            x = TRACK_X - TRACK_W / 2
            r = TRACK_W / 2
            cr.new_sub_path()
            cr.arc(x + r, y1, r, math.pi, 0)
            cr.arc(x + r, y0, r, 0, math.pi)
            cr.close_path()

        # The whole scale, faint; the part up to the knob, full.
        track(bottom, top)
        cr.set_source(scale(0.25))
        cr.fill()
        track(bottom, knob_y)
        cr.set_source(scale(1.0))
        cr.fill()

        # The stops, and their names (the chosen one, or the one under the held knob).
        shown = ls.nearest(self.pos) if self.held else self.level
        for n in range(ls.TOP_LEVEL + 1):
            y = ls.y_of(n, PAD, height)
            r, g, b = (c / 255 for c in ls.COLOURS[n])
            cr.arc(TRACK_X, y, 3.5, 0, 2 * math.pi)
            cr.set_source_rgb(r, g, b)
            cr.fill()
            layout = self._label(n, bold=n == shown)
            _w, h = layout.get_pixel_size()
            cr.move_to(LABEL_X, y - h / 2)
            cr.set_source_rgba(fg.red, fg.green, fg.blue, fg.alpha * (1.0 if n == shown else 0.6))
            PangoCairo.show_layout(cr, layout)
            if n == ls.TOP_LEVEL:
                self._draw_warning(cr, *self._warning_centre(height))

        # The knob: the colour of where it is, with a light ring and a soft shadow.
        r, g, b = ls.colour_at(self.pos)
        radius = max(2.0, self.radius)
        cr.arc(TRACK_X, knob_y + 1.5, radius + 1, 0, 2 * math.pi)
        cr.set_source_rgba(0, 0, 0, 0.25)
        cr.fill()
        cr.arc(TRACK_X, knob_y, radius, 0, 2 * math.pi)
        cr.set_source_rgb(r, g, b)
        cr.fill_preserve()
        cr.set_line_width(2.0)
        cr.set_source_rgba(1, 1, 1, 0.9)
        cr.stroke()
        if self.has_focus():
            Gtk.render_focus(style, cr, TRACK_X - radius - 4, knob_y - radius - 4,
                             2 * radius + 8, 2 * radius + 8)
        return False

    def _warning_centre(self, height: float) -> tuple[float, float]:
        """Where the warning sign beside Delegate is (after its label, bold or not)."""
        w, _h = self._label(ls.TOP_LEVEL, bold=True).get_pixel_size()
        return LABEL_X + w + WARN_GAP + WARN_W / 2, ls.y_of(ls.TOP_LEVEL, PAD, height)

    @staticmethod
    def _draw_warning(cr: cairo.Context, cx: float, cy: float) -> None:
        """A small yellow triangle with an exclamation mark: Delegate is a risky choice."""
        top, bottom = cy - WARN_H / 2, cy + WARN_H / 2
        cr.save()
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.move_to(cx, top)
        cr.line_to(cx + WARN_W / 2, bottom)
        cr.line_to(cx - WARN_W / 2, bottom)
        cr.close_path()
        cr.set_source_rgb(0xf5 / 255, 0xc2 / 255, 0x11 / 255)
        cr.fill_preserve()
        cr.set_line_width(1.5)
        cr.set_source_rgba(0x86 / 255, 0x5e / 255, 0x3c / 255, 0.9)
        cr.stroke()
        # The "!": a bar and a dot, dark on the yellow.
        cr.set_source_rgb(0x24 / 255, 0x1f / 255, 0x31 / 255)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_width(2.0)
        cr.move_to(cx, top + 5)
        cr.line_to(cx, bottom - 5)
        cr.stroke()
        cr.arc(cx, bottom - 2.5, 1.1, 0, 2 * math.pi)
        cr.fill()
        cr.restore()

    def _on_query_tooltip(self, _widget, x: int, y: int, _keyboard: bool, tooltip) -> bool:
        cx, cy = self._warning_centre(self._height())
        if abs(x - cx) <= WARN_W / 2 + 2 and abs(y - cy) <= WARN_H / 2 + 2:
            tooltip.set_text(_("Risky: at Delegate the agent may change almost everything "
                               "on its own, without asking you"))
        else:
            tooltip.set_text(_("Drag up for more privilege, down for less "
                               "(or use the arrow keys)"))
        return True

    def _log_geometry(self, _widget, alloc) -> None:
        y = ls.y_of(self.level, PAD, alloc.height)
        ok, x, wy = self.translate_coordinates(self.get_toplevel(), TRACK_X, int(y))
        if ok:
            print(f"starah-session: slider {self.agent} knob at {x} {wy} step {STEP}",
                  flush=True)

    # ------------------------------------------------------------------ accessibility

    def _describe(self) -> None:
        acc = self.get_accessible()
        if acc is None:
            return
        try:
            gi.require_version("Atk", "1.0")
            from gi.repository import Atk  # noqa: PLC0415

            acc.set_role(Atk.Role.SLIDER)
        except (ValueError, ImportError):
            pass
        if self.agent:
            acc.set_name(self.agent)
        title = level_title(self.level)
        if self.level == ls.TOP_LEVEL:
            title = _("{level} (risky)").format(level=title)
        acc.set_description(title)

