# 安装与维护

[项目首页](../README.zh-CN.md) · [使用指南](guide.md)

## 安装

已在 **Ubuntu 26.04、GNOME Shell 50、Wayland + XWayland** 环境测试。系统截图扩展依赖 GNOME Shell 50 的内部接口。其他版本可跳过扩展安装，尝试独立截图和标注功能。

### 1. 获取源码和依赖

先用 `gnome-shell --version` 确认版本。没有安装 Git 时，先运行 `sudo apt install git`。

```bash
git clone https://github.com/decajoin/LumaPin.git
cd LumaPin

sudo apt update
sudo apt install python3-gi python3-gi-cairo python3-pil python3-numpy \
  gir1.2-gtk-3.0 fonts-noto-cjk librsvg2-common wl-clipboard \
  xdg-desktop-portal-gnome xwayland
```

需要文字识别和扫码时，再安装以下依赖，统一装在项目的 `.deps/` 目录中。文字识别优先使用 RapidOCR（PP-OCRv6 ONNX，自带标准离线模型），未安装时自动回退到 Tesseract。

```bash
sudo apt install python3-pip
/usr/bin/python3 -m pip install --target .deps rapidocr onnxruntime zxing-cpp==3.2.2
```

### 2. 添加应用入口

```bash
./install.sh
./lumapin.py
```

也可以在应用菜单搜索 **LumaPin**。选择本地图片或使用剪贴板中的图片即可开始标注。

<img src="images/preview.png" width="338" alt="LumaPin 主窗口">

### 3. 启用系统截图增强

在 GNOME Shell 50 的图形会话中，以当前用户运行以下脚本，无需 sudo。

```bash
gnome-shell --version
./install-native.sh
```

脚本会安装用户级扩展 `lumapin@local` 并注册 **Ctrl + Alt + 2**。保存工作并注销、重新登录后，按快捷键打开截图面板。已有的 **Ctrl + Alt + 1** 设置保持不变。

> 安装脚本会记录项目路径，请保留源码目录。移动目录后需要重新执行安装脚本。

## 常见问题

**为什么系统截图面板没有增强按钮？**

使用 Ctrl + Alt + 2 或主窗口的「截图」进入。执行 `gnome-extensions info lumapin@local` 检查扩展是否为 `ACTIVE`。安装或更新后需要重新登录。扩展未加载时，程序会尝试调用系统截图门户，完成后短暂显示操作面板。

**如何更新或停用？**

在项目目录运行 `git pull --ff-only`，重新打开应用即可使用 Python 代码更新。桌面入口或扩展发生变化时，分别重新执行 `./install.sh` 或 `./install-native.sh`。

```bash
# 移除全局快捷键并停用扩展
/usr/bin/python3 shortcut.py --remove
gnome-extensions disable lumapin@local
```

要移除应用菜单入口，删除 `~/.local/share/applications/lumapin.desktop`。个人偏好保存在 `~/.config/lumapin/`（`font-family` 为字体、`options.json` 为标注工具参数、`ocr.json` 为识别模式与 Markdown 开关）；高精度 OCR 模型缓存在 `~/.cache/lumapin/ocr/`，可随时删除以重置或释放空间。

## 开发与测试

`lumapin.py` 管理主窗口与贴图，`native.py` 和 `shell/` 对接 GNOME。`editor.py` 处理画布交互，`marks.py`、`geometry.py`、`inline_text.py` 和 `raster.py` 分别负责标注合成、几何变换、文字排版和缩放显示，`ocr.py` 负责本机文字识别与排版还原。

安装上述依赖后，在图形会话中运行测试。打包脚本会在项目上级目录生成 `LumaPin-source.zip`，其中不含本机依赖和个人设置。

```bash
GDK_SCALE=1 /usr/bin/python3 test_luma.py -v
GDK_SCALE=2 /usr/bin/python3 test_luma.py -v
/usr/bin/python3 package_source.py
```
