"""Canvas interaction geometry in source pixels."""

import math
from dataclasses import replace


def brush(m):
    return m.tool == "画笔" or m.style == "笔刷"


def nodes(m):
    return m.tool in ("箭头", "直线", "折线") or (
        brush(m) and len(m.points) == 2 and m.points[0] != m.points[1]
    )


def handles(m):
    if nodes(m):
        return dict(enumerate(m.points))
    x, y, r, b = m.bounds()
    if brush(m) and (x, y) == (r, b):
        return {}
    if m.tool in ("文字", "序号", "水印"):
        return {"se": (r, b)}
    return {
        "nw": (x, y),
        "ne": (r, y),
        "se": (r, b),
        "sw": (x, b),
        "n": ((x + r) // 2, y),
        "s": ((x + r) // 2, b),
        "w": (x, (y + b) // 2),
        "e": (r, (y + b) // 2),
    }


def handle_at(m, pt, scale):
    points = handles(m)
    if not points:
        return None
    key = min(points, key=lambda k: math.dist(points[k], pt))
    return key if math.dist(points[key], pt) * scale <= 7 else None


def hit(m, pt, pad):
    x, y = pt
    l, t, r, b = m.bounds()
    pad += m.width * 2 if m.style == "笔刷" else m.width / 2
    if not (l - pad <= x <= r + pad and t - pad <= y <= b + pad):
        return False
    if brush(m) or nodes(m):
        for (a, c), (u, v) in zip(m.points, m.points[1:]):
            dx, dy = u - a, v - c
            k = max(
                0, min(1, ((x - a) * dx + (y - c) * dy) / max(1, dx * dx + dy * dy))
            )
            if math.hypot(x - a - k * dx, y - c - k * dy) <= pad:
                return True
        return math.dist(m.points[0], pt) <= pad
    if m.tool in ("椭圆", "放大镜") or m.style == "椭圆":
        return ((2 * x - l - r) / (r - l + 2 * pad)) ** 2 + (
            (2 * y - t - b) / (b - t + 2 * pad)
        ) ** 2 <= 1
    return True


def constrain(a, pt, size, line):
    dx, dy = pt[0] - a[0], pt[1] - a[1]
    if line:
        angle = round(math.atan2(dy, dx) * 4 / math.pi) * math.pi / 4
        sx, sy = round(math.cos(angle)), round(math.sin(angle))
        length = round(math.hypot(dx, dy) / math.hypot(sx, sy))
    else:
        sx, sy = math.copysign(1, dx), math.copysign(1, dy)
        length = min(abs(dx), abs(dy))
    for v, s, n in zip(a, (sx, sy), size):
        if s:
            length = min(length, n - 1 - v if s > 0 else v)
    return tuple(round(v + length * s) for v, s in zip(a, (sx, sy)))


def transform(m, key, delta, size, shift):
    dx, dy = delta
    if dx == dy == 0:
        return m
    l, t, r, b = m.bounds()
    if key is None:
        if shift:
            dx, dy = (dx, 0) if abs(dx) >= abs(dy) else (0, dy)

        def limit(d, lo, hi, n):
            return max(min(0, -lo), min(d, max(0, n - 1 - hi)))

        return m.move(limit(dx, l, r, size[0]), limit(dy, t, b, size[1]))
    if isinstance(key, int):
        points = list(m.points)
        p = tuple(
            max(0, min(s - 1, v + d)) for v, d, s in zip(points[key], delta, size)
        )
        if shift:
            p = constrain(points[key - 1 if key else 1], p, size, True)
        points[key] = p
        return replace(m, points=tuple(points))
    if brush(m) and (x, y) == (r, b):
        return {}
    if m.tool in ("文字", "序号", "水印"):
        factor = 1 + (dx * (r - l) + dy * (b - t)) / max(1, (r - l) ** 2 + (b - t) ** 2)
        return replace(
            m,
            width=max(1, min(48 if m.tool == "序号" else 120, round(m.width * factor))),
        )
    # Scale around the opposite handle, including reverse-drawn shapes.
    anchor = (r if "w" in key else l, b if "n" in key else t)
    tip = handles(m)[key]
    if key in ("n", "s"):
        dx = 0
    if key in ("e", "w"):
        dy = 0
    factors = []
    for a, v, d, n in zip(anchor, tip, (dx, dy), size):
        to = max(0, min(n - 1, v + d))
        factors.append(max(1 / abs(v - a), (to - a) / (v - a)) if v != a else 1)
    if shift and len(key) == 2:
        spans = (r - l, b - t)
        k = sum(f * d * d for f, d in zip(factors, spans)) / max(
            1, sum(d * d for d in spans)
        )
        for a, v, n in zip(anchor, tip, size):
            if a != v:
                k = min(k, (n - 1 - a if v > a else a) / abs(v - a))
        factors = [k, k]
    return replace(
        m,
        points=tuple(
            tuple(round(a + (v - a) * k) for a, v, k in zip(anchor, p, factors))
            for p in m.points
        ),
    )
