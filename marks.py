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
            if self.tool == "文字" and self.layout is not None:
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
        if t == "文字" and m.layout is not None:
            from inline_text import draw_text

            return draw_text(out, m)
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
            tile = Image.new("RGB", tile.size, "#151922")
        elif t == "马赛克":
            tile = tile.resize(
                tuple(max(1, i // (w * 3)) for i in tile.size), Image.Resampling.BOX
            ).resize(tile.size, 0)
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
    """Find exact non-overlapping RGB repeats. Skip uniform or tiny samples."""
    import numpy as np

    x, y, r, b = m.bounds()
    w, h = r - x + 1, b - y + 1
    if min(w, h) < 5:
        return [m]
    a = np.asarray(base)
    sample = a[y : b + 1, x : r + 1]
    if sample.size == 0 or sample.shape[:2] != (h, w):
        return [m]
    gray = sample.astype(np.int16).sum(axis=2)
    if gray.max() - gray.min() < 25:
        return [m]
    candidates = np.ones((base.height - h + 1, base.width - w + 1), bool)
    for index in [gray.argmin(), gray.argmax(), w * h // 2, 0, w * h - 1]:
        j, i = divmod(int(index), w)
        for k in range(3):
            candidates &= (
                a[j : j + candidates.shape[0], i : i + candidates.shape[1], k]
                == sample[j, i, k]
            )
    if candidates.sum() > 5000:
        return [m]
    found = [m]
    for j, i in zip(*np.nonzero(candidates)):
        i, j = int(i), int(j)
        if any(
            abs(i - other.bounds()[0]) < w and abs(j - other.bounds()[1]) < h
            for other in found
        ):
            continue
        if np.array_equal(sample, a[j : j + h, i : i + w]):
            found.append(m.move(i - x, j - y))
        if len(found) >= 100:
            break
    return found
