"""Shared offline image actions for captures, pins and the editor."""

import gi
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from gi.repository import Gtk, Gdk, GLib
from PIL import Image, ImageDraw, ImageOps
from ocr import (
    format_structured,
    has_accurate_models,
    has_rapidocr,
    recognize_structured,
    recognize_text,
)

OCR_PREFS_FILE = Path(GLib.get_user_config_dir()) / "lumapin" / "ocr.json"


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


def copy_image(im, pix_fn=None):
    """Copy a PIL image so it survives short-lived Wayland/XWayland processes."""
    if pix_fn is not None:
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clip.set_image(pix_fn(im))
        clip.store()
    if os.environ.get("WAYLAND_DISPLAY"):
        from quick import wayland_copy

        snapshot = im.copy()
        threading.Thread(target=wayland_copy, args=(snapshot,), daemon=True).start()
        return True
    return False


def _load_ocr_prefs():
    try:
        data = json.loads(OCR_PREFS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError, UnicodeError):
        pass
    return {}


def _save_ocr_prefs(prefs):
    try:
        OCR_PREFS_FILE.parent.mkdir(parents=True, exist_ok=True)
        GLib.file_set_contents(
            str(OCR_PREFS_FILE),
            json.dumps(prefs, ensure_ascii=False, indent=2).encode("utf-8"),
        )
    except (OSError, GLib.Error):
        pass


