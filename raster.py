"""GTK image presentation. All GTK operations run on the main thread."""

import sys
import threading
from gi.repository import Gtk, GLib
from PIL import Image
from actions import has_cairo


def surface(image):
    import cairo

    raw = "BGRX" if sys.byteorder == "little" else "XRGB"
    data = bytearray(image.tobytes("raw", raw))
    return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_RGB24, *image.size)


def paint_surface(cr, source, size, exact=False):
    import cairo

    cr.save()
    cr.scale(size[0] / source.get_width(), size[1] / source.get_height())
    cr.set_source_surface(source, 0, 0)
    pattern = cr.get_source()
    pattern.set_extend(cairo.EXTEND_PAD)
    pattern.set_filter(cairo.FILTER_NEAREST if exact else cairo.FILTER_BILINEAR)
    cr.paint()
    cr.restore()


class Raster:
    """One cached source, one settled preview, at most one resize in flight."""

    def __init__(self, pix):
        self.pix = pix
        self.fast = has_cairo()
        self.widget = Gtk.DrawingArea() if self.fast else Gtk.Image()
        self.image = self.source = self.sharp = self.overlay = None
        self.size = None
        self.serial = self.timer = 0
        self.running = self.closed = False
        if self.fast:
            self.widget.set_has_window(False)
            self.widget.connect("draw", self.draw)
            self.widget.connect("notify::scale-factor", self.scale_changed)
        self.widget.connect("destroy", self.close)

    def close(self, *_):
        self.closed = True
        self.cancel()
        self.image = self.source = self.sharp = self.overlay = None

    def cancel(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.serial += 1

    def scale_changed(self, *_):
        if self.image is not None:
            self.set(self.image, self.size, True)

    def set(self, image, size, force=False):
        if self.closed:
            return
        if image is self.image and size == self.size and not force:
            self.widget.queue_draw()
            return
        self.cancel()
        self.sharp = None
        if not self.fast:
            self.widget.set_from_pixbuf(
                self.pix(
                    image
                    if size == image.size
                    else image.resize(size, Image.Resampling.LANCZOS)
                )
            )
        else:
            if image is not self.image:
                self.source = surface(image)
            if self.size != size:
                self.widget.set_size_request(*size)
            density = self.widget.get_scale_factor()
            target = tuple(n * density for n in size)
            if image.size not in (size, target) and target[0] * target[1] <= 16000000:
                self.timer = GLib.timeout_add(105, self.refine, target)
            self.widget.queue_draw()
        self.size = size
        self.image = image

    def refine(self, target):
        if self.running:
            return True
        self.timer = 0
        self.running = True
        version, image = self.serial, self.image

        def work():
            result = None
            try:
                resized = image.resize(target, Image.Resampling.LANCZOS)
                if version == self.serial:
                    result = surface(resized)
            finally:
                GLib.idle_add(self.complete, version, result)

        threading.Thread(target=work, daemon=True).start()
        return False

    def complete(self, version, result):
        self.running = False
        if not self.closed and version == self.serial and result is not None:
            self.sharp = result
            self.widget.queue_draw()
        return False

    def draw(self, widget, cr):
        if self.source is None:
            return False
        paint_surface(
            cr,
            self.sharp or self.source,
            self.size,
            self.size == self.image.size or self.sharp is not None,
        )
        if self.overlay:
            self.overlay(cr)
        return True
