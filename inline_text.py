"""Canvas-local text input and matching Pango layout for image export."""

from dataclasses import replace
import json
import gi

gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, Pango, PangoCairo
from PIL import Image, ImageColor
from actions import has_cairo


def layout_for(mark, scale=1):
    ctx = PangoCairo.FontMap.get_default().create_context()
    layout = Pango.Layout.new(ctx)
    font = Pango.FontDescription()
    font.set_family(mark.family)
    font.set_absolute_size(max(1, mark.width * scale) * Pango.SCALE)
    if mark.style == "粗体":
        font.set_weight(Pango.Weight.BOLD)
    layout.set_font_description(font)
    layout.set_text(mark.text, -1)
    if mark.wrap:
        layout.set_width(max(1, round(mark.wrap * scale)) * Pango.SCALE)
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    return layout


def _rounded_rect(cr, x, y, w, h, r):
    import math

    r = max(0.0, min(float(r), w / 2.0, h / 2.0))
    if r <= 0:
        cr.rectangle(x, y, w, h)
        return
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def render_note_image(text, family="Noto Sans CJK SC", size=20, max_width=540, color_banner=None):
    """Render a crisp note/color pin image using PangoCairo (with PIL fallback)."""
    from PIL import ImageDraw, ImageFont

    if not has_cairo():
        import textwrap

        f = ImageFont.truetype(
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", size, index=2
        )
        lines = "\n".join(textwrap.fill(s, 32) for s in text.splitlines())
        w, h = ImageDraw.Draw(Image.new("RGB", (1, 1))).multiline_textbbox(
            (0, 0), lines, font=f
        )[2:]
        im = Image.new("RGB", (w + 40, h + 40 + (90 if color_banner else 0)), "#fff8d9")
        d = ImageDraw.Draw(im)
        if color_banner:
            d.rectangle((0, 0, w + 40, 90), color_banner)
        d.multiline_text((20, 110 if color_banner else 20), lines, "#152535", f)
        return im

    import cairo

    ctx = PangoCairo.FontMap.get_default().create_context()
    layout = Pango.Layout.new(ctx)
    desc = Pango.FontDescription()
    desc.set_family(family)
    desc.set_absolute_size(size * Pango.SCALE)
    layout.set_font_description(desc)
    layout.set_width(max_width * Pango.SCALE)
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    layout.set_spacing(4 * Pango.SCALE)
    layout.set_text(text, -1)
    tw, th = layout.get_pixel_size()
    pad_x, pad_y = 22, 18
    banner_h = 88 if color_banner else 0
    w = max(160 if color_banner else 80, tw + pad_x * 2)
    h = max(48, th + pad_y * 2) + banner_h
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(surf)
    cr.set_source_rgb(1.0, 0.973, 0.851)  # #fff8d9
    cr.paint()
    if color_banner:
        cr.set_source_rgb(*(v / 255 for v in ImageColor.getrgb(color_banner)))
        cr.rectangle(0, 0, w, banner_h)
        cr.fill()
    cr.set_source_rgb(0.082, 0.145, 0.208)  # #152535
    cr.translate(pad_x, banner_h + pad_y)
    PangoCairo.show_layout(cr, layout)
    surf.flush()
    return Image.frombytes("RGBa", (w, h), surf.get_data(), "raw", "BGRa").convert("RGB")