def _decode_qr(im):
    try:
        import zxingcpp
    except ImportError as exc:
        raise RuntimeError("请安装 zxing-cpp 以识别二维码") from exc

    def read_zxing(img):
        try:
            items = zxingcpp.read_barcodes(
                img, try_rotate=True, try_downscale=True, try_invert=True
            )
        except TypeError:
            items = zxingcpp.read_barcodes(img)
        seen = []
        for item in items:
            if item.valid and item.text and item.text not in seen:
                seen.append(item.text)
        return seen

    import numpy as np

    rgb = im.convert("RGB")
    w, h = rgb.size
    pad = max(16, min(48, min(w, h) // 10))
    padded = Image.fromarray(
        np.pad(np.asarray(rgb), ((pad, pad), (pad, pad), (0, 0)), mode="edge")
    )

    # Pass 1: edge-padded original (handles tight crops, dark/light quiet zones, rotation).
    found = read_zxing(padded)
    if found:
        return "\n\n".join(found)

    # Pass 2: 2x upscale + autocontrast for tiny or low-contrast QR/barcodes.
    gray = ImageOps.autocontrast(padded.convert("L"), cutoff=1)
    if max(padded.size) < 2200:
        scale = 2 if min(w, h) >= 120 else 3
        up = gray.resize(
            (padded.width * scale, padded.height * scale), Image.Resampling.LANCZOS
        )
    else:
        up = gray
    found = read_zxing(up)
    if found:
        return "\n\n".join(found)

    # Pass 3: inverted high-contrast pass for dark-mode/stylized QR codes.
    found = read_zxing(ImageOps.invert(up))
    if found:
        return "\n\n".join(found)

    # Pass 4: OpenCV adaptive threshold + OpenCV QRCodeDetector fallback.
    try:
        import cv2

        arr = np.asarray(up)
        block = max(15, (min(arr.shape) // 16) | 1)
        bw = cv2.adaptiveThreshold(
            arr, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, block, 4
        )
        found = read_zxing(Image.fromarray(bw))
        if not found:
            found = read_zxing(Image.fromarray(255 - bw))
        if not found:
            det = cv2.QRCodeDetector()
            ok, texts, _, _ = det.detectAndDecodeMulti(arr)
            if ok and texts:
                found = [t for t in dict.fromkeys(texts) if t]
    except Exception:
        pass
    return "\n\n".join(found)


def recognize(im, mode, language="fast", enlarge=False, markdown=False):
    if mode == "qr":
        return _decode_qr(im)
    return recognize_text(im, language, enlarge, markdown=markdown)


def scan(parent, im, mode, closed=None):
    title = "识别文字" if mode == "ocr" else "识别二维码和条码"
    dlg = Gtk.Dialog(
        title="LumaPin · " + title, transient_for=parent, destroy_with_parent=True
    )
    dlg.set_keep_above(True)
    dlg.set_default_size(560, 340)
    dlg.add_button("关闭", Gtk.ResponseType.CLOSE)
    copy = dlg.add_button("复制全部", Gtk.ResponseType.OK)
    copy.set_sensitive(False)
    box = dlg.get_content_area()
    box.set_border_width(12)
    rapid = mode == "ocr" and has_rapidocr()
    prefs = _load_ocr_prefs() if mode == "ocr" else {}
    if rapid:
        choices = {
            "标准识别（快速）": "fast",
            "高精度识别": "accurate",
        }
    else:
        choices = {
            "中英混合": "chi_sim+eng",
            "简体中文": "chi_sim",
            "繁體中文": "chi_tra",
            "English": "eng",
        }
    md_toggle = None
    if mode == "ocr":
        dlg.get_style_context().add_class("tools")
        row = Gtk.Box(spacing=8)
        lang = Gtk.ComboBoxText()
        choice_names = list(choices)
        for name in choice_names:
            lang.append_text(name)
        saved_profile = prefs.get("profile")
        active_idx = next(
            (i for i, n in enumerate(choice_names) if choices[n] == saved_profile),
            0,
        )
        lang.set_active(active_idx)
        row.add(lang)
        if rapid:
            md_toggle = Gtk.CheckButton(label="Markdown 格式")
            md_toggle.set_active(bool(prefs.get("markdown", True)))
            row.add(md_toggle)
        bigger = Gtk.CheckButton(label="放大小字")
        bigger.set_sensitive(max(im.size) < 3600)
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

    def on_key(_, e):
        if (
            e.state & Gdk.ModifierType.CONTROL_MASK
            and e.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
            and copy.get_sensitive()
        ):
            copy_text(buf.get_text(*buf.get_bounds(), True))
            dlg.destroy()
            return True
        return False

    dlg.connect("key-press-event", on_key)

    token = 0
    cached_data = None

    def save_prefs():
        if mode != "ocr":
            return
        updated = dict(prefs)
        updated["profile"] = choices[lang.get_active_text()]
        if md_toggle is not None:
            updated["markdown"] = bool(md_toggle.get_active())
        prefs.update(updated)
        _save_ocr_prefs(updated)

    def render_cached(*_):
        save_prefs()
        if not cached_data or not dlg.get_visible():
            return
        as_md = bool(md_toggle and md_toggle.get_active())
        value = format_structured(cached_data, markdown=as_md)
        buf.set_text(value)
        field.set_editable(bool(value))
        copy.set_sensitive(bool(value))
        if value:
            label = "Markdown 格式" if as_md else "纯文本格式"
            status.set_text(f"已切换为{label} · 可修改结果，或选中部分文字复制")

    def done(run_id, value, data, error, elapsed):
        nonlocal cached_data
        if run_id != token or not dlg.get_visible():
            return
        cached_data = data
        if error:
            status.set_text(error)
        elif value:
            if mode == "ocr":
                status.set_text(
                    f"已识别（{elapsed:.1f}s）· Ctrl+Enter 复制并关闭，或选中部分文字复制"
                )
            else:
                status.set_text("Ctrl+Enter 复制并关闭，或选中部分文字复制")
        else:
            status.set_text(
                "没有识别到内容，请尝试缩小选区或切换高精度识别"
                if rapid
                else "没有识别到内容，请尝试缩小选区"
            )
        if mode == "ocr":
            row.set_sensitive(True)
        buf.set_text(value)
        field.set_editable(bool(value))
        copy.set_sensitive(bool(value))

    def run(run_id, language, enlarge, as_md):
        started = time.perf_counter()
        try:
            if mode == "ocr" and rapid:
                data = recognize_structured(im, language, enlarge)
                text = format_structured(data, markdown=as_md)
            else:
                text = recognize(im, mode, language, enlarge, markdown=as_md)
                data = None
            GLib.idle_add(done, run_id, text, data, "", time.perf_counter() - started)
        except Exception as exc:
            GLib.idle_add(
                done, run_id, "", None, str(exc), time.perf_counter() - started
            )

    dlg.connect("response", respond)
    if closed:
        dlg.connect("destroy", lambda *_: closed())
    dlg.show_all()

    def start(*_):
        nonlocal token, cached_data
        token += 1
        run_id = token
        cached_data = None
        language, enlarge, as_md = None, False, False
        if mode == "ocr":
            language = choices[lang.get_active_text()]
            enlarge = bigger.get_active()
            as_md = bool(md_toggle and md_toggle.get_active())
            save_prefs()
            row.set_sensitive(False)
        if rapid and language == "accurate" and not has_accurate_models():
            status.set_text("首次使用高精度模式，正在下载模型并识别…")
        else:
            status.set_text("正在本机识别…")
        field.set_editable(False)
        copy.set_sensitive(False)
        threading.Thread(
            target=run, args=(run_id, language, enlarge, as_md), daemon=True
        ).start()

    if mode == "ocr":
        retry.connect("clicked", start)
        lang.connect("changed", start)
        bigger.connect("toggled", start)
        if md_toggle is not None:
            md_toggle.connect("toggled", render_cached)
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
    dlg = Gtk.Dialog(title="裁剪 · 拖动框选或调整边缘", transient_for=parent, modal=True)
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
        | Gdk.EventMask.POINTER_MOTION_MASK
        | Gdk.EventMask.BUTTON_RELEASE_MASK
    )
    start = None
    sel = None  # preview coords (x, y, r, b)
    area = None  # source image coords
    adjust = None  # (side, (l, t, r, b))
    last_cursor = None

    def hit_side(pt, box_rect):
        if box_rect is None:
            return None
        l, t, r, b = box_rect
        x, y = pt
        if not (l - 6 <= x <= r + 6 and t - 6 <= y <= b + 6):
            return None
        side = ("w" if abs(x - l) <= 6 else "e" if abs(x - r) <= 6 else "") + (
            "n" if abs(y - t) <= 6 else "s" if abs(y - b) <= 6 else ""
        )
        return side

    def cursor_for(side):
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

    def render_crop(box_rect):
        nonlocal area
        x, y, r, b = box_rect
        area = tuple(
            round(v * n / s) for v, n, s in zip((x, y, r, b), im.size * 2, size * 2)
        )
        w, h = area[2] - area[0], area[3] - area[1]
        apply.set_sensitive(w > 0 and h > 0)
        dlg.set_title(f"裁剪 · {w} × {h} px")
        frame = dim.copy()
        if r > x and b > y:
            frame.paste(preview.crop((x, y, r, b)), (x, y))
        d = ImageDraw.Draw(frame)
        d.rectangle((x, y, max(x, r - 1), max(y, b - 1)), outline="#3294ff", width=2)
        if r - x >= 12 and b - y >= 12:
            mx, my = (x + r) // 2, (y + b) // 2
            for hx, hy in (
                (x, y),
                (r, y),
                (x, b),
                (r, b),
                (mx, y),
                (mx, b),
                (x, my),
                (r, my),
            ):
                d.rectangle((hx - 3, hy - 3, hx + 3, hy + 3), fill="white", outline="#1764df")
        view.set_from_pixbuf(pix(frame))

    def update(widget, e):
        nonlocal start, sel, adjust, last_cursor
        p = tuple(max(0, min(n, round(v))) for v, n in zip((e.x, e.y), size))
        if e.type == Gdk.EventType.MOTION_NOTIFY and start is None:
            cur = cursor_for(hit_side(p, sel))
            if cur != last_cursor and widget.get_window():
                last_cursor = cur
                widget.get_window().set_cursor(
                    Gdk.Cursor.new_from_name(dlg.get_display(), cur)
                )
            return
        if e.type == Gdk.EventType.BUTTON_PRESS and e.button == 1:
            side = hit_side(p, sel)
            if side is not None:
                adjust = (side, sel)
            else:
                adjust = None
            start = p
            return
        if start is None:
            return
        if adjust is not None:
            side, (l, t, r, b) = adjust
            if side:
                x = min(p[0], r - 2) if "w" in side else l
                r2 = max(l + 2, p[0]) if "e" in side else r
                y = min(p[1], b - 2) if "n" in side else t
                b2 = max(t + 2, p[1]) if "s" in side else b
                sel = (x, y, r2, b2)
            else:
                dx = max(-l, min(size[0] - r, p[0] - start[0]))
                dy = max(-t, min(size[1] - b, p[1] - start[1]))
                sel = (l + dx, t + dy, r + dx, b + dy)
        else:
            x, r = sorted((start[0], p[0]))
            y, b = sorted((start[1], p[1]))
            sel = (x, y, r, b)
        render_crop(sel)
        if e.type == Gdk.EventType.BUTTON_RELEASE:
            start = None
            adjust = None

    for name in ("button-press-event", "motion-notify-event", "button-release-event"):
        events.connect(name, update)
    dlg.get_content_area().add(events)
    dlg.show_all()
    ok = dlg.run() == Gtk.ResponseType.OK
    dlg.destroy()
    return area if ok else None
