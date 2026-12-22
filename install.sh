#!/bin/bash
set -eu
cd "$(dirname "$0")"
target="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$target"
chmod +x lumapin.py native.py
cat > "$target/lumapin.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LumaPin
Comment=截图、标注与贴图
Exec=/usr/bin/python3 "$PWD/lumapin.py"
Icon=$PWD/lumapin.svg
Terminal=false
Categories=Graphics;
Actions=Shot;Pin;Edit;
StartupWMClass=Lumapin

[Desktop Action Shot]
Name=截图
Exec=/usr/bin/python3 "$PWD/native.py"

[Desktop Action Pin]
Name=贴图
Exec=/usr/bin/python3 "$PWD/lumapin.py" pin

[Desktop Action Edit]
Name=选择图片进行标注
Exec=/usr/bin/python3 "$PWD/lumapin.py" edit
EOF
