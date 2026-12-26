"""A frozen monitor overlay. Map logical GTK coordinates back to portal pixels."""

import io
import math
import os
import shutil
import subprocess
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk
from actions import has_cairo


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


def _side_cursor(side):
    if side is None:
        return "crosshair"
    if side == "":
        return "move"
    return {
        "n": "n-resize",
        "s": "s-resize",
        "w": "w-resize",
        "e": "e-resize",
        "wn": "nw-resize",
        "en": "ne-resize",
        "ws": "sw-resize",
        "es": "se-resize",
    }.get(side, "crosshair")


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
        self.overlays = {}
        self.active_rect = {}
        self.loupe_state = {}
        self.cursors = {}
        self.use_cairo = has_cairo()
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
            if self.use_cairo:
                canvas = Gtk.DrawingArea()
                canvas.set_size_request(r.width, r.height)
                canvas.set_has_window(False)
                canvas.connect("draw", self._draw_overlay, w, im, (r.width, r.height))
                layer.put(canvas, 0, 0)
                self.overlays[w] = canvas
            hint = Gtk.Label(
                label="拖动框选   ·   双击智能选区   ·   Ctrl+A 全屏   ·   C 取色   ·   Enter 复制   ·   Esc 取消"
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

    def _queue_overlays(self):
        for canvas in getattr(self, "overlays", {}).values():
            canvas.queue_draw()

    def _set_cursor(self, w, name):
        if w is None or not w.get_window():
            return
        cursors = getattr(self, "cursors", None)
        if cursors is None:
            return
        if cursors.get(w) != name:
            cursors[w] = name
            w.get_window().set_cursor(
                Gdk.Cursor.new_from_name(w.get_display(), name)
            )

    def _draw_overlay(self, widget, cr, w, im, size):
        import cairo

        gi.require_version("PangoCairo", "1.0")
        from gi.repository import Pango, PangoCairo

        sw, sh = size
        rect = self.active_rect.get(w)
        if rect is not None:
            x, y, u, v, px_w, px_h = rect
            # Darken outside the selection so the captured region stands out clearly.
            cr.set_source_rgba(0, 0, 0, 0.42)
            cr.rectangle(0, 0, sw, max(0, y))
            cr.rectangle(0, v, sw, max(0, sh - v))
            cr.rectangle(0, y, max(0, x), max(0, v - y))
            cr.rectangle(u, y, max(0, sw - u), max(0, v - y))
            cr.fill()
            # Crisp 2px blue border + 8 white resize handles.
            cr.set_source_rgb(0.20, 0.58, 1.0)
            cr.set_line_width(2.0)
            cr.rectangle(x + 0.5, y + 0.5, max(1, u - x - 1), max(1, v - y - 1))
            cr.stroke()
            if u - x >= 16 and v - y >= 16:
                mx, my = (x + u) / 2.0, (y + v) / 2.0
                cr.set_line_width(1.5)
                for hx, hy in (
                    (x, y),
                    (u, y),
                    (x, v),
                    (u, v),
                    (mx, y),
                    (mx, v),
                    (x, my),
                    (u, my),
                ):
                    cr.rectangle(hx - 3.5, hy - 3.5, 7, 7)
                    cr.set_source_rgb(1, 1, 1)
                    cr.fill_preserve()
                    cr.set_source_rgb(0.10, 0.40, 0.93)
                    cr.stroke()
            # Live pixel dimensions badge.
            badge = f"{px_w} × {px_h}"
            layout = PangoCairo.create_layout(cr)
            desc = Pango.FontDescription()
            desc.set_family("Noto Sans CJK SC")
            desc.set_absolute_size(12 * Pango.SCALE)
            layout.set_font_description(desc)
            layout.set_text(badge, -1)
            tw, th = layout.get_pixel_size()
            bw, bh = tw + 14, th + 6
            bx = max(4, min(sw - bw - 4, x))
            by = y - bh - 6 if y >= bh + 10 else min(sh - bh - 4, y + 6)
            cr.set_source_rgba(0.08, 0.14, 0.23, 0.88)
            cr.rectangle(bx, by, bw, bh)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.move_to(bx + 7, by + 3)
            PangoCairo.show_layout(cr, layout)

        # Pixel magnifier loupe while hovering before selection or dragging edges.
        loupe = self.loupe_state.get(w)
        if loupe is not None and (self.panel is None or self.start is not None):
            lx, ly, px, py, rgb, hex_val = loupe
            grid = 11
            cell = 10
            box_w = grid * cell
            box_h = box_w
            footer_h = 34
            total_h = box_h + footer_h
            dx = lx + 18 if lx + 18 + box_w + 4 < sw else lx - box_w - 18
            dy = ly + 18 if ly + 18 + total_h + 4 < sh else ly - total_h - 18
            dx = max(4, min(sw - box_w - 4, dx))
            dy = max(4, min(sh - total_h - 4, dy))
            half = grid // 2
            cr.save()
            cr.set_source_rgba(0.08, 0.13, 0.21, 0.92)
            cr.rectangle(dx - 2, dy - 2, box_w + 4, total_h + 4)
            cr.fill()
            for gy in range(grid):
                sy = max(0, min(im.height - 1, py + gy - half))
                for gx in range(grid):
                    sx = max(0, min(im.width - 1, px + gx - half))
                    r0, g0, b0 = im.getpixel((sx, sy))[:3]
                    cr.set_source_rgb(r0 / 255.0, g0 / 255.0, b0 / 255.0)
                    cr.rectangle(dx + gx * cell, dy + gy * cell, cell, cell)
                    cr.fill()
            # Center pixel crosshair reticle.
            cx = dx + half * cell
            cy = dy + half * cell
            cr.set_source_rgba(0.20, 0.58, 1.0, 0.95)
            cr.set_line_width(1.5)
            cr.rectangle(cx + 0.5, cy + 0.5, cell - 1, cell - 1)
            cr.stroke()
            # Footer color swatch + HEX & coordinates.
            cr.set_source_rgb(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
            cr.rectangle(dx + 6, dy + box_h + 7, 16, 16)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(1.0)
            cr.rectangle(dx + 6.5, dy + box_h + 7.5, 15, 15)
            cr.stroke()
            layout = PangoCairo.create_layout(cr)
            desc = Pango.FontDescription()
            desc.set_family("monospace")
            desc.set_absolute_size(10 * Pango.SCALE)
            layout.set_font_description(desc)
            layout.set_text(f"{hex_val}\n{px},{py}", -1)
            cr.set_source_rgb(0.95, 0.97, 1.0)
            cr.move_to(dx + 28, dy + box_h + 4)
            PangoCairo.show_layout(cr, layout)
            cr.restore()
        return False

    def close(self, action="cancel", im=None):
        if self.windows:
            self.dismiss()
            windows, self.windows = self.windows, []
            for w in windows:
                w.destroy()
            self.finish(action, im)
        return True

    def dismiss(self):
        if hasattr(self, "active_rect"):
            self.active_rect.clear()
        if self.panel is not None:
            self.panel.destroy()
            self.panel = None
            self.outline.hide()
            self.selection = None
        self._queue_overlays()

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
        if getattr(self, "use_cairo", False) and layer.get_toplevel() in getattr(
            self, "overlays", {}
        ):
            self.active_rect[layer.get_toplevel()] = (
                x,
                y,
                u,
                v,
                area[2] - area[0],
                area[3] - area[1],
            )
            outline.hide()
            self._queue_overlays()
        else:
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
        kv = Gdk.keyval_to_lower(event.keyval)
        if event.keyval == Gdk.KEY_Escape:
            return self.close()
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        if kv == Gdk.KEY_a and ctrl and getattr(self, "screens", None):
            args = self.hover[0] if self.hover else self.screens[w]
            self.start = None
            for hint in self.hints:
                hint.hide()
            self.present(*args, (0, 0, *args[2].size))
            return True
        if kv == Gdk.KEY_c and not ctrl and getattr(self, "hover", None):
            return self.close("color", self.hover[1])
        if self.panel is not None:
            if kv in (Gdk.KEY_o, Gdk.KEY_q, Gdk.KEY_p, Gdk.KEY_e):
                return self.perform(
                    {
                        Gdk.KEY_o: "ocr",
                        Gdk.KEY_q: "qr",
                        Gdk.KEY_p: "pin",
                        Gdk.KEY_e: "edit",
                    }[kv]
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
            if ctrl:
                if kv in (Gdk.KEY_c, Gdk.KEY_s):
                    return self.perform("copy" if kv == Gdk.KEY_c else "save")

    def pointer(self, w, event, im, size, layer, outline, hint):
        if self.panel is not None and Gtk.get_event_widget(event) is not None:
            target = Gtk.get_event_widget(event)
            if target == self.panel or target.is_ancestor(self.panel):
                return False
        point = tuple(max(0, min(s, int(x))) for x, s in zip((event.x, event.y), size))
        px, py, _, _ = region(point, point, size, im.size)
        px = min(im.width - 1, px)
        py = min(im.height - 1, py)
        rgb = im.getpixel((px, py))
        value = "#%02X%02X%02X" % rgb[:3]
        self.hover = ((layer, outline, im, size), value)
        if w is not None and hasattr(self, "loupe_state"):
            self.loupe_state.clear()
            self.loupe_state[w] = (point[0], point[1], px, py, rgb[:3], value)
        if event.type == Gdk.EventType.MOTION_NOTIFY and self.start is None:
            if self.panel is not None and self.selection[0] is im:
                l, t, r, b = region(
                    self.selection[1][:2], self.selection[1][2:], im.size, size
                )
                hx, hy = point
                if l - 6 <= hx <= r + 6 and t - 6 <= hy <= b + 6:
                    side = (
                        "w" if abs(hx - l) <= 6 else "e" if abs(hx - r) <= 6 else ""
                    ) + ("n" if abs(hy - t) <= 6 else "s" if abs(hy - b) <= 6 else "")
                    self._set_cursor(w, _side_cursor(side))
                else:
                    self._set_cursor(w, "crosshair")
            else:
                self._set_cursor(w, "crosshair")
                self._queue_overlays()
        if (
            hint
            and event.type == Gdk.EventType.MOTION_NOTIFY
            and self.start is None
            and self.panel is None
            and not hint.get_text().startswith(value)
        ):
            hint.set_text(
                f"{value}   ·   C 取色   ·   拖动框选   ·   双击智能选区   ·   Ctrl+A 全屏   ·   Esc 取消"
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
                    if l - 6 <= x <= r + 6 and t - 6 <= y <= b + 6:
                        side = (
                            "w" if abs(x - l) <= 6 else "e" if abs(x - r) <= 6 else ""
                        ) + ("n" if abs(y - t) <= 6 else "s" if abs(y - b) <= 6 else "")
                        self.adjust = (side, (l, t, r, b), self.selection[1])
                self.dismiss()
                self.start = point
                for item in self.hints:
                    item.hide()
            return True
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            self.start = None
            area = self.detect(im, (px, py))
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
                lx0, ly0, lx1, ly1 = min(x, u), min(y, v), max(x, u), max(y, v)
                if getattr(self, "use_cairo", False) and w in getattr(
                    self, "overlays", {}
                ):
                    area = region((lx0, ly0), (lx1, ly1), size, im.size)
                    self.active_rect[w] = (
                        lx0,
                        ly0,
                        lx1,
                        ly1,
                        area[2] - area[0],
                        area[3] - area[1],
                    )
                    self._queue_overlays()
                else:
                    outline.set_size_request(lx1 - lx0, ly1 - ly0)
                    layer.move(outline, lx0, ly0)
                    outline.show()
            return True
        if event.type == Gdk.EventType.BUTTON_RELEASE and event.button == 1:
            area = region(self.start, point, size, im.size)
            self.start = None
            if abs(x - u) < 3 or abs(y - v) < 3:
                outline.hide()
                if hasattr(self, "active_rect"):
                    self.active_rect.clear()
                    self._queue_overlays()
                for item in self.hints:
                    item.show()
                return True
            self.present(layer, outline, im, size, area)
            return True
        return False
