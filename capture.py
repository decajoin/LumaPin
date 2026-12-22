import os
import secrets
from gi.repository import Gio, GLib
from PIL import Image

V = GLib.Variant
HOST = "org.freedesktop.portal.Desktop"
ROOT = "/org/freedesktop/portal/desktop"


class Snapshot:
    def __init__(self, ready, failed):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.ready, self.failed = ready, failed
        self.watch = None

    def close(self):
        if self.watch:
            self.bus.signal_unsubscribe(self.watch)
            self.watch = None

    def request(self, method, signature, args, options, callback, interface):
        token = "luma" + secrets.token_hex(8)
        options["handle_token"] = V("s", token)
        path = (
            ROOT
            + "/request/"
            + self.bus.get_unique_name()[1:].replace(".", "_")
            + "/"
            + token
        )

        def response(bus, sender, obj, iface, name, params):
            bus.signal_unsubscribe(self.watch)
            self.watch = None
            code, result = params.unpack()
            try:
                if code:
                    self.failed("已取消截图" if code == 1 else "系统拒绝了截图请求")
                else:
                    callback(result)
            except Exception as exc:
                self.failed(str(exc))

        self.watch = self.bus.signal_subscribe(
            HOST,
            "org.freedesktop.portal.Request",
            "Response",
            path,
            None,
            Gio.DBusSignalFlags.NONE,
            response,
        )
        try:
            self.bus.call_sync(
                HOST,
                ROOT,
                interface,
                method,
                V("(" + signature + "a{sv})", args + (options,)),
                None,
                0,
                5000,
                None,
            )
        except Exception as exc:
            self.failed(str(exc))

    def start(self):
        import time

        self.started = time.time()
        self.request(
            "Screenshot",
            "s",
            ("",),
            {"interactive": V("b", False)},
            self.load,
            "org.freedesktop.portal.Screenshot",
        )
        return False

    def load(self, result):
        file = Gio.File.new_for_uri(result["uri"])
        path = file.get_path()
        if not path:
            raise ValueError("截图接口未返回本地文件")
        try:
            with Image.open(path) as source:
                frame = source.convert("RGB")
        finally:
            # The portal creates a fresh PNG even for clipboard-only requests.
            if (
                path.lower().endswith(".png")
                and os.stat(path).st_ctime >= self.started - 0.01
            ):
                os.unlink(path)
        self.ready(frame)
