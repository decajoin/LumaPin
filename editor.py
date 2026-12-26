from geometry import brush, nodes, handles, handle_at, hit, constrain, transform
from dataclasses import replace
import json
from pathlib import Path
import sys
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib, Pango
from PIL import Image, ImageDraw
from raster import Raster, paint_surface, surface
from actions import copy_image, copy_text, menu_for, scan, crop_box
from marks import DEFAULT_FONT, Mark, TOOLS, paint, render, repeats

FONT_FILE = Path(GLib.get_user_config_dir()) / "lumapin" / "font-family"
OPTIONS_FILE = Path(GLib.get_user_config_dir()) / "lumapin" / "options.json"
SWATCHES = (
    "#eb3649",
    "#f97316",
    "#ffdc21",
    "#22c55e",
    "#2866db",
    "#8b5cf6",
    "#151922",
    "#ffffff",
)
TOOL_KEYS = {
    "v": "选择",
    "a": "箭头",
    "r": "矩形",
    "e": "椭圆",
    "l": "直线",
    "k": "折线",
    "p": "画笔",
    "h": "荧光笔",
    "t": "文字",
    "n": "序号",
    "m": "马赛克",
    "b": "模糊",
    "g": "聚光灯",
    "z": "放大镜",
    "w": "水印",
    "x": "橡皮擦",
}
KEY_FOR_TOOL = {tool: key for key, tool in TOOL_KEYS.items()}