def draw_text(out, mark):
    import cairo

    x, y = mark.points[0]
    l, t, r, b = mark.bounds()
    l, t, r, b = max(0, l), max(0, t), min(r, out.width), min(b, out.height)
    if r <= l or b <= t:
        return
    bw, bh = r - l, b - t
    tile = cairo.ImageSurface(cairo.FORMAT_ARGB32, bw, bh)
    cr = cairo.Context(tile)
    cr.set_antialias(cairo.ANTIALIAS_BEST)
    cr.set_source_rgb(*(v / 255 for v in ImageColor.getrgb(mark.color)))
    if mark.style == "底色":
        _rounded_rect(cr, 0, 0, bw, bh, min(6, bw / 4, bh / 4))
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
    cr.translate(x - l, y - t)
    if mark.style == "白边":
        PangoCairo.layout_path(cr, mark.layout)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_width(2 * max(1, mark.width // 14))
        cr.save()
        cr.set_source_rgb(1, 1, 1)
        cr.stroke_preserve()
        cr.restore()
        cr.fill()
    else:
        PangoCairo.show_layout(cr, mark.layout)
    tile.flush()
    layer = Image.frombytes(
        "RGBa", (bw, bh), tile.get_data(), "raw", "BGRa"
    ).convert("RGBA")
    mask = layer.getchannel("A")
    if mark.alpha < 255:
        mask = mask.point(lambda a: round(a * mark.alpha / 255))
    out.paste(layer, (l, t), mask)


class InlineText(Gtk.TextView):
    def __init__(self, canvas, mark):
        super().__init__()
        self.canvas = canvas
        self.mark = mark
        self.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.set_accepts_tab(False)
        self.set_name(f"luma-entry-{id(self)}")
        self.preedit = False
        self.connect("preedit-changed", self.composing)
        self.anchor = mark.points[0]
        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(), self.css, 800)
        self.connect(
            "destroy",
            lambda w: Gtk.StyleContext.remove_provider_for_screen(
                w.get_screen(), w.css
            ),
        )
        self.connect("scroll-event", canvas.scroll)
        buf = self.get_buffer()
        buf.set_text(mark.text)
        buf.connect("changed", self.changed)
        self.undo_stack = []
        self.redo_stack = []
        buf.connect("begin-user-action", self.remember)
        self.restyle()

    def composing(self, _, text):
        self.preedit = bool(text)

    def remember(self, buf):
        self.undo_stack.append((self.mark.text, buf.props.cursor_position))
        del self.undo_stack[:-60]
        self.redo_stack.clear()

    def undo_text(self, redo):
        src, dest = self.undo_stack, self.redo_stack
        if redo:
            src, dest = dest, src
        if src:
            buf = self.get_buffer()
            dest.append((self.mark.text, buf.props.cursor_position))
            value, pos = src.pop()
            buf.set_text(value)
            buf.place_cursor(buf.get_iter_at_offset(pos))

    def fit_height(self):
        x, y = self.anchor
        h = (
            self.mark.layout.get_pixel_size()[1]
            if self.mark.layout
            else self.mark.width
        )
        y = max(0, min(y, self.canvas.base.height - h))
        if self.mark.points[0] != (x, y):
            self.mark = replace(self.mark, points=((x, y),))

    def changed(self, buf):
        self.mark = replace(self.mark, text=buf.get_text(*buf.get_bounds(), True))
        self.fit_height()
        self.canvas.layer.queue_resize()

    def restyle(self):
        m = self.mark
        size = max(1, m.width * self.canvas.scale)
        bg = m.color if m.style == "底色" else "transparent"
        fg = "white" if m.style == "底色" else m.color
        w = max(1, round(size / 14))
        shadow = (
            ", ".join(
                f"{x*w}px {y*w}px white" for x, y in [(1, 0), (-1, 0), (0, 1), (0, -1)]
            )
            if m.style == "白边"
            else "none"
        )
        self.css.load_from_data(f"""
        #luma-entry, #luma-entry text {{
            background: transparent; color:{fg}; caret-color:#368cff;
            font-family:{json.dumps(m.family,ensure_ascii=False)}; font-size:{size}px;
            font-weight:{700 if m.style=="粗体" else 400};
            text-shadow:{shadow}; padding:0; margin:0; border:none;
        }}
        #luma-entry {{ background:{bg}; border:1px dashed #418aff; padding:3px; }}
        #luma-entry text selection {{background:#2563eb; color:white;}}
        """.replace("luma-entry", self.get_name()).encode())
        self.set_opacity(max(0.25, m.alpha / 255))
        self.fit_height()
        self.canvas.layer.queue_resize()

    def position(self, rect):
        k = self.canvas.scale
        x, y = (round(v * k) for v in self.mark.points[0])
        w, h = (
            self.mark.layout
            if k == 1 and self.mark.layout
            else layout_for(self.mark, k)
        ).get_pixel_size()
        rect.x, rect.y = x - 4, y - 4
        rect.width = min(round(self.mark.wrap * k), max(42, w + 4)) + 9
        rect.height = max(h + 10, self.get_preferred_height_for_width(rect.width)[0])
        return True
