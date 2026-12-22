"""Shared offline image actions for captures, pins and the editor."""

import gi
import io
import os
import subprocess
import threading
from pathlib import Path
from gi.repository import Gtk, Gdk, GLib
from PIL import Image


def has_cairo():
    local_gi = (
        Path(__file__).resolve().parent / ".deps/usr/lib/python3/dist-packages/gi"
    )
    if local_gi.exists() and str(local_gi) not in gi.__path__:
        gi.__path__.append(str(local_gi))
    try:
        gi.require_foreign("cairo")
        return True
    except ImportError:
        return False


def copy_text(value):
    if os.environ.get("WAYLAND_DISPLAY"):
        try:
            subprocess.run(
                ["wl-copy", "--type", "text/plain;charset=utf-8"],
                input=value.encode(),
                timeout=3,
                check=True,
            )
            return True
        except (OSError, subprocess.SubprocessError):
            pass
    clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    clip.set_text(value, -1)
    clip.store()
    return False


def recognize(im, mode, language="chi_sim+eng+chi_tra", enlarge=False):
    if mode == "qr":
        try:
            import zxingcpp
        except ImportError as exc:
            raise RuntimeError("请安装 zxing-cpp 以识别二维码") from exc
        return "\n\n".join(
            item.text for item in zxingcpp.read_barcodes(im) if item.valid
        )
    root = Path(__file__).resolve().parent / ".deps/usr"
    env = dict(os.environ, OMP_THREAD_LIMIT="2")
    exe = root / "bin/tesseract"
    if exe.exists():
        env["LD_LIBRARY_PATH"] = str(root / "lib/x86_64-linux-gnu")
        env["TESSDATA_PREFIX"] = str(root / "share/tesseract-ocr/5/tessdata")
    else:
        exe = "tesseract"
    data = io.BytesIO()
    if enlarge and max(im.size) < 4000:
        im = im.resize((im.width * 2, im.height * 2), Image.Resampling.LANCZOS)
    im.save(data, "PNG", compress_level=1)
    result = subprocess.run(
        [exe, "stdin", "stdout", "-l", language, "--psm", "6"],
        env=env,
        input=data.getvalue(),
        capture_output=True,
        timeout=45,
    )
    if result.returncode:
        raise RuntimeError("请检查 Tesseract 和中英文语言包是否已安装")
    return result.stdout.decode().strip()


def scan(parent, im, mode, closed=None):
    title = "识别文字" if mode == "ocr" else "识别二维码和条码"
    dlg = Gtk.Dialog(
        title="LumaPin · " + title, transient_for=parent, destroy_with_parent=True
    )
    dlg.set_keep_above(True)
    dlg.set_default_size(490, 300)
    dlg.add_button("关闭", Gtk.ResponseType.CLOSE)
    copy = dlg.add_button("复制全部", Gtk.ResponseType.OK)
    copy.set_sensitive(False)
    box = dlg.get_content_area()
    box.set_border_width(12)
    langs = {
        "中英混合": "chi_sim+eng+chi_tra",
        "简体中文": "chi_sim",
        "繁體中文": "chi_tra",
        "English": "eng",
    }
    if mode == "ocr":
        dlg.get_style_context().add_class("tools")
        row = Gtk.Box(spacing=8)
        lang = Gtk.ComboBoxText()
        for name in langs:
            lang.append_text(name)
        lang.set_active(0)
        row.add(lang)
        bigger = Gtk.CheckButton(label="放大小字")
        bigger.set_sensitive(max(im.size) < 4000)
        row.add(bigger)
        retry = Gtk.Button(label="重新识别")
        row.add(retry)
        box.pack_start(row, False, False, 0)
    status = Gtk.Label(label="正在本机识别…", xalign=0)
    box.pack_start(status, False, False, 8)
    pane = Gtk.ScrolledWindow()
    field = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
    field.set_border_width(10)
    buf = field.get_buffer()
    field.set_editable(False)
    pane.add(field)
    box.pack_start(pane, True, True, 0)

    def respond(_, code):
        if code == Gtk.ResponseType.OK:
            copy_text(buf.get_text(*buf.get_bounds(), True))
            status.set_text("已复制到剪贴板")
        else:
            dlg.destroy()

    def done(value, error):
        if not dlg.get_visible():
            return
        status.set_text(
            error
            or (
                "可修改结果，或选中部分文字复制"
                if value
                else "没有识别到内容，请尝试缩小选区"
            )
        )
        if mode == "ocr":
            row.set_sensitive(True)
        buf.set_text(value)
        field.set_editable(bool(value))
        copy.set_sensitive(bool(value))

    def run(language, enlarge):
        try:
            GLib.idle_add(done, recognize(im, mode, language, enlarge), "")
        except Exception as exc:
            GLib.idle_add(done, "", str(exc))

    dlg.connect("response", respond)
    if closed:
        dlg.connect("destroy", lambda *_: closed())
    dlg.show_all()

    def start(*_):
        language, enlarge = None, False
        if mode == "ocr":
            language = langs[lang.get_active_text()]
            enlarge = bigger.get_active()
            row.set_sensitive(False)
        status.set_text("正在本机识别…")
        field.set_editable(False)
        copy.set_sensitive(False)
        threading.Thread(target=run, args=(language, enlarge), daemon=True).start()

    if mode == "ocr":
        retry.connect("clicked", start)
    start()
    return dlg


