<p align="center">
  <img src="assets/banner.svg" alt="CC Media Converter & In-Game Lua Player Banner" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/PalmTree814/cctweaked-media-converter-player/releases/latest"><img src="https://img.shields.io/github/v/release/PalmTree814/cctweaked-media-converter-player?style=for-the-badge&color=22c55e&label=Download" alt="Latest Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-3b82f6?style=for-the-badge" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776ab?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Lua-CC%3ATweaked-eab308?style=for-the-badge&logo=lua&logoColor=white" alt="CC:Tweaked Lua" />
  <img src="https://img.shields.io/badge/Platform-Windows-0078d4?style=for-the-badge&logo=windows&logoColor=white" alt="Windows" />
</p>

<p align="center">
  <strong>Convert videos, GIFs, images, audio, and URLs into high-resolution CC:Tweaked teletext graphics &amp; DFPWM audio — and play them on an Advanced Monitor in Minecraft.</strong>
</p>

<p align="center">
  <a href="#-at-a-glance">Preview</a> •
  <a href="#-how-it-works">How It Works</a> •
  <a href="#-supported-formats">Formats</a> •
  <a href="#-quick-start">Quick Start</a> •
  <a href="#-cctweaked-setup">CC:Tweaked Setup</a> •
  <a href="#-controls--commands">Controls</a> •
  <a href="#-license--legal">Legal</a>
</p>

---

## ✨ At a Glance

<p align="center">
  <img src="assets/gui-preview.svg" alt="Desktop Converter GUI and CC:Tweaked Monitor Player UI" width="100%" />
</p>

- **Custom Monitor Size (in Blocks)** — Set your exact Minecraft monitor dimensions (`1×1` up to `32×32` blocks, default `8×6` = `328×243` px) with automatic CC:Tweaked teletext scaling for videos, GIFs, and images.
- **20 FPS Teletext Video** with optional per-frame 16-color palettes (`K-means`, `MedianCut`, or `Octree`) and `Bayer` dithering.
- **48 kHz DFPWM Audio** with built-in denoising (`Strong`, `Medium`, `Off`) and dynamic volume normalization (`Auto`, `0 dB` to `+18 dB`).
- **Live In-Game Preview** on desktop so you can inspect the exact 16-color teletext rendering, live palette strip, and DFPWM audio before launching Minecraft.
- **Touchscreen + Terminal Lua Player** (`computercraft/startup.lua`) with pagination, volume buttons, wireless audio/control channels, and optional **3-strip Ambilight / Rainbow LEDs**.

---

## 🔄 How It Works

<p align="center">
  <img src="assets/pipeline.svg" alt="4-Step Media Conversion Pipeline" width="100%" />
</p>

---

## 📦 Supported Formats

