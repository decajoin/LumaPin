<h1 align="center">
  <img src="lumapin.svg" width="64" alt=""><br>
  LumaPin
</h1>

<p align="center"><a href="README.md">English</a> · <strong>简体中文</strong></p>

<p align="center"><strong>给 Ubuntu 的系统截图面板加上贴图、标注、文字识别和扫码。</strong></p>

<p align="center">
  <a href="#快速安装">快速安装</a> ·
  <a href="docs/guide.md">使用指南</a> ·
  <a href="docs/install.md">安装与排错</a> ·
  <a href="https://github.com/decajoin/LumaPin/issues">反馈问题</a>
</p>

<p align="center">
  <img src="docs/images/gnome.png" width="420" alt="GNOME 原生截图面板，下方新增贴图、标注、识别文字和扫码按钮">
</p>

按 <kbd>Ctrl</kbd> + <kbd>Alt</kbd> + <kbd>2</kbd>，像平时一样框选屏幕。只想复制和保存，按 <kbd>Enter</kbd> 即可。想继续处理，就点面板下方的按钮。

| 按钮 | 可以做什么 |
| --- | --- |
| **贴图** | 把参考图钉在其他窗口上方，带 1px 细边框与操作角标。滚轮缩放，Ctrl+滚轮调不透明度，按空格补充标注，双击关闭。 |
| **标注** | 抗锯齿绘制箭头、文字说明与敏感信息遮挡，支持常用色板一键换色与单键切换工具。完成后按 Enter 复制，直接粘贴到聊天窗口。 |
| **识别文字** | 本机 RapidOCR 提取中英文并自动还原 Markdown 表格、标题和列表，支持快速/高精度切换与一键切纯文本，按 Ctrl+Enter 复制并关闭。 |
| **扫码** | 读取屏幕上的二维码或条码（支持小码、紧裁码与暗色反色码），先查看内容，再决定是否复制。 |

截图和识别都在本机完成。登录后由 GNOME 扩展提供截图入口，无需提前打开 LumaPin 主窗口。

## 在图上直接改

![在项目进度图上高亮完成比例，用文字、箭头和矩形标出需要跟进的测试进度](docs/images/editor.png)

- **改位置与样式**　画完就能拖动，箭头指错了拖端点即可；按住 <kbd>Shift</kbd> 用画笔画直线。支持单键切换工具（`V/A/R/E/P/T/M/N/X` 等）和常用色板一键换色，所有工具的配色与粗细会自动记住。
- **改文字**　按 <kbd>T</kbd> 单击画布直接输入，<kbd>Enter</kbd> 换行，<kbd>Esc</kbd> 完成。再点文字就能修改，字体沿用上次的选择。
- **改贴图**　鼠标放在贴图上按空格，改完点「应用到贴图」。下次再按空格，仍能调整原来的标注。

想标注已有图片？从应用菜单打开 LumaPin，点「选择图片进行标注」或「从剪贴板标注」。

## 快速安装

以下步骤适用于 **Ubuntu 26.04 · GNOME Shell 50 · Wayland + XWayland**。其他 GNOME 版本可以跳过扩展，使用[独立截图面板](docs/guide.md#独立截图面板)。

```bash
sudo apt update
sudo apt install git python3-gi python3-gi-cairo python3-pil python3-numpy \
  gir1.2-gtk-3.0 fonts-noto-cjk librsvg2-common wl-clipboard \
  xdg-desktop-portal-gnome xwayland

git clone https://github.com/decajoin/LumaPin.git
cd LumaPin
./install.sh
./install-native.sh
```

**注销并重新登录**，按 <kbd>Ctrl</kbd> + <kbd>Alt</kbd> + <kbd>2</kbd> 开始截图。安装后请保留项目目录，应用入口和扩展会从这里启动程序。

<details>
<summary><strong>可选：启用文字识别和扫码</strong></summary>

在 LumaPin 项目目录中执行以下命令。文字识别默认使用本机 RapidOCR（PP-OCRv6 ONNX），未安装时自动回退到 Tesseract。

```bash
sudo apt install python3-pip
/usr/bin/python3 -m pip install --target .deps rapidocr onnxruntime zxing-cpp==3.2.2
```

</details>

[查看全部快捷键和标注工具](docs/guide.md) · [检查扩展状态、更新或停用](docs/install.md#常见问题)