def menu_for(widget, items):
    menu = Gtk.Menu()
    menu.get_style_context().add_class("actions")
    for pair in items:
        if not pair:
            menu.append(Gtk.SeparatorMenuItem())
            continue
        title, fn = pair
        item = Gtk.MenuItem(label=title)
        item.connect("activate", lambda _, cb=fn: cb())
        item.set_sensitive(fn is not None)
        menu.append(item)
    menu.attach_to_widget(widget, None)
    menu.connect("selection-done", lambda m: m.destroy())
    menu.show_all()
    return menu


def crop_box(parent, im, pix):
    dlg = Gtk.Dialog(title="裁剪 · 拖动框选保留区域", transient_for=parent, modal=True)
    dlg.set_keep_above(True)
    dlg.add_button("取消", Gtk.ResponseType.CANCEL)
    apply = dlg.add_button("裁剪", Gtk.ResponseType.OK)
    apply.set_sensitive(False)
    dlg.set_default_response(Gtk.ResponseType.OK)
    rect = (
        parent.get_display().get_monitor_at_window(parent.get_window()).get_workarea()
    )
    k = min(2, rect.width * 0.72 / im.width, rect.height * 0.7 / im.height)
    size = tuple(max(1, round(v * k)) for v in im.size)
    preview = im.resize(size, Image.Resampling.BILINEAR)
    dim = preview.point(lambda c: int(c * 0.45))
    view = Gtk.Image.new_from_pixbuf(pix(preview))
    events = Gtk.EventBox()
    events.set_halign(Gtk.Align.CENTER)
    events.set_valign(Gtk.Align.CENTER)
    events.add(view)
    events.add_events(
        Gdk.EventMask.BUTTON_PRESS_MASK
        | Gdk.EventMask.BUTTON1_MOTION_MASK
        | Gdk.EventMask.BUTTON_RELEASE_MASK
    )
    start = area = None

    def update(_, e):
        nonlocal start, area
        p = tuple(max(0, min(n, round(v))) for v, n in zip((e.x, e.y), size))
        if e.type == Gdk.EventType.BUTTON_PRESS:
            start = p
        if start is None:
            return
        x, r = sorted((start[0], p[0]))
        y, b = sorted((start[1], p[1]))
        area = tuple(
            round(v * n / s) for v, n, s in zip((x, y, r, b), im.size * 2, size * 2)
        )
        w, h = area[2] - area[0], area[3] - area[1]
        apply.set_sensitive(w > 0 and h > 0)
        dlg.set_title(f"裁剪 · {w} × {h} px")
        frame = dim.copy()
        frame.paste(preview.crop((x, y, r, b)), (x, y))
        view.set_from_pixbuf(pix(frame))
        if e.type == Gdk.EventType.BUTTON_RELEASE:
            start = None

    for name in ("button-press-event", "motion-notify-event", "button-release-event"):
        events.connect(name, update)
    dlg.get_content_area().add(events)
    dlg.show_all()
    ok = dlg.run() == Gtk.ResponseType.OK
    dlg.destroy()
    return area if ok else None
