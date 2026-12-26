"""Editable operations in original image pixel coordinates."""

from dataclasses import dataclass, replace
from functools import lru_cache, cached_property
import math
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageColor

DEFAULT_FONT = "Noto Sans CJK SC"

TOOLS = {
    "选择": (),
    "箭头": ("实心", "开放", "双向", "尺寸"),
    "矩形": ("描边", "填充", "圆角", "虚线"),
    "椭圆": ("描边", "填充"),
    "直线": ("实线", "虚线", "尺寸"),
    "折线": ("实线", "虚线", "箭头"),
    "画笔": (),
    "荧光笔": ("笔刷", "矩形"),
    "文字": ("常规", "粗体", "白边", "底色"),
    "序号": ("数字", "字母", "方形"),
    "马赛克": ("矩形", "笔刷", "相同区域", "实色遮挡"),
    "模糊": ("矩形", "笔刷"),
    "聚光灯": ("矩形", "椭圆"),
    "放大镜": ("2×", "3×", "4×"),
    "水印": ("单个", "平铺"),
    "橡皮擦": ("笔刷", "矩形"),
}


@lru_cache(maxsize=32)
def font(size, bold=False):
    return ImageFont.truetype(
        "/usr/share/fonts/opentype/noto/NotoSansCJK-"
        + ("Bold" if bold else "Regular")
        + ".ttc",
        size,
        index=2,
    )


@dataclass(frozen=True)
class Mark:
    tool: str
    points: tuple
    color: str = "#ed394a"
    width: int = 4
    style: str = ""
    text: str = ""
    alpha: int = 255
    wrap: int = 0
    family: str = DEFAULT_FONT

    @cached_property
    def layout(self):
        from inline_text import layout_for, has_cairo

        return layout_for(self) if has_cairo() else None

    def bounds(self):
        return self._bounds

    @cached_property
    def _bounds(self):
        xs, ys = zip(*self.points)
        x, y, u, v = min(xs), min(ys), max(xs), max(ys)
        if self.tool in ("文字", "水印"):
            if self.layout is not None:
                w, h = self.layout.get_pixel_size()
                pad = max(4, self.width // 14 + 1)
                return x - pad, y - pad, x + w + pad, y + h + pad
            f = font(self.width, self.style == "粗体")
            a, b, c, d = ImageDraw.Draw(Image.new("L", (1, 1))).multiline_textbbox(
                (x, y),
                self.text,
                font=f,
                anchor="lt" if "\n" not in self.text else None,
            )
            return x - 4, y - 4, c + 5, d + 5
        if self.tool == "序号":
            r = self.width * 4
            return x - r, y - r, x + r, y + r
        return x, y, u, v

    def move(self, dx, dy):
        return replace(self, points=tuple((x + dx, y + dy) for x, y in self.points))


def _cairo_available():
    from actions import has_cairo

    return has_cairo()


def _cairo_rounded_rect(cr, x, y, w, h, r):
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


def _cairo_composite(out, bounds, alpha, draw_fn):
    import cairo

    l, t, r, b = bounds
    l, t, r, b = max(0, int(l)), max(0, int(t)), min(out.width, int(r)), min(out.height, int(b))
    if r <= l or b <= t:
        return
    bw, bh = r - l, b - t
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, bw, bh)
    cr = cairo.Context(surf)
    cr.set_antialias(cairo.ANTIALIAS_BEST)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.translate(-l, -t)
    draw_fn(cr)
    surf.flush()
    layer = Image.frombytes("RGBa", (bw, bh), surf.get_data(), "raw", "BGRa").convert("RGBA")
    mask = layer.getchannel("A")
    if alpha < 255:
        mask = mask.point(lambda a: round(a * alpha / 255))
    out.paste(layer, (l, t), mask)


def _cairo_pango_text(cr, text, family, size, bold=False):
    import gi

    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo

    layout = PangoCairo.create_layout(cr)
    desc = Pango.FontDescription()
    desc.set_family(family)
    desc.set_absolute_size(max(1, size) * Pango.SCALE)
    if bold:
        desc.set_weight(Pango.Weight.BOLD)
    layout.set_font_description(desc)
    layout.set_text(text, -1)
    return layout


