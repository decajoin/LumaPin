def detect_box(im, point):
    """Find nearby horizontal and vertical UI boundaries around a click."""
    import numpy as np

    arr = np.asarray(im.convert("RGB"), dtype=np.int16)
    h, w, _ = arr.shape
    x = max(0, min(w - 1, int(point[0])))
    y = max(0, min(h - 1, int(point[1])))

    def scan_axis(strip, pos, thresh=0.64):
        if strip.shape[0] == 0 or strip.shape[1] < 2:
            return 0, strip.shape[1]
        diffs = np.max(np.abs(np.diff(strip, axis=1)), axis=2)
        edges = (diffs >= 12).mean(axis=0)
        candidates = np.flatnonzero(edges > thresh) + 1
        left = candidates[candidates < pos - 3]
        right = candidates[candidates > pos + 3]
        return (
            int(left[-1]) if left.size else 0,
            int(right[0]) if right.size else strip.shape[1],
        )

    def border_support(l, t, r, b):
        if r - l < 12 or b - t < 12:
            return 0.0
        scores = []
        if l > 0:
            s = (np.max(np.abs(arr[t:b, l] - arr[t:b, l - 1]), axis=1) >= 12).mean()
            scores.append(float(s))
        if r < w:
            s = (np.max(np.abs(arr[t:b, r] - arr[t:b, r - 1]), axis=1) >= 12).mean()
            scores.append(float(s))
        if t > 0:
            s = (np.max(np.abs(arr[t, l:r] - arr[t - 1, l:r]), axis=1) >= 12).mean()
            scores.append(float(s))
        if b < h:
            s = (np.max(np.abs(arr[b, l:r] - arr[b - 1, l:r]), axis=1) >= 12).mean()
            scores.append(float(s))
        return min(scores) if len(scores) >= 3 else 0.0

    # Try tight-to-wide probes so small buttons/inputs aren't missed while
    # verifying 4-side edge support prevents snapping to individual glyphs.
    for half in (8, 16):
        t0, b0 = scan_axis(
            arr[:, max(0, x - half) : min(w, x + half + 1)].transpose(1, 0, 2), y
        )
        y1 = max(t0 + 2, y - half)
        y2 = min(b0 - 2, y + half + 1)
        if y2 <= y1:
            y1, y2 = max(0, y - half), min(h, y + half + 1)
        l0, r0 = scan_axis(arr[y1:y2, :], x)
        if (r0 - l0 < w or b0 - t0 < h) and border_support(l0, t0, r0, b0) >= 0.62:
            return (l0, t0, r0, b0)

    # Standard fallback for larger containers / partial borders.
    l, r = scan_axis(arr[max(0, y - 28) : min(h, y + 29), :], x)
    t, b = scan_axis(
        arr[:, max(0, x - 28) : min(w, x + 29)].transpose(1, 0, 2), y
    )
    return (l, t, r, b)
