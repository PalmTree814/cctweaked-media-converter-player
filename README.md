<p align="center">
  <img src="assets/banner.svg?v=2" alt="CC Media Converter & In-Game Lua Player Banner" width="100%" />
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
  <a href="#-cctweaked-setup--wiring-guide">CC:Tweaked Setup</a> •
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
3. Double-click **`CCMediaConverter.exe`** to start converting right away, and drop **`startup.lua`** into your CC:Tweaked computer folder. On first launch, if `ffmpeg` is not already in `PATH`, the app automatically downloads the official `GyanD/codexffmpeg` binary with SHA-256 verification into `%APPDATA%\CCMediaConverter\bin\ffmpeg.exe` in the background (subsequent launches are instant).

### Option B: Run from Python Source

Requires **Python 3.10+** (Windows is recommended for native `winmm` audio preview and dark titlebar).

```bash
pip install -r requirements.txt
python cc_media_converter.py
```

- Pick a local file, paste a YouTube/media URL, or press **`Ctrl+V`** (or click **Clipboard**) to import an image, path, or link directly.
- Set **Output folder** to your Minecraft world's CC:Tweaked computer folder (e.g., `.../saves/<World>/computercraft/computer/<id>`). The selected folder is automatically remembered between launches (`%APPDATA%\CCMediaConverter\settings.json`).
- Click **In-Game Preview** to test a 5-second clip (with real DFPWM audio) or **Convert** to export.

<details>
<summary><strong>Optional Environment Variables</strong></summary>

| Variable | Description | Default |
| :--- | :--- | :--- |
| `CC_OUTPUT_DIR` | Default output directory shown in the converter | `./output` |
| `CC_POCKET_DIR` | Optional Pocket Computer folder to auto-link/copy newly converted `.dfpwm` files | *(disabled)* |

</details>

---

## 🖥️ CC:Tweaked Setup & Wiring Guide

### 1. Main Media Player (Required)

1. Place an **Advanced Computer** and build a large **Advanced Monitor** wall (recommended `8×6` blocks, or any custom size from `1×1` to `32×32` matching the width/height set in the converter).
2. Connect the monitor to the computer either directly (touching a side) or via **Wired Modems + Networking Cable** (right-click each Wired Modem so its ring turns red).
3. Copy `computercraft/startup.lua` into the computer's save folder:
   ```text
   <minecraft-save>/computercraft/computer/<player_id>/startup.lua
   ```
4. Reboot the computer (`reboot`). Whenever you convert new files into that folder, tap **`REFRESH`** on the monitor to reload the playlist.

### 2. Audio Setup — Local Speakers or Wireless Multi-Speaker Nodes

You can play audio either directly from the main computer or wirelessly across multiple speaker computers around your room (all kept in sync on modem channel **`4242`**):

- **Option A — Direct / Wired Speakers:**
  Attach one or more **Speakers** directly to the main player computer (or connect them to the same Wired Modem network). No extra computer needed.
- **Option B — Wireless Speaker Computer (`computercraft/speaker_startup.lua`):**
  1. Attach a **Wireless Modem** or **Ender Modem** to the main player computer.
  2. Anywhere in range (or anywhere in the world/dimensions with Ender Modems), place a **Computer** (standard or Advanced) with:
     - a **Wireless Modem** or **Ender Modem** on one side, and
     - one or more **Speakers** attached directly or via Wired Modems + Networking Cable.
  3. Copy `computercraft/speaker_startup.lua` into that speaker computer's save folder as `startup.lua`:
     ```text
     <minecraft-save>/computercraft/computer/<speaker_id>/startup.lua
     ```
  4. Run `reboot` on the speaker computer. It opens channel **`4242`** and prints `Wireless Speaker #<id> ready (ch 4242, Nx speaker)...`.
  5. You can place **multiple** wireless speaker computers (e.g., left/right of the screen or around a room) — the main player sends synchronized `prep` / `go` / `chunk` / `vol` / `stop` / `reboot` packets to all of them simultaneously.

### 3. Optional 3-Strip Ambilight / Rainbow LEDs

1. Place three narrow **Advanced Monitors** around your main screen (leave a 1-block gap or separate them so they don't merge into the main monitor):
   - **Left strip** — vertical `1×H` monitor along the left edge (default peripheral name `monitor_0`)
   - **Right strip** — vertical `1×H` monitor along the right edge (default peripheral name `monitor_1`)
   - **Top strip** — horizontal `W×1` monitor along the top edge (default peripheral name `monitor_2`)
2. Connect all three strip monitors to the main player computer using **Wired Modems + Networking Cable** (make sure every Wired Modem is turned **on** / red).
3. The player always picks the **largest** connected monitor as the main screen, then binds the strips by `monitor_0` / `monitor_1` / `monitor_2` — or automatically falls back to any other connected monitors by shape (horizontal → `top`, vertical → `left` / `right`) and re-initializes them automatically if a peripheral is reconnected or resized.
4. Check the yellow status line in the main computer's terminal (`LED: AMBILIGHT (L:... T:... R:...)`) to verify all strips were detected.
5. Tap the purple **`[LED:...]`** button on the monitor (or type `led`, `led ambilight`, `led rainbow`, `led off`) to switch between real-time **Ambilight**, **Rainbow**, and **OFF**.

---

## 🎮 Controls & Commands

| Interface | Action | How To |
| :--- | :--- | :--- |
| **Monitor (Touch)** | Play item | Tap any media row |
| **Monitor (Touch)** | Stop playback | Tap anywhere on the main monitor |
| **Monitor (Touch)** | Volume / Refresh / LED | Tap `[-]`, `[+]`, `REFRESH`, or `[LED:...]` |
| **Computer Terminal** | Browse &amp; Play | Mouse scroll / arrow keys / PageUp / PageDown, or click a row |
| **Computer Terminal** | Stop playback | Press `Enter`, `Space`, or `Q` |
| **Computer Terminal** | Commands | Type `<number>`, `<name>`, `vol 1.5`, `volume 2.0`, `+`, `-`, `led`, `led ambilight`, `led rainbow`, `led off`, `refresh`, `reboot` |

---

## 🏗️ Building a Standalone Windows `.exe`

<details>
<summary><strong>PyInstaller Build Instructions</strong></summary>

```bash
pip install pyinstaller
python build_exe.py
```

The lightweight self-caching standalone executable is created at `dist/CCMediaConverter.exe` without bundling FFmpeg inside the `.exe` (unpacks its runtime once into `%LOCALAPPDATA%\CCMediaConverter\` for ~1–2 s subsequent launches; FFmpeg is used from `PATH` or downloaded on first launch with SHA-256 verification). See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) for third-party dependency licenses.

</details>

---

## ⚖️ License & Legal

- Licensed under the **MIT License** — see [`LICENSE`](LICENSE).
- Third-party dependency licenses (**FFmpeg**, **CustomTkinter**, **yt-dlp**, **Pillow**, **NumPy**) and Minecraft / CC:Tweaked trademark disclaimers are documented in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
- Users are solely responsible for complying with copyright laws and platform Terms of Service when downloading or converting media.
