import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from lumapin import ROOT, App, choose, pin, pix
from editor import Canvas
from raster import Raster
from media import detect_box
from quick import Quick, region
from gi.repository import GLib, Gdk, Gtk
from PIL import Image, ImageDraw


class Tests(unittest.TestCase):
    def test_launcher(self):

        app = App()
        buttons = [
            w for w in app.get_child().get_children() if isinstance(w, Gtk.Button)
        ]
        self.assertEqual(len(buttons), 2)
        with patch.object(app, "iconify") as minimize, patch.object(
            GLib, "timeout_add"
        ) as schedule, patch.object(GLib, "spawn_async") as spawn:
            buttons[0].clicked()
            minimize.assert_called_once()
            schedule.call_args.args[1]()
            spawn.assert_called_once_with([sys.executable, str(ROOT / "native.py")])
        with patch.object(app, "launch") as launch:
            buttons[1].clicked()
            launch.assert_called_once_with("edit")

    def test_open_oriented_image(self):

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "portrait.jpg"
            exif = Image.Exif()
            exif[274] = 6
            Image.new("RGB", (80, 40), "red").save(path, exif=exif)
            with patch("lumapin.choose_image", return_value=path), patch(
                "lumapin.Canvas"
            ) as canvas:
                App().launch("edit")
                image = canvas.call_args.args[1]
                self.assertEqual(image.size, (40, 80))
                self.assertNotIn(274, image.getexif())

    def test_quick(self):

        self.assertEqual(
            region((1920, 0), (4480, 1440), (4480, 1920), (5973, 1920)),
            (2560, 0, 5973, 1440),
        )
        im = Image.new("RGB", (600, 450), "blue")
        for idx, expected in enumerate(
            ("edit", "pin", "saved", "ocr", "qr", "cancel", "copy"), 1
        ):
            q = Quick.__new__(Quick)
            output = []
            q.windows = [Gtk.Window()]
            q.panel = None
            q.hints = []
            layer = Gtk.Fixed()
            outline = Gtk.Label()
            layer.put(outline, 0, 0)
            q.finish = lambda action, img: output.append(
                (action, img.size if img else None)
            )
            for t, x, y in [
                (Gdk.EventType.BUTTON_PRESS, 240, 140),
                (Gdk.EventType.BUTTON_RELEASE, 40, 20),
            ]:
                e = SimpleNamespace(type=t, x=x, y=y, state=0, button=1)
                q.pointer(None, e, im, (400, 300), layer, outline, None)
            self.assertEqual(output, [])
            self.assertTrue(q.panel.get_visible())
            with tempfile.TemporaryDirectory() as d:
                path = d + "/out.png"
                q.choose = lambda *_: path
                q.panel.get_child().get_children()[idx].clicked()
                if expected == "saved":
                    with Image.open(path) as saved:
                        self.assertEqual(saved.size, (300, 180))
            self.assertEqual(
                output,
                [(expected, None if expected in ("cancel", "saved") else (300, 180))],
            )

    def test_pin_density(self):
        im = Image.effect_noise((280, 156), 65).convert("RGB")
        raster = Raster(pix)
        self.addCleanup(raster.widget.destroy)
        raster.set(im, (140, 78))
        first = raster.source
        raster.set(im, im.size)
        self.assertIs(raster.source, first)
        raster.set(im, (175, 98))
        self.assertIs(raster.source, first)
        self.assertEqual(raster.size, (175, 98))

    def test_pin(self):
        w = pin(Image.new("RGB", (200, 150), "teal"))

        def scroll(direction):
            e = Gdk.Event.new(Gdk.EventType.SCROLL)
            e.window = w.get_window()
            e.direction = direction
            e.x_root = e.y_root = 400
            w.emit("scroll-event", e)
            return w.get_child().get_preferred_width()[1]

        self.assertEqual(scroll(Gdk.ScrollDirection.UP), 224)
        self.assertEqual(scroll(Gdk.ScrollDirection.DOWN), 200)
        for t in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.DOUBLE_BUTTON_PRESS):
            e = Gdk.Event.new(t)
            e.window = w.get_window()
            e.button = 1
            w.emit("button-press-event", e)
        self.assertFalse(w.get_visible())

    def test_panel_enter(self):
        for key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            q = Quick.__new__(Quick)
            q.panel = None
            w = Gtk.Window()
            q.windows = [w]
            layer = Gtk.Fixed()
            w.add(layer)
            outline = Gtk.Label()
            layer.put(outline, 0, 0)
            output = []
            q.finish = lambda action, img: output.append((action, img.size))
            w.connect("key-press-event", q.key)
            w.show_all()
            q.present(
                layer,
                outline,
                Image.new("RGB", (800, 600)),
                (800, 600),
                (40, 50, 540, 250),
            )
            self.assertEqual(w.get_focus(), q.panel)
            e = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            e.window = w.get_window()
            e.keyval = key
            w.emit("key-press-event", e)
            self.assertEqual(output, [("copy", (500, 200))])
            self.assertIsNone(q.panel)
            self.assertFalse(w.get_visible())

    def test_detection(self):
        im = Image.new("RGB", (500, 400), "white")
        ImageDraw.Draw(im).rectangle((30, 50, 439, 259), "navy")
        self.assertEqual(detect_box(im, (130, 150)), (30, 50, 440, 260))

    def test_editor(self):

        c = Canvas(App(), Image.new("RGB", (600, 400), "white"), pix, choose)

        def drag(a, b):
            for point, event in (
                (a, Gdk.EventType.BUTTON_PRESS),
                (b, Gdk.EventType.MOTION_NOTIFY),
                (b, Gdk.EventType.BUTTON_RELEASE),
            ):
                c.pointer(
                    None,
                    SimpleNamespace(
                        x=point[0], y=point[1], button=1, state=0, type=event
                    ),
                )

        c.buttons["矩形"].set_active(True)
        drag((50, 30), (160, 140))
        c.buttons["选择"].set_active(True)
        drag((80, 70), (90, 80))
        self.assertEqual(c.marks[0].bounds(), (60, 40, 170, 150))
        drag((170, 150), (200, 200))
        self.assertEqual(c.marks[0].bounds(), (60, 40, 200, 200))
        c.size.set_value(10)
        self.assertEqual(c.marks[0].width, 10)
        c.duplicate()
        self.assertEqual(len(c.marks), 2)
        c.delete()
        c.undo()
        self.assertEqual(len(c.marks), 2)
        c.redo()
        self.assertEqual(len(c.marks), 1)
        expected = c.output().tobytes()
        c.zoom(0.5)
        self.assertEqual(c.output().tobytes(), expected)
        c.commit(())
        self.assertEqual(c.output().tobytes(), c.base.tobytes())
        c.destroy()

    def test_all_styles(self):
        from marks import TOOLS, Mark, render

        im = Image.effect_noise((200, 160), 65).convert("RGB")
        for name, variants in TOOLS.items():
            if name in ("选择", "橡皮擦"):
                continue
            for style in variants or ("",):
                with self.subTest(name=name, style=style):
                    m = Mark(
                        name,
                        ((24, 35), (130, 109)),
                        style=style,
                        width=7,
                        text="文字\nTest",
                    )
                    out = render(im, [m])
                    self.assertNotEqual(out.tobytes(), im.tobytes())
                    self.assertEqual(out.size, im.size)

    def test_repeated(self):
        from marks import Mark, repeats, render

        im = Image.new("RGB", (250, 125), "white")
        patch = Image.effect_noise((30, 20), 60).convert("RGB")
        for pos in [(30, 10), (110, 90)]:
            im.paste(patch, pos)
        m = Mark("马赛克", ((30, 10), (59, 29)), style="相同区域")
        group = repeats(im, m)
        self.assertEqual(len(group), 2)
        self.assertEqual(group[1].bounds(), (110, 90, 139, 109))
        out = render(im, group)
        self.assertNotEqual(out.crop((110, 90, 140, 110)).tobytes(), patch.tobytes())

    def test_eraser(self):
        from marks import Mark, render

        im = Image.new("RGB", (180, 100), "white")
        box = Mark("矩形", ((0, 0), (170, 90)), style="填充")
        for style in ("笔刷", "矩形"):
            eraser = Mark("橡皮擦", ((20, 20), (60, 60)), style=style)
            out = render(im, [box, eraser])
            self.assertEqual(out.getpixel((40, 40)), (255, 255, 255))
            self.assertNotEqual(out.getpixel((120, 40)), (255, 255, 255))