def _cairo_paint_vector(out, m, number):
    """Anti-aliased Cairo renderer for vector shapes, badges, and dimension labels."""
    import cairo
    import gi

    gi.require_version("PangoCairo", "1.0")
    from gi.repository import PangoCairo

    t, p, w, s = m.tool, m.points, m.width, m.style
    x, y = p[0]
    u, v = p[-1]
    l, top, r, bot = m.bounds()
    rgb = tuple(c / 255.0 for c in ImageColor.getrgb(m.color))

    if t in ("矩形", "椭圆"):
        pad = max(4, w + 4)
        bounds = (l - pad, top - pad, r + pad + 1, bot + pad + 1)

        def draw(cr):
            cr.set_source_rgb(*rgb)
            cr.set_line_width(w)
            bw, bh = max(1, r - l), max(1, bot - top)
            if t == "椭圆":
                cx, cy = (l + r) / 2.0, (top + bot) / 2.0
                rx, ry = max(0.5, bw / 2.0), max(0.5, bh / 2.0)
                cr.save()
                cr.translate(cx, cy)
                cr.scale(rx, ry)
                cr.arc(0, 0, 1.0, 0, 2 * math.pi)
                cr.restore()
                if s == "填充":
                    cr.fill_preserve()
                cr.stroke()
            else:
                if s == "虚线":
                    cr.set_dash([max(4.0, w * 3.5), max(3.0, w * 2.2)])
                    cr.set_line_cap(cairo.LINE_CAP_BUTT)
                rad = w * 3 if s == "圆角" else 0
                _cairo_rounded_rect(cr, l + 0.5, top + 0.5, bw, bh, rad)
                if s == "填充":
                    cr.fill_preserve()
                cr.stroke()

        _cairo_composite(out, bounds, m.alpha, draw)
        return True

    if t in ("直线", "箭头", "折线", "画笔"):
        has_head = t == "箭头" or s == "箭头"
        two_way = has_head and s in ("双向", "尺寸")
        pad = max(6 * w + 4, 24) if (has_head or s == "尺寸") else max(4, w + 4)
        if s == "尺寸":
            bounds = (0, 0, out.width, out.height)
        else:
            bounds = (l - pad, top - pad, r + pad + 1, bot + pad + 1)

        def head_geom(a, b):
            dist = math.dist(a, b)
            angle = math.atan2(b[1] - a[1], b[0] - a[0])
            length = min(max(w * 4.5, 10.0), dist * 0.6)
            return angle, length

        def draw_head(cr, a, b):
            if math.dist(a, b) < 1e-3:
                return
            angle, length = head_geom(a, b)
            spread = 0.44 if s != "开放" else 0.50
            left = (b[0] - length * math.cos(angle - spread), b[1] - length * math.sin(angle - spread))
            right = (b[0] - length * math.cos(angle + spread), b[1] - length * math.sin(angle + spread))
            if s == "开放":
                cr.set_dash([])
                cr.set_line_width(w)
                cr.move_to(*left)
                cr.line_to(*b)
                cr.line_to(*right)
                cr.stroke()
            else:
                # Subtle PixPin-style notched arrowhead for crisp directionality.
                notch = (
                    b[0] - length * 0.78 * math.cos(angle),
                    b[1] - length * 0.78 * math.sin(angle),
                )
                cr.move_to(*b)
                cr.line_to(*left)
                cr.line_to(*notch)
                cr.line_to(*right)
                cr.close_path()
                cr.fill()

        def draw(cr):
            cr.set_source_rgb(*rgb)
            cr.set_line_width(w)
            if t == "画笔" and len(p) <= 2 and p[0] == p[-1]:
                cr.arc(x, y, max(0.5, w / 2.0), 0, 2 * math.pi)
                cr.fill()
                return
            pts = [tuple(map(float, pt)) for pt in p]
            # Shorten shaft into filled arrowhead so thick strokes never poke past the tip.
            if has_head and s != "开放" and len(pts) >= 2:
                if math.dist(pts[-2], pts[-1]) > 1:
                    ang, ln = head_geom(pts[-2], pts[-1])
                    back = ln * 0.68
                    pts[-1] = (pts[-1][0] - back * math.cos(ang), pts[-1][1] - back * math.sin(ang))
                if two_way and math.dist(pts[1], pts[0]) > 1:
                    ang, ln = head_geom(pts[1], pts[0])
                    back = ln * 0.68
                    pts[0] = (pts[0][0] - back * math.cos(ang), pts[0][1] - back * math.sin(ang))
            if s == "虚线":
                cr.set_dash([max(4.0, w * 3.5), max(3.0, w * 2.2)])
                cr.set_line_cap(cairo.LINE_CAP_BUTT)
            if len(pts) >= 2 and any(pt != pts[0] for pt in pts[1:]):
                cr.move_to(*pts[0])
                for pt in pts[1:]:
                    cr.line_to(*pt)
                cr.stroke()
            if has_head and len(p) >= 2:
                draw_head(cr, p[-2], p[-1])
                if two_way:
                    draw_head(cr, p[1], p[0])
            if s == "尺寸":
                label = f"{round(math.dist(p[0], p[-1]))} px"
                layout = _cairo_pango_text(cr, label, DEFAULT_FONT, max(12, w * 4), bold=True)
                tw, th = layout.get_pixel_size()
                mx, my = (x + u) / 2.0 - tw / 2.0, (y + v) / 2.0 - th / 2.0
                cr.save()
                cr.translate(mx, my)
                PangoCairo.layout_path(cr, layout)
                cr.set_source_rgb(1, 1, 1)
                cr.set_line_width(4)
                cr.stroke_preserve()
                cr.set_source_rgb(*rgb)
                cr.fill()
                cr.restore()

        _cairo_composite(out, bounds, m.alpha, draw)
        return True

    if t == "序号":
        r_badge = w * 4
        pad = 6
        bounds = (l - pad, top - pad, r + pad + 1, bot + pad + 1)

        def draw(cr):
            # Subtle white outer ring improves contrast over both light and dark backgrounds.
            if s == "方形":
                _cairo_rounded_rect(cr, x - r_badge, y - r_badge, r_badge * 2, r_badge * 2, max(3, r_badge * 0.25))
            else:
                cr.arc(x, y, r_badge, 0, 2 * math.pi)
            cr.set_source_rgb(*rgb)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 0.85)
            cr.set_line_width(max(1.5, min(3.0, w * 0.35)))
            cr.stroke()
            value = chr(65 + (number - 1) % 26) if s == "字母" else str(number)
            fsize = max(8, round(r_badge * (0.95 if len(value) > 2 else 1.18)))
            layout = _cairo_pango_text(cr, value, DEFAULT_FONT, fsize, bold=True)
            ink, logical = layout.get_pixel_extents()
            tx = x - (ink.x + ink.width / 2.0)
            ty = y - (ink.y + ink.height / 2.0)
            cr.set_source_rgb(1, 1, 1)
            cr.translate(tx, ty)
            PangoCairo.show_layout(cr, layout)

        _cairo_composite(out, bounds, m.alpha, draw)
        return True

    return False


