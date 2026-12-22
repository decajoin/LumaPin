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


def draw_text(out, mark):
    import cairo

    x, y = mark.points[0]
    l, t, r, b = mark.bounds()
    l, t, r, b = max(0, l), max(0, t), min(r, out.width), min(b, out.height)
    if r <= l or b <= t:
        return
    tile = cairo.ImageSurface(cairo.FORMAT_ARGB32, r - l, b - t)
    cr = cairo.Context(tile)
    cr.translate(x - l, y - t)
    cr.set_source_rgb(*(v / 255 for v in ImageColor.getrgb(mark.color)))
    if mark.style == "底色":
        cr.paint()
        cr.set_source_rgb(1, 1, 1)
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
        "RGBa", (r - l, b - t), tile.get_data(), "raw", "BGRa"
    ).convert("RGBA")
    mask = layer.getchannel("A")
    if mark.alpha < 255:
        mask = mask.point(lambda a: a * mark.alpha / 255)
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
