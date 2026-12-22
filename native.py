#!/usr/bin/python3
"""Open the enhanced GNOME screenshot panel without loading the editor."""

import os
import secrets
import sys
from pathlib import Path
from gi.repository import Gio, GLib

ROOT = Path(__file__).resolve().parent
HOST = "org.freedesktop.portal.Desktop"
BASE = "/org/freedesktop/portal/desktop"
bus = Gio.bus_get_sync(Gio.BusType.SESSION)
loop = GLib.MainLoop()


def run_app(*args):
    os.execv(sys.executable, [sys.executable, str(ROOT / "lumapin.py"), *args])


def response(bus, sender, obj, iface, name, params):
    code, result = params.unpack()
    if not code and result.get("uri"):
        file = Gio.File.new_for_uri(result["uri"])
        if file.get_path():
            run_app("native-result", file.get_path())
    loop.quit()


def open_ui():
    try:
        bus.call_sync(
            "org.gnome.Shell",
            "/org/gnome/Shell/Extensions/LumaPin",
            "org.gnome.Shell.Extensions.LumaPin",
            "Open",
            None,
            None,
            0,
            1500,
            None,
        )
        return
    except GLib.Error as error:
        if error.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.TIMED_OUT):
            return
    token = "lumapin" + secrets.token_hex(8)
    path = (
        BASE + "/request/" + bus.get_unique_name()[1:].replace(".", "_") + "/" + token
    )
    bus.signal_subscribe(
        HOST, "org.freedesktop.portal.Request", "Response", path, None, 0, response
    )
    opts = {
        "interactive": GLib.Variant("b", True),
        "handle_token": GLib.Variant("s", token),
    }
    try:
        bus.call_sync(
            HOST,
            BASE,
            "org.freedesktop.portal.Screenshot",
            "Screenshot",
            GLib.Variant("(sa{sv})", ("", opts)),
            None,
            0,
            5000,
            None,
        )
    except GLib.Error:
        run_app("shot")
    loop.run()


if __name__ == "__main__":
    open_ui()