def segments(draw, points, color, width, dashed=False):
    if not dashed:
        draw.line(points, color, width, joint="curve")
        return
    for (x, y), (u, v) in zip(points, points[1:]):
        length = max(1, math.hypot(u - x, v - y))
        for i in range(0, math.ceil(length), 6 * width):
            draw.line(
                [
                    (x + (u - x) * t / length, y + (v - y) * t / length)
                    for t in (i, min(length, i + 4 * width))
                ],
                color,
                width,
            )


def paint(out, base, m, number):
    t, p, w, s = m.tool, m.points, m.width, m.style
    x, y = p[0]
    u, v = p[-1]
    box = m.bounds()
    c = (*ImageColor.getrgb(m.color), m.alpha)
    if t in ("矩形", "椭圆", "直线", "箭头", "折线", "画笔", "序号") and _cairo_available():
        if _cairo_paint_vector(out, m, number):
            return
    d = ImageDraw.Draw(out, "RGBA")
    if t in ("矩形", "椭圆"):
        if s == "虚线":
            segments(d, [(x, y), (u, y), (u, v), (x, v), (x, y)], c, w, True)
        elif t == "椭圆":
            d.ellipse(box, fill=c if s == "填充" else None, outline=c, width=w)
        else:
            d.rounded_rectangle(
                box,
                radius=w * 3 if s == "圆角" else 0,
                fill=c if s == "填充" else None,
                outline=c,
                width=w,
            )
    elif t in ("直线", "箭头", "折线", "画笔"):
        segments(d, p, c, w, s == "虚线")
        if t == "画笔" and (x, y) == (u, v):
            r = w / 2
            d.ellipse((x - r, y - r, x + r, y + r), c)
        if t == "箭头" or s == "箭头":

            def head(a, b):
                angle = math.atan2(b[1] - a[1], b[0] - a[0])
                length = min(w * 5, math.dist(a, b) * 0.6)
                left, right = [
                    (b[0] - length * math.cos(k), b[1] - length * math.sin(k))
                    for k in (angle - 0.48, angle + 0.48)
                ]
                if s == "开放":
                    d.line([left, b, right], c, w)
                else:
                    d.polygon([left, b, right], c)

            head(p[-2], p[-1])
            if s in ("双向", "尺寸"):
                head(p[1], p[0])
        if s == "尺寸":
            d.text(
                ((x + u) // 2, (y + v) // 2),
                f"{round(math.dist(p[0],p[-1]))} px",
                c,
                font(max(11, w * 4), True),
                anchor="mm",
                stroke_width=2,
                stroke_fill="white",
            )
    elif t == "序号":
        (d.rectangle if s == "方形" else d.ellipse)(box, c)
        value = chr(65 + (number - 1) % 26) if s == "字母" else str(number)
        d.text(
            (x, y),
            value,
            "white",
            font(max(1, w * (4 if len(value) > 2 else 5)), True),
            anchor="mm",
        )
    elif t in ("文字", "水印"):
        if m.layout is not None:
            if t == "文字" or s != "平铺":
                from inline_text import draw_text

                return draw_text(out, m)
            import gi

            gi.require_version("PangoCairo", "1.0")
            from gi.repository import PangoCairo

            tw, th = m.layout.get_pixel_size()
            step_x = max(80, tw + w * 3)
            step_y = max(56, th + w * 4)
            rgb = tuple(ch / 255.0 for ch in ImageColor.getrgb(m.color))

            def draw_tiled(cr):
                cr.set_source_rgb(*rgb)
                angle = -0.35  # ~ -20 deg subtle diagonal watermark
                diag = int(math.hypot(out.width, out.height))
                cr.translate(out.width / 2.0, out.height / 2.0)
                cr.rotate(angle)
                for j in range(-diag, diag, step_y):
                    for i in range(-diag, diag, step_x):
                        cr.save()
                        cr.translate(i, j)
                        PangoCairo.show_layout(cr, m.layout)
                        cr.restore()

            _cairo_composite(out, (0, 0, out.width, out.height), m.alpha, draw_tiled)
            return
        f = font(w, s == "粗体")
        if s == "平铺":
            for j in range(y % max(50, 5 * w) - 5 * w, out.height, max(50, 5 * w)):
                step = max(80, box[2] - x + w * 3)
                for i in range(x % step - step, out.width, step):
                    d.multiline_text((i, j), m.text, c, f)
        else:
            if s == "底色":
                d.rounded_rectangle(box, 5, c)
            d.multiline_text(
                (x, y),
                m.text,
                "white" if s == "底色" else c,
                f,
                anchor="lt" if "\n" not in m.text else None,
                stroke_width=max(1, w // 14) if s == "白边" else 0,
                stroke_fill="white",
            )
    elif t == "聚光灯":
        shade = Image.new("L", out.size, round(m.alpha * 0.65))
        if _cairo_available():
            import cairo

            surf = cairo.ImageSurface(cairo.FORMAT_A8, *out.size)
            cr = cairo.Context(surf)
            cr.set_antialias(cairo.ANTIALIAS_BEST)
            cr.set_source_rgba(0, 0, 0, round(m.alpha * 0.65) / 255.0)
            cr.paint()
            cr.set_operator(cairo.OPERATOR_CLEAR)
            bl, bt, br, bb = box
            if s == "椭圆":
                cx, cy = (bl + br) / 2.0, (bt + bb) / 2.0
                rx, ry = max(0.5, (br - bl) / 2.0), max(0.5, (bb - bt) / 2.0)
                cr.save()
                cr.translate(cx, cy)
                cr.scale(rx, ry)
                cr.arc(0, 0, 1.0, 0, 2 * math.pi)
                cr.restore()
            else:
                cr.rectangle(bl, bt, max(0, br - bl), max(0, bb - bt))
            cr.fill()
            surf.flush()
            stride = surf.get_stride()
            shade = Image.frombytes("L", out.size, bytes(surf.get_data()), "raw", "L", stride)
        else:
            shape = ImageDraw.Draw(shade)
            (shape.ellipse if s == "椭圆" else shape.rectangle)(box, 0)
        out.paste("black", (0, 0, *out.size), shade)
    elif t == "放大镜":
        l, h, r, b = box
        l, h, r, b = max(0, l), max(0, h), min(out.width, r), min(out.height, b)
        if r <= l or b <= h:
            return
        factor = int(s[0])
        cx, cy = (l + r) / 2, (h + b) / 2
        rx, ry = (r - l) / (2 * factor), (b - h) / (2 * factor)
        tile = out.resize(
            (r - l, b - h),
            Image.Resampling.BICUBIC,
            box=(cx - rx, cy - ry, cx + rx, cy + ry),
        )
        if _cairo_available():
            import cairo

            tw, th = tile.size
            surf = cairo.ImageSurface(cairo.FORMAT_A8, tw, th)
            cr = cairo.Context(surf)
            cr.set_antialias(cairo.ANTIALIAS_BEST)
            cr.translate(tw / 2.0, th / 2.0)
            cr.scale(max(0.5, tw / 2.0), max(0.5, th / 2.0))
            cr.arc(0, 0, 1.0, 0, 2 * math.pi)
            cr.set_source_rgba(0, 0, 0, 1.0)
            cr.fill()
            surf.flush()
            mask = Image.frombytes("L", (tw, th), bytes(surf.get_data()), "raw", "L", surf.get_stride())
            out.paste(tile, (l, h), mask)
            rgb = tuple(ch / 255.0 for ch in ImageColor.getrgb(m.color))
            pad = max(6, w + 4)

            def draw_ring(cr):
                cx0, cy0 = (l + r) / 2.0, (h + b) / 2.0
                rx0, ry0 = max(0.5, (r - l) / 2.0), max(0.5, (b - h) / 2.0)
                cr.save()
                cr.translate(cx0, cy0)
                cr.scale(rx0, ry0)
                cr.arc(0, 0, 1.0, 0, 2 * math.pi)
                cr.restore()
                cr.set_source_rgba(1, 1, 1, 0.9)
                cr.set_line_width(w + 2.5)
                cr.stroke_preserve()
                cr.set_source_rgb(*rgb)
                cr.set_line_width(w)
                cr.stroke()

            _cairo_composite(out, (l - pad, h - pad, r + pad + 1, b + pad + 1), 255, draw_ring)
        else:
            mask = Image.new("L", tile.size)
            ImageDraw.Draw(mask).ellipse((0, 0, r - l - 1, b - h - 1), 255)
            out.paste(tile, (l, h), mask)
            d.ellipse(box, outline=c, width=w)
    elif t in ("荧光笔", "马赛克", "模糊", "橡皮擦"):
        brush = s == "笔刷"
        radius = w * 2 if brush else 0
        a, b, r, h = box
        area = (
            max(0, a - radius),
            max(0, b - radius),
            min(out.width, r + radius + 1),
            min(out.height, h + radius + 1),
        )
        if area[2] <= area[0] or area[3] <= area[1]:
            return
        tile = out.crop(area)
        mask = Image.new("L", tile.size, 0 if brush else 255)
        if brush:
            pen = ImageDraw.Draw(mask)
            path = [(i - area[0], j - area[1]) for i, j in p]
            pen.line(path, 255, radius * 2, joint="curve")
            for i, j in (path[0], path[-1]):
                pen.ellipse((i - radius, j - radius, i + radius, j + radius), 255)
        if t == "荧光笔":
            tile = Image.new("RGB", tile.size, m.color)
            mask = mask.point(lambda a: round(a * m.alpha / 255))
        elif t == "马赛克" and s == "实色遮挡":
            tile = Image.new("RGB", tile.size, m.color)
        elif t == "马赛克":
            block = max(2, w * 3)
            small = tuple(max(1, (i + block - 1) // block) for i in tile.size)
            if small == tile.size and max(tile.size) > 1:
                small = tuple(max(1, i // 2) for i in tile.size)
            tile = tile.resize(small, Image.Resampling.BOX).resize(
                tile.size, Image.Resampling.NEAREST
            )
        elif t == "模糊":
            tile = tile.filter(ImageFilter.GaussianBlur(w))
        else:
            tile = base.crop(area)
        out.paste(tile, area, mask)


def render(base, marks, *, composite=None, start=0):
    # The previous composite can be reused only when its marks are unchanged.
    # Always copy since a background preview may still be reading that image.
    out = (base if composite is None else composite).copy()
    n = sum(m.tool == "序号" for m in marks[:start])
    for m in marks[start:]:
        n += m.tool == "序号"
        paint(out, base, m, n)
    return out


def repeats(base, m):
    """Find matching non-overlapping regions (supports minor AA/compression diffs)."""
    import numpy as np

    x, y, r, b = m.bounds()
    w, h = r - x + 1, b - y + 1
    if min(w, h) < 5:
        return [m]
    a = np.asarray(base, dtype=np.int16)
    sample = a[y : b + 1, x : r + 1]
    if sample.size == 0 or sample.shape[:2] != (h, w):
        return [m]
    gray = sample.sum(axis=2)
    if gray.max() - gray.min() < 25:
        return [m]

    # Pick discriminative probe pixels (darkest, brightest, center, and quadrants).
    flat_probes = [
        int(gray.argmin()),
        int(gray.argmax()),
        (h // 2) * w + (w // 2),
        (h // 4) * w + (w // 4),
        (3 * h // 4) * w + (3 * w // 4),
        0,
        w * h - 1,
    ]
    probe_tol = 18
    ch_h = base.height - h + 1
    ch_w = base.width - w + 1
    candidates = np.ones((ch_h, ch_w), dtype=bool)
    for index in dict.fromkeys(flat_probes):
        j, i = divmod(index, w)
        diff = np.abs(a[j : j + ch_h, i : i + ch_w, :] - sample[j, i, :])
        candidates &= diff.max(axis=2) <= probe_tol
        if not candidates.any():
            return [m]

    if candidates.sum() > 8000:
        # Too many loose candidates: tighten to exact probe match.
        candidates = np.ones((ch_h, ch_w), dtype=bool)
        for index in dict.fromkeys(flat_probes):
            j, i = divmod(index, w)
            for k in range(3):
                candidates &= a[j : j + ch_h, i : i + ch_w, k] == sample[j, i, k]
        if candidates.sum() > 5000:
            return [m]

    scored = []
    for j, i in zip(*np.nonzero(candidates)):
        i, j = int(i), int(j)
        if i == x and j == y:
            continue
        patch = a[j : j + h, i : i + w]
        abs_diff = np.abs(patch - sample)
        mae = float(abs_diff.mean())
        if mae <= 7.5 and float(np.percentile(abs_diff, 95)) <= 24.0:
            scored.append((mae, i, j))

    # Prefer highest-similarity (exact) matches first before non-overlap suppression.
    scored.sort(key=lambda item: item[0])
    found = [m]
    for _, i, j in scored:
        if any(
            abs(i - other.bounds()[0]) < w and abs(j - other.bounds()[1]) < h
            for other in found
        ):
            continue
        found.append(m.move(i - x, j - y))
        if len(found) >= 100:
            break
    return found
