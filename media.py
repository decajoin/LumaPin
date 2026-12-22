def detect_box(im, point):
    """Find nearby horizontal and vertical boundaries around a click."""
    import numpy as np

    def bounds(image, x):
        stripe = np.asarray(image.convert("L"), dtype=np.int16)
        edges = (np.abs(np.diff(stripe, axis=1)) >= 10).mean(axis=0)
        candidates = np.flatnonzero(edges > 0.64) + 1
        left = candidates[candidates < x - 3]
        right = candidates[candidates > x + 3]
        return int(left[-1]) if left.size else 0, (
            int(right[0]) if right.size else stripe.shape[1]
        )

    x, y = point
    from PIL import Image

    rows = im.crop((0, max(0, y - 28), im.width, min(im.height, y + 29)))
    columns = im.crop((max(0, x - 28), 0, min(im.width, x + 29), im.height))
    l, r = bounds(rows, x)
    t, b = bounds(columns.transpose(Image.Transpose.TRANSPOSE), y)
    return (l, t, r, b)
