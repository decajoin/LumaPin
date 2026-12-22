#!/usr/bin/python3
import os
import sys
import time
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".deps"))
if os.environ.get("DISPLAY"):
    os.environ["GDK_BACKEND"] = "x11"
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib
from PIL import Image, ImageDraw, ImageFont, ImageOps
from media import detect_box
from editor import Canvas
from raster import Raster
from actions import copy_text, scan, menu_for, crop_box
from capture import Snapshot
from quick import Quick, wayland_copy

STYLE = b"""
.tools button:checked label,.tools button.primary label,.lumapin button.primary label,.shotbar button.primary label {color:white;}
.tools combobox menu {background:#ffffff;color:#192c43;border:1px solid #cad6e6;padding:4px;}
.tools combobox menuitem {background:#ffffff;color:#192c43;border-radius:5px;padding:7px 10px;}
.tools combobox menuitem cellview {color:inherit;background:transparent;}
.tools combobox menuitem:hover, .tools combobox menuitem:selected,
.tools combobox menuitem:checked {background:#245bc4;color:#ffffff;}
menu.actions {background:#ffffff;border:1px solid #cad6e6;padding:5px;}
menu.actions menuitem {background:white;color:#192c43;border-radius:5px;padding:5px 12px;}
menu.actions menuitem label {color:inherit;}
menu.actions menuitem:hover {background:#245bc4;color:white;}
menu.actions menuitem:disabled {color:#79879a;}
menu.actions separator {background:#e1e7f0;min-height:1px;margin:3px;}
.canvas {background:#e1e7f0;}
window.lumapin,window.tools {background:#f6f8fc;color:#192c43;}
.lumapin label,.tools label,.shotbar label {font-family:"Noto Sans CJK SC",sans-serif;font-size:14px;}
.lumapin button,.tools button,.shotbar button {background:white;color:#253952;border:1px solid #e1e7f0;border-radius:9px;padding:7px 12px;box-shadow:none;}
.lumapin button:hover,.tools button:hover,.shotbar button:hover {background:#ecf3ff;border-color:#91b9ff;}
.lumapin button:checked,.lumapin button.primary,.tools button:checked,.tools button.primary,.shotbar button:checked,.shotbar button.primary {background:#2866db;color:white;border-color:#2866db;}
.lumapin label.title {font-size:23px;font-weight:800;}
.lumapin label.name {font-weight:bold;font-size:16px;}
.lumapin label.hint,.tools label.hint {font-size:13px;color:#61748c;}
.shotbar {background:#17263b;color:white;border-radius:10px;}
.tools button {padding:5px 8px;border-radius:7px;}
.shotbar button {padding:5px 10px;}
.outline {background:transparent;border:2px solid #3294ff;}
.quickhint {color:white;background:rgba(12,22,38,0.90);padding:9px 18px;border-radius:10px;}
"""
css = Gtk.CssProvider()
css.load_from_data(STYLE)
Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, 600)
clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)


def pix(im):
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(im.tobytes()),
        GdkPixbuf.Colorspace.RGB,
        False,
        8,
        *im.size,
        im.width * 3,
    )


def label(text, style="hint"):
    widget = Gtk.Label(label=text, xalign=0)
    widget.get_style_context().add_class(style)
    return widget


def box(vertical=False, space=8):
    return Gtk.Box(orientation=int(vertical), spacing=space)


def button(text, fn, primary=False):
    b = Gtk.Button(label=text)
    b.connect("clicked", lambda _: fn())
    if primary:
        b.get_style_context().add_class("primary")
    return b


def choose_image(parent):
    dialog = Gtk.FileChooserNative.new(
        "选择图片进行标注", parent, Gtk.FileChooserAction.OPEN, "打开", "取消"
    )
    images = Gtk.FileFilter()
    images.set_name("图片文件")
    images.add_mime_type("image/*")
    dialog.add_filter(images)
    files = Gtk.FileFilter()
    files.set_name("所有文件")
    files.add_pattern("*")
    dialog.add_filter(files)
    try:
        if dialog.run() == Gtk.ResponseType.ACCEPT:
            return dialog.get_filename()
    finally:
        dialog.destroy()


