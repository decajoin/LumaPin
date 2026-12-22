#!/bin/bash
set -eu
cd "$(dirname "$0")"
uuid=lumapin@local
target="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/$uuid"
if [[ "$(gnome-shell --version)" != "GNOME Shell 50."* ]]; then
    echo "此扩展仅在 GNOME Shell 50 验证过"
    exit 1
fi
mkdir -p "$target"
cp shell/metadata.json shell/extension.js "$target/"
/usr/bin/python3 - "$target" <<'PY'
import json,sys
from pathlib import Path
from gi.repository import Gio
folder=Path(sys.argv[1])
js=folder/'extension.js'
js.write_text(js.read_text().replace("GLib.build_filenamev([GLib.get_home_dir(), 'LumaPin', 'lumapin.py'])",json.dumps(str(Path.cwd()/'lumapin.py'))))
settings=Gio.Settings.new("org.gnome.shell")
uuid="lumapin@local"
disabled=settings.get_strv("disabled-extensions")
if uuid in disabled:
    settings.set_strv("disabled-extensions",[i for i in disabled if i!=uuid])
enabled=settings.get_strv("enabled-extensions")
if uuid not in enabled:
    settings.set_strv("enabled-extensions",[*enabled,uuid])
Gio.Settings.sync()
PY
/usr/bin/python3 shortcut.py