class Canvas(Gtk.Window):
    def __init__(self, app, im, pix, choose, apply_pin=None):
        super().__init__(title="LumaPin · 截图标注")
        self.app, self.base, self.pix, self.choose = app, im, pix, choose
        self.group = set()
        self.apply_pin = apply_pin
        self.picking = False
        self.marks = ()
        self.history = []
        self.future = []
        self.tool = "箭头"
        self.options = self._load_options()
        self.selected = self.drag = self.poly = None
        self.panning = None
        self.underlay_idx = None
        self.entry = None
        self.sync = False
        self.connect("delete-event", lambda *_: self.cancel())
        self.connect("key-press-event", self.key)
        self.connect("key-release-event", self.release_key)
        self.cloning = False
        self.straight = None
        self.set_position(Gtk.WindowPosition.CENTER)
        self.get_style_context().add_class("tools")
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        root.set_border_width(12)
        self.add(root)
        bar = Gtk.Box(spacing=6)
        root.pack_start(bar, False, False, 0)

        def button(row, name, fn):
            b = Gtk.Button(label=name)
            b.set_can_focus(False)

            def clicked(_):
                if row is bar and name not in ("−", "适应", "1:1", "＋"):
                    self.end_text()
                fn()

            b.connect("clicked", clicked)
            row.add(b)
            return b

        self.back = button(bar, "撤销", self.undo)
        self.forward = button(bar, "重做", self.redo)
        button(bar, "删除", self.delete)
        button(bar, "清空", lambda: self.commit(()))
        self.hide_marks = Gtk.ToggleButton(label="原图")
        self.hide_marks.set_can_focus(False)
        self.hide_marks.connect("toggled", lambda *_: self.end_text())
        self.hide_marks.connect("toggled", lambda *_: self.draw())
        bar.add(self.hide_marks)
        button(bar, "−", lambda: self.zoom(self.scale / 1.25))
        button(bar, "适应", lambda: self.zoom(self.fit))
        button(bar, "1:1", lambda: self.zoom(1))
        button(bar, "＋", lambda: self.zoom(self.scale * 1.25))
        gap = Gtk.Label()
        bar.pack_start(gap, True, True, 0)
        self.more = button(bar, "更多 ▾", self.more_actions)
        button(bar, "应用到贴图" if apply_pin else "贴图", lambda: self.finish("pin"))
        button(bar, "保存", self.save)
        button(
            bar, "复制  ↵", lambda: self.finish("copy")
        ).get_style_context().add_class("primary")
        body = Gtk.Box(spacing=12)
        root.pack_start(body, True, True, 0)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        body.pack_start(side, False, False, 0)
        grid = Gtk.Grid(column_spacing=5, row_spacing=5, column_homogeneous=True)
        side.add(grid)
        self.buttons = {}
        group = None
        for i, t in enumerate(TOOLS):
            b = Gtk.RadioButton.new_with_label_from_widget(group, t)
            b.set_mode(False)
            b.set_can_focus(False)
            if t in KEY_FOR_TOOL:
                b.set_tooltip_text(f"{t}（快捷键 {KEY_FOR_TOOL[t].upper()}）")
            group = b
            b.connect(
                "toggled",
                lambda widget, name=t: (
                    self.switch(name) if widget.get_active() else None
                ),
            )
            grid.attach(b, i % 2, i // 2, 1, 1)
            self.buttons[t] = b
        side.add(Gtk.Separator())
        self.style = Gtk.ComboBoxText()
        self.style.set_can_focus(False)
        self.font_button = button(side, "", self.choose_font)
        self.font_button.set_no_show_all(True)
        self.font_label = self.font_button.get_child()
        self.font_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.font_label.set_max_width_chars(10)
        self.font_label.show()
        self.family = DEFAULT_FONT
        self.preferred_family = None
        side.add(self.style)
        self.color = Gtk.ColorButton()
        self.color.set_can_focus(False)
        self.color.set_title("标注颜色")
        side.add(self.color)
        self.swatch_box = Gtk.Grid(
            column_spacing=4, row_spacing=4, column_homogeneous=True
        )
        for idx, hex_color in enumerate(SWATCHES):
            swatch = Gtk.Button()
            swatch.set_can_focus(False)
            swatch.set_size_request(24, 20)
            swatch.set_tooltip_text(hex_color.upper())
            prov = Gtk.CssProvider()
            border = "#cbd5e1" if hex_color.lower() == "#ffffff" else hex_color
            prov.load_from_data(
                f"button {{background:{hex_color};border:1px solid {border};"
                f"border-radius:5px;min-width:18px;min-height:18px;padding:0;}}".encode()
            )
            swatch.get_style_context().add_provider(prov, 800)
            swatch.connect("clicked", self.pick_swatch, hex_color)
            self.swatch_box.attach(swatch, idx % 4, idx // 4, 1, 1)
        side.add(self.swatch_box)
        self.size = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 64, 1)
        self.alpha = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 5, 100, 1)
        self.size_name = Gtk.Label(xalign=0)
        for item, title in (
            (self.size, self.size_name),
            (self.alpha, Gtk.Label(label="不透明度 %", xalign=0)),
        ):
            item.set_can_focus(False)
            item.set_value_pos(Gtk.PositionType.RIGHT)
            item.set_digits(0)
            side.add(title)
            side.add(item)
        for item, event in (
            (self.size, "value-changed"),
            (self.alpha, "value-changed"),
            (self.color, "color-set"),
            (self.style, "changed"),
        ):
            item.connect(event, self.changed)
        self.dirty = self.underlay = None
        self.raster = Raster(self.pix)
        self.view = self.raster.widget
        self.raster.overlay = self.paint_overlay
        events = Gtk.EventBox()
        events.add(self.view)
        events.set_halign(Gtk.Align.CENTER)
        events.set_valign(Gtk.Align.CENTER)
        events.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
        )
        for name in [
            "button-press-event",
            "button-release-event",
            "motion-notify-event",
        ]:
            events.connect(name, self.pointer)
        events.connect("scroll-event", self.scroll)
        pane = self.pane = Gtk.ScrolledWindow()
        pane.get_style_context().add_class("canvas")
        self.layer = Gtk.Overlay()
        self.layer.add(events)
        self.layer.set_halign(Gtk.Align.CENTER)
        self.layer.set_valign(Gtk.Align.CENTER)
        self.layer.connect(
            "get-child-position", lambda _, child, rect: child.position(rect)
        )
        pane.add(self.layer)
        pane.connect("button-press-event", self.outside_text)
        body.pack_start(pane, True, True, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.get_style_context().add_class("hint")
        root.pack_end(self.status, False, False, 0)
        display = self.get_display()
        _, x, y = display.get_default_seat().get_pointer().get_position()
        rect = display.get_monitor_at_point(x, y).get_workarea()
        width = min(round(rect.width * 0.94), max(920, im.width + 225))
        height = min(round(rect.height * 0.92), max(690, im.height + 125))
        self.set_default_size(width, height)
        self.viewport = (max(1, width - 224), max(1, height - 128))
        self.fit = self.fit_scale()
        pane.connect("size-allocate", self.viewport_changed)
        self.scale = self.fit
        self.refresh()
        self.buttons["箭头"].set_active(True)
        self.show_all()

    def fit_scale(self):
        return min(1, *(n / v for n, v in zip(self.viewport, self.base.size)))

    def viewport_changed(self, pane, allocation):
        if allocation.width > 1 and allocation.height > 1:
            self.viewport = (allocation.width, allocation.height)
            self.fit = self.fit_scale()

    def switch(self, name):
        self.end_text()
        if self.poly:
            self.end_poly()
        self.tool = name
        self.reset()
        self.draw()

    def last_font(self):
        if self.preferred_family is None:
            self.preferred_family = DEFAULT_FONT
            try:
                name = FONT_FILE.read_text(encoding="utf-8").strip()
            except (OSError, UnicodeError):
                return self.preferred_family
            if name and any(
                f.get_name() == name for f in self.get_pango_context().list_families()
            ):
                self.preferred_family = name
        return self.preferred_family

    def apply_font(self, family):
        self.preferred_family = family
        try:
            FONT_FILE.parent.mkdir(parents=True, exist_ok=True)
            GLib.file_set_contents(str(FONT_FILE), family.encode("utf-8"))
        except (OSError, GLib.Error):
            print("LumaPin 无法保存字体偏好", file=sys.stderr)
        if family != self.family:
            self.display_font(family)
            self.changed()

    def display_font(self, family):
        self.family = family
        label = {"Noto Sans CJK SC": "Noto 黑体", "Noto Serif CJK SC": "Noto 宋体"}.get(
            family, family
        )
        self.font_label.set_text("字体  " + label)
        self.font_button.set_tooltip_text("选择字体 · " + family)

    def choose_font(self):
        dialog = Gtk.FontChooserDialog(
            title="选择标注字体", transient_for=self, modal=True
        )
        dialog.set_level(Gtk.FontChooserLevel.FAMILY)
        desc = Pango.FontDescription()
        desc.set_family(self.family)
        desc.set_size(18 * Pango.SCALE)
        dialog.set_font_desc(desc)
        sample = (
            self.entry.mark.text
            if self.entry
            else (self.marks[self.selected].text if self.selected is not None else "")
        )
        dialog.set_preview_text(sample.strip().split("\n")[0][:64] or "截图标注 Aa 123")
        response = dialog.run()
        chosen = dialog.get_font_family() if response == Gtk.ResponseType.OK else None
        family = chosen.get_name() if chosen else None
        dialog.destroy()
        if family:
            self.apply_font(family)
        if self.entry:
            self.entry.grab_focus()

    def _load_options(self):
        loaded = {}
        try:
            raw = json.loads(OPTIONS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return loaded
        if not isinstance(raw, dict):
            return loaded
        for t, cfg in raw.items():
            if t not in TOOLS or not isinstance(cfg, dict):
                continue
            try:
                color = str(cfg.get("color", "#eb3649"))
                rgba = Gdk.RGBA()
                if not rgba.parse(color):
                    continue
                width = max(1, min(120 if t in ("文字", "水印") else 48, int(cfg.get("width", 4))))
                style = str(cfg.get("style", ""))
                if TOOLS[t] and style not in TOOLS[t]:
                    style = TOOLS[t][0]
                alpha = max(13, min(255, int(cfg.get("alpha", 255))))
                loaded[t] = Mark(t, (), color, width, style, alpha=alpha)
            except (TypeError, ValueError):
                continue
        return loaded

    def _save_options(self):
        payload = {
            t: {
                "color": m.color,
                "width": m.width,
                "style": m.style,
                "alpha": m.alpha,
            }
            for t, m in self.options.items()
            if t in TOOLS
        }
        try:
            OPTIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
            GLib.file_set_contents(
                str(OPTIONS_FILE),
                json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
            )
        except (OSError, GLib.Error):
            pass

    def pick_swatch(self, _, hex_color):
        if not self.color.get_sensitive():
            return
        rgba = Gdk.RGBA()
        if rgba.parse(hex_color):
            self.color.set_rgba(rgba)
            self.changed()

    def _color_allowed(self, t, style):
        if t in ("选择", "模糊", "橡皮擦", "聚光灯"):
            return False
        if t == "马赛克":
            return style == "实色遮挡"
        return True

    def configure(self, t, m=None):
        self.sync = True
        self.scroll_remainder = 0.0
        default = Mark(
            t,
            (),
            "#ffdc21" if t == "荧光笔" else ("#151922" if t == "马赛克" else "#eb3649"),
            {
                "文字": 28,
                "水印": 30,
                "马赛克": 6,
                "模糊": 8,
                "序号": 5,
                "荧光笔": 6,
            }.get(t, 4),
            TOOLS[t][0] if TOOLS[t] else "",
            alpha={"荧光笔": 106, "水印": 78}.get(t, 255),
        )
        self.font_button.set_visible(t in ("文字", "水印"))
        if t in ("文字", "水印"):
            self.display_font(m.family if m is not None else self.last_font())
        m = m or self.options.get(t, default)
        self.style.remove_all()
        for value in TOOLS[t] or ("默认",):
            self.style.append_text(value)
        self.style.set_active(TOOLS[t].index(m.style) if m.style in TOOLS[t] else 0)
        self.style.set_sensitive(bool(TOOLS[t]))
        rgba = Gdk.RGBA()
        rgba.parse(m.color)
        self.color.set_rgba(rgba)
        self.size_name.set_text("字号 px" if t in ("文字", "水印") else "粗细 / 强度")
        self.size.set_range(1, 120 if t in ("文字", "水印") else 48)
        self.size.set_value(m.width)
        self.alpha.set_value(round(m.alpha * 100 / 255))
        self.size.set_sensitive(t not in ("选择", "聚光灯"))
        can_color = self._color_allowed(t, m.style)
        self.color.set_sensitive(can_color)
        self.swatch_box.set_sensitive(can_color)
        self.alpha.set_sensitive(
            t not in ("选择", "马赛克", "模糊", "橡皮擦", "放大镜")
        )
        self.sync = False

    def params(self, t):
        c = self.color.get_rgba()
        return dict(
            color="#%02x%02x%02x"
            % tuple(round(v * 255) for v in (c.red, c.green, c.blue)),
            family=self.family if t in ("文字", "水印") else DEFAULT_FONT,
            width=int(self.size.get_value()),
            style=self.style.get_active_text() if TOOLS[t] else "",
            alpha=round(self.alpha.get_value() * 2.55),
        )

    def changed(self, *_):
        if self.sync:
            return
        active_tool = (
            "文字"
            if self.entry
            else (self.marks[self.selected].tool if self.selected is not None else self.tool)
        )
        active_style = self.style.get_active_text() if TOOLS[active_tool] else ""
        can_color = self._color_allowed(active_tool, active_style)
        self.color.set_sensitive(can_color)
        self.swatch_box.set_sensitive(can_color)
        if self.entry:
            self.entry.mark = replace(self.entry.mark, **self.params("文字"))
            self.options["文字"] = Mark("文字", (), **self.params("文字"))
            self._save_options()
            self.entry.restyle()
            self.entry.grab_focus()
            return
        if self.selected is not None:
            m = self.marks[self.selected]
            changed = replace(m, **self.params(m.tool))
            if brush(m) and not brush(changed):
                l, t, r, b = m.bounds()
                changed = replace(changed, points=((l, t), (r, b)))
            if self.tool == m.tool:
                self.options[self.tool] = replace(changed, points=(), text="")
                self._save_options()
            self.update(changed)
        else:
            self.options[self.tool] = Mark(self.tool, (), **self.params(self.tool))
            self._save_options()
            if self.drag:
                self.drag = replace(self.drag, **self.params(self.tool))
                self.draw(self.drag)

    def zoom(self, k, anchor=None):
        old_scale = self.scale
        new_scale = max(min(0.05, self.fit), min(k, 5, 6000 / max(self.base.size)))
        self.scale = new_scale
        if self.entry:
            self.entry.restyle()
        self.draw()
        if anchor is not None and new_scale != old_scale and getattr(self, "pane", None):
            ax, ay = anchor
            hadj = self.pane.get_hadjustment()
            vadj = self.pane.get_vadjustment()
            old_w, old_h = self.base.width * old_scale, self.base.height * old_scale
            off_x = max(0.0, (hadj.get_page_size() - old_w) / 2.0)
            off_y = max(0.0, (vadj.get_page_size() - old_h) / 2.0)
            vx = ax + off_x - hadj.get_value()
            vy = ay + off_y - vadj.get_value()
            ix, iy = ax / old_scale, ay / old_scale

            def recenter():
                if not self.get_visible():
                    return False
                new_w, new_h = self.base.width * new_scale, self.base.height * new_scale
                noff_x = max(0.0, (hadj.get_page_size() - new_w) / 2.0)
                noff_y = max(0.0, (vadj.get_page_size() - new_h) / 2.0)
                tx = ix * new_scale + noff_x - vx
                ty = iy * new_scale + noff_y - vy
                hadj.set_value(
                    max(hadj.get_lower(), min(hadj.get_upper() - hadj.get_page_size(), tx))
                )
                vadj.set_value(
                    max(vadj.get_lower(), min(vadj.get_upper() - vadj.get_page_size(), ty))
                )
                return False

            GLib.idle_add(recenter)

    def scroll(self, widget, e):
        if e.direction == Gdk.ScrollDirection.SMOOTH:
            step = max(-4, min(4, -e.delta_y))
            if not step:
                return False
        elif e.direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.DOWN):
            step = 1 if e.direction == Gdk.ScrollDirection.UP else -1
        else:
            return False
        if e.state & Gdk.ModifierType.CONTROL_MASK:
            self.scroll_remainder = 0.0
            anchor = (
                (e.x, e.y)
                if widget is not None and hasattr(e, "x") and hasattr(e, "y")
                else None
            )
            self.zoom(self.scale * 1.2**step, anchor=anchor)
        elif self.size.get_sensitive():
            if e.direction == Gdk.ScrollDirection.SMOOTH:
                if step * self.scroll_remainder < 0:
                    self.scroll_remainder = 0.0
                self.scroll_remainder += step
                step = int(self.scroll_remainder)
                self.scroll_remainder -= step
            else:
                self.scroll_remainder = 0.0
            if step:
                self.size.set_value(self.size.get_value() + step)
        else:
            return False
        return True

    def refresh(self, appended_from=0):
        self.back.set_sensitive(bool(self.history))
        self.forward.set_sensitive(bool(self.future))
        if appended_from:
            self.composite = render(
                self.base, self.marks, composite=self.composite, start=appended_from
            )
        else:
            self.composite = render(self.base, self.marks) if self.marks else self.base
        self.draw()

    def interactive(self):
        extra, moving, group = self.pending
        if group is not None:
            return render(self.base, group)
        if moving is not None:
            if self.cloning:
                return render(
                    self.base,
                    self.marks + (moving,),
                    composite=self.composite,
                    start=len(self.marks),
                )
            idx = self.selected
            if self.underlay is None or self.underlay_idx != idx:
                self.underlay = (
                    render(self.base, self.marks[:idx]) if idx > 0 else self.base
                )
                self.underlay_idx = idx
            return render(
                self.base,
                self.replaced(moving),
                composite=self.underlay,
                start=idx,
            )
        if extra:
            image = self.composite.copy()
            paint(
                image, self.base, extra, 1 + sum(m.tool == "序号" for m in self.marks)
            )
            return image
        return self.composite

    def boxes(self):
        _, moving, group = self.pending
        if self.entry:
            return
        if self.selected is not None:
            m = moving or self.marks[self.selected]
            yield m, True
        for i in self.group:
            yield (group or self.marks)[i], False

    def paint_overlay(self, cr):
        if self.hide_marks.get_active():
            return
        extra, moving, group = self.pending
        if extra or moving or group:
            # GTK coalesces pointer events. Draw only the latest geometry.
            if self.dirty:
                mark = extra or moving
                box = self.dirty
                x, y = box[:2]
                tile = self.raster.image.crop(box)
                paint(
                    tile,
                    self.base.crop(box),
                    mark.move(-x, -y),
                    1
                    + sum(
                        m.tool == "序号"
                        for m in (
                            self.marks[:-1]
                            if moving and not self.cloning
                            else self.marks
                        )
                    ),
                )
                cr.save()
                cr.scale(
                    self.raster.size[0] / self.base.width,
                    self.raster.size[1] / self.base.height,
                )
                cr.translate(x, y)
                cr.rectangle(0, 0, *tile.size)
                cr.clip()
                paint_surface(cr, surface(tile), tile.size, self.scale == 1)
                cr.restore()
            else:
                paint_surface(
                    cr, surface(self.interactive()), self.raster.size, self.scale == 1
                )
        for m, single in self.boxes():
            cr.set_source_rgb(0.1, 0.4, 0.93)
            if not single or not nodes(m):
                x, y, r, b = (round(v * self.scale) for v in m.bounds())
                cr.set_line_width(1 if single else 2)
                cr.rectangle(x + 0.5, y + 0.5, r - x, b - y)
                cr.stroke()
            if single:
                cr.set_line_width(2)
                for u, v in handles(m).values():
                    cr.rectangle(
                        round(u * self.scale) - 4, round(v * self.scale) - 4, 8, 8
                    )
                    cr.set_source_rgb(1, 1, 1)
                    cr.fill_preserve()
                    cr.set_source_rgb(0.1, 0.4, 0.93)
                    cr.stroke()

    def patch_bounds(self, m):
        if m.tool == "聚光灯" or m.style in ("尺寸", "平铺"):
            return None
        x, y, r, b = m.bounds()
        pad = max(6 * m.width + 3, round(8 / self.scale))
        return (
            max(0, x - pad),
            max(0, y - pad),
            min(self.base.width, r + pad + 1),
            min(self.base.height, b + pad + 1),
        )

    def invalidate(self, box):
        x, y, r, b = box
        alloc = self.view.get_allocation()
        self.view.queue_draw_area(
            alloc.x + int(x * self.scale) - 2,
            alloc.y + int(y * self.scale) - 2,
            int((r - x) * self.scale) + 6,
            int((b - y) * self.scale) + 6,
        )

    def draw(self, extra=None, moving=None, group_preview=None):
        self.pending = (extra, moving, group_preview)
        size = tuple(max(1, round(v * self.scale)) for v in self.base.size)
        image = self.base if self.hide_marks.get_active() else self.composite
        previous = self.dirty
        self.dirty = None
        if self.raster.fast and not self.hide_marks.get_active():
            if extra:
                self.dirty = self.patch_bounds(extra)
            elif moving and (self.cloning or self.selected == len(self.marks) - 1):
                self.dirty = self.patch_bounds(moving)
                if self.dirty and not self.cloning:
                    if self.underlay is None:
                        self.underlay = (
                            render(self.base, self.marks[:-1])
                            if len(self.marks) > 1
                            else self.base
                        )
                    image = self.underlay
            if not moving:
                self.underlay = None
                self.underlay_idx = None
            if (
                self.dirty
                and previous
                and self.raster.image is image
                and self.raster.size == size
            ):
                self.invalidate(previous)
                self.invalidate(self.dirty)
                return
        if not self.raster.fast and not self.hide_marks.get_active():
            image = self.interactive().copy()
            d = ImageDraw.Draw(image)
            for m, single in self.boxes():
                if not single or not nodes(m):
                    d.rectangle(m.bounds(), outline="#2581ff")
                if single:
                    r = max(2, round(4 / self.scale))
                    for x, y in handles(m).values():
                        d.rectangle((x - r, y - r, x + r, y + r), "white", "#1764df", 2)
        self.raster.set(image, size)
        if self.entry:
            self.status.set_text(
                f"{self.scale:.0%}   ·   Enter 换行   ·   Esc 或点击空白完成   ·   滚轮调字号   ·   Ctrl+V 粘贴"
            )
            return
        if extra or moving or group_preview:
            return
        tip = {
            "选择": "Ctrl 点击多选 · Ctrl+A 全选 · Alt 拖动复制",
            "画笔": "按住 Shift 画直线，松开接着手绘 · 滚轮调粗细",
            "折线": "单击添加节点，右键或双击结束",
            "文字": "点击输入或改字 · 拖动移位 · 滚轮调字号",
            "水印": "单击输入水印",
            "序号": "单击添加连续编号",
        }.get(self.tool, "滚轮调粗细 · Ctrl+滚轮缩放 · Shift 约束方向或比例")
        if self.selected is not None:
            tip = "拖控制点调整 · Alt 拖动复制 · Esc 取消选中 · Delete 删除"
            if self.tool == "画笔":
                tip = "Shift 画直线 · 拖控制点调整 · Ctrl 强制起笔"
            elif self.marks[self.selected].tool in ("文字", "水印"):
                tip = "双击改字 · 拖右下角调整大小 · Alt 拖动复制"
        if self.group:
            tip = f"选中 {len(self.group)} 项 · 拖动移位 · Ctrl+D 复制 · Delete 删除"
        self.status.set_text(
            f"{self.base.width} × {self.base.height}    {self.scale:.0%}    ·    {self.tool}    {tip}    ·    Ctrl+Z 撤销    Enter 复制"
        )

    def more_actions(self):
        active = self.selected is not None
        menu_for(
            self.more,
            [
                ("识别文字     Ctrl+O", lambda: scan(self, self.output(), "ocr")),
                ("扫描二维码 / 条码", lambda: scan(self, self.output(), "qr")),
                ("吸取颜色     I", self.pick),
                ("裁剪并合并标注", self.crop),
                None,
                (
                    ("移到最上层", lambda: self.reorder(len(self.marks) - 1))
                    if active
                    else ("移到最上层", None)
                ),
                (
                    ("移到最下层", lambda: self.reorder(0))
                    if active
                    else ("移到最下层", None)
                ),
                ("全选标注     Ctrl+A", self.select_all),
                (
                    "复制标注     Ctrl+D",
                    self.duplicate if active or self.group else None,
                ),
                (
                    "反转箭头方向",
                    (
                        self.reverse_arrow
                        if active and self.marks[self.selected].tool == "箭头"
                        else None
                    ),
                ),
            ],
        ).popup_at_widget(
            self.more, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None
        )

    def pick(self):
        self.picking = True
        self.status.set_text("移动查看色值 · 点击取色并复制 HEX · Esc 取消")

    def reorder(self, index):
        if self.selected is None:
            return
        items = list(self.marks)
        m = items.pop(self.selected)
        self.selected = max(0, min(index, len(items)))
        items.insert(self.selected, m)
        self.commit(tuple(items), True)

    def reverse_arrow(self):
        m = self.marks[self.selected]
        self.update(replace(m, points=m.points[::-1]))

    def crop(self):
        image = self.output()
        area = crop_box(self, image, self.pix)
        if area:
            self.commit((), base=image.crop(area))

    def set_base(self, base):
        if self.base is not base:
            self.base = base
            self.fit = self.scale = self.fit_scale()

    def commit(self, new, keep=False, base=None):
        if base is None and new == self.marks:
            return
        count = len(self.marks)
        appended = base is None and len(new) > count and new[:count] == self.marks
        self.history = (self.history + [(self.base, self.marks)])[-100:]
        if base is not None:
            self.set_base(base)
        self.future.clear()
        self.marks = new
        if not keep:
            self.reset()
        self.refresh(count if appended else 0)

    def reset(self):
        self.group = set()
        self.picking = False
        self.selected = self.poly = self.drag = None
        self.cloning = False
        self.straight = None
        self.configure(self.tool)

    def undo(self):
        if self.poly:
            self.poly = self.poly[:-1] or None
            self.draw(self.new(self.poly) if self.poly else None)
        elif self.history:
            self.future.append((self.base, self.marks))
            base, self.marks = self.history.pop()
            self.set_base(base)
            self.reset()
            self.refresh()

    def redo(self):
        if self.future:
            self.history.append((self.base, self.marks))
            base, self.marks = self.future.pop()
            self.set_base(base)
            self.reset()
            self.refresh()

    def replaced(self, m):
        i = self.selected
        return self.marks[:i] + (m,) + self.marks[i + 1 :]

    def update(self, m):
        self.commit(self.replaced(m), True)

    def select_all(self):
        self.buttons["选择"].set_active(True)
        self.reset()
        self.group = set(range(len(self.marks)))
        self.draw()

    def shifted(self, dx, dy):
        boxes = [self.marks[i].bounds() for i in self.group]

        def limit(d, axis):
            lo = min(b[axis] for b in boxes)
            hi = max(b[axis + 2] for b in boxes)
            return max(min(0, -lo), min(d, max(0, self.base.size[axis] - 1 - hi)))

        dx, dy = limit(dx, 0), limit(dy, 1)
        return tuple(
            m.move(dx, dy) if i in self.group else m for i, m in enumerate(self.marks)
        )

    def delete(self):
        if self.group:
            self.commit(
                tuple(m for i, m in enumerate(self.marks) if i not in self.group)
            )
        elif self.selected is not None:
            i = self.selected
            self.commit(self.marks[:i] + self.marks[i + 1 :])

    def new(self, points):
        return Mark(self.tool, points, **self.params(self.tool))

    def outside_text(self, _, event):
        if self.entry and Gtk.get_event_widget(event) not in (
            self.entry,
            self.view,
            self.view.get_parent(),
        ):
            self.end_text()
        return False

    def end_text(self):
        if not self.entry:
            return
        field, self.entry = self.entry, None
        m = field.mark
        field.destroy()
        self.set_focus(None)
        if not m.text.strip():
            if self.selected is not None:
                self.delete()
            else:
                self.draw()
        elif self.selected is None:
            self.add_mark(m)
        elif m == self.marks[self.selected]:
            self.refresh()
        else:
            self.update(m)

    def text_dialog(self, m, pt=None):
        if m.tool == "文字":
            from inline_text import InlineText

            x, y = m.points[0]
            if self.selected is None:
                x = max(0, min(x, self.base.width - max(42, m.width * 2)))
                m = replace(m, points=((x, y),))
            if self.selected is not None:
                i = self.selected
                self.composite = render(self.base, self.marks[:i] + self.marks[i + 1 :])
            self.cloning = False
            self.entry = InlineText(
                self, replace(m, wrap=m.wrap or max(1, self.base.width - x))
            )
            self.layer.add_overlay(self.entry)
            self.entry.show()
            self.entry.grab_focus()
            if pt:
                field = self.entry

                def place():
                    if field is self.entry:
                        _, it = field.get_iter_at_location(
                            round((pt[0] - x) * self.scale),
                            round((pt[1] - y) * self.scale),
                        )
                        field.get_buffer().place_cursor(it)
                    return False

                GLib.idle_add(place)
            self.draw()
            return

        dialog = Gtk.Dialog(title=m.tool, transient_for=self, modal=True)
        dialog.add_buttons("取消", Gtk.ResponseType.CANCEL, "完成", Gtk.ResponseType.OK)
        field = Gtk.TextView()
        field.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        field.set_border_width(12)
        buf = field.get_buffer()
        buf.set_text(m.text)
        pane = Gtk.ScrolledWindow()
        pane.set_size_request(380, 165)
        pane.add(field)
        dialog.get_content_area().add(pane)
        dialog.show_all()
        field.grab_focus()
        ok = dialog.run() == Gtk.ResponseType.OK
        value = buf.get_text(*buf.get_bounds(), True).strip()
        dialog.destroy()
        if ok and value:
            changed = replace(m, text=value)
            if self.selected is None:
                self.add_mark(changed)
            else:
                self.update(changed)

    def end_poly(self):
        if self.poly and len(self.poly) > 1:
            self.add_mark(self.new(self.poly))
        self.poly = None
        self.draw()

    def duplicate(self):
        if self.group:
            shifted = self.shifted(16, 16)
            copies = tuple(shifted[i] for i in sorted(self.group))
            self.group = set(range(len(self.marks), len(self.marks) + len(copies)))
            self.commit(self.marks + copies, True)
            return
        if self.selected is None:
            return
        m = self.marks[self.selected]
        _, _, u, v = m.bounds()
        clone = m.move(
            min(16, self.base.width - 1 - u), min(16, self.base.height - 1 - v)
        )
        self.selected = len(self.marks)
        self.commit(self.marks + (clone,), True)

    def add_mark(self, m):
        self.selected = len(self.marks)
        self.poly = self.drag = self.straight = None
        self.cloning = False
        self.commit(self.marks + (m,), True)

    def target(self, pt, state):
        alt = bool(state & Gdk.ModifierType.MOD1_MASK)
        if self.poly or state & Gdk.ModifierType.CONTROL_MASK:
            return None
        if not alt and (
            self.tool == "橡皮擦"
            or (
                state & Gdk.ModifierType.SHIFT_MASK
                and (
                    self.tool == "画笔"
                    or (self.tool != "选择" and self.style.get_active_text() == "笔刷")
                )
            )
        ):
            return None
        if self.selected is not None and not alt:
            key = handle_at(self.marks[self.selected], pt, self.scale)
            if key is not None:
                return self.selected, key
        for i in reversed(range(len(self.marks))):
            m = self.marks[i]
            if not alt and self.tool not in ("选择", m.tool):
                continue
            if hit(m, pt, 5 / self.scale):
                return i, None
        return None

    def hover(self, widget, pt, state):
        if not widget or not widget.get_window():
            return
        target = self.target(pt, state)
        cursor = "crosshair" if self.tool != "选择" else "default"
        if self.tool == "文字":
            cursor = "text"
        if target:
            key = target[1]
            cursor = (
                "move"
                if key is None
                else "pointer" if isinstance(key, int) else key + "-resize"
            )
        if cursor != getattr(self, "cursor_name", None):
            self.cursor_name = cursor
            widget.get_window().set_cursor(
                Gdk.Cursor.new_from_name(self.get_display(), cursor)
            )

    def release_key(self, _, e):
        if Gdk.keyval_name(e.keyval) in ("Shift_L", "Shift_R"):
            self.straight = None
        return False

    def pointer(self, widget, e):
        pt = tuple(
            max(0, min(limit - 1, int(v / self.scale)))
            for v, limit in zip((e.x, e.y), self.base.size)
        )
        if self.entry:
            if e.type == Gdk.EventType.BUTTON_PRESS:
                self.end_text()
            return
        if self.picking:
            rgb = (
                self.base if self.hide_marks.get_active() else self.composite
            ).getpixel(pt)
            value = "#%02X%02X%02X" % rgb
            if e.type == Gdk.EventType.BUTTON_PRESS:
                self.picking = False
                self.draw()
                if e.button == 1:
                    if self.color.get_sensitive():
                        rgba = Gdk.RGBA()
                        rgba.parse(value)
                        self.color.set_rgba(rgba)
                        self.changed()
                    copy_text(value)
                    self.status.set_text("已复制 " + value)
            else:
                self.status.set_text(
                    f"{value}   RGB {rgb}   ·   点击取色并复制 HEX   ·   Esc 取消"
                )
            return
        if e.type == Gdk.EventType.BUTTON_PRESS and e.button == 2 and getattr(self, "pane", None):
            hadj = self.pane.get_hadjustment()
            vadj = self.pane.get_vadjustment()
            self.panning = (e.x_root, e.y_root, hadj.get_value(), vadj.get_value())
            if widget and widget.get_window():
                widget.get_window().set_cursor(
                    Gdk.Cursor.new_from_name(self.get_display(), "grabbing")
                )
            return
        if self.panning:
            if e.type == Gdk.EventType.MOTION_NOTIFY:
                ox, oy, hx, vy = self.panning
                hadj = self.pane.get_hadjustment()
                vadj = self.pane.get_vadjustment()
                hadj.set_value(
                    max(
                        hadj.get_lower(),
                        min(hadj.get_upper() - hadj.get_page_size(), hx - (e.x_root - ox)),
                    )
                )
                vadj.set_value(
                    max(
                        vadj.get_lower(),
                        min(vadj.get_upper() - vadj.get_page_size(), vy - (e.y_root - oy)),
                    )
                )
                return
            if e.type == Gdk.EventType.BUTTON_RELEASE and e.button == 2:
                self.panning = None
                self.cursor_name = None
                self.hover(widget, pt, e.state)
                return
        if e.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and e.button == 1:
            if self.poly:
                self.end_poly()
            elif self.selected is not None and self.marks[self.selected].tool in (
                "文字",
                "水印",
            ):
                self.drag = None
                self.text_dialog(self.marks[self.selected])
            return
        if e.type == Gdk.EventType.BUTTON_PRESS:
            if e.button == 3:
                if self.poly:
                    self.end_poly()
                else:
                    self.buttons["选择"].set_active(True)
                return
            if e.button != 1:
                return
            self.hide_marks.set_active(False)
            if self.tool == "选择" and e.state & Gdk.ModifierType.CONTROL_MASK:
                target = self.target(pt, 0)
                if target:
                    chosen = self.group.copy()
                    if self.selected is not None:
                        chosen.add(self.selected)
                    chosen.symmetric_difference_update({target[0]})
                    self.reset()
                    self.group = chosen
                    self.draw()
                return
            target = self.target(pt, e.state)
            if self.group:
                if target and target[0] in self.group:
                    self.drag = self.marks[target[0]]
                    self.origin = pt
                    return
                self.reset()
                self.draw()
            if target:
                self.selected, self.handle = target
                self.drag = self.marks[self.selected]
                self.cloning = bool(e.state & Gdk.ModifierType.MOD1_MASK)
                self.origin = pt
                self.configure(self.drag.tool, self.drag)
                self.draw()
                return
            if self.selected is not None:
                self.reset()
                self.draw()
            if self.tool == "选择":
                return
            if self.tool in ("文字", "水印"):
                self.text_dialog(self.new((pt,)))
            elif self.tool == "序号":
                self.add_mark(self.new((pt,)))
            elif self.tool == "折线":
                if not self.poly or self.poly[-1] != pt:
                    self.poly = (self.poly or ()) + (pt,)
                self.draw(self.new(self.poly + (pt,)))
            else:
                self.straight = None
                self.drag = self.new((pt, pt))
            return
        if self.poly and e.type == Gdk.EventType.MOTION_NOTIFY:
            self.draw(self.new(self.poly + (pt,)))
            return
        if not self.drag:
            if e.type == Gdk.EventType.MOTION_NOTIFY:
                self.hover(widget, pt, e.state)
            return
        done = e.type == Gdk.EventType.BUTTON_RELEASE
        if done and e.button != 1:
            return
        shift = bool(e.state & Gdk.ModifierType.SHIFT_MASK)
        if self.group:
            dx, dy = pt[0] - self.origin[0], pt[1] - self.origin[1]
            if shift:
                dx, dy = (dx, 0) if abs(dx) >= abs(dy) else (0, dy)
            moved = self.shifted(dx, dy)
            if done:
                self.drag = None
                if moved == self.marks:
                    self.draw()
                else:
                    self.commit(moved, True)
            else:
                self.draw(group_preview=moved)
            return
        if self.selected is not None:
            delta = (pt[0] - self.origin[0], pt[1] - self.origin[1])
            m = transform(self.drag, self.handle, delta, self.base.size, shift)
            if done:
                clone = self.cloning
                self.drag = None
                self.cloning = False
                if m == self.marks[self.selected]:
                    if (
                        self.tool == "文字"
                        and self.handle is None
                        and not clone
                        and delta == (0, 0)
                    ):
                        self.text_dialog(m, pt)
                    else:
                        self.draw()
                elif clone:
                    self.add_mark(m)
                else:
                    self.update(m)
                    self.configure(m.tool, m)
            else:
                self.draw(moving=m)
            return
        m = self.drag
        a = m.points[0]
        if brush(m):
            points = m.points
            if points == (a, a):
                points = (a,)
            if shift:
                if self.straight is None:
                    self.straight = points
                points = self.straight
            else:
                self.straight = None
            if points[-1] != pt or len(points) == 1:
                points = points + (pt,)
            m = replace(m, points=points)
        else:
            if shift:
                pt = constrain(a, pt, self.base.size, m.tool in ("直线", "箭头"))
            m = replace(m, points=(a, pt))
        if done:
            self.drag = self.straight = None
            if not brush(m) and a == pt:
                self.draw()
                return
            if m.style == "相同区域":
                found = repeats(self.base, m)
                self.commit(self.marks + tuple(found))
                self.status.set_text(
                    f"已遮挡 {len(found)} 处，匹配仅限完全相同的像素，请检查结果"
                )
            else:
                self.add_mark(m)
        else:
            self.drag = m
            self.draw(m)

    def key(self, _, e):
        name = Gdk.keyval_name(e.keyval) or ""
        low = name.lower()
        ctrl = bool(e.state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(e.state & Gdk.ModifierType.MOD1_MASK)
        shift = bool(e.state & Gdk.ModifierType.SHIFT_MASK)
        if self.entry:
            if self.entry.preedit:
                return False
            if ctrl and low in ("z", "y"):
                self.entry.undo_text(low == "y" or shift)
                return True
            if name == "Escape" or (name in ("Return", "KP_Enter") and ctrl):
                self.end_text()
                return True
            return False
        if name in ("asterisk", "8") and shift and not ctrl and not alt and not self.drag:
            self.buttons["文字"].set_active(True)
        elif name == "Escape" and self.picking:
            self.picking = False
            self.draw()
        elif low == "i" and not ctrl and not alt and not self.drag:
            self.pick()
        elif not ctrl and not alt and not self.drag and low in TOOL_KEYS:
            self.buttons[TOOL_KEYS[low]].set_active(True)
        elif self.selected is not None and name in ("bracketleft", "bracketright"):
            self.reorder(self.selected + (1 if name == "bracketright" else -1))
        elif name == "Escape":
            if self.drag or self.poly or self.group or self.selected is not None:
                self.reset()
                self.draw()
            else:
                self.cancel()
        elif name in ("Return", "KP_Enter"):
            if self.poly:
                self.end_poly()
            else:
                self.finish("copy")
        elif name in ("Delete", "BackSpace"):
            self.delete()
        elif (self.group or self.selected is not None) and name in (
            "Left",
            "Right",
            "Up",
            "Down",
        ):
            delta = 10 if shift else 1
            dx, dy = {
                "Left": (-delta, 0),
                "Right": (delta, 0),
                "Up": (0, -delta),
                "Down": (0, delta),
            }[name]
            if self.group:
                self.commit(self.shifted(dx, dy), True)
                return True
            m = self.marks[self.selected]
            a, b, r, h = m.bounds()
            if (
                0 <= a + dx
                and 0 <= b + dy
                and r + dx < self.base.width
                and h + dy < self.base.height
            ):
                self.update(m.move(dx, dy))
        elif ctrl:
            if low == "z":
                (self.redo if shift else self.undo)()
                return True
            action = {
                "a": self.select_all,
                "o": lambda: scan(self, self.output(), "ocr"),
                "d": self.duplicate,
                "y": self.redo,
                "s": self.save,
                "c": self.copy,
            }.get(low)
            if not action:
                return False
            action()
        else:
            return False
        return True

    def output(self):
        self.end_text()
        if self.poly:
            self.end_poly()
        return self.composite

    def finish(self, action):
        image = self.output()
        self.destroy()
        if self.apply_pin:
            self.apply_pin(image, (self.base, self.marks))
            if action == "copy":
                copy_image(image, self.pix)
        elif action == "pin":
            self.app.quick_done(action, image, (self.base, self.marks))
        else:
            self.app.quick_done(action, image)

    def cancel(self):
        self.destroy()
        if self.apply_pin:
            return True
        if self.app.direct:
            Gtk.main_quit()
        else:
            self.app.home()
        return True

    def copy(self):
        copy_image(self.output(), self.pix)
        self.status.set_text("已复制到剪贴板")

    def save(self):
        path = self.choose(self, "png")
        if path:
            try:
                self.output().save(path)
                self.status.set_text("已保存到 " + path)
            except OSError as exc:
                self.status.set_text(str(exc))