def choose(parent, ext):
    dialog = Gtk.FileChooserDialog(
        title="保存文件", transient_for=parent, action=Gtk.FileChooserAction.SAVE
    )
    dialog.add_buttons("取消", Gtk.ResponseType.CANCEL, "保存", Gtk.ResponseType.OK)
    dialog.set_do_overwrite_confirmation(True)
    dialog.set_current_folder(
        GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
        or str(Path.home())
    )
    dialog.set_current_name(time.strftime("LumaPin-%Y%m%d-%H%M%S.") + ext)

    def suffix(d):
        name = d.get_current_name()
        if name and not name.lower().endswith("." + ext):
            d.set_current_name(name + "." + ext)

    path = None
    while dialog.run() == Gtk.ResponseType.OK:
        path = dialog.get_filename()
        if not path or path.lower().endswith("." + ext):
            break
        suffix(dialog)
        path = None
    dialog.destroy()
    return path


def pin(im, document=None):
    raster = Raster(pix)
    w = Gtk.Window(title="LumaPin · 贴图")
    w.set_decorated(False)
    w.set_keep_above(True)
    w.set_resizable(False)
    w.set_position(Gtk.WindowPosition.CENTER)
    w.add(raster.widget)
    display = w.get_display()
    _, x, y = display.get_default_seat().get_pointer().get_position()
    rect = display.get_monitor_at_point(x, y).get_workarea()
    scale = min(1, rect.width * 0.90 / im.width, rect.height * 0.90 / im.height)
    press = None
    w.set_gravity(Gdk.Gravity.NORTH_WEST)

    def show():
        size = tuple(max(1, round(i * scale)) for i in im.size)
        raster.set(im, size)
        return size

    locked = False
    above = True
    original = (im, document)
    previous = []
    mini = None

    def replace_image(image, doc=None, remember=True):
        nonlocal im, document, scale, mini
        if remember:
            previous.append((im, document))
            del previous[:-8]
        im, document = image, doc
        mini = None
        scale = min(scale, 6000 / max(im.size))
        show()

    def edit():
        w.hide()

        def applied(image, doc):
            replace_image(image, doc)

        base, marks = document or (im, ())
        editor = Canvas(None, base, pix, choose, apply_pin=applied)
        editor.marks = marks
        editor.refresh()
        editor.connect("destroy", lambda *_: w.show_all())
        editor.present()

    def toggle_lock():
        nonlocal locked
        locked = not locked

    def toggle_above():
        nonlocal above
        above = not above
        w.set_keep_above(above)

    def zoom(value):
        nonlocal scale, mini
        mini = None
        scale = min(value, 6000 / max(im.size))
        show()

    def thumbnail():
        nonlocal scale, mini
        if mini is None:
            mini = scale
            scale = min(scale, 160 / max(im.size))
        else:
            scale, mini = mini, None
        show()

    def save():
        path = choose(w, "png")
        if path:
            try:
                im.save(path)
            except OSError as exc:
                d = Gtk.MessageDialog(
                    transient_for=w, buttons=Gtk.ButtonsType.CLOSE, text=str(exc)
                )
                d.run()
                d.destroy()

    def crop():
        area = crop_box(w, im, pix)
        if area:
            replace_image(im.crop(area))

    def undo():
        if previous:
            replace_image(*previous.pop(), remember=False)

    def copy():
        clipboard.set_image(pix(im))
        clipboard.store()

    def opacity(step):
        w.set_opacity(max(0.15, min(1, w.get_opacity() + step)))

    def rotate(method):
        replace_image(im.transpose(method))

    def popup(e):
        T = Image.Transpose
        menu_for(
            w,
            [
                ("标注贴图      Space", edit),
                ("复制图片      Ctrl+C", copy),
                ("另存为         Ctrl+S", save),
                ("识别文字", lambda: scan(w, im, "ocr")),
                ("扫描二维码 / 条码", lambda: scan(w, im, "qr")),
                None,
                ("裁剪", crop),
                ("向右旋转      R", lambda: rotate(T.ROTATE_270)),
                ("向左旋转", lambda: rotate(T.ROTATE_90)),
                ("水平翻转", lambda: rotate(T.FLIP_LEFT_RIGHT)),
                ("垂直翻转", lambda: rotate(T.FLIP_TOP_BOTTOM)),
                ("撤销编辑      Ctrl+Z", undo if previous else None),
                ("恢复原图", lambda: replace_image(*original)),
                None,
                (f"原始大小      当前 {scale:.0%}", lambda: zoom(1)),
                ("展开贴图" if mini else "缩略图         Tab", thumbnail),
                ("解锁位置" if locked else "锁定位置", toggle_lock),
                ("取消置顶" if above else "窗口置顶", toggle_above),
                (f"恢复不透明    当前 {w.get_opacity():.0%}", lambda: w.set_opacity(1)),
                ("Ctrl + 滚轮调透明度", None),
                ("关闭            Esc", w.destroy),
            ],
        ).popup_at_pointer(e)

    def key(_, e):
        name = Gdk.keyval_name(e.keyval)
        fn = (
            {"c": copy, "s": save, "z": undo, "0": lambda: zoom(1)}
            if e.state & Gdk.ModifierType.CONTROL_MASK
            else {
                "Escape": w.destroy,
                "space": edit,
                "Tab": thumbnail,
                "r": lambda: rotate(Image.Transpose.ROTATE_270),
                "o": lambda: scan(w, im, "ocr"),
            }
        ).get(name)
        if fn:
            fn()
            return True
        return False

    def scroll(_, e):
        nonlocal mini
        nonlocal scale
        if e.direction == Gdk.ScrollDirection.SMOOTH:
            steps = max(-4, min(4, -e.delta_y))
        elif e.direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.DOWN):
            steps = 1 if e.direction == Gdk.ScrollDirection.UP else -1
        else:
            return False
        if not steps:
            return True
        if e.state & Gdk.ModifierType.CONTROL_MASK:
            opacity(0.1 * steps)
            return True
        if locked:
            return True
        mini = None
        old = scale
        scale = min(
            8, 6000 / max(im.size), max(min(1, 32 / max(im.size)), scale * 1.12**steps)
        )
        if scale != old:
            # Several wheel events can arrive before GTK allocates the new size.
            # The cursor is relative to the window that was actually displayed.
            width, height = w.get_size()
            target_w, target_h = show()
            w.move(
                round(e.x_root - e.x * target_w / max(1, width)),
                round(e.y_root - e.y * target_h / max(1, height)),
            )
        return True

    def click(_, e):
        nonlocal press
        press = None
        if e.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and e.button == 1:
            w.destroy()
        elif e.button == 3:
            popup(e)
        elif e.button == 2:
            copy()
        elif e.button == 1 and not locked:
            press = int(e.x_root), int(e.y_root)
        return True

    def move(_, e):
        nonlocal press
        if (
            press
            and e.state & Gdk.ModifierType.BUTTON1_MASK
            and w.drag_check_threshold(*press, int(e.x_root), int(e.y_root))
        ):
            press = None
            w.begin_move_drag(1, int(e.x_root), int(e.y_root), e.time)

    def release(*_):
        nonlocal press
        press = None

    w.add_events(
        Gdk.EventMask.BUTTON_PRESS_MASK
        | Gdk.EventMask.BUTTON_RELEASE_MASK
        | Gdk.EventMask.BUTTON1_MOTION_MASK
        | Gdk.EventMask.SCROLL_MASK
        | Gdk.EventMask.SMOOTH_SCROLL_MASK
    )
    w.connect("button-press-event", click)
    w.connect("button-release-event", release)
    w.connect("motion-notify-event", move)
    w.connect("scroll-event", scroll)
    w.connect("key-press-event", key)
    show()
    w.show_all()
    return w


