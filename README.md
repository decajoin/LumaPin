<p align="center">
  <img src="lumapin.svg" width="80" alt="LumaPin 图标">
</p>

# LumaPin

LumaPin 是为 Ubuntu GNOME 桌面开发的截图、贴图和图片标注工具。按 **Ctrl + Alt + 2** 打开系统截图面板，框选后直接贴到屏幕上、添加标注、提取文字或扫描二维码。

![在 LumaPin 中用箭头、序号和荧光笔标注项目进度](docs/images/editor.png)

[安装](#安装) · [常用操作](#常用操作) · [完整使用指南](docs/guide.md) · [反馈问题](https://github.com/decajoin/LumaPin/issues)

## 功能

- **系统截图**　保留 GNOME 原生选区，在截图面板中增加贴图、标注、识别文字和扫码按钮。主程序按需启动。
- **桌面贴图**　将图片、文字或色值置顶。滚轮围绕鼠标指针缩放，按空格打开标注，双击关闭。
- **图片标注**　在图上直接输入文字，调整字体和字号。箭头、形状、画笔等标注可再次选中、移动、缩放或撤销。
- **本地识别**　用 Tesseract 提取简体中文、繁体中文和英文，用 ZXing 读取二维码和条码。识别过程在本机完成，扫码结果不会自动打开。

## 安装

已在 **Ubuntu 26.04、GNOME Shell 50、Wayland + XWayland** 环境测试。系统截图扩展依赖 GNOME Shell 50 的内部接口。其他版本可跳过扩展安装，尝试独立截图和标注功能。

### 1. 获取源码和依赖

```bash
git clone https://github.com/decajoin/LumaPin.git
cd LumaPin

sudo apt update
sudo apt install python3-gi python3-gi-cairo python3-pil python3-numpy \
  gir1.2-gtk-3.0 fonts-noto-cjk librsvg2-common wl-clipboard \
  xdg-desktop-portal-gnome xwayland
```

需要文字识别和扫码时，再安装以下依赖。扫码库安装在项目的 `.deps/` 目录中。

```bash
sudo apt install tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-chi-tra \
  tesseract-ocr-eng python3-pip
/usr/bin/python3 -m pip install --target .deps --no-deps zxing-cpp==3.2.2
```

### 2. 添加应用入口

```bash
./install.sh
./lumapin.py
```

也可以在应用菜单搜索 **LumaPin**。选择本地图片或使用剪贴板中的图片即可开始标注。

<img src="docs/images/preview.png" width="338" alt="LumaPin 主窗口">

### 3. 启用系统截图增强

在 GNOME Shell 50 的图形会话中，以当前用户运行以下脚本，无需 sudo。

```bash
gnome-shell --version
./install-native.sh
```

脚本会安装用户级扩展 `lumapin@local` 并注册 **Ctrl + Alt + 2**。保存工作并注销、重新登录后，按快捷键打开截图面板。已有的 **Ctrl + Alt + 1** 设置保持不变。

> 安装脚本会记录项目路径，请保留源码目录。移动目录后需要重新执行安装脚本。

## 常用操作

| 场景 | 操作 |
| --- | --- |
| 系统截图 | 按 Ctrl + Alt + 2，框选后点击「贴图」或「标注」。按 Enter 沿用系统复制和保存行为 |
| 贴图 | 拖动移位，滚轮缩放，Ctrl + 滚轮调透明度，Ctrl + 0 恢复原始大小，双击左键关闭 |
| 编辑贴图 | 空格打开编辑器，点「应用到贴图」返回。按 Enter 应用并复制 |
| 绘制标注 | 按住 Shift 用画笔画直线。拖动已有标注调整位置，拖控制点调整形状 |
| 输入文字 | Shift + 8 切换文字工具，单击输入，Enter 换行，Esc 完成。下次沿用上次选择的字体 |
| 完成标注 | Ctrl + C 复制并继续编辑，Enter 复制并关闭，Ctrl + S 保存 PNG |

导出的 PNG 会合并所有标注。遮挡敏感信息时建议使用「马赛克 → 实色遮挡」，分享前检查导出的图片。

### 独立截图与命令行

没有安装扩展时，可运行 `./lumapin.py shot` 使用独立框选面板。松开鼠标后选择操作，按 Enter 复制、P 贴图、E 标注或 Esc 取消。

![独立截图面板](docs/images/panel.png)

| 命令 | 用途 |
| --- | --- |
| `./native.py` | 打开增强的系统截图面板，与 Ctrl + Alt + 2 相同 |
| `./lumapin.py shot` | 打开独立截图面板 |
| `./lumapin.py pin` | 将剪贴板中的图片、文字或色值贴到屏幕上 |
| `./lumapin.py edit` | 选择本地图片进行标注 |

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

要移除应用菜单入口，删除 `~/.local/share/applications/lumapin.desktop`。字体偏好默认保存在 `~/.config/lumapin/font-family`。

## 开发与测试

`lumapin.py` 管理主窗口与贴图，`native.py` 和 `shell/` 对接 GNOME。`editor.py` 处理画布交互，`marks.py`、`geometry.py`、`inline_text.py` 和 `raster.py` 分别负责标注合成、几何变换、文字排版和缩放显示。

安装上述依赖后，在图形会话中运行测试。打包脚本会在项目上级目录生成 `LumaPin-source.zip`，其中不含本机依赖和个人设置。

```bash
GDK_SCALE=1 /usr/bin/python3 test_luma.py -v
GDK_SCALE=2 /usr/bin/python3 test_luma.py -v
/usr/bin/python3 package_source.py
```