class InteractionTests(unittest.TestCase):
    shift = Gdk.ModifierType.SHIFT_MASK
    alt = Gdk.ModifierType.MOD1_MASK
    ctrl = Gdk.ModifierType.CONTROL_MASK

    def setUp(self):
        self.c = Canvas(App(), Image.new("RGB", (600, 400), "white"), pix, choose)
        self.addCleanup(self.c.destroy)

    def gesture(self, *steps):

        for i, (x, y, *mask) in enumerate(steps):
            event = (
                Gdk.EventType.BUTTON_PRESS
                if not i
                else (
                    Gdk.EventType.BUTTON_RELEASE
                    if i == len(steps) - 1
                    else Gdk.EventType.MOTION_NOTIFY
                )
            )
            self.c.pointer(
                None,
                SimpleNamespace(
                    x=x, y=y, state=mask[0] if mask else 0, button=1, type=event
                ),
            )

    def test_inline_text(self):
        c = self.c

        def key(name, mask=0):
            e = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            e.keyval = Gdk.keyval_from_name(name)
            e.state = mask
            return c.key(None, e)

        key("asterisk", self.shift)
        self.gesture((100, 90), (100, 90))
        self.assertIs(c.get_focus(), c.entry)
        buf = c.entry.get_buffer()
        buf.insert_interactive_at_cursor("中文 Hello", -1, True)
        self.assertFalse(key("Return"))
        self.assertFalse(key("BackSpace"))
        self.assertFalse(key("c", self.ctrl))
        buf.insert_interactive_at_cursor("\n第二行", -1, True)
        key("z", self.ctrl)
        self.assertEqual(c.entry.mark.text, "中文 Hello")
        key("y", self.ctrl)
        c.style.set_active(1)
        c.size.set_value(24)
        self.assertEqual(c.marks, ())
        self.assertTrue(key("Escape"))
        self.assertIsNone(c.entry)
        original = c.marks[0]
        self.assertEqual(
            (original.text, original.width, original.style),
            ("中文 Hello\n第二行", 24, "粗体"),
        )
        self.gesture((105, 100), (105, 100))
        c.entry.get_buffer().set_text("改字")
        self.assertNotEqual(c.output().tobytes(), c.base.tobytes())
        self.assertEqual(c.marks[0].text, "改字")
        c.undo()
        self.assertEqual(c.marks, (original,))
        self.gesture((105, 100), (105, 100))
        c.entry.get_buffer().set_text("")
        key("Escape")
        self.assertEqual(c.marks, ())

    def test_font_change(self):
        c = self.c
        self.assertFalse(c.font_button.get_visible())
        c.buttons["文字"].set_active(True)
        self.assertTrue(c.font_button.get_visible())
        self.gesture((100, 90), (100, 90))
        c.entry.get_buffer().set_text("截图测试 Hello 123")
        c.display_font("Noto Serif CJK SC")
        c.changed()
        self.assertIs(c.get_focus(), c.entry)
        before = c.output().tobytes()
        serif = c.marks[0]
        self.assertEqual(
            serif.layout.get_font_description().get_family(), "Noto Serif CJK SC"
        )
        self.assertEqual(c.new(((0, 0),)).family, serif.family)
        c.buttons["选择"].set_active(True)
        self.gesture((110, 105), (110, 105))
        self.assertTrue(c.font_button.get_visible())
        self.assertEqual(c.family, serif.family)
        c.display_font("Noto Sans CJK SC")
        c.changed()
        self.assertNotEqual(c.output().tobytes(), before)
        self.assertEqual(c.marks[0].text, serif.text)
        c.undo()
        self.assertEqual(c.output().tobytes(), before)

    def test_font_preference(self):

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lumapin" / "font-family"
            with patch("editor.FONT_FILE", path):
                c = self.c
                c.buttons["文字"].set_active(True)
                c.apply_font("Noto Serif CJK SC")
                other = Canvas(App(), c.base, pix, choose)
                self.addCleanup(other.destroy)
                other.buttons["文字"].set_active(True)
                self.assertEqual(other.new(((5, 5),)).family, "Noto Serif CJK SC")
                from marks import Mark, DEFAULT_FONT

                other.configure("文字", Mark("文字", ((10, 10),), style="常规"))
                self.assertEqual(other.family, DEFAULT_FONT)
                other.reset()
                self.assertEqual(other.family, "Noto Serif CJK SC")
                self.assertEqual(path.read_text(), "Noto Serif CJK SC")
                path.write_text("Missing Test Font XYZ")
                fresh = Canvas(App(), c.base, pix, choose)
                self.addCleanup(fresh.destroy)
                fresh.buttons["文字"].set_active(True)
                self.assertEqual(fresh.family, DEFAULT_FONT)

    def test_inline_edges(self):
        c = self.c
        c.buttons["文字"].set_active(True)
        self.gesture((595, 395), (595, 395))
        c.entry.get_buffer().set_text("右下角文字")
        c.zoom(0.7)
        c.buttons["矩形"].set_active(True)
        self.assertIsNone(c.entry)
        self.assertLessEqual(c.marks[0].bounds()[3], 404)
        c.buttons["文字"].set_active(True)
        self.gesture((100, 100), (100, 100))
        self.gesture((120, 100), (120, 100))
        self.assertEqual(len(c.marks), 1)
        self.assertIsNone(c.entry)

    def test_shift_mid_stroke(self):
        c = self.c
        c.buttons["画笔"].set_active(True)
        self.gesture(
            (10, 20),
            (20, 40),
            (33, 45, self.shift),
            (80, 78, self.shift),
            (95, 100),
            (110, 70),
        )
        self.assertEqual(
            c.marks[0].points, ((10, 20), (20, 40), (80, 78), (95, 100), (110, 70))
        )
        self.gesture(
            (110, 70, self.shift), (190, 150, self.shift), (235, 103, self.shift)
        )
        self.assertEqual(c.marks[1].points, ((110, 70), (235, 103)))
        self.gesture((235, 103), (200, 95))
        self.assertEqual(c.marks[1].points[-1], (200, 95))
        c.size.set_value(9)
        self.assertEqual(c.marks[1].width, 9)
        c.undo()
        self.assertEqual(c.marks[1].width, 4)

    def test_edit_arrow(self):
        c = self.c
        self.gesture((40, 20), (300, 200))
        self.assertEqual(c.selected, 0)
        self.gesture((40, 20), (100, 200))
        self.assertEqual(c.marks[0].points, ((100, 200), (300, 200)))
        self.gesture((200, 200, self.alt), (210, 260, self.alt | self.shift))
        self.assertEqual(c.marks[1].points, ((100, 260), (300, 260)))
        self.gesture((120, 200), (120, 180))
        self.assertEqual(c.selected, 0)
        c.undo()
        c.undo()
        self.assertEqual(len(c.marks), 1)
        self.gesture((300, 200), (360, 206, self.shift))
        self.assertEqual(c.marks[0].points[-1][1], 200)

    def test_stale_zoom(self):
        from raster import surface

        raster = self.c.raster
        if not raster.fast:
            self.skipTest("Cairo unavailable")
        im = self.c.base
        raster.set(im, (270, 180))
        serial = raster.serial
        raster.set(im, (300, 200))
        stale = surface(im)
        raster.complete(serial, stale)
        self.assertIsNone(raster.sharp)
        raster.complete(raster.serial, stale)
        self.assertIs(raster.sharp, stale)
        raster.set(im, im.size)
        self.assertIsNone(raster.sharp)
        self.assertFalse(raster.timer)

    def test_append_matches_full_render(self):
        from marks import Mark, render

        c = self.c
        c.commit((), base=Image.effect_noise(c.base.size, 60).convert("RGB"))
        for tool, style in [
            ("序号", "数字"),
            ("模糊", "矩形"),
            ("序号", "数字"),
            ("橡皮擦", "笔刷"),
            ("放大镜", "2×"),
            ("文字", "白边"),
        ]:
            old = c.output()
            pixels = old.tobytes()
            m = Mark(tool, ((50, 50), (190, 160)), style=style, text="测试", width=8)
            c.add_mark(m)
            self.assertEqual(old.tobytes(), pixels)
            self.assertEqual(c.output().tobytes(), render(c.base, c.marks).tobytes())
        c.undo()
        c.add_mark(Mark("序号", ((90, 90),), style="数字"))
        self.assertEqual(c.output().tobytes(), render(c.base, c.marks).tobytes())

    def test_resize_fit_and_touchpad(self):

        c = self.c
        c.viewport_changed(None, SimpleNamespace(width=300, height=300))
        c.zoom(c.fit)
        self.assertEqual(c.raster.size, (300, 200))
        c.viewport_changed(None, SimpleNamespace(width=600, height=400))
        self.assertEqual(c.scale, 0.5)
        c.zoom(c.fit)
        self.assertEqual(c.raster.size, c.base.size)
        e = SimpleNamespace(
            direction=Gdk.ScrollDirection.SMOOTH, delta_y=-0.25, state=0
        )
        initial = c.size.get_value()
        for _ in range(4):
            c.scroll(None, e)
        self.assertEqual(c.size.get_value(), initial + 1)
        e.state = self.ctrl
        c.scroll(None, e)
        self.assertAlmostEqual(c.scale, 1.2**0.25)
        e.delta_y = 0
        self.assertFalse(c.scroll(None, e))

    def test_brush_patch(self):
        from marks import Mark, render

        c = self.c
        if not c.raster.fast:
            self.skipTest("Cairo unavailable")
        import cairo

        source = Image.effect_noise(c.base.size, 40).convert("RGB")
        c.commit((), base=source)
        for tool, style in (
            ("箭头", "实心"),
            ("画笔", ""),
            ("马赛克", "笔刷"),
            ("模糊", "矩形"),
            ("放大镜", "2×"),
            ("聚光灯", "椭圆"),
        ):
            with self.subTest(tool=tool):
                m = Mark(tool, ((75, 60), (250, 130)), style=style)
                c.draw(m)
                raster = cairo.ImageSurface(cairo.FORMAT_RGB24, *source.size)
                c.raster.draw(c.view, cairo.Context(raster))
                pb = Gdk.pixbuf_get_from_surface(raster, 0, 0, *source.size)
                self.assertTrue(bytes(pb.get_pixels()) == render(source, [m]).tobytes())
                self.assertIs(c.output(), source)

    def test_canvas_pixels(self):
        c = self.c
        source = Image.effect_noise((600, 400), 70).convert("RGB")
        c.commit((), base=source)
        c.zoom(1)
        self.assertIs(c.raster.image, source)
        if c.raster.fast and c.view.get_scale_factor() == 2:
            import cairo

            surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 1200, 800)
            surface.set_device_scale(2, 2)
            self.assertTrue(c.raster.draw(c.view, cairo.Context(surface)))
            pb = Gdk.pixbuf_get_from_surface(surface, 0, 0, 1200, 800)
            self.assertEqual(
                bytes(pb.get_pixels()),
                source.resize((1200, 800), Image.Resampling.NEAREST).tobytes(),
            )
        for k in (0.5, 0.73, 1.2, 1):
            c.zoom(k)
            self.assertEqual(c.raster.size, tuple(round(v * k) for v in source.size))
            self.assertEqual(c.output().tobytes(), source.tobytes())

    def test_side_handles(self):
        c = self.c
        c.buttons["矩形"].set_active(True)
        c.zoom(0.5)
        self.gesture((200, 150), (50, 50))
        self.gesture((50, 100), (30, 125))
        self.assertEqual(c.marks[0].bounds(), (60, 100, 400, 300))
        self.gesture((115, 50), (125, 30))
        self.assertEqual(c.marks[0].bounds(), (60, 60, 400, 300))
        self.gesture((60, 60, self.ctrl), (100, 100))
        self.assertEqual(len(c.marks), 2)
        from marks import render

        self.assertEqual(c.output().tobytes(), render(c.base, c.marks).tobytes())

    def test_poly(self):
        c = self.c
        c.buttons["折线"].set_active(True)
        for p in [(20, 20), (180, 20), (180, 140)]:
            self.gesture(p, p)
        c.end_poly()
        self.assertIsNone(c.target((60, 100), 0))
        self.gesture((180, 20), (150, 50))
        self.assertEqual(c.marks[0].points, ((20, 20), (150, 50), (180, 140)))

    def test_multi(self):
        c = self.c
        self.gesture((30, 50), (180, 50))
        self.gesture((30, 120), (180, 120))
        c.buttons["选择"].set_active(True)
        for y in (50, 120):
            self.gesture((100, y, self.ctrl), (100, y, self.ctrl))
        self.assertEqual(c.group, {0, 1})
        self.gesture((100, 50), (135, 70), (145, 80))
        self.assertEqual([m.points[0] for m in c.marks], [(75, 80), (75, 150)])
        c.duplicate()
        self.assertEqual(c.group, {2, 3})
        c.delete()
        self.assertEqual(len(c.marks), 2)
        c.undo()
        self.assertEqual(len(c.marks), 4)
        c.select_all()
        c.delete()
        self.assertFalse(c.marks)

    def test_layers_crop(self):

        c = self.c
        self.gesture((40, 20), (300, 200))
        self.gesture((40, 210), (300, 320))
        c.reverse_arrow()
        c.reorder(0)
        self.assertEqual(c.marks[0].points[0], (300, 320))
        before = c.output()
        with patch("editor.crop_box", return_value=(30, 10, 320, 350)):
            c.crop()
        self.assertEqual(
            c.output().tobytes(), before.crop((30, 10, 320, 350)).tobytes()
        )
        c.undo()
        self.assertEqual(len(c.marks), 2)
        self.assertEqual(c.output().size, (600, 400))
        c.redo()
        self.assertEqual(c.output().size, (290, 340))

    def test_pin_edit(self):
        w = pin(self.c.base)
        self.addCleanup(w.destroy)

        def key(k, mask=0):
            e = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            e.window = w.get_window()
            e.keyval = k
            e.state = mask
            w.emit("key-press-event", e)

        def enter():
            key(Gdk.KEY_space)
            return next(
                c
                for c in Gtk.Window.list_toplevels()
                if isinstance(c, Canvas) and c != self.c and c.get_visible()
            )

        key(Gdk.KEY_r)
        self.assertEqual(w.get_child().get_preferred_width()[1], 400)
        key(Gdk.KEY_z, self.ctrl)
        self.assertEqual(w.get_child().get_preferred_width()[1], 600)
        c = enter()
        from marks import Mark

        m = Mark("箭头", ((30, 30), (140, 50)))
        c.add_mark(m)
        c.finish("pin")
        self.assertTrue(w.get_visible())
        c = enter()
        self.assertEqual(c.marks, (m,))
        c.cancel()
        self.assertTrue(w.get_visible())

    def test_decode(self):
        from actions import recognize

        try:
            import zxingcpp as zx
        except ImportError:
            self.skipTest("zxing-cpp unavailable")
        import numpy as np

        qr = zx.create_barcode("LumaPin 123", zx.BarcodeFormat.QRCode)
        image = Image.fromarray(np.asarray(zx.write_barcode_to_image(qr, scale=4)))
        self.assertEqual(recognize(image, "qr"), "LumaPin 123")

    def test_ocr(self):
        from actions import recognize
        from marks import font

        im = Image.new("RGB", (530, 80), "white")
        ImageDraw.Draw(im).text((12, 5), "截图标注 2026", fill="black", font=font(40))
        try:
            result = recognize(im, "ocr")
        except FileNotFoundError:
            self.skipTest("tesseract unavailable")
        self.assertIn("2026", result)
        self.assertIn("截图", result.replace(" ", ""))


if __name__ == "__main__":
    unittest.main()