ACTIONS = [
    (
        "native",
        "截图",
        "系统框选后可贴图、标注或识别文字",
        "#2774ee",
        "M4 9V4H9 M15 4H20V9 M20 15V20H15 M9 20H4V15 M8 12H16 M12 8V16",
    ),
    (
        "edit",
        "选择图片进行标注",
        "绘制、裁剪、取色或遮挡敏感信息",
        "#ed702e",
        "M4 16L16 4L20 8L8 20L3 21Z M13 20H21",
    ),
]


def icon(color, path):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"><rect width="48" height="48" rx="14" fill="{color}" opacity=".10"/><path transform="translate(10 10) scale(1.16)" d="{path}" stroke="{color}" stroke-width="2.2" fill="none" stroke-linejoin="round" stroke-linecap="round"/></svg>'
    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
    loader.write(svg.encode())
    loader.close()
    return Gtk.Image.new_from_pixbuf(loader.get_pixbuf())


class App(Gtk.Window):
    direct = False
    stream = None

    def __init__(self):
        super().__init__(title="LumaPin")
        self.get_style_context().add_class("lumapin")
        self.connect("destroy", lambda *_: Gtk.main_quit())
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_resizable(False)
        panel = box(True, 10)
        panel.set_border_width(20)
        self.add(panel)
        header = box()
        header.add(label("LumaPin", "title"))
        header.pack_end(label("截图与标注"), False, False, 0)
        panel.add(header)
        for mode, name, desc, color, path in ACTIONS:
            row = box(False, 14)
            row.add(icon(color, path))
            words = box(True, 2)
            words.add(label(name, "name"))
            words.add(label(desc))
            row.add(words)
            b = Gtk.Button()
            b.add(row)
            b.connect("clicked", lambda _, action=mode: self.launch(action))
            panel.add(b)
        options = box()
        options.add(label("截图  Ctrl + Alt + 2"))
        options.pack_end(
            button("从剪贴板标注", lambda: self.paste(True)), False, False, 0
        )
        panel.add(options)
        self.note = label("框选后按 Enter 复制并保存截图")
        self.note.set_line_wrap(True)
        self.note.set_max_width_chars(42)
        self.note.set_selectable(True)
        panel.add(self.note)

    def release(self):
        if self.stream:
            self.stream.close()
            self.stream = None

    def home(self, msg="就绪"):
        self.release()
        self.note.set_text(msg)
        self.show_all()
        self.present()

    def paste(self, edit=False):
        pb = clipboard.wait_for_image()
        if pb:
            im = Image.frombytes(
                "RGBA" if pb.get_has_alpha() else "RGB",
                (pb.get_width(), pb.get_height()),
                bytes(pb.get_pixels()),
                "raw",
                "RGBA" if pb.get_has_alpha() else "RGB",
                pb.get_rowstride(),
            ).convert("RGB")
        else:
            text = (clipboard.wait_for_text() or "").strip()
            if not text:
                self.note.set_text("请先复制图片或文字")
                return
            import re, textwrap

            color = re.fullmatch("#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})", text)
            font = ImageFont.truetype(
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 20, index=2
            )
            lines = "\n".join(textwrap.fill(s, 32) for s in text[:4096].splitlines())
            w, h = ImageDraw.Draw(Image.new("RGB", (1, 1))).multiline_textbbox(
                (0, 0), lines, font=font
            )[2:]
            im = Image.new("RGB", (w + 40, h + 40 + (90 if color else 0)), "#fff8d9")
            d = ImageDraw.Draw(im)
            if color:
                d.rectangle((0, 0, w + 40, 90), text)
            d.multiline_text((20, 110 if color else 20), lines, "#152535", font)
        if edit:
            self.hide()
            Canvas(self, im, pix, choose)
        else:
            pin(im)
            self.iconify()

    def open_native(self):
        try:
            GLib.spawn_async([sys.executable, str(ROOT / "native.py")])
        except GLib.Error as error:
            self.deiconify()
            self.home(str(error))
        return GLib.SOURCE_REMOVE

    def launch(self, mode):
        if mode == "native":
            self.iconify()
            # Let GNOME finish minimizing the launcher before freezing the screen.
            GLib.timeout_add(220, self.open_native)
            return
        if mode == "pin":
            return self.paste()
        if mode == "edit":
            path = choose_image(self)
            if path:
                try:
                    with Image.open(path) as source:
                        ImageOps.exif_transpose(source, in_place=True)
                        im = source.convert("RGB")
                    self.hide()
                    Canvas(self, im, pix, choose)
                except (OSError, ValueError, Image.DecompressionBombError) as exc:
                    self.home(f"无法打开图片 · {exc}")
            return
        self.hide()
        self.stream = Snapshot(self.freeze, self.home)
        GLib.timeout_add(20 if self.direct else 220, self.stream.start)

    def native_result(self, path):
        # GNOME already copied and saved the screenshot. Never steal paste focus.
        popup = Gtk.Window(title="LumaPin · 截图操作")
        popup.get_style_context().add_class("lumapin")
        popup.set_decorated(False)
        popup.set_resizable(False)
        popup.set_keep_above(True)
        popup.set_skip_taskbar_hint(True)
        popup.set_accept_focus(False)
        popup.set_focus_on_map(False)
        row = box()
        row.set_border_width(8)
        popup.add(row)

        def act(action):
            popup.destroy()
            if action == "cancel":
                Gtk.main_quit()
                return
            try:
                with Image.open(path) as source:
                    self.quick_done(action, source.convert("RGB"))
            except OSError as error:
                self.home(str(error))

        row.add(label("系统截图", "name"))
        row.add(button("贴图", lambda: act("pin"), True))
        row.add(button("标注", lambda: act("edit")))
        row.add(button("识别文字", lambda: act("ocr")))
        row.add(button("扫码", lambda: act("qr")))
        row.add(button("关闭", lambda: act("cancel")))
        popup.connect("delete-event", lambda *_: act("cancel") or True)
        display = popup.get_display()
        _, x, y = display.get_default_seat().get_pointer().get_position()
        rect = display.get_monitor_at_point(x, y).get_workarea()
        row.show_all()
        req = popup.get_preferred_size()[1]
        popup.move(
            rect.x + max(0, (rect.width - req.width) // 2),
            rect.y + rect.height - req.height - 48,
        )
        popup.show_all()

        def expire():
            if popup.get_visible():
                act("cancel")
            return False

        GLib.timeout_add_seconds(12, expire)

    def freeze(self, im):
        self.release()
        Quick(im, pix, self.quick_done, detect_box, choose)

    def quick_done(self, action, im, document=None):
        if action == "color":
            if copy_text(im) and self.direct:
                Gtk.main_quit()
                return
            self.home("已复制色值 " + im)
            return
        if action in ("ocr", "qr"):
            scan(None, im, action, Gtk.main_quit if self.direct else self.home)
            return
        if action == "pin" and self.direct:
            window = pin(im, document)
            window.connect("destroy", lambda *_: Gtk.main_quit())
            return
        if action == "edit":
            Canvas(self, im, pix, choose)
            return
        if action == "copy":
            if self.direct:

                def copy_worker():
                    if wayland_copy(im):
                        GLib.idle_add(Gtk.main_quit)
                    else:
                        GLib.idle_add(self.copy_fallback, im)

                threading.Thread(target=copy_worker, daemon=True).start()
                return
            clipboard.set_image(pix(im))
            self.note.set_text("已复制，可直接粘贴")
        elif action in ("cancel", "saved") and self.direct:
            Gtk.main_quit()
            return
        self.set_focus_on_map(False)
        self.iconify()
        self.show_all()
        if action == "pin":
            pin(im, document)

    def copy_fallback(self, im):
        clipboard.set_image(pix(im))
        self.iconify()
        self.show_all()


if __name__ == "__main__":
    GLib.set_prgname("lumapin")
    Gtk.Window.set_default_icon_from_file(str(ROOT / "lumapin.svg"))
    app = App()
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    app.direct = mode in (
        "shot",
        "native-result",
        "native-pin",
        "native-edit",
        "native-ocr",
        "native-qr",
    )
    if mode in ("native-pin", "native-edit", "native-ocr", "native-qr"):
        with Image.open(sys.stdin.buffer) as source:
            app.quick_done(mode.split("-")[1], source.convert("RGB"))
    elif mode == "native-result":
        app.native_result(sys.argv[2])
    if not app.direct:
        app.show_all()
    if len(sys.argv) > 1 and sys.argv[1] in ("shot", "pin", "edit"):
        app.launch(mode)
    Gtk.main()