| Source Type | Input Formats | Output Files | Resolution / Audio Spec | In-Game Badge |
| :--- | :--- | :--- | :--- | :--- |
| **Video** | `.mp4`, `.mkv`, `.webm`, `.mov`, `.avi`, `.m4v`, URLs | `name.bin` + `name.dfpwm` | Custom monitor size (default `8×6` = `328×243` px) @ 20 FPS + 48 kHz mono | `[VIDEO+AUDIO]` / `[VIDEO]` |
| **Animated GIF** | `.gif`, direct GIF URLs | `name.dat` | Custom monitor size, shared 16-color palette | `[GIF]` |
| **Static Image** | `.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, Clipboard | `name.dat` | Custom monitor size (`1×1` to `32×32` blocks) | `[IMAGE]` |
| **Audio** | `.mp3`, `.wav`, `.ogg`, `.flac`, `.m4a`, `.aac`, `.opus`, `.wma` | `name.dfpwm` | 48 kHz mono DFPWM with denoise &amp; limiter | `[AUDIO]` |

### Quality Presets

| Preset | Palette Mode | Quantization | Dithering | Best For |
| :--- | :--- | :--- | :--- | :--- |
| **Best** | Per-frame 16-color | K-means | Bayer (sharp) | Maximum color accuracy &amp; sharp detail |
| **Fast** | Per-frame 16-color | Octree | Subtle (dither) | Quick conversions of longer clips |
| **Small file** | Global 16-color | MedianCut | Subtle (dither) | Minimal `.bin` file size |

---

## 🚀 Quick Start

### Option A: Ready-to-Use Download (Windows — No Python Required)

1. Go to the **[Latest Release](https://github.com/PalmTree814/cctweaked-media-converter-player/releases/latest)**.
2. Download **`CCMediaConverter.exe`** (desktop converter) and **`startup.lua`** (CC:Tweaked player).
3. Double-click **`CCMediaConverter.exe`** to start converting right away, and drop **`startup.lua`** into your CC:Tweaked computer folder.

### Option B: Run from Python Source

Requires **Python 3.10+** (Windows is recommended for native `winmm` audio preview and dark titlebar).

```bash
pip install -r requirements.txt
python cc_media_converter.py
```

- Pick a local file, paste a YouTube/media URL, or press **`Ctrl+V`** (or click **Clipboard**) to import an image, path, or link directly.
- Set **Output folder** to your Minecraft world's CC:Tweaked computer folder (e.g., `.../saves/<World>/computercraft/computer/<id>`).
- Click **In-Game Preview** to test a 5-second clip (with real DFPWM audio) or **Convert** to export.

<details>
<summary><strong>Optional Environment Variables</strong></summary>

| Variable | Description | Default |
| :--- | :--- | :--- |
| `CC_OUTPUT_DIR` | Default output directory shown in the converter | `./output` |
| `CC_POCKET_DIR` | Optional Pocket Computer folder to auto-link/copy newly converted `.dfpwm` files | *(disabled)* |

</details>

---

## 🖥️ CC:Tweaked Setup

1. In Minecraft, place an **Advanced Computer** connected to a large **Advanced Monitor** (recommended `8×6` blocks or larger).
2. Attach one or more **Speakers** (or a **Wireless Modem** for remote audio streaming).
3. Copy `computercraft/startup.lua` into your computer's folder in your world save:
   ```text
   <minecraft-save>/computercraft/computer/<computer_id>/startup.lua
   ```
4. Reboot the computer in Minecraft. Whenever you convert new files into that folder, tap **`REFRESH`** on the monitor to update the playlist.

<details>
<summary><strong>Optional 3-Strip Ambilight / Rainbow LED Setup</strong></summary>

Attach three extra narrow Advanced Monitors around your main screen with these peripheral names:

- `monitor_0` — Left strip
- `monitor_1` — Right strip
- `monitor_2` — Top strip

The player automatically detects them and samples the edges of the main screen in real time (**Ambilight** mode), or cycles a smooth **Rainbow** gradient. Toggle between `AMBI`, `RAINBOW`, and `OFF` using the purple `[LED:...]` button on the monitor.

</details>

---

## 🎮 Controls & Commands

| Interface | Action | How To |
| :--- | :--- | :--- |
| **Monitor (Touch)** | Play item | Tap any media row |
| **Monitor (Touch)** | Stop playback | Tap anywhere on the main monitor |
| **Monitor (Touch)** | Volume / Refresh / LED | Tap `[-]`, `[+]`, `REFRESH`, or `[LED:...]` |
| **Computer Terminal** | Browse &amp; Play | Mouse scroll / arrow keys / PageUp / PageDown, or click a row |
| **Computer Terminal** | Stop playback | Press `Enter`, `Space`, or `Q` |
| **Computer Terminal** | Commands | Type `<number>`, `<name>`, `vol 1.5`, `volume 2.0`, `+`, `-`, `led`, `led ambilight`, `led rainbow`, `led off`, `refresh` |

---

## 🏗️ Building a Standalone Windows `.exe`

<details>
<summary><strong>PyInstaller Build Instructions</strong></summary>

```bash
pip install pyinstaller
pyinstaller CCMediaConverter.spec
```

The standalone executable is created at `dist/CCMediaConverter.exe`. If you redistribute a compiled binary that bundles FFmpeg, make sure to follow the FFmpeg license requirements noted in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

</details>

---

## ⚖️ License & Legal

- Licensed under the **MIT License** — see [`LICENSE`](LICENSE).
- Third-party dependency licenses (**FFmpeg**, **yt-dlp**, **Pillow**, **NumPy**) and Minecraft / CC:Tweaked trademark disclaimers are documented in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
- Users are solely responsible for complying with copyright laws and platform Terms of Service when downloading or converting media.
