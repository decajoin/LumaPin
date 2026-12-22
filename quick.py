"""A frozen monitor overlay. Map logical GTK coordinates back to portal pixels."""

import io
import os
import shutil
import subprocess
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk


def region(start, end, size, source):
    bounds = []
    for a, b, limit, pixels in zip(start, end, size, source):
        low, high = sorted((a, b))
        bounds.append(
            (
                max(0, round(low * pixels / limit)),
                min(pixels, round(high * pixels / limit)),
            )
        )
    (x, u), (y, v) = bounds
    return x, y, u, v


def wayland_copy(image):
    if not os.environ.get("WAYLAND_DISPLAY") or not shutil.which("wl-copy"):
        return False
    data = io.BytesIO()
    image.save(data, "PNG", compress_level=1)
    try:
        return (
            subprocess.run(
                ["wl-copy", "--type", "image/png"], input=data.getvalue(), timeout=5
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


class Quick:
    def __init__(self, frame, pix, finish, detect, choose):
        self.choose = choose
        self.panel = None
        self.hints = []
        self.finish, self.detect = finish, detect
        self.windows = []
        self.start = None
        self.hover = None
        self.screens = {}
        self.adjust = None
        display = Gdk.Display.get_default()
        monitors = [
            display.get_monitor(i).get_geometry()
            for i in range(display.get_n_monitors())
        ]
        desktop = (
            max(r.x + r.width for r in monitors),
            max(r.y + r.height for r in monitors),
        )
        for i, r in enumerate(monitors):
            crop = region(
                (r.x, r.y), (r.x + r.width, r.y + r.height), desktop, frame.size
            )
            im = frame.crop(crop)
            w = Gtk.Window(title="LumaPin · 快速截图")
            self.windows.append(w)
            w.set_decorated(False)
            w.set_skip_taskbar_hint(True)
            w.set_keep_above(True)
            w.move(r.x, r.y)
            w.set_default_size(r.width, r.height)
            w.fullscreen_on_monitor(w.get_screen(), i)
            layer = Gtk.Fixed()
            w.add(layer)
            preview = im.resize((r.width, r.height), 2)
            layer.put(Gtk.Image.new_from_pixbuf(pix(preview)), 0, 0)
            outline = Gtk.Label(label="")
            outline.get_style_context().add_class("outline")
            outline.set_no_show_all(True)
            layer.put(outline, 0, 0)
            hint = Gtk.Label(
                label="拖动框选   ·   Ctrl+A 全屏   ·   C 取色   ·   Enter 复制   ·   Esc 取消"
            )
            hint.get_style_context().add_class("quickhint")
            self.hints.append(hint)
            hint.show()
            layer.put(hint, max(0, (r.width - hint.get_preferred_width()[1]) // 2), 28)
            w.add_events(
                Gdk.EventMask.BUTTON_PRESS_MASK
                | Gdk.EventMask.BUTTON_RELEASE_MASK
                | Gdk.EventMask.POINTER_MOTION_MASK
            )
            for name in (
                "button-press-event",
                "button-release-event",
                "motion-notify-event",
            ):
                w.connect(
                    name, self.pointer, im, (r.width, r.height), layer, outline, hint
                )
            self.screens[w] = (layer, outline, im, (r.width, r.height))
            w.connect("key-press-event", self.key)
            w.connect("delete-event", lambda *_: self.close())
            w.show_all()
            w.get_window().set_cursor(Gdk.Cursor.new_from_name(display, "crosshair"))

    def close(self, action="cancel", im=None):
        if self.windows:
            self.dismiss()
            windows, self.windows = self.windows, []
            for w in windows:
                w.destroy()
            self.finish(action, im)
        return True

    def dismiss(self):
        if self.panel is not None:
            self.panel.destroy()
            self.panel = None
            self.outline.hide()
            self.selection = None

    def perform(self, action):
        if self.panel is None:
            return
        im, area = self.selection
        if action == "cancel":
            return self.close()
        if action == "save":
            path = self.choose(self.panel.get_toplevel(), "png")
            if not path:
                return
            try:
                im.crop(area).save(path)
            except OSError as exc:
                dialog = Gtk.MessageDialog(
                    transient_for=self.panel.get_toplevel(),
                    message_type=Gtk.MessageType.ERROR,
                    buttons=Gtk.ButtonsType.CLOSE,
                    text=str(exc),
                )
                dialog.run()
                dialog.destroy()
                return
            return self.close("saved")
        return self.close(action, im.crop(area))

    def present(self, layer, outline, im, size, area):
        reuse = self.panel is not None and self.panel.get_parent() == layer
        if not reuse:
            self.dismiss()
        self.selection = im, area
        self.current = (layer, outline, im, size)
        self.outline = outline
        x, y, u, v = region(area[:2], area[2:], im.size, size)
        outline.set_size_request(max(4, u - x), max(4, v - y))
        layer.move(outline, x, y)
        outline.show()
        if reuse:
            panel = self.panel
            self.dimensions.set_text(f"  {area[2]-area[0]} × {area[3]-area[1]}  ")
        else:
            panel = self.panel = Gtk.EventBox()
            panel.get_style_context().add_class("shotbar")
            row = Gtk.Box(spacing=5)
            row.set_border_width(6)
            panel.add(row)
            self.dimensions = dimensions = Gtk.Label(
                label=f"  {area[2]-area[0]} × {area[3]-area[1]}  "
            )
            row.add(dimensions)
            for title, action in (
                ("标注", "edit"),
                ("贴图", "pin"),
                ("保存", "save"),
                ("识别文字", "ocr"),
                ("扫码", "qr"),
                ("取消", "cancel"),
                ("复制  ↵", "copy"),
            ):
                b = Gtk.Button(label=title)
                b.set_can_focus(False)
                if action == "copy":
                    b.get_style_context().add_class("primary")
                b.connect("clicked", lambda _, a=action: self.perform(a))
                row.add(b)
            panel.show_all()
        req = panel.get_preferred_size()[1]
        width, height = req.width, req.height
        left = max(0, min(u - width, size[0] - width - 6))
        top = v + 8 if v + height + 8 <= size[1] else max(0, y - height - 8)
        if top == 0 and y < height + 8:
            top = max(0, size[1] - height - 8)
        if reuse:
            layer.move(panel, left, top)
        else:
            layer.put(panel, left, top)
        panel.set_can_focus(True)
        panel.grab_focus()
        if panel.get_window():
            panel.get_window().set_cursor(
                Gdk.Cursor.new_from_name(layer.get_display(), "default")
            )

    def key(self, w, event):
        if event.keyval == Gdk.KEY_Escape:
            return self.close()
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        if event.keyval == Gdk.KEY_a and ctrl and getattr(self, "screens", None):
            args = self.hover[0] if self.hover else self.screens[w]
            self.start = None
            for hint in self.hints:
                hint.hide()
            self.present(*args, (0, 0, *args[2].size))
            return True
        if event.keyval == Gdk.KEY_c and not ctrl and getattr(self, "hover", None):
            return self.close("color", self.hover[1])
        if self.panel is not None:
            if event.keyval in (Gdk.KEY_o, Gdk.KEY_q, Gdk.KEY_p, Gdk.KEY_e):
                return self.perform(
                    {
                        Gdk.KEY_o: "ocr",
                        Gdk.KEY_q: "qr",
                        Gdk.KEY_p: "pin",
                        Gdk.KEY_e: "edit",
                    }[event.keyval]
                )
            arrow = {
                Gdk.KEY_Left: (-1, 0),
                Gdk.KEY_Right: (1, 0),
                Gdk.KEY_Up: (0, -1),
                Gdk.KEY_Down: (0, 1),
            }.get(event.keyval)
            if arrow:
                im, (l, t, r, b) = self.selection
                step = 10 if event.state & Gdk.ModifierType.SHIFT_MASK else 1
                dx, dy = (step * v for v in arrow)
                if ctrl:
                    r = max(l + 1, min(im.width, r + dx))
                    b = max(t + 1, min(im.height, b + dy))
                else:
                    dx = max(-l, min(im.width - r, dx))
                    dy = max(-t, min(im.height - b, dy))
                    l, t, r, b = l + dx, t + dy, r + dx, b + dy
                self.present(*self.current, (l, t, r, b))
                return True
            if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                return self.perform("copy")
            if event.state & Gdk.ModifierType.CONTROL_MASK:
                if event.keyval in (Gdk.KEY_c, Gdk.KEY_s):
                    return self.perform("copy" if event.keyval == Gdk.KEY_c else "save")

    def pointer(self, w, event, im, size, layer, outline, hint):
        if self.panel is not None and Gtk.get_event_widget(event) is not None:
            target = Gtk.get_event_widget(event)
            if target == self.panel or target.is_ancestor(self.panel):
                return False
        point = tuple(max(0, min(s, int(x))) for x, s in zip((event.x, event.y), size))
        px, py, _, _ = region(point, point, size, im.size)
        rgb = im.getpixel((min(im.width - 1, px), min(im.height - 1, py)))
        value = "#%02X%02X%02X" % rgb[:3]
        self.hover = ((layer, outline, im, size), value)
        if (
            hint
            and event.type == Gdk.EventType.MOTION_NOTIFY
            and self.start is None
            and self.panel is None
            and not hint.get_text().startswith(value)
        ):
            hint.set_text(
                f"{value}   ·   C 取色   ·   拖动框选   ·   Ctrl+A 全屏   ·   Esc 取消"
            )
        if event.type == Gdk.EventType.BUTTON_PRESS:
            if event.button == 3:
                return self.close()
            if event.button == 1:
                self.adjust = None
                if self.panel is not None and self.selection[0] is im:
                    l, t, r, b = region(
                        self.selection[1][:2], self.selection[1][2:], im.size, size
                    )
                    x, y = point
                    if l - 5 <= x <= r + 5 and t - 5 <= y <= b + 5:
                        side = (
                            "w" if abs(x - l) <= 5 else "e" if abs(x - r) <= 5 else ""
                        ) + ("n" if abs(y - t) <= 5 else "s" if abs(y - b) <= 5 else "")
                        self.adjust = (side, (l, t, r, b), self.selection[1])
                self.dismiss()
                self.start = point
                for item in self.hints:
                    item.hide()
            return True
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            self.start = None
            x, y, _, _ = region(point, point, size, im.size)
            area = self.detect(im, (min(im.width - 1, x), min(im.height - 1, y)))
            self.present(layer, outline, im, size, area)
            return True
        if self.start is None:
            return False
        x, y = self.start
        u, v = point
        if self.adjust:
            side, (l, t, r, b), old = self.adjust
            if side:
                x, u = (min(u, r - 1) if "w" in side else l), (
                    max(l + 1, u) if "e" in side else r
                )
                y, v = (min(v, b - 1) if "n" in side else t), (
                    max(t + 1, v) if "s" in side else b
                )
            else:
                dx = max(-l, min(size[0] - r, u - x))
                dy = max(-t, min(size[1] - b, v - y))
                x, y, u, v = l + dx, t + dy, r + dx, b + dy
            if event.type == Gdk.EventType.BUTTON_RELEASE:
                area = (
                    old
                    if point == self.start
                    else region((x, y), (u, v), size, im.size)
                )
                self.start = self.adjust = None
                self.present(layer, outline, im, size, area)
                return True
        if event.type == Gdk.EventType.MOTION_NOTIFY:
            if abs(u - x) > 4 and abs(v - y) > 4:
                outline.set_size_request(abs(u - x), abs(v - y))
                layer.move(outline, min(x, u), min(y, v))
                outline.show()
            return True
        if event.type == Gdk.EventType.BUTTON_RELEASE and event.button == 1:
            area = region(self.start, point, size, im.size)
            self.start = None
            if abs(x - u) < 3 or abs(y - v) < 3:
                outline.hide()
                for item in self.hints:
                    item.show()
                return True
            self.present(layer, outline, im, size, area)
            return True
        return False
