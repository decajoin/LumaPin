"""Install/remove only LumaPin's GNOME custom shortcut."""

from gi.repository import Gio
from pathlib import Path
import sys

schema = "org.gnome.settings-daemon.plugins.media-keys"
settings = Gio.Settings.new(schema)
key = "custom-keybindings"
path = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/lumapin-shot/"
paths = settings.get_strv(key)


def entry(p):
    return Gio.Settings.new_with_path(schema + ".custom-keybinding", p)


binding = "<Control><Alt>2"
target = entry(path)
if "--remove" in sys.argv:
    settings.set_strv(key, [p for p in paths if p != path])
    for name in ("name", "command", "binding"):
        target.reset(name)
else:
    for p in paths:
        if p != path and entry(p).get_string("binding") in (
            binding,
            "<Alt><Control>2",
            "<Ctrl><Alt>2",
        ):
            sys.exit("Ctrl+Alt+2 已被占用，未修改快捷键")
    target.set_string("name", "LumaPin 快速截图")
    target.set_string(
        "command",
        f'/usr/bin/python3 "{Path(__file__).resolve().with_name("native.py")}"',
    )
    target.set_string("binding", binding)
    if path not in paths:
        settings.set_strv(key, [*paths, path])
Gio.Settings.sync()
