# CC Media Converter & Player (CC:Tweaked)

A desktop media converter and in-game Lua media player for the **CC:Tweaked** Minecraft mod. Convert videos, GIFs, images, audio files, clipboard items, or URLs into high-resolution CC:Tweaked teletext graphics (`.bin` / `.dat`) and `.dfpwm` audio, preview how they will look and sound before copying, and play them on an Advanced Monitor in Minecraft.

## Features

### Desktop Converter (`cc_media_converter.py`)
- **Video to `.bin` + `.dfpwm`**: 328x243 teletext resolution (`164x81` chars @ 20 FPS) with optional per-frame 16-color palette or compact global palette.
- **GIF & Image to `.dat`**: Supports `16x12` (`334x166` chars) and `8x6` (`164x81` chars) monitor sizes.
- **Audio to `.dfpwm`**: 48 kHz mono DFPWM encoding with configurable denoising (`Strong`, `Medium`, `Off`) and volume normalization (`Auto`, `0 dB`, `+6 dB`, `+12 dB`, `+18 dB`).
- **Flexible Inputs**: Local files, clipboard paste (`Ctrl+V` / images, file paths, or URLs), and URL downloads via `yt-dlp`.
- **Quality Controls & Presets**: `Best` (K-means + Bayer), `Fast` (Octree), and `Small file` (global palette), plus color saturation boost and start/end video trimming.
- **In-Game Preview**: Built-in preview player showing the exact 16-color teletext rendering, live palette bar, and DFPWM audio playback on Windows.

### CC:Tweaked Player (`computercraft/startup.lua`)
- **Touchscreen Monitor UI**: Paginated media list with type badges (`[VIDEO+AUDIO]`, `[VIDEO]`, `[GIF]`, `[IMAGE]`, `[AUDIO]`), volume controls, LED mode toggle, and `[REFRESH]` button.
- **Terminal Interface**: Scrollable list with mouse click, arrow keys, or typed commands (`vol 1.5`, `led`, `led ambilight`, `led rainbow`, `led off`, `refresh`, or file name/number).
- **Optional Ambilight & Rainbow LED Strips**: Automatically drives side/top monitor strips (`monitor_0`, `monitor_1`, `monitor_2`) with real-time Ambilight sampling or a rainbow cycle.
- **Wireless Audio & Remote Control**: Supports attached speakers or wireless modem streaming (`channel 4242` audio, `channel 4243` control).

## Requirements

- **Desktop Converter**: Python 3.10+ (Windows recommended for native `winmm` audio preview and dark titlebar).
- **Minecraft**: CC:Tweaked mod with an **Advanced Computer**, an **Advanced Monitor** (recommended 8x6 or larger), and optional **Speaker(s)** / **Wireless Modem**.

## Installation

1. Clone or download this repository.
2. Install Python dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Run the converter:
   ```bash
   python cc_media_converter.py
   ```

### Optional Environment Variables
- `CC_OUTPUT_DIR`: Default output folder (for example, your Minecraft save's `computercraft/computer/<id>` folder). Defaults to `./output`.
- `CC_POCKET_DIR`: Optional Pocket Computer folder to automatically link/copy newly converted `.dfpwm` audio files when saving to `CC_OUTPUT_DIR`.

## CC:Tweaked Setup

1. Place an **Advanced Computer** connected to a large **Advanced Monitor** (and optionally **Speakers** or a **Wireless Modem**).
2. Copy `computercraft/startup.lua` into your computer's folder in your Minecraft world save:
   ```text
   <minecraft-save>/computercraft/computer/<computer_id>/startup.lua
   ```
3. Convert media using **CC Media Converter** into that same computer folder.
4. Reboot the computer in Minecraft (or click **`[REFRESH]`** on the monitor) to see and play your files.
5. To stop playback, click the main monitor or press `Enter`, `Space`, or `Q` in the computer terminal.

### Optional Ambilight Monitors
If you attach three extra narrow monitors named `monitor_0` (left), `monitor_1` (right), and `monitor_2` (top) around the main screen, the player will automatically use them as Ambilight / Rainbow LED strips.

## Building a Standalone Windows Executable

To bundle the converter into a single `.exe` using PyInstaller:

```bash
pip install pyinstaller
pyinstaller CCMediaConverter.spec
```

The executable will be generated in `dist/CCMediaConverter.exe`. Note that if you redistribute a compiled binary bundling FFmpeg, review `THIRD_PARTY_NOTICES.md` for FFmpeg license obligations.

## License & Legal

This project is licensed under the **MIT License** — see [LICENSE](LICENSE) for details.  
For third-party library licenses (FFmpeg, yt-dlp, Pillow, NumPy) and copyright notices, see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
