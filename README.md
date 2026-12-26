<h1 align="center">
  <img src="lumapin.svg" width="64" alt=""><br>
  LumaPin
</h1>

<p align="center"><strong>English</strong> · <a href="README.zh-CN.md">简体中文</a></p>

<p align="center"><strong>Pin screenshots, annotate images, extract text, and scan QR codes from GNOME’s built-in screenshot panel.</strong></p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#shortcuts">Shortcuts</a> ·
  <a href="#troubleshooting">Troubleshooting</a> ·
  <a href="https://github.com/decajoin/LumaPin/issues">Report an issue</a>
</p>

<p align="center">
  <img src="docs/images/gnome.png" width="420" alt="GNOME screenshot panel with four additional actions along the bottom">
</p>

Press <kbd>Ctrl</kbd> + <kbd>Alt</kbd> + <kbd>2</kbd> and select an area. Press <kbd>Enter</kbd> to copy and save the screenshot as usual, or choose one of the four buttons below the capture controls.

The LumaPin interface is currently in Simplified Chinese. Here are the buttons from left to right.

| Button | What it does |
| --- | --- |
| **贴图 · Pin** | Keep a screenshot above other windows while you work. Scroll to zoom and double-click to close. |
| **标注 · Annotate** | Draw arrows, add notes, or cover sensitive details. Press Enter to copy the result and close the editor. |
| **识别文字 · OCR** | Extract English, Simplified Chinese, or Traditional Chinese text. Review it and copy just the part you need. |
| **扫码 · Scan** | Read a QR code or barcode on your screen. Preview the result without opening links automatically. |

All image processing and recognition run locally. Once the extension is active, you can use the shortcut without opening the LumaPin launcher.

## Edit directly on the image

![LumaPin editor showing a progress chart with a highlight, a numbered note, an arrow, and a selected rectangle](docs/images/editor.png)

- **Adjust a mark.** Drag it to move it, or drag an endpoint to redirect an arrow. Hold <kbd>Shift</kbd> while drawing with the brush to make a straight line.
- **Type on the canvas.** Choose the text tool and click where you want to write. Press <kbd>Enter</kbd> for a new line and <kbd>Esc</kbd> to finish. Click the text again to edit it. LumaPin remembers your last font.
- **Update a pin.** Focus the pin and press <kbd>Space</kbd>. Click **应用到贴图** to apply your changes. Press Space again to keep editing the same marks.

To annotate an existing image, open LumaPin from the applications menu. Choose **选择图片进行标注** for a file or **从剪贴板标注** for the clipboard.

## Quick start

Tested on **Ubuntu 26.04 with GNOME Shell 50, Wayland, and XWayland**. Run `gnome-shell --version` to check your version. The extension targets GNOME Shell 50. On other versions, skip `./install-native.sh` and try the standalone capture tool with `./lumapin.py shot`.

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

**Log out and back in** to load the extension, then press <kbd>Ctrl</kbd> + <kbd>Alt</kbd> + <kbd>2</kbd>. Keep the project directory in place. Both the launcher and the extension use it to start LumaPin.

<details>
<summary><strong>Optional: enable OCR and barcode scanning</strong></summary>

Run these commands from the LumaPin directory. Text recognition uses local RapidOCR (PP-OCRv6 ONNX) by default and falls back to Tesseract if RapidOCR is not installed. ZXing reads QR codes and barcodes.

```bash
sudo apt install python3-pip
/usr/bin/python3 -m pip install --target .deps rapidocr onnxruntime zxing-cpp==3.2.2
```

</details>

## Shortcuts

| Where | Shortcut | Action |
| --- | --- | --- |
| Desktop | Ctrl + Alt + 2 | Open the enhanced GNOME screenshot panel |
| Pin | Scroll / Ctrl + Scroll | Zoom / adjust opacity |
| Pin | Ctrl + 0 / Tab | Restore original size / toggle thumbnail view |
| Pin | Space | Edit the pinned image |
| Editor | Shift + 8 | Switch to the text tool |
| Editor | Ctrl + Scroll | Zoom the canvas without changing export resolution |
| Editor | Ctrl + C / Ctrl + S | Copy the image / save a PNG |
| Editor | Enter | Copy and close after you finish typing or drawing a polyline |

## Troubleshooting

**Missing the four extra buttons?** Open the panel with Ctrl + Alt + 2. Run `gnome-extensions info lumapin@local` and check that the state is `ACTIVE`. After installing or updating the extension, log out and back in.

**Moved the project folder?** Run the install scripts again from the new location to update the paths.

**Want to disable the integration?** Run `/usr/bin/python3 shortcut.py --remove` and `gnome-extensions disable lumapin@local` from the project directory.

More documentation in Simplified Chinese: [User guide](docs/guide.md) · [Installation and maintenance](docs/install.md)
