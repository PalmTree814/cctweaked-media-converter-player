from __future__ import annotations

import ctypes
import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

import atexit
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import unicodedata
import urllib.parse
import urllib.request
import zipfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path
from tkinter import filedialog, messagebox, ttk


class ConversionCancelled(Exception):
    pass


DEFAULT_OUT_DIR = os.environ.get("CC_OUTPUT_DIR", str(Path.cwd() / "output"))
POCKET_OUT_DIR = os.environ.get("CC_POCKET_DIR", "")
VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".opus", ".wma"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

FFMPEG_RELEASE_VERSION = "9.1"
FFMPEG_ZIP_URL = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip"
FFMPEG_ZIP_SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"

# Lazily loaded heavy libraries & lookup tables (warmed up in background after GUI renders)
np = None
Image = None
ImageEnhance = None
ImageGrab = None
ImageTk = None

HEX_LUT = None
HEX_INV_LUT = None
PAL_RANGE = None
BIT_WEIGHTS = None
_RGB_WEIGHTS = None
_BAYER_BASE = None
_PAIR_I = None
_PAIR_J = None

_MEDIA_LIBS_LOCK = threading.Lock()
_MEDIA_LIBS_READY = threading.Event()
_YT_DLP_READY = threading.Event()

_FFMPEG_LOCK = threading.Lock()
_FFMPEG_PATH_CACHE: str | None = None
_FFMPEG_PROGRESS_LISTENERS: list = []


def _appdata_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "CCMediaConverter"


def ensure_media_libs() -> None:
    """Lazily import numpy & Pillow and initialize lookup tables (thread-safe)."""
    if _MEDIA_LIBS_READY.is_set():
        return
    global np, Image, ImageEnhance, ImageGrab, ImageTk
    global HEX_LUT, HEX_INV_LUT, PAL_RANGE, BIT_WEIGHTS
    global _RGB_WEIGHTS, _BAYER_BASE, _PAIR_I, _PAIR_J
    with _MEDIA_LIBS_LOCK:
        if _MEDIA_LIBS_READY.is_set():
            return
        import numpy as _np
        from PIL import Image as _Image
        from PIL import ImageEnhance as _ImageEnhance
        from PIL import ImageGrab as _ImageGrab
        from PIL import ImageTk as _ImageTk

        np = _np
        Image = _Image
        ImageEnhance = _ImageEnhance
        ImageGrab = _ImageGrab
        ImageTk = _ImageTk

        HEX_LUT = _np.frombuffer(b"0123456789abcdef", dtype=_np.uint8)
        HEX_INV_LUT = _np.zeros(256, dtype=_np.uint8)
        for _i, _ch in enumerate(b"0123456789abcdef"):
            HEX_INV_LUT[_ch] = _i
        PAL_RANGE = _np.arange(16, dtype=_np.uint8)
        BIT_WEIGHTS = _np.array([1, 2, 4, 8, 16, 32], dtype=_np.uint8)
        _RGB_WEIGHTS = _np.array([1.4142135, 2.0, 1.7320508], dtype=_np.float32)
        _BAYER_BASE = (
            _np.array(
                [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]],
                dtype=_np.float32,
            )
            / 16.0
            - 0.5
        )
        _PAIR_I, _PAIR_J = _np.triu_indices(6, k=1)
        _MEDIA_LIBS_READY.set()


def _find_existing_ffmpeg() -> str | None:
    """Return an existing local ffmpeg executable path if already available."""
    global _FFMPEG_PATH_CACHE
    if _FFMPEG_PATH_CACHE and Path(_FFMPEG_PATH_CACHE).is_file():
        return _FFMPEG_PATH_CACHE

    local_bin = _appdata_dir() / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if local_bin.is_file() and local_bin.stat().st_size > 1_000_000:
        _FFMPEG_PATH_CACHE = str(local_bin)
        return _FFMPEG_PATH_CACHE

    sys_ff = shutil.which("ffmpeg")
    if sys_ff:
        _FFMPEG_PATH_CACHE = sys_ff
        return _FFMPEG_PATH_CACHE

    try:
        import imageio_ffmpeg as _iio_ff  # optional dev fallback

        cand = _iio_ff.get_ffmpeg_exe()
        if cand and Path(cand).is_file():
            _FFMPEG_PATH_CACHE = cand
            return _FFMPEG_PATH_CACHE
    except Exception:
        pass
    return None


def _notify_ffmpeg_status(text: str, pct: float | None = None) -> None:
    for cb in list(_FFMPEG_PROGRESS_LISTENERS):
        try:
            cb(text, pct)
        except Exception:
            pass


def ensure_ffmpeg(status_cb=None, cancel_event: threading.Event | None = None) -> str:
    """Locate FFmpeg or download official GyanD/codexffmpeg essentials with SHA-256 verification."""
    global _FFMPEG_PATH_CACHE
    existing = _find_existing_ffmpeg()
    if existing:
        return existing

    if status_cb is not None:
        _FFMPEG_PROGRESS_LISTENERS.append(status_cb)
    try:
        with _FFMPEG_LOCK:
            existing = _find_existing_ffmpeg()
            if existing:
                return existing

            if os.name != "nt":
                raise RuntimeError("FFmpeg not found in PATH. Please install ffmpeg and try again.")

            bin_dir = _appdata_dir() / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            target_exe = bin_dir / "ffmpeg.exe"
            tmp_zip = bin_dir / f"ffmpeg-{FFMPEG_RELEASE_VERSION}.zip.tmp"
            tmp_exe = bin_dir / "ffmpeg.exe.tmp"

            _notify_ffmpeg_status("Downloading FFmpeg (first launch)...", 0.0)
            req = urllib.request.Request(
                FFMPEG_ZIP_URL,
                headers={"User-Agent": "CCMediaConverter"},
            )
            hasher = hashlib.sha256()
            try:
                with urllib.request.urlopen(req, timeout=60) as resp, tmp_zip.open("wb") as out_f:
                    total = int(resp.headers.get("Content-Length") or 0)
                    done = 0
                    last_pct = -1
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            raise ConversionCancelled("FFmpeg download cancelled.")
                        chunk = resp.read(262144)
                        if not chunk:
                            break
                        out_f.write(chunk)
                        hasher.update(chunk)
                        done += len(chunk)
                        if total > 0:
                            pct = min(99, int((done / total) * 100))
                            if pct != last_pct:
                                last_pct = pct
                                _notify_ffmpeg_status(f"Downloading FFmpeg (first launch): {pct}%", float(pct))

                digest = hasher.hexdigest().lower()
                if digest != FFMPEG_ZIP_SHA256:
                    raise RuntimeError(
                        f"FFmpeg SHA-256 verification failed.\nExpected: {FFMPEG_ZIP_SHA256}\nActual:   {digest}"
                    )

                _notify_ffmpeg_status("Extracting FFmpeg...", 99.0)
                with zipfile.ZipFile(tmp_zip, "r") as zf:
                    ff_member = next(
                        (
                            name
                            for name in zf.namelist()
                            if name.lower().endswith("/bin/ffmpeg.exe") or name.lower() == "ffmpeg.exe"
                        ),
                        None,
                    )
                    if ff_member is None:
                        raise RuntimeError("ffmpeg.exe not found inside downloaded archive.")
                    with zf.open(ff_member, "r") as src_f, tmp_exe.open("wb") as dst_f:
                        shutil.copyfileobj(src_f, dst_f, length=262144)

                os.replace(tmp_exe, target_exe)
                _FFMPEG_PATH_CACHE = str(target_exe)
                _notify_ffmpeg_status("FFmpeg ready.", 100.0)
                return _FFMPEG_PATH_CACHE
            finally:
                tmp_zip.unlink(missing_ok=True)
                tmp_exe.unlink(missing_ok=True)
    finally:
        if status_cb is not None:
            try:
                _FFMPEG_PROGRESS_LISTENERS.remove(status_cb)
            except ValueError:
                pass


def _warmup_background(on_libs_ready=None, on_ffmpeg_status=None) -> None:
    """Warm up numpy/PIL, yt-dlp, and FFmpeg on a background daemon thread."""
    try:
        ensure_media_libs()
    except Exception:
        pass
    if on_libs_ready is not None:
        try:
            on_libs_ready()
        except Exception:
            pass
    try:
        import yt_dlp  # noqa: F401
    except Exception:
        pass
    finally:
        _YT_DLP_READY.set()
    if _find_existing_ffmpeg() is None:
        try:
            ensure_ffmpeg(status_cb=on_ffmpeg_status)
        except Exception:
            if on_ffmpeg_status is not None:
                try:
                    on_ffmpeg_status("FFmpeg download pending (will retry on convert).", None)
                except Exception:
                    pass


def sanitize_name(stem: str) -> str:
    norm = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", norm.lower()).strip("_")
    return cleaned or "media"


def blocks_to_chars(blocks_w: int, blocks_h: int) -> tuple[int, int]:
    """Convert CC:Tweaked monitor size in blocks to character dimensions at textScale=0.5."""
    bw = max(1, int(blocks_w))
    bh = max(1, int(blocks_h))
    w = max(1, int((bw * 64 - 20) // 3))
    h = max(1, round((bh * 64 - 20) / 4.5))
    return w, h


def _bin_header_size(w: int, h: int) -> int:
    return 9 if (w > 255 or h > 255) else 6


def _pack_bin_header(w: int, h: int, fps: int, per_frame_palette: bool, num_frames: int) -> bytes:
    fps_flag = (fps | 128) if per_frame_palette else fps
    n_bytes = bytes([(num_frames >> 16) & 255, (num_frames >> 8) & 255, num_frames & 255])
    if w > 255 or h > 255:
        return bytes([0, (w >> 8) & 255, w & 255, (h >> 8) & 255, h & 255, fps_flag]) + n_bytes
    return bytes([w, h, fps_flag]) + n_bytes


def _read_bin_header(fh) -> tuple[int, int, int, bool, int, int] | None:
    """Return (w, h, fps, per_frame, num_frames, header_len) or None if invalid."""
    b0 = fh.read(1)
    if not b0:
        return None
    if b0[0] == 0:
        rest = fh.read(8)
        if len(rest) < 8:
            return None
        w = (rest[0] << 8) | rest[1]
        h = (rest[2] << 8) | rest[3]
        fps_flag, b3, b4, b5 = rest[4], rest[5], rest[6], rest[7]
        header_len = 9
    else:
        rest = fh.read(5)
        if len(rest) < 5:
            return None
        w = b0[0]
        h = rest[0]
        fps_flag, b3, b4, b5 = rest[1], rest[2], rest[3], rest[4]
        header_len = 6
    n = (b3 << 16) | (b4 << 8) | b5
    per_frame = (fps_flag & 128) != 0
    fps = max(1, fps_flag & 127)
    if w <= 0 or h <= 0:
        return None
    return w, h, fps, per_frame, n, header_len


_URL_CACHE_DIR: Path | None = None
_URL_CACHE: dict[str, tuple[Path, str]] = {}


def is_url(value: str) -> bool:
    low = value.strip().lower()
    return low.startswith("http://") or low.startswith("https://")


def _get_url_cache_dir() -> Path:
    global _URL_CACHE_DIR
    if _URL_CACHE_DIR is None:
        _URL_CACHE_DIR = Path(tempfile.mkdtemp(prefix="cc_yt_"))
        atexit.register(shutil.rmtree, _URL_CACHE_DIR, True)
    return _URL_CACHE_DIR


def download_url_media(url: str, progress_cb=None, cancel_event: threading.Event | None = None) -> tuple[Path, str]:
    url = url.strip()
    cached = _URL_CACHE.get(url)
    if cached and cached[0].is_file():
        return cached

    sub_dir = _get_url_cache_dir() / hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
    sub_dir.mkdir(parents=True, exist_ok=True)

    parsed_path = urllib.parse.urlparse(url).path
    url_ext = Path(parsed_path).suffix.lower()
    if url_ext in IMAGE_EXTS or url_ext == ".gif":
        if progress_cb is not None:
            progress_cb(20, 100, "Downloading image / GIF...")
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        out_path = sub_dir / f"media{url_ext}"
        with urllib.request.urlopen(req, timeout=20) as resp, out_path.open("wb") as f:
            shutil.copyfileobj(resp, f)
        if not out_path.is_file() or out_path.stat().st_size == 0:
            raise RuntimeError("Downloaded file is empty.")
        title = Path(urllib.parse.unquote(parsed_path)).stem or "media"
        if progress_cb is not None:
            progress_cb(100, 100, "Downloaded.")
        _URL_CACHE[url] = (out_path, title)
        return out_path, title

    import yt_dlp

    def _hook(d: dict):
        if cancel_event is not None and cancel_event.is_set():
            raise ConversionCancelled("Download cancelled.")
        if progress_cb is None:
            return
        st = d.get("status")
        if st == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            pct = min(98.0, (done / total) * 100.0) if total > 0 else 0.0
            progress_cb(pct, 100, f"Downloading video: {pct:.0f}%")
        elif st == "finished":
            progress_cb(99, 100, "Processing downloaded video...")

    js_runtimes: dict[str, dict[str, str]] = {}
    deno_path = shutil.which("deno")
    if deno_path:
        js_runtimes["deno"] = {"path": deno_path}
    node_path = shutil.which("node")
    if not node_path:
        for cand in (r"C:\Program Files\nodejs\node.exe", r"C:\Program Files (x86)\nodejs\node.exe"):
            if Path(cand).is_file():
                node_path = cand
                break
    if node_path:
        js_runtimes["node"] = {"path": node_path}

    base_opts = {
        "format": (
            "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[width<=480][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=480]+bestaudio/"
            "bestvideo[width<=480]+bestaudio/"
            "best[height<=480]/best[width<=480]/best"
        ),
        "merge_output_format": "mp4",
        "outtmpl": str(sub_dir / "video.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "no_color": True,
        "ffmpeg_location": ensure_ffmpeg(
            status_cb=(lambda txt, pct: progress_cb(pct or 0, 100, txt)) if progress_cb is not None else None,
            cancel_event=cancel_event,
        ),
        "progress_hooks": [_hook],
    }
    if js_runtimes:
        base_opts["js_runtimes"] = js_runtimes
        base_opts["remote_components"] = ["ejs:github"]

    # Optional user-provided cookies.txt (next to launcher/app or in %APPDATA%\CCMediaConverter)
    launcher_dir = os.environ.get("CC_LAUNCHER_DIR", "").strip()
    cookie_candidates = [
        *([Path(launcher_dir) / "cookies.txt"] if launcher_dir else []),
        Path(sys.executable).resolve().parent / "cookies.txt",
        Path(__file__).resolve().parent / "cookies.txt",
        Path(os.environ.get("APPDATA") or str(Path.home())) / "CCMediaConverter" / "cookies.txt",
    ]
    cookie_file = next((c for c in cookie_candidates if c.is_file()), None)
    if cookie_file is not None:
        base_opts["cookiefile"] = str(cookie_file)

    def _strip_ansi(text: str) -> str:
        return re.sub(r"\x1b\[[0-9;]*m", "", text).strip()

    def _run_ydl(opts: dict):
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            file_path: Path | None = None
            req = info.get("requested_downloads") if isinstance(info, dict) else None
            if req and isinstance(req, list) and req[0].get("filepath"):
                cand = Path(req[0]["filepath"])
                if cand.is_file():
                    file_path = cand
            if file_path is None and isinstance(info, dict):
                prep = Path(ydl.prepare_filename(info))
                for cand in (prep.with_suffix(".mp4"), prep):
                    if cand.is_file():
                        file_path = cand
                        break
            if file_path is None:
                for cand in sub_dir.iterdir():
                    if cand.is_file() and cand.suffix.lower() != ".part":
                        file_path = cand
                        break
            if file_path is None:
                raise RuntimeError("Could not find downloaded file.")
            title = str((info.get("title") if isinstance(info, dict) else None) or "youtube_video")
            return file_path, title

    if progress_cb is not None:
        progress_cb(0, 100, "Fetching video info...")

    attempts: list[tuple[str, dict]] = [("default", dict(base_opts))]
    if cookie_file is None:
        visionos_opts = {k: v for k, v in base_opts.items() if k not in ("js_runtimes", "remote_components")}
        visionos_opts["extractor_args"] = {"youtube": {"player_client": ["visionos"]}}
        attempts.append(("YouTube visionos", visionos_opts))

        alt_client_opts = dict(base_opts)
        alt_client_opts["extractor_args"] = {"youtube": {"player_client": ["android_vr", "tv", "ios"]}}
        attempts.append(("YouTube alt client", alt_client_opts))

        opera_gx_dir = Path(os.environ.get("APPDATA") or "") / "Opera Software" / "Opera GX Stable"
        if opera_gx_dir.is_dir():
            gx_opts = dict(base_opts)
            gx_opts["cookiesfrombrowser"] = ("opera", str(opera_gx_dir))
            attempts.append(("Opera GX cookies", gx_opts))

        for browser in ("firefox", "edge", "chrome", "brave", "opera"):
            b_opts = dict(base_opts)
            b_opts["cookiesfrombrowser"] = (browser,)
            attempts.append((f"{browser} cookies", b_opts))

    first_err: Exception | None = None
    file_path: Path | None = None
    title = "youtube_video"
    for idx, (label, opts) in enumerate(attempts):
        if cancel_event is not None and cancel_event.is_set():
            raise ConversionCancelled("Download cancelled.")
        if idx > 0 and progress_cb is not None:
            progress_cb(0, 100, f"Retrying via {label}...")
        try:
            file_path, title = _run_ydl(opts)
            first_err = None
            break
        except ConversionCancelled:
            raise
        except Exception as exc:
            if first_err is None:
                first_err = exc
            err_lower = _strip_ansi(str(exc)).lower()
            is_bot_or_auth = any(k in err_lower for k in ("not a bot", "sign in to confirm", "cookies", "login required"))
            if idx == 0 and not is_bot_or_auth:
                break

    if first_err is not None or file_path is None:
        clean_msg = _strip_ansi(str(first_err or "Download failed."))
        if "not a bot" in clean_msg.lower() or "sign in to confirm" in clean_msg.lower():
            clean_msg = (
                "YouTube blocked unauthenticated download (Sign in to confirm you're not a bot).\n\n"
                "How to fix:\n"
                "1) Close your browser (Firefox / Chrome / Edge) and click Convert again, OR\n"
                "2) Export YouTube cookies to:\n"
                f"   {_settings_path().parent / 'cookies.txt'}"
            )
        raise RuntimeError(clean_msg) from first_err

    _URL_CACHE[url] = (file_path, title)
    return file_path, title


def load_clipboard_source(root: tk.Tk) -> tuple[str, str] | None:
    ensure_media_libs()
    try:
        clip = ImageGrab.grabclipboard()
    except Exception:
        clip = None

    if isinstance(clip, Image.Image):
        rgb = clip.convert("RGBA") if clip.mode in ("RGBA", "LA", "P") else clip.convert("RGB")
        digest = hashlib.sha1(rgb.tobytes()[:65536] + str(rgb.size).encode("ascii")).hexdigest()[:10]
        out_png = _get_url_cache_dir() / f"clip_{digest}.png"
        if not out_png.is_file():
            rgb.save(out_png, format="PNG")
        return str(out_png), f"clipboard_{digest}"

    if isinstance(clip, list):
        for item in clip:
            p = Path(item)
            if p.is_file():
                return str(p), sanitize_name(p.stem)

    try:
        txt = root.clipboard_get().strip()
    except tk.TclError:
        return None
    if len(txt) >= 2 and ((txt[0] == '"' and txt[-1] == '"') or (txt[0] == "'" and txt[-1] == "'")):
        txt = txt[1:-1].strip()
    if not txt:
        return None
    if is_url(txt):
        return txt, ""
    p = Path(txt)
    if p.is_file():
        return str(p), sanitize_name(p.stem)
    return txt, ""


def _pad_palette(raw_pal):
    pal = list(raw_pal or [])
    if len(pal) < 48:
        pal.extend([0] * (48 - len(pal)))
    else:
        pal = pal[:48]
    return pal


QUANT_MODES = ["Best (K-means)", "Balanced (MedianCut)", "Fast (Octree)"]
DITHER_MODES = ["Bayer (sharp)", "Subtle (dither)", "No dithering"]

_BAYER_CACHE: dict[tuple[int, int, float], np.ndarray] = {}


def parse_timecode(text: str) -> float | None:
    s = text.strip()
    if not s:
        return None
    parts = s.split(":")
    if len(parts) > 3:
        raise ValueError(f"Invalid time '{text}'. Use SS, MM:SS, or HH:MM:SS.")
    try:
        vals = [float(p.replace(",", ".")) for p in parts]
    except ValueError as exc:
        raise ValueError(f"Invalid time '{text}'. Use SS, MM:SS, or HH:MM:SS.") from exc
    if any(v < 0 for v in vals):
        raise ValueError("Time cannot be negative.")
    sec = 0.0
    for v in vals:
        sec = sec * 60.0 + v
    return sec


def _apply_color_mode_pil(im: Image.Image, color_mode: str) -> Image.Image:
    if color_mode == "Vivid +25%":
        im = ImageEnhance.Color(im).enhance(1.25)
        return ImageEnhance.Contrast(im).enhance(1.05)
    if color_mode == "Very vivid +50%":
        im = ImageEnhance.Color(im).enhance(1.50)
        return ImageEnhance.Contrast(im).enhance(1.08)
    return im


def _get_bayer(h: int, w: int, strength: float) -> np.ndarray:
    key = (h, w, strength)
    b = _BAYER_CACHE.get(key)
    if b is None:
        b = np.tile(_BAYER_BASE * strength, ((h + 3) // 4, (w + 3) // 4))[:h, :w, None]
        _BAYER_CACHE[key] = b
    return b


def _dither_strength(dither_mode: str) -> float:
    if dither_mode == "No dithering":
        return 0.0
    if dither_mode == "Subtle (dither)":
        return 11.0
    return 18.0


def _map_to_palette_np(im: Image.Image, raw_pal: list[int], dither_mode: str) -> np.ndarray:
    pal_f = np.array(raw_pal, dtype=np.float32).reshape(16, 3) * _RGB_WEIGHTS
    p_norm = (pal_f * pal_f).sum(axis=1)
    arr_f = np.asarray(im, dtype=np.float32)
    strength = _dither_strength(dither_mode)
    if strength > 0.0:
        arr_f = arr_f + _get_bayer(im.height, im.width, strength)
    arr_w = (arr_f * _RGB_WEIGHTS).reshape(-1, 3)
    return np.argmin(p_norm - 2.0 * (arr_w @ pal_f.T), axis=1).astype(np.uint8).reshape(im.height, im.width)


def _fast_quantize_frame(im: Image.Image, quant_mode: str, dither_mode: str) -> tuple[np.ndarray, list[int]]:
    if quant_mode == "Fast (Octree)":
        dither = Image.Dither.NONE if dither_mode == "No dithering" else Image.Dither.FLOYDSTEINBERG
        q = im.quantize(colors=16, method=Image.Quantize.FASTOCTREE, dither=dither)
        return np.asarray(q, dtype=np.uint8), _pad_palette(q.getpalette())

    kmeans = 1 if quant_mode == "Best (K-means)" else 0
    sw, sh = max(16, im.width // 4), max(16, im.height // 4)
    pal_im = im.resize((sw, sh), Image.Resampling.NEAREST).quantize(
        colors=16, method=Image.Quantize.MEDIANCUT, kmeans=kmeans, dither=Image.Dither.NONE
    )
    raw_pal = _pad_palette(pal_im.getpalette())
    return _map_to_palette_np(im, raw_pal, dither_mode), raw_pal


def _ffmpeg_dither_arg(dither_mode: str) -> str:
    if dither_mode == "No dithering":
        return "none"
    if dither_mode == "Subtle (dither)":
        return "bayer:bayer_scale=3"
    return "floyd_steinberg"


def make_dist_lut(pal_arr: np.ndarray) -> np.ndarray:
    rmean = (pal_arr[:, None, 0] + pal_arr[None, :, 0]) >> 1
    dr = pal_arr[:, None, 0] - pal_arr[None, :, 0]
    dg = pal_arr[:, None, 1] - pal_arr[None, :, 1]
    db = pal_arr[:, None, 2] - pal_arr[None, :, 2]
    return ((((512 + rmean) * dr * dr) >> 8) + 4 * dg * dg + (((767 - rmean) * db * db) >> 8)).astype(np.int32)


_IDX_CACHE: dict[tuple[int, int], np.ndarray] = {}


def encode_frame_np(q_img_or_arr, dist_lut: np.ndarray, w: int, h: int, ascii_mode: bool):
    arr = q_img_or_arr if isinstance(q_img_or_arr, np.ndarray) else np.asarray(q_img_or_arr, dtype=np.uint8)
    c = arr.reshape(h, 3, w, 2).transpose(0, 2, 1, 3).reshape(-1, 6)

    freq = (c[:, :, None] == c[:, None, :]).sum(axis=2, dtype=np.uint8)
    idx = _IDX_CACHE.setdefault((h, w), np.arange(h * w, dtype=np.intp))
    fg = c[idx, np.argmax(freq, axis=1)]
    freq2 = np.where(c == fg[:, None], 0, freq)
    bg_idx = np.argmax(freq2, axis=1)
    bg = np.where(freq2[idx, bg_idx] == 0, fg, c[idx, bg_idx])

    multi = np.any((c != fg[:, None]) & (c != bg[:, None]), axis=1)
    if np.any(multi):
        cm = c[multi]
        ca = cm[:, _PAIR_I]
        cb = cm[:, _PAIR_J]
        err = np.minimum(dist_lut[cm[:, None, :], ca[:, :, None]], dist_lut[cm[:, None, :], cb[:, :, None]]).sum(axis=2)
        best_p = np.argmin(err, axis=1)
        m_idx = np.arange(cm.shape[0])
        fg = fg.copy()
        bg = bg.copy()
        fg[multi] = ca[m_idx, best_p]
        bg[multi] = cb[m_idx, best_p]

    u = (dist_lut[c, fg[:, None]] <= dist_lut[c, bg[:, None]]).astype(np.uint8)
    mask = u[:, 0] | (u[:, 1] << 1) | (u[:, 2] << 2) | (u[:, 3] << 3) | (u[:, 4] << 4) | (u[:, 5] << 5)
    flip = (mask & 32) != 0

    fg_final = np.where(flip, bg, fg).reshape(h, w)
    bg_final = np.where(flip, fg, bg).reshape(h, w)
    mask_final = np.where(flip, (~mask) & 0x1F, mask & 0x1F).astype(np.uint8).reshape(h, w)

    if ascii_mode:
        sp = np.full((h, 1), 32, dtype=np.uint8)
        nl = np.full((h, 1), 10, dtype=np.uint8)
        out = np.concatenate(
            [(35 + mask_final), sp, HEX_LUT[fg_final], sp, HEX_LUT[bg_final], nl],
            axis=1,
        )
        return out.tobytes().decode("ascii")

    out = np.empty((h, w * 3), dtype=np.uint8)
    out[:, :w] = 128 + mask_final
    out[:, w : 2 * w] = HEX_LUT[fg_final]
    out[:, 2 * w :] = HEX_LUT[bg_final]
    return out.tobytes()


def _reconstruct_teletext_rgb(mask: np.ndarray, fg: np.ndarray, bg: np.ndarray, pal_rgb: np.ndarray, w: int, h: int) -> np.ndarray:
    px_idx = np.empty((h * 3, w * 2), dtype=np.uint8)
    px_idx[0::3, 0::2] = np.where((mask & 1) != 0, fg, bg)
    px_idx[0::3, 1::2] = np.where((mask & 2) != 0, fg, bg)
    px_idx[1::3, 0::2] = np.where((mask & 4) != 0, fg, bg)
    px_idx[1::3, 1::2] = np.where((mask & 8) != 0, fg, bg)
    px_idx[2::3, 0::2] = np.where((mask & 16) != 0, fg, bg)
    px_idx[2::3, 1::2] = bg
    return pal_rgb[px_idx]


def decode_teletext_to_rgb(frame_bytes: bytes, pal_rgb: np.ndarray, w: int, h: int) -> np.ndarray:
    ensure_media_libs()
    raw = np.frombuffer(frame_bytes, dtype=np.uint8).reshape(h, w * 3)
    mask = raw[:, :w] - 128
    fg = HEX_INV_LUT[raw[:, w : 2 * w]]
    bg = HEX_INV_LUT[raw[:, 2 * w :]]
    return _reconstruct_teletext_rgb(mask, fg, bg, pal_rgb, w, h)


def decode_dat_frames(dat_path: Path) -> tuple[list[np.ndarray], np.ndarray, int, int, int]:
    ensure_media_libs()
    lines = dat_path.read_text(encoding="ascii").splitlines()
    parts = lines[0].split()
    w, h = int(parts[0]), int(parts[1])
    if len(parts) >= 4:
        n_frames = int(parts[2])
        delay_ms = max(20, int(float(parts[3]) * 1000))
    else:
        n_frames = 1
        delay_ms = 1000
    pal_rgb = np.array([[int(x) for x in lines[1 + i].split()] for i in range(16)], dtype=np.uint8)
    frames = []
    for fi in range(n_frames):
        base = 17 + fi * h
        mask = np.empty((h, w), dtype=np.uint8)
        fg = np.empty((h, w), dtype=np.uint8)
        bg = np.empty((h, w), dtype=np.uint8)
        for r in range(h):
            m_s, f_s, b_s = lines[base + r].split(" ")
            mask[r] = np.frombuffer(m_s.encode("ascii"), dtype=np.uint8) - 35
            fg[r] = HEX_INV_LUT[np.frombuffer(f_s.encode("ascii"), dtype=np.uint8)]
            bg[r] = HEX_INV_LUT[np.frombuffer(b_s.encode("ascii"), dtype=np.uint8)]
        frames.append(_reconstruct_teletext_rgb(mask, fg, bg, pal_rgb, w, h))
    return frames, pal_rgb, w, h, delay_ms


def decode_dat_to_rgb(dat_path: Path) -> tuple[np.ndarray, np.ndarray, int, int]:
    frames, pal_rgb, w, h, _ = decode_dat_frames(dat_path)
    return frames[0], pal_rgb, w, h


def _fit_rgb(im: Image.Image, pw: int, ph: int, stretch: bool) -> Image.Image:
    rgb = im.convert("RGB")
    if stretch:
        return rgb.resize((pw, ph), Image.Resampling.LANCZOS)
    scale = min(pw / rgb.width, ph / rgb.height)
    nw, nh = max(1, round(rgb.width * scale)), max(1, round(rgb.height * scale))
    resized = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (pw, ph), (0, 0, 0))
    canvas.paste(resized, ((pw - nw) // 2, (ph - nh) // 2))
    return canvas


def sync_dfpwm_to_pocket(audio_out: Path, out_dir: Path) -> None:
    """Optionally link or copy newly converted .dfpwm into a configured Pocket Computer directory."""
    if not POCKET_OUT_DIR:
        return
    try:
        pocket_dir = Path(POCKET_OUT_DIR)
        if out_dir.resolve() != Path(DEFAULT_OUT_DIR).resolve():
            return
        if not pocket_dir.is_dir() or not audio_out.is_file():
            return
        dst = pocket_dir / audio_out.name
        dst.unlink(missing_ok=True)
        try:
            os.link(audio_out, dst)
        except OSError:
            shutil.copy2(audio_out, dst)
    except OSError:
        pass


DENOISE_MODES = ["Strong (clean)", "Medium", "Off"]


def audio_filter_args(gain_mode: str, denoise: str | bool = "Strong (clean)") -> list[str]:
    mode = "Medium" if denoise is True else ("Off" if denoise is False else denoise)
    filters = []
    if mode == "Strong (clean)":
        filters.extend(["highpass=f=110", "lowpass=f=7000", "afftdn=nr=22:nf=-20", "agate=threshold=-38dB:ratio=6:attack=10:release=120"])
        max_gain = 5
    elif mode == "Medium":
        filters.extend(["highpass=f=90", "lowpass=f=8500", "afftdn=nr=14:nf=-22"])
        max_gain = 8
    else:
        max_gain = 10

    if gain_mode == "Auto (loud)":
        filters.append(f"dynaudnorm=f=150:g=15:p=0.92:m={max_gain},alimiter=limit=0.98")
    elif gain_mode == "+6 dB":
        filters.append("volume=6dB,alimiter=limit=0.98")
    elif gain_mode == "+12 dB":
        filters.append("volume=12dB,alimiter=limit=0.98")
    elif gain_mode == "+18 dB":
        filters.append("volume=18dB,alimiter=limit=0.98")
    return ["-af", ",".join(filters)] if filters else []


def video_color_filter(color_mode: str) -> str:
    if color_mode == "Vivid +25%":
        return ",eq=saturation=1.25:contrast=1.05"
    if color_mode == "Very vivid +50%":
        return ",eq=saturation=1.50:contrast=1.08"
    return ""


def _read_exact(stream, n: int) -> bytes:
    chunks = []
    rem = n
    while rem > 0:
        chunk = stream.read(rem)
        if not chunk:
            break
        chunks.append(chunk)
        rem -= len(chunk)
    return b"".join(chunks)


def _trim_args(start_sec: float | None, end_sec: float | None) -> tuple[list[str], list[str], float | None]:
    pre: list[str] = []
    post: list[str] = []
    dur: float | None = None
    if start_sec is not None:
        pre = ["-ss", f"{start_sec:.3f}"]
    if end_sec is not None:
        s = start_sec or 0.0
        if end_sec <= s:
            raise ValueError("End time ('To') must be greater than start time ('From').")
        dur = end_sec - s
        post = ["-t", f"{dur:.3f}"]
    return pre, post, dur


def _start_audio_proc(ffmpeg: str, src: Path, audio_out: Path, gain_mode: str, denoise: str | bool = "Strong (clean)", start_sec: float | None = None, end_sec: float | None = None):
    pre_ss, post_t, _ = _trim_args(start_sec, end_sec)
    return subprocess.Popen(
        [ffmpeg, "-y", *pre_ss, "-i", str(src), *post_t, "-vn", *audio_filter_args(gain_mode, denoise), "-ac", "1", "-ar", "48000", "-c:a", "dfpwm", "-f", "dfpwm", str(audio_out)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )


def _stream_encode_frames(
    ffmpeg_cmd: list[str],
    frame_stride: int,
    enc_fn,
    video_out: Path,
    header_fn,
    extra_header: bytes,
    fps: int,
    workers: int,
    on_progress,
    pct_start: int = 5,
    err_label: str = "ffmpeg decode",
    cancel_event: threading.Event | None = None,
    est_frames_override: int | None = None,
    header_size: int = 6,
) -> int:
    proc = subprocess.Popen(
        ffmpeg_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=frame_stride * 8,
        creationflags=NO_WINDOW,
    )
    est_n = [est_frames_override or 0]
    stderr_lines: list[str] = []
    dur_re = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")

    def _drain_stderr():
        assert proc.stderr is not None
        for raw_line in proc.stderr:
            line = raw_line.decode("utf-8", errors="replace").rstrip()
            stderr_lines.append(line)
            if len(stderr_lines) > 40:
                del stderr_lines[0]
            if est_n[0] == 0:
                m = dur_re.search(line)
                if m:
                    secs = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
                    est_n[0] = max(1, int(secs * fps))

    stderr_t = threading.Thread(target=_drain_stderr, daemon=True)
    stderr_t.start()

    span = 97 - pct_start

    def _report(done_cnt: int):
        if est_n[0] > 0:
            pct = min(97, pct_start + int(done_cnt / est_n[0] * span))
            on_progress(pct, 100, f"Encoding frames {done_cnt}/{est_n[0]}...")
        else:
            pct = min(95, pct_start + int((95 - pct_start) * (1 - 1 / (1 + done_cnt / 200))))
            on_progress(pct, 100, f"Encoding frames {done_cnt}...")

    pending: deque = deque()
    max_in_flight = workers * 3
    done = 0

    try:
        with video_out.open("wb") as wf, ThreadPoolExecutor(max_workers=workers) as ex:
            wf.write(b"\x00" * header_size)
            if extra_header:
                wf.write(extra_header)
            assert proc.stdout is not None
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionCancelled("Conversion cancelled.")
                buf = _read_exact(proc.stdout, frame_stride)
                if len(buf) < frame_stride:
                    break
                pending.append(ex.submit(enc_fn, buf))
                if len(pending) >= max_in_flight:
                    wf.write(pending.popleft().result())
                    done += 1
                    if done % 32 == 0:
                        _report(done)

            while pending:
                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionCancelled("Conversion cancelled.")
                wf.write(pending.popleft().result())
                done += 1
                if done % 32 == 0:
                    _report(done)
            if done > 0 and done % 32 != 0:
                _report(done)

            proc.stdout.close()
            proc.wait()
            stderr_t.join(timeout=2)
            if proc.returncode != 0:
                raise RuntimeError(f"Error in {err_label}:\n" + "\n".join(stderr_lines)[-500:])
            if done <= 0:
                raise RuntimeError("Failed to extract any frames from the video.")
            wf.seek(0)
            wf.write(header_fn(done))
        return done
    except Exception:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()
        video_out.unlink(missing_ok=True)
        raise


def _video_vf_chain(fps_arg: str, pw: int, ph: int, stretch: bool, color_mode: str) -> str:
    color_f = video_color_filter(color_mode)
    sharp = ",unsharp=3:3:0.35:3:3:0.0"
    if stretch:
        return f"{fps_arg},scale={pw}:{ph}:flags=lanczos{sharp}{color_f}"
    return f"{fps_arg},scale={pw}:{ph}:flags=lanczos:force_original_aspect_ratio=decrease{sharp}{color_f},format=rgb24,pad={pw}:{ph}:(ow-iw)/2:(oh-ih)/2:black"


def convert_video(src: Path, out_dir: Path, name: str, include_audio: bool, stretch: bool, on_progress, gain_mode: str = "Auto (loud)", denoise: str | bool = "Strong (clean)", per_frame_palette: bool = True, color_mode: str = "Vivid +25%", quant_mode: str = "Best (K-means)", dither_mode: str = "Bayer (sharp)", start_sec: float | None = None, end_sec: float | None = None, cancel_event: threading.Event | None = None, w: int = 164, h: int = 81):
    ensure_media_libs()
    ffmpeg = ensure_ffmpeg(
        status_cb=(lambda txt, pct: on_progress(pct or 0, 100, txt)) if on_progress is not None else None,
        cancel_event=cancel_event,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    fps = 20
    hdr_size = _bin_header_size(w, h)
    pw, ph = w * 2, h * 3
    frame_px = pw * ph
    pre_ss, post_t, trim_dur = _trim_args(start_sec, end_sec)
    est_override = max(1, int(trim_dur * fps)) if trim_dur is not None else None

    audio_out = out_dir / f"{name}.dfpwm"
    audio_proc = _start_audio_proc(ffmpeg, src, audio_out, gain_mode, denoise, start_sec, end_sec) if include_audio else None
    audio_msg = ""
    completed = False

    try:
        vf_base = _video_vf_chain(f"fps={fps}", pw, ph, stretch, color_mode)
        video_out = out_dir / f"{name}.bin"
        workers = os.cpu_count() or 8

        if per_frame_palette:
            on_progress(5, 100, "Starting video decoding...")

            def _enc_buf(buf: bytes) -> bytes:
                im = Image.frombytes("RGB", (pw, ph), buf)
                q_idx, raw_pal = _fast_quantize_frame(im, quant_mode, dither_mode)
                pal_arr = np.array(raw_pal, dtype=np.int32).reshape(16, 3)
                return bytes(raw_pal) + encode_frame_np(q_idx, make_dist_lut(pal_arr), w, h, ascii_mode=False)

            n = _stream_encode_frames(
                [ffmpeg, "-y", *pre_ss, "-i", str(src), *post_t, "-an", "-vf", vf_base, "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                frame_px * 3,
                _enc_buf,
                video_out,
                lambda cnt: _pack_bin_header(w, h, fps, True, cnt),
                b"",
                fps,
                workers,
                on_progress,
                pct_start=5,
                err_label="ffmpeg decode",
                cancel_event=cancel_event,
                est_frames_override=est_override,
                header_size=hdr_size,
            )
        else:
            with tempfile.TemporaryDirectory() as tmp:
                pal_png = Path(tmp) / "pal.png"

                on_progress(10, 100, "Computing 16-color palette (ffmpeg)...")
                vf_pal = _video_vf_chain("fps=4", pw, ph, stretch, color_mode) + ",palettegen=max_colors=16:reserve_transparent=0:stats_mode=diff"
                res_p = subprocess.run(
                    [ffmpeg, "-y", *pre_ss, "-i", str(src), *post_t, "-an", "-vf", vf_pal, str(pal_png)],
                    capture_output=True,
                    text=True,
                    creationflags=NO_WINDOW,
                )
                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionCancelled("Conversion cancelled.")
                if res_p.returncode != 0:
                    raise RuntimeError(f"FFmpeg palettegen error:\n{res_p.stderr[-500:]}")

                with Image.open(pal_png) as pim:
                    prgb = pim.convert("RGB")
                    raw_pal = []
                    for i in range(16):
                        r, g, b = prgb.getpixel((i, 0))
                        raw_pal.extend((r, g, b))
                pal_arr = np.array(raw_pal, dtype=np.int32).reshape(16, 3)
                dist_lut = make_dist_lut(pal_arr)

                on_progress(25, 100, "Quantizing and encoding frames...")

                def _enc_buf(buf: bytes) -> bytes:
                    arr = np.frombuffer(buf[:frame_px], dtype=np.uint8).reshape(ph, pw) & 0x0F
                    return encode_frame_np(arr, dist_lut, w, h, ascii_mode=False)

                n = _stream_encode_frames(
                    [ffmpeg, "-y", *pre_ss, "-i", str(src), "-i", str(pal_png), *post_t, "-an", "-lavfi", f"{vf_base}[x];[x][1:v]paletteuse=dither={_ffmpeg_dither_arg(dither_mode)}", "-f", "rawvideo", "-pix_fmt", "pal8", "pipe:1"],
                    frame_px + 1024,
                    _enc_buf,
                    video_out,
                    lambda cnt: _pack_bin_header(w, h, fps, False, cnt),
                    bytes(raw_pal),
                    fps,
                    workers,
                    on_progress,
                    pct_start=25,
                    err_label="ffmpeg paletteuse",
                    cancel_event=cancel_event,
                    est_frames_override=est_override,
                    header_size=hdr_size,
                )

        if audio_proc is not None:
            if audio_proc.poll() is None:
                on_progress(98, 100, "Finalizing audio...")
            while audio_proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionCancelled("Conversion cancelled.")
                time.sleep(0.1)
            if audio_proc.returncode == 0 and audio_out.exists() and audio_out.stat().st_size > 0:
                sync_dfpwm_to_pocket(audio_out, out_dir)
                audio_msg = f" + {name}.dfpwm"
            elif audio_out.exists():
                audio_out.unlink(missing_ok=True)
        completed = True
    finally:
        if audio_proc is not None and audio_proc.poll() is None:
            audio_proc.terminate()
            audio_proc.wait()
        if not completed and include_audio:
            audio_out.unlink(missing_ok=True)

    return f"Done: {name}.bin{audio_msg} ({n} frames @ {fps} FPS)"


def convert_gif(src: Path, out_dir: Path, name: str, stretch: bool, on_progress, quant_mode: str = "Best (K-means)", dither_mode: str = "Bayer (sharp)", color_mode: str = "Vivid +25%", cancel_event: threading.Event | None = None, w: int = 164, h: int = 81):
    ensure_media_libs()
    out_dir.mkdir(parents=True, exist_ok=True)
    pw, ph = w * 2, h * 3

    on_progress(10, 100, "Loading GIF...")
    frames: list[Image.Image] = []
    with Image.open(src) as im:
        total = getattr(im, "n_frames", 1)
        step = max(1, (total + 59) // 60)
        raw_dur = im.info.get("duration", 100) or 100
        delay = max(0.10, round((raw_dur * step) / 1000.0, 2))

        for idx in range(0, total, step):
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionCancelled("Conversion cancelled.")
            im.seek(idx)
            frames.append(_apply_color_mode_pil(_fit_rgb(im, pw, ph, stretch), color_mode))

    on_progress(35, 100, "Computing palette...")
    sample_step = max(1, len(frames) // 24)
    sampled = frames[::sample_step][:24]
    sheet = Image.new("RGB", (pw, ph * len(sampled)))
    for i, fr in enumerate(sampled):
        sheet.paste(fr, (0, i * ph))

    q_method = Image.Quantize.FASTOCTREE if quant_mode == "Fast (Octree)" else Image.Quantize.MEDIANCUT
    q_kmeans = 1 if quant_mode == "Best (K-means)" else 0
    pal_img = sheet.quantize(colors=16, method=q_method, kmeans=q_kmeans, dither=Image.Dither.NONE)
    raw_pal = _pad_palette(pal_img.getpalette())
    pal_arr = np.array(raw_pal, dtype=np.int32).reshape(16, 3)
    dist_lut = make_dist_lut(pal_arr)

    def _enc_gif_frame(fr: Image.Image) -> str:
        q_idx = _map_to_palette_np(fr, raw_pal, dither_mode)
        return encode_frame_np(q_idx, dist_lut, w, h, ascii_mode=True)

    out_file = out_dir / f"{name}.dat"
    workers = os.cpu_count() or 8
    try:
        with out_file.open("w", encoding="ascii", newline="\n") as f, ThreadPoolExecutor(max_workers=workers) as ex:
            f.write(f"{w} {h} {len(frames)} {delay}\n")
            for r, g, b in pal_arr:
                f.write(f"{r} {g} {b}\n")
            for idx, row_txt in enumerate(ex.map(_enc_gif_frame, frames)):
                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionCancelled("Conversion cancelled.")
                f.write(row_txt)
                pct = 40 + int((idx + 1) / len(frames) * 60)
                on_progress(pct, 100, f"Encoding frame {idx + 1}/{len(frames)}...")
    except Exception:
        out_file.unlink(missing_ok=True)
        raise

    return f"Done: {name}.dat ({len(frames)} frames)"


def convert_image(src_or_img, out_dir: Path, name: str, w: int, h: int, stretch: bool, on_progress, quant_mode: str = "Best (K-means)", dither_mode: str = "Bayer (sharp)", color_mode: str = "Vivid +25%"):
    ensure_media_libs()
    out_dir.mkdir(parents=True, exist_ok=True)
    pw, ph = w * 2, h * 3
    on_progress(30, 100, "Converting image...")

    if isinstance(src_or_img, Image.Image):
        canvas = _apply_color_mode_pil(_fit_rgb(src_or_img, pw, ph, stretch), color_mode)
    else:
        with Image.open(src_or_img) as im:
            canvas = _apply_color_mode_pil(_fit_rgb(im, pw, ph, stretch), color_mode)

    q_idx, raw_pal = _fast_quantize_frame(canvas, quant_mode, dither_mode)
    pal_arr = np.array(raw_pal, dtype=np.int32).reshape(16, 3)
    text_rows = encode_frame_np(q_idx, make_dist_lut(pal_arr), w, h, ascii_mode=True)

    out_file = out_dir / f"{name}.dat"
    with out_file.open("w", encoding="ascii", newline="\n") as f:
        f.write(f"{w} {h}\n")
        for r, g, b in pal_arr:
            f.write(f"{r} {g} {b}\n")
        f.write(text_rows)

    on_progress(100, 100, "Done!")
    return f"Done: {name}.dat ({pw}x{ph} px)"


def convert_audio(src: Path, out_dir: Path, name: str, on_progress, gain_mode: str = "Auto (loud)", denoise: str | bool = "Strong (clean)", start_sec: float | None = None, end_sec: float | None = None, cancel_event: threading.Event | None = None):
    ffmpeg = ensure_ffmpeg(
        status_cb=(lambda txt, pct: on_progress(pct or 0, 100, txt)) if on_progress is not None else None,
        cancel_event=cancel_event,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    audio_out = out_dir / f"{name}.dfpwm"
    pre_ss, post_t, _ = _trim_args(start_sec, end_sec)

    on_progress(20, 100, "Converting audio (.dfpwm)...")
    proc = subprocess.Popen(
        [ffmpeg, "-y", *pre_ss, "-i", str(src), *post_t, "-vn", *audio_filter_args(gain_mode, denoise), "-ac", "1", "-ar", "48000", "-c:a", "dfpwm", "-f", "dfpwm", str(audio_out)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=NO_WINDOW,
    )
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                proc.wait()
                audio_out.unlink(missing_ok=True)
                raise ConversionCancelled("Conversion cancelled.")
            time.sleep(0.1)
        stderr_txt = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        if proc.returncode != 0 or not audio_out.exists() or audio_out.stat().st_size == 0:
            audio_out.unlink(missing_ok=True)
            raise RuntimeError(f"Audio conversion error:\n{stderr_txt[-500:]}")
    except Exception:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()
        raise

    sync_dfpwm_to_pocket(audio_out, out_dir)
    on_progress(100, 100, "Done!")
    return f"Done: {name}.dfpwm ({audio_out.stat().st_size / 1024:.1f} KB)"


def _probe_video_duration(ffmpeg: str, src: Path) -> float:
    res = subprocess.run(
        [ffmpeg, "-i", str(src)],
        capture_output=True,
        text=True,
        errors="replace",
        creationflags=NO_WINDOW,
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr or "")
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def _render_short_video_preview(
    src: Path,
    start_sec: float,
    duration_sec: float,
    stretch: bool,
    per_frame_palette: bool,
    color_mode: str,
    quant_mode: str = "Best (K-means)",
    dither_mode: str = "Bayer (sharp)",
    w: int = 164,
    h: int = 81,
) -> tuple[list[tuple[np.ndarray, np.ndarray]], int]:
    ensure_media_libs()
    ffmpeg = ensure_ffmpeg()
    fps = 20
    pw, ph = w * 2, h * 3
    frame_px = pw * ph
    max_frames = max(1, int(duration_sec * fps))
    vf_base = _video_vf_chain(f"fps={fps}", pw, ph, stretch, color_mode)
    workers = os.cpu_count() or 8

    if per_frame_palette:
        stride = frame_px * 3
        proc = subprocess.Popen(
            [ffmpeg, "-y", "-ss", f"{start_sec:.2f}", "-t", f"{duration_sec:.2f}", "-i", str(src), "-an", "-vf", vf_base, "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=stride * 8,
            creationflags=NO_WINDOW,
        )
        raw_frames = []
        assert proc.stdout is not None
        while len(raw_frames) < max_frames:
            buf = _read_exact(proc.stdout, stride)
            if len(buf) < stride:
                break
            raw_frames.append(buf)
        proc.stdout.close()
        if proc.poll() is None:
            proc.terminate()
        proc.wait()

        def _enc_dec(buf: bytes) -> tuple[np.ndarray, np.ndarray]:
            im = Image.frombytes("RGB", (pw, ph), buf)
            q_idx, raw_pal = _fast_quantize_frame(im, quant_mode, dither_mode)
            pal_arr = np.array(raw_pal, dtype=np.int32).reshape(16, 3)
            pal_u8 = pal_arr.astype(np.uint8)
            fb = encode_frame_np(q_idx, make_dist_lut(pal_arr), w, h, ascii_mode=False)
            return decode_teletext_to_rgb(fb, pal_u8, w, h), pal_u8

        with ThreadPoolExecutor(max_workers=workers) as ex:
            return list(ex.map(_enc_dec, raw_frames)), fps

    with tempfile.TemporaryDirectory() as tmp:
        pal_png = Path(tmp) / "pal.png"
        vf_pal = _video_vf_chain("fps=4", pw, ph, stretch, color_mode) + ",palettegen=max_colors=16:reserve_transparent=0:stats_mode=diff"
        res_p = subprocess.run(
            [ffmpeg, "-y", "-ss", f"{start_sec:.2f}", "-t", f"{duration_sec:.2f}", "-i", str(src), "-an", "-vf", vf_pal, str(pal_png)],
            capture_output=True,
            text=True,
            creationflags=NO_WINDOW,
        )
        if res_p.returncode != 0:
            raise RuntimeError(f"FFmpeg palettegen error:\n{res_p.stderr[-500:]}")
        with Image.open(pal_png) as pim:
            prgb = pim.convert("RGB")
            raw_pal = []
            for i in range(16):
                r, g, b = prgb.getpixel((i, 0))
                raw_pal.extend((r, g, b))
        pal_arr = np.array(raw_pal, dtype=np.int32).reshape(16, 3)
        pal_u8 = pal_arr.astype(np.uint8)
        dist_lut = make_dist_lut(pal_arr)

        stride = frame_px + 1024
        proc = subprocess.Popen(
            [ffmpeg, "-y", "-ss", f"{start_sec:.2f}", "-t", f"{duration_sec:.2f}", "-i", str(src), "-i", str(pal_png), "-an", "-lavfi", f"{vf_base}[x];[x][1:v]paletteuse=dither={_ffmpeg_dither_arg(dither_mode)}", "-f", "rawvideo", "-pix_fmt", "pal8", "pipe:1"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=stride * 8,
            creationflags=NO_WINDOW,
        )
        raw_frames = []
        assert proc.stdout is not None
        while len(raw_frames) < max_frames:
            buf = _read_exact(proc.stdout, stride)
            if len(buf) < stride:
                break
            raw_frames.append(buf)
        proc.stdout.close()
        if proc.poll() is None:
            proc.terminate()
        proc.wait()

        def _enc_dec_pal8(buf: bytes) -> tuple[np.ndarray, np.ndarray]:
            arr = np.frombuffer(buf[:frame_px], dtype=np.uint8).reshape(ph, pw) & 0x0F
            fb = encode_frame_np(arr, dist_lut, w, h, ascii_mode=False)
            return decode_teletext_to_rgb(fb, pal_u8, w, h), pal_u8

        with ThreadPoolExecutor(max_workers=workers) as ex:
            return list(ex.map(_enc_dec_pal8, raw_frames)), fps


def _render_short_audio_preview(
    src: Path,
    start_sec: float,
    duration_sec: float,
    gain_mode: str = "Auto (loud)",
    denoise: str | bool = "Strong (clean)",
) -> bytes | None:
    ffmpeg = ensure_ffmpeg()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dfpwm = Path(tmp) / "preview.dfpwm"
        res = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-ss",
                f"{start_sec:.2f}",
                "-t",
                f"{duration_sec:.2f}",
                "-i",
                str(src),
                "-vn",
                *audio_filter_args(gain_mode, denoise),
                "-ac",
                "1",
                "-ar",
                "48000",
                "-c:a",
                "dfpwm",
                "-f",
                "dfpwm",
                str(tmp_dfpwm),
            ],
            capture_output=True,
            creationflags=NO_WINDOW,
        )
        if res.returncode != 0 or not tmp_dfpwm.is_file() or tmp_dfpwm.stat().st_size == 0:
            return None
        return _decode_dfpwm_to_pcm(tmp_dfpwm)


def _render_image_preview(src: Path, w: int, h: int, stretch: bool, quant_mode: str = "Best (K-means)", dither_mode: str = "Bayer (sharp)", color_mode: str = "Vivid +25%") -> tuple[np.ndarray, np.ndarray]:
    ensure_media_libs()
    pw, ph = w * 2, h * 3
    with Image.open(src) as im:
        canvas = _apply_color_mode_pil(_fit_rgb(im, pw, ph, stretch), color_mode)
    q_idx, raw_pal = _fast_quantize_frame(canvas, quant_mode, dither_mode)
    pal_arr = np.array(raw_pal, dtype=np.int32).reshape(16, 3)
    pal_u8 = pal_arr.astype(np.uint8)
    fb = encode_frame_np(q_idx, make_dist_lut(pal_arr), w, h, ascii_mode=False)
    return decode_teletext_to_rgb(fb, pal_u8, w, h), pal_u8


def _render_gif_preview(src: Path, stretch: bool, max_frames: int = 100, quant_mode: str = "Best (K-means)", dither_mode: str = "Bayer (sharp)", color_mode: str = "Vivid +25%", w: int = 164, h: int = 81) -> tuple[list[tuple[np.ndarray, np.ndarray]], int]:
    ensure_media_libs()
    pw, ph = w * 2, h * 3
    frames: list[Image.Image] = []
    with Image.open(src) as im:
        total = getattr(im, "n_frames", 1)
        step = max(1, (total + max_frames - 1) // max_frames)
        raw_dur = im.info.get("duration", 100) or 100
        delay = max(0.05, (raw_dur * step) / 1000.0)
        fps = max(1, min(20, round(1.0 / delay)))

        for idx in range(0, total, step):
            im.seek(idx)
            frames.append(_apply_color_mode_pil(_fit_rgb(im, pw, ph, stretch), color_mode))
            if len(frames) >= max_frames:
                break

    sample_step = max(1, len(frames) // 24)
    sampled = frames[::sample_step][:24]
    sheet = Image.new("RGB", (pw, ph * len(sampled)))
    for i, fr in enumerate(sampled):
        sheet.paste(fr, (0, i * ph))

    q_method = Image.Quantize.FASTOCTREE if quant_mode == "Fast (Octree)" else Image.Quantize.MEDIANCUT
    q_kmeans = 1 if quant_mode == "Best (K-means)" else 0
    pal_img = sheet.quantize(colors=16, method=q_method, kmeans=q_kmeans, dither=Image.Dither.NONE)
    raw_pal = _pad_palette(pal_img.getpalette())
    pal_arr = np.array(raw_pal, dtype=np.int32).reshape(16, 3)
    pal_u8 = pal_arr.astype(np.uint8)
    dist_lut = make_dist_lut(pal_arr)

    out = []
    for fr in frames:
        q_idx = _map_to_palette_np(fr, raw_pal, dither_mode)
        fb = encode_frame_np(q_idx, dist_lut, w, h, ascii_mode=False)
        out.append((decode_teletext_to_rgb(fb, pal_u8, w, h), pal_u8))
    return out, fps


def run_self_test():
    ensure_media_libs()
    assert len(FFMPEG_ZIP_SHA256) == 64
    ffmpeg = ensure_ffmpeg()
    res = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True, creationflags=NO_WINDOW)
    if res.returncode != 0:
        raise RuntimeError("ffmpeg -version failed")
    with tempfile.TemporaryDirectory() as tmp:
        img = Image.new("RGB", (64, 64), (200, 100, 50))
        convert_image(img, Path(tmp), "test", 164, 81, True, lambda *_: None)
        lines = (Path(tmp) / "test.dat").read_text(encoding="ascii").splitlines()
        assert len(lines) == 1 + 16 + 81
        assert lines[0] == "164 81"

        q = img.resize((328, 243)).quantize(colors=16, method=Image.Quantize.MAXCOVERAGE)
        pal_arr = np.array(_pad_palette(q.getpalette()), dtype=np.int32).reshape(16, 3)
        raw_bin = encode_frame_np(q, make_dist_lut(pal_arr), 164, 81, ascii_mode=False)
        assert len(raw_bin) == 164 * 81 * 3

        rgb_bin = decode_teletext_to_rgb(raw_bin, pal_arr.astype(np.uint8), 164, 81)
        assert rgb_bin.shape == (243, 328, 3) and rgb_bin.dtype == np.uint8
        rgb_dat, _, dw, dh = decode_dat_to_rgb(Path(tmp) / "test.dat")
        assert (dw, dh) == (164, 81) and rgb_dat.shape == (243, 328, 3) and rgb_dat.dtype == np.uint8
        devs = list_audio_output_devices()
        assert len(devs) >= 1 and devs[0][0] == WAVE_MAPPER
        ap = PcmAudioPlayer(b"\x00\x00" * 48000)
        assert ap.duration() == 1.0
    assert is_url("https://youtu.be/dQw4w9WgXcQ")
    assert is_url("http://www.youtube.com/watch?v=test")
    assert not is_url(r"C:\video\test.mp4")
    assert parse_timecode("") is None
    assert parse_timecode("45") == 45.0
    assert parse_timecode("1:30") == 90.0
    assert parse_timecode("01:02:03.5") == 3723.5
    sat_img = _apply_color_mode_pil(Image.new("RGB", (8, 8), (200, 100, 50)), "Vivid +25%")
    assert sat_img.size == (8, 8)
    pal16 = [0, 0, 0, 255, 0, 0, 0, 255, 0, 0, 0, 255] + [128, 128, 128] * 12
    mapped = _map_to_palette_np(Image.new("RGB", (6, 6), (250, 10, 10)), pal16, "No dithering")
    assert mapped.shape == (6, 6) and int(mapped[0, 0]) == 1
    cell3 = np.array([[1, 1], [1, 2], [3, 3]], dtype=np.uint8)
    pal_arr3 = np.array(pal16, dtype=np.int32).reshape(16, 3)
    enc3 = encode_frame_np(cell3, make_dist_lut(pal_arr3), 1, 1, ascii_mode=False)
    assert len(enc3) == 3
    assert blocks_to_chars(8, 6) == (164, 81)
    assert blocks_to_chars(16, 12) == (334, 166)
    assert blocks_to_chars(4, 3) == (78, 38)
    import io
    h1 = _pack_bin_header(164, 81, 20, True, 1234)
    assert len(h1) == 6
    assert _read_bin_header(io.BytesIO(h1)) == (164, 81, 20, True, 1234, 6)
    h2 = _pack_bin_header(334, 166, 20, False, 56789)
    assert len(h2) == 9
    assert _read_bin_header(io.BytesIO(h2)) == (334, 166, 20, False, 56789, 9)
    import yt_dlp
    assert hasattr(yt_dlp, "YoutubeDL")
    print("SELF-TEST OK")


WAVE_MAPPER = 0xFFFFFFFF


class _WAVEOUTCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
        ("dwSupport", wintypes.DWORD),
    ]


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class _WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_void_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_size_t),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_size_t),
    ]


_winmm = ctypes.windll.winmm
_winmm.waveOutGetNumDevs.argtypes = []
_winmm.waveOutGetNumDevs.restype = wintypes.UINT
_winmm.waveOutGetDevCapsW.argtypes = [wintypes.UINT, ctypes.POINTER(_WAVEOUTCAPSW), wintypes.UINT]
_winmm.waveOutGetDevCapsW.restype = wintypes.UINT
_winmm.waveOutOpen.argtypes = [ctypes.POINTER(wintypes.HANDLE), wintypes.UINT, ctypes.POINTER(_WAVEFORMATEX), ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]
_winmm.waveOutOpen.restype = wintypes.UINT
_winmm.waveOutPrepareHeader.argtypes = [wintypes.HANDLE, ctypes.POINTER(_WAVEHDR), wintypes.UINT]
_winmm.waveOutPrepareHeader.restype = wintypes.UINT
_winmm.waveOutWrite.argtypes = [wintypes.HANDLE, ctypes.POINTER(_WAVEHDR), wintypes.UINT]
_winmm.waveOutWrite.restype = wintypes.UINT
_winmm.waveOutReset.argtypes = [wintypes.HANDLE]
_winmm.waveOutReset.restype = wintypes.UINT
_winmm.waveOutUnprepareHeader.argtypes = [wintypes.HANDLE, ctypes.POINTER(_WAVEHDR), wintypes.UINT]
_winmm.waveOutUnprepareHeader.restype = wintypes.UINT
_winmm.waveOutClose.argtypes = [wintypes.HANDLE]
_winmm.waveOutClose.restype = wintypes.UINT


def list_audio_output_devices() -> list[tuple[int, str]]:
    out = [(WAVE_MAPPER, "Default (Windows)")]
    try:
        n = _winmm.waveOutGetNumDevs()
        for i in range(n):
            caps = _WAVEOUTCAPSW()
            if _winmm.waveOutGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                out.append((i, caps.szPname))
    except Exception:
        pass
    return out


def _decode_dfpwm_to_pcm(dfpwm_path: Path) -> bytes:
    ffmpeg = ensure_ffmpeg()
    res = subprocess.run(
        [ffmpeg, "-v", "error", "-f", "dfpwm", "-ar", "48000", "-ac", "1", "-i", str(dfpwm_path), "-f", "s16le", "-ar", "48000", "-ac", "1", "pipe:1"],
        capture_output=True,
        creationflags=NO_WINDOW,
    )
    if res.returncode != 0 or not res.stdout:
        raise RuntimeError("Error decoding .dfpwm audio.")
    return res.stdout


class PcmAudioPlayer:
    def __init__(self, pcm: bytes, sample_rate: int = 48000, device_id: int = WAVE_MAPPER):
        self.pcm = pcm
        self.sample_rate = sample_rate
        self.device_id = device_id
        self._hwo: wintypes.HANDLE | None = None
        self._hdr: _WAVEHDR | None = None
        self._buf = None
        self._lock = threading.Lock()

    def duration(self) -> float:
        return len(self.pcm) / (self.sample_rate * 2)

    def set_device(self, device_id: int):
        self.device_id = device_id

    def _stop_locked(self):
        if self._hwo is not None:
            _winmm.waveOutReset(self._hwo)
            if self._hdr is not None:
                _winmm.waveOutUnprepareHeader(self._hwo, ctypes.byref(self._hdr), ctypes.sizeof(self._hdr))
            _winmm.waveOutClose(self._hwo)
            self._hwo = None
        self._hdr = None
        self._buf = None

    def play_from(self, sec: float):
        with self._lock:
            self._stop_locked()
            byte_off = max(0, int(sec * self.sample_rate) * 2)
            if byte_off >= len(self.pcm):
                return
            slice_bytes = self.pcm[byte_off:]
            buf = ctypes.create_string_buffer(slice_bytes, len(slice_bytes))
            sr = self.sample_rate
            wfx = _WAVEFORMATEX(1, 1, sr, sr * 2, 2, 16, 0)
            hwo = wintypes.HANDLE()
            rc = _winmm.waveOutOpen(ctypes.byref(hwo), self.device_id, ctypes.byref(wfx), 0, 0, 0)
            if rc != 0:
                raise RuntimeError(f"waveOutOpen error {rc}")
            hdr = _WAVEHDR()
            hdr.lpData = ctypes.cast(buf, ctypes.c_void_p)
            hdr.dwBufferLength = len(slice_bytes)
            rc = _winmm.waveOutPrepareHeader(hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
            if rc != 0:
                _winmm.waveOutClose(hwo)
                raise RuntimeError(f"waveOutPrepareHeader error {rc}")
            rc = _winmm.waveOutWrite(hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
            if rc != 0:
                _winmm.waveOutReset(hwo)
                _winmm.waveOutUnprepareHeader(hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
                _winmm.waveOutClose(hwo)
                raise RuntimeError(f"waveOutWrite error {rc}")
            self._buf = buf
            self._hdr = hdr
            self._hwo = hwo

    def stop(self):
        with self._lock:
            self._stop_locked()


DARK = {
    "bg": "#11141a",
    "card": "#1a1f29",
    "input": "#232a36",
    "border": "#2d3544",
    "fg": "#e6edf3",
    "muted": "#8b949e",
    "accent": "#3b82f6",
    "accent_hover": "#2563eb",
    "danger": "#dc2626",
    "danger_hover": "#b91c1c",
}


def apply_dark_titlebar(win: tk.Misc) -> None:
    if sys.platform != "win32":
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        val = ctypes.c_int(1)
        dwm = ctypes.windll.dwmapi
        for attr in (20, 19):
            dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), ctypes.c_uint(attr), ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def _apply_window_icon(win: tk.Misc) -> None:
    try:
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        ico = base / "assets" / "icon.ico"
        if ico.is_file():
            if isinstance(win, tk.Tk):
                win.iconbitmap(default=str(ico))
            else:
                win.iconbitmap(str(ico))
    except Exception:
        pass


def style_dark_window(win: tk.Misc) -> None:
    win.configure(bg=DARK["bg"])
    apply_dark_titlebar(win)
    _apply_window_icon(win)


def style_dark_scale(scale: tk.Scale, bg: str | None = None) -> None:
    scale.configure(
        bg=bg or DARK["bg"],
        fg=DARK["fg"],
        troughcolor=DARK["input"],
        activebackground=DARK["accent"],
        highlightthickness=0,
        bd=0,
        sliderrelief="flat",
    )


def setup_dark_theme(root: tk.Tk) -> None:
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(bg=DARK["bg"])
    root.option_add("*Font", ("Segoe UI", 9))
    root.option_add("*TCombobox*Listbox*Background", DARK["input"])
    root.option_add("*TCombobox*Listbox*Foreground", DARK["fg"])
    root.option_add("*TCombobox*Listbox*selectBackground", DARK["accent"])
    root.option_add("*TCombobox*Listbox*selectForeground", "#ffffff")

    style.configure(".", background=DARK["bg"], foreground=DARK["fg"], bordercolor=DARK["border"], darkcolor=DARK["border"], lightcolor=DARK["border"])
    style.configure("TFrame", background=DARK["bg"])
    style.configure("Card.TFrame", background=DARK["card"], bordercolor=DARK["border"], borderwidth=1, relief="solid")
    style.configure("TLabel", background=DARK["bg"], foreground=DARK["fg"])
    style.configure("Title.TLabel", background=DARK["bg"], foreground="#ffffff", font=("Segoe UI", 13, "bold"))
    style.configure("Subtitle.TLabel", background=DARK["bg"], foreground=DARK["muted"], font=("Segoe UI", 9))
    style.configure("Card.TLabel", background=DARK["card"], foreground=DARK["fg"])
    style.configure("Section.TLabel", background=DARK["card"], foreground="#93c5fd", font=("Segoe UI", 9, "bold"))
    style.configure("Muted.TLabel", background=DARK["card"], foreground=DARK["muted"], font=("Segoe UI", 8))

    style.configure("TEntry", fieldbackground=DARK["input"], foreground=DARK["fg"], insertcolor=DARK["fg"], bordercolor=DARK["border"], padding=4)
    style.configure("TCombobox", fieldbackground=DARK["input"], background=DARK["input"], foreground=DARK["fg"], arrowcolor=DARK["fg"], bordercolor=DARK["border"], padding=4)
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", DARK["input"]), ("disabled", DARK["bg"])],
        selectbackground=[("readonly", DARK["input"])],
        selectforeground=[("readonly", DARK["fg"])],
        background=[("active", DARK["border"]), ("readonly", DARK["input"])],
        foreground=[("disabled", DARK["muted"])],
    )

    style.configure("TCheckbutton", background=DARK["bg"], foreground=DARK["fg"], indicatorcolor=DARK["input"], indicatorrelief="flat")
    style.map("TCheckbutton", background=[("active", DARK["bg"])], indicatorcolor=[("selected", DARK["accent"]), ("!selected", DARK["input"])])
    style.configure("Card.TCheckbutton", background=DARK["card"], foreground=DARK["fg"], indicatorcolor=DARK["input"], indicatorrelief="flat")
    style.map("Card.TCheckbutton", background=[("active", DARK["card"])], indicatorcolor=[("selected", DARK["accent"]), ("!selected", DARK["input"])])

    style.configure("TButton", background=DARK["input"], foreground=DARK["fg"], bordercolor=DARK["border"], padding=(10, 5), relief="flat")
    style.map("TButton", background=[("active", DARK["border"]), ("disabled", DARK["bg"])], foreground=[("disabled", DARK["muted"])])

    style.configure("Primary.TButton", background=DARK["accent"], foreground="#ffffff", bordercolor=DARK["accent"], padding=(14, 6), font=("Segoe UI", 9, "bold"), relief="flat")
    style.map("Primary.TButton", background=[("active", DARK["accent_hover"]), ("disabled", DARK["input"])], foreground=[("disabled", DARK["muted"])])

    style.configure("Danger.TButton", background=DARK["input"], foreground="#fca5a5", bordercolor=DARK["border"], padding=(10, 6), relief="flat")
    style.map("Danger.TButton", background=[("active", DARK["danger"]), ("!disabled", "#3b1d24"), ("disabled", DARK["bg"])], foreground=[("active", "#ffffff"), ("disabled", DARK["muted"])])

    style.configure("Preset.TButton", background=DARK["card"], foreground="#cbd5e1", bordercolor=DARK["border"], padding=(8, 3), font=("Segoe UI", 8), relief="flat")
    style.map("Preset.TButton", background=[("active", DARK["border"])])

    style.configure("Horizontal.TProgressbar", troughcolor=DARK["input"], background=DARK["accent"], bordercolor=DARK["border"], lightcolor=DARK["accent"], darkcolor=DARK["accent"], thickness=10)
    apply_dark_titlebar(root)


def _fmt_mmss(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


def _preview_display_size(pw: int, ph: int) -> tuple[int, int]:
    max_w, max_h = 800, 520
    if pw <= 360 and ph <= 260:
        dw, dh = pw * 2, ph * 2
    else:
        dw, dh = pw, ph
    if dw > max_w or dh > max_h:
        scale = min(max_w / dw, max_h / dh)
        dw, dh = max(1, int(dw * scale)), max(1, int(dh * scale))
    return dw, dh


def _rgb_to_photo(rgb: np.ndarray) -> ImageTk.PhotoImage:
    im = Image.fromarray(rgb, mode="RGB")
    dw, dh = _preview_display_size(im.width, im.height)
    if (dw, dh) != (im.width, im.height):
        im = im.resize((dw, dh), Image.Resampling.NEAREST)
    return ImageTk.PhotoImage(im)


def _init_palette_canvas(canvas: tk.Canvas, width: int) -> list[int]:
    cw = max(16, width)
    step = cw / 16.0
    return [canvas.create_rectangle(i * step, 0, (i + 1) * step, 18, fill="#000000", outline="") for i in range(16)]


def _update_palette_canvas(canvas: tk.Canvas, rect_ids: list[int], pal_rgb: np.ndarray):
    for i, rid in enumerate(rect_ids):
        r, g, b = int(pal_rgb[i, 0]), int(pal_rgb[i, 1]), int(pal_rgb[i, 2])
        canvas.itemconfig(rid, fill=f"#{r:02x}{g:02x}{b:02x}")


def open_bin_preview(parent: tk.Tk, bin_path: Path, audio_path: Path | None = None):
    ensure_media_libs()
    fh = bin_path.open("rb")
    parsed = _read_bin_header(fh)
    if parsed is None:
        fh.close()
        messagebox.showerror("Error", "Invalid .bin file.")
        return
    w, h, fps, per_frame, n, header_len = parsed
    if n <= 0:
        fh.close()
        messagebox.showerror("Error", "Video contains no frames.")
        return

    global_pal = np.frombuffer(fh.read(48), dtype=np.uint8).reshape(16, 3) if not per_frame else None
    data_offset = header_len if per_frame else (header_len + 48)
    frame_len = (48 + w * h * 3) if per_frame else (w * h * 3)

    if audio_path is None:
        cand = bin_path.with_suffix(".dfpwm")
        if cand.is_file():
            audio_path = cand

    win = tk.Toplevel(parent)
    win.title(f"In-Game Preview: {bin_path.name}")
    win.resizable(False, False)
    style_dark_window(win)

    disp_w, _ = _preview_display_size(w * 2, h * 3)
    img_lbl = tk.Label(win, bg="black")
    img_lbl.pack(padx=8, pady=(8, 4))

    pal_canvas = tk.Canvas(win, width=disp_w, height=18, highlightthickness=0, bg="black")
    pal_canvas.pack(padx=8, pady=(0, 6))
    pal_rects = _init_palette_canvas(pal_canvas, disp_w)
    if not per_frame and global_pal is not None:
        _update_palette_canvas(pal_canvas, pal_rects, global_pal)

    ctrl = ttk.Frame(win)
    ctrl.pack(fill="x", padx=8, pady=(0, 4))

    audio_ctrl = ttk.Frame(win)
    audio_ctrl.pack(fill="x", padx=8, pady=(0, 8))

    devices = list_audio_output_devices()
    dev_names = [name for _, name in devices]
    dev_map = {name: did for did, name in devices}

    mute_var = tk.BooleanVar(value=False)
    dev_var = tk.StringVar(value=dev_names[0])
    audio_var = tk.StringVar(value="No audio")
    info_var = tk.StringVar()

    state = {
        "idx": 0,
        "playing": True,
        "after_id": None,
        "photo": None,
        "scrubbing": False,
        "origin_t": time.perf_counter(),
        "origin_idx": 0,
        "audio": None,
        "audio_gen": 0,
        "device_id": dev_map[dev_names[0]],
    }

    def show_frame(idx: int):
        idx = max(0, min(n - 1, idx))
        state["idx"] = idx
        fh.seek(data_offset + idx * frame_len)
        raw = fh.read(frame_len)
        if len(raw) < frame_len:
            return
        if per_frame:
            pal = np.frombuffer(raw[:48], dtype=np.uint8).reshape(16, 3)
            fb = raw[48:]
            _update_palette_canvas(pal_canvas, pal_rects, pal)
        else:
            assert global_pal is not None
            pal = global_pal
            fb = raw
        rgb = decode_teletext_to_rgb(fb, pal, w, h)
        photo = _rgb_to_photo(rgb)
        state["photo"] = photo
        img_lbl.configure(image=photo)
        scale.set(idx)
        info_var.set(f"{_fmt_mmss(idx / fps)} / {_fmt_mmss(n / fps)} (frame {idx + 1}/{n} @ {fps} FPS)")

    def start_audio_at(sec: float):
        ap = state["audio"]
        if ap is not None and state["playing"] and not mute_var.get() and not state["scrubbing"]:
            try:
                ap.play_from(sec)
            except Exception as exc:
                audio_var.set(f"Output error: {exc}")

    def stop_audio():
        ap = state["audio"]
        if ap is not None:
            ap.stop()

    def load_audio(path: Path):
        state["audio_gen"] += 1
        my_gen = state["audio_gen"]
        stop_audio()
        state["audio"] = None
        audio_var.set(f"Loading audio: {path.name}...")

        def bg():
            try:
                pcm = _decode_dfpwm_to_pcm(path)
                ap = PcmAudioPlayer(pcm, device_id=state["device_id"])
            except Exception as exc:
                err_txt = str(exc)
                parent.after(0, lambda: win.winfo_exists() and my_gen == state["audio_gen"] and audio_var.set(f"Audio error: {err_txt[:40]}"))
                return

            def apply():
                if not win.winfo_exists() or my_gen != state["audio_gen"]:
                    return
                state["audio"] = ap
                audio_var.set(f"Audio: {path.name} ({_fmt_mmss(ap.duration())})")
                start_audio_at(state["idx"] / fps)

            parent.after(0, apply)

        threading.Thread(target=bg, daemon=True).start()

    def on_dev_change(_e=None):
        state["device_id"] = dev_map[dev_var.get()]
        ap = state["audio"]
        if ap is not None:
            ap.set_device(state["device_id"])
            if state["playing"] and not mute_var.get() and not state["scrubbing"]:
                start_audio_at(state["idx"] / fps)

    def choose_audio():
        p = filedialog.askopenfilename(
            parent=win,
            title="Select .dfpwm audio",
            initialdir=str(bin_path.parent),
            filetypes=[("DFPWM audio", "*.dfpwm"), ("All files", "*.*")],
        )
        if p:
            load_audio(Path(p))

    def on_mute():
        if mute_var.get():
            stop_audio()
        else:
            start_audio_at(state["idx"] / fps)

    def toggle_play():
        state["playing"] = not state["playing"]
        btn_play.configure(text="Pause" if state["playing"] else "Play")
        if state["playing"]:
            state["origin_idx"] = state["idx"]
            state["origin_t"] = time.perf_counter()
            start_audio_at(state["idx"] / fps)
            tick()
        else:
            stop_audio()

    def on_scrub_press(_e):
        state["scrubbing"] = True
        stop_audio()

    def on_seek(_val):
        if not state["scrubbing"]:
            return
        idx = int(float(_val))
        show_frame(idx)
        state["origin_idx"] = idx
        state["origin_t"] = time.perf_counter()

    def on_scrub_release(_e):
        idx = int(float(scale.get()))
        if idx != state["idx"]:
            show_frame(idx)
        state["scrubbing"] = False
        state["origin_idx"] = state["idx"]
        state["origin_t"] = time.perf_counter()
        start_audio_at(state["idx"] / fps)

    btn_play = ttk.Button(ctrl, text="Pause", width=8, command=toggle_play)
    btn_play.pack(side="left")

    scale = tk.Scale(ctrl, from_=0, to=max(0, n - 1), orient="horizontal", showvalue=False, command=on_seek)
    style_dark_scale(scale)
    scale.pack(side="left", fill="x", expand=True, padx=8)
    scale.bind("<ButtonPress-1>", on_scrub_press)
    scale.bind("<ButtonRelease-1>", on_scrub_release)

    ttk.Label(ctrl, textvariable=info_var).pack(side="right")

    ttk.Button(audio_ctrl, text="Audio...", command=choose_audio).pack(side="left")
    ttk.Checkbutton(audio_ctrl, text="Mute", variable=mute_var, command=on_mute).pack(side="left", padx=(8, 8))
    ttk.Label(audio_ctrl, text="Output:").pack(side="left")
    dev_cb = ttk.Combobox(audio_ctrl, textvariable=dev_var, values=dev_names, state="readonly", width=26)
    dev_cb.pack(side="left", padx=(4, 8))
    dev_cb.bind("<<ComboboxSelected>>", on_dev_change)
    ttk.Label(audio_ctrl, textvariable=audio_var).pack(side="left")

    def tick():
        if not state["playing"] or not win.winfo_exists():
            return
        if not state["scrubbing"]:
            now = time.perf_counter()
            target = state["origin_idx"] + int((now - state["origin_t"]) * fps)
            if target >= n:
                target = 0
                state["origin_idx"] = 0
                state["origin_t"] = now
                start_audio_at(0.0)
            if target != state["idx"]:
                show_frame(target)
        state["after_id"] = win.after(max(10, int(500 / fps)), tick)

    def on_close():
        state["playing"] = False
        state["audio_gen"] += 1
        stop_audio()
        if state["after_id"] is not None:
            win.after_cancel(state["after_id"])
        fh.close()
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", on_close)
    show_frame(0)
    if audio_path is not None and audio_path.is_file():
        load_audio(audio_path)
    state["after_id"] = win.after(max(10, int(500 / fps)), tick)


def open_dfpwm_preview(parent: tk.Tk, dfpwm_path: Path):
    win = tk.Toplevel(parent)
    win.title(f"Audio Player: {dfpwm_path.name}")
    win.resizable(False, False)
    style_dark_window(win)

    body = ttk.Frame(win, padding=12)
    body.pack(fill="both", expand=True)

    info_var = tk.StringVar(value=f"Loading {dfpwm_path.name}...")
    ttk.Label(body, textvariable=info_var).pack(anchor="w", pady=(0, 8))

    devices = list_audio_output_devices()
    dev_names = [name for _, name in devices]
    dev_map = {name: did for did, name in devices}
    dev_var = tk.StringVar(value=dev_names[0])

    ctrl = ttk.Frame(body)
    ctrl.pack(fill="x", pady=(0, 6))

    out_row = ttk.Frame(body)
    out_row.pack(fill="x")

    state = {
        "audio": None,
        "playing": True,
        "pos": 0.0,
        "origin_t": time.perf_counter(),
        "origin_pos": 0.0,
        "after_id": None,
        "scrubbing": False,
        "closed": False,
        "device_id": dev_map[dev_names[0]],
    }

    def safe_play(sec: float):
        ap = state["audio"]
        if ap is None:
            return
        try:
            ap.play_from(sec)
        except Exception as exc:
            info_var.set(f"Output error: {exc}")

    def on_dev_change(_e=None):
        state["device_id"] = dev_map[dev_var.get()]
        ap = state["audio"]
        if ap is not None:
            ap.set_device(state["device_id"])
            if state["playing"] and not state["scrubbing"]:
                safe_play(state["pos"])

    def sync_ui():
        ap = state["audio"]
        if ap is None or not win.winfo_exists():
            return
        dur = max(0.1, ap.duration())
        pos = max(0.0, min(dur, state["pos"]))
        scale.set(pos)
        info_var.set(f"{dfpwm_path.name}  |  {_fmt_mmss(pos)} / {_fmt_mmss(dur)}")

    def toggle_play():
        ap = state["audio"]
        if ap is None:
            return
        state["playing"] = not state["playing"]
        btn_play.configure(text="Pause" if state["playing"] else "Play")
        if state["playing"]:
            if state["pos"] >= ap.duration():
                state["pos"] = 0.0
            state["origin_pos"] = state["pos"]
            state["origin_t"] = time.perf_counter()
            safe_play(state["pos"])
            tick()
        else:
            ap.stop()

    def on_scrub_press(_e):
        state["scrubbing"] = True
        if state["audio"] is not None:
            state["audio"].stop()

    def on_seek(_val):
        if not state["scrubbing"] or state["audio"] is None:
            return
        state["pos"] = float(_val)
        state["origin_pos"] = state["pos"]
        state["origin_t"] = time.perf_counter()
        sync_ui()

    def on_scrub_release(_e):
        state["pos"] = float(scale.get())
        state["scrubbing"] = False
        sync_ui()
        ap = state["audio"]
        if ap is not None and state["playing"]:
            state["origin_pos"] = state["pos"]
            state["origin_t"] = time.perf_counter()
            safe_play(state["pos"])

    btn_play = ttk.Button(ctrl, text="Pause", width=8, command=toggle_play)
    btn_play.pack(side="left")

    scale = tk.Scale(ctrl, from_=0, to=1, orient="horizontal", length=340, showvalue=False, resolution=0.1, command=on_seek)
    style_dark_scale(scale)
    scale.pack(side="left", fill="x", expand=True, padx=(8, 0))
    scale.bind("<ButtonPress-1>", on_scrub_press)
    scale.bind("<ButtonRelease-1>", on_scrub_release)

    ttk.Label(out_row, text="Output:").pack(side="left")
    dev_cb = ttk.Combobox(out_row, textvariable=dev_var, values=dev_names, state="readonly", width=32)
    dev_cb.pack(side="left", padx=(6, 0))
    dev_cb.bind("<<ComboboxSelected>>", on_dev_change)

    def tick():
        if not state["playing"] or not win.winfo_exists():
            return
        ap = state["audio"]
        if ap is not None and not state["scrubbing"]:
            dur = ap.duration()
            pos = state["origin_pos"] + (time.perf_counter() - state["origin_t"])
            if pos >= dur:
                pos = 0.0
                state["origin_pos"] = 0.0
                state["origin_t"] = time.perf_counter()
                safe_play(0.0)
            state["pos"] = pos
            sync_ui()
        state["after_id"] = win.after(100, tick)

    def bg():
        try:
            pcm = _decode_dfpwm_to_pcm(dfpwm_path)
            ap = PcmAudioPlayer(pcm, device_id=state["device_id"])
        except Exception as exc:
            err_txt = str(exc)
            parent.after(0, lambda: win.winfo_exists() and info_var.set(f"Error: {err_txt}"))
            return

        def apply():
            if state["closed"] or not win.winfo_exists():
                return
            state["audio"] = ap
            scale.configure(to=max(0.1, ap.duration()))
            state["origin_pos"] = 0.0
            state["origin_t"] = time.perf_counter()
            sync_ui()
            if state["playing"]:
                safe_play(0.0)
                tick()

        parent.after(0, apply)

    def on_close():
        state["closed"] = True
        state["playing"] = False
        if state["after_id"] is not None:
            win.after_cancel(state["after_id"])
        if state["audio"] is not None:
            state["audio"].stop()
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", on_close)
    threading.Thread(target=bg, daemon=True).start()


def open_dat_preview(parent: tk.Tk, dat_path: Path):
    ensure_media_libs()
    try:
        frames, pal_rgb, w, h, delay_ms = decode_dat_frames(dat_path)
    except Exception as exc:
        messagebox.showerror("Error", f"Could not load .dat:\n{exc}")
        return

    win = tk.Toplevel(parent)
    win.title(f"In-Game Preview: {dat_path.name}")
    win.resizable(False, False)
    style_dark_window(win)

    disp_w, _ = _preview_display_size(w * 2, h * 3)
    img_lbl = tk.Label(win, bg="black")
    img_lbl.pack(padx=8, pady=(8, 4))

    pal_canvas = tk.Canvas(win, width=disp_w, height=18, highlightthickness=0, bg="black")
    pal_canvas.pack(padx=8, pady=(0, 6))
    pal_rects = _init_palette_canvas(pal_canvas, disp_w)
    _update_palette_canvas(pal_canvas, pal_rects, pal_rgb)

    photos = [_rgb_to_photo(fr) for fr in frames]
    img_lbl.configure(image=photos[0])
    win._photos = photos  # keep references

    info = ttk.Label(win, text=f"{w * 2}x{h * 3} px ({w}x{h} chars) | 16 colors" + (f" | {len(frames)} frames" if len(frames) > 1 else ""))
    info.pack(padx=8, pady=(0, 8))

    if len(frames) > 1:
        state = {"idx": 0, "after_id": None}

        def tick():
            if not win.winfo_exists():
                return
            state["idx"] = (state["idx"] + 1) % len(photos)
            img_lbl.configure(image=photos[state["idx"]])
            state["after_id"] = win.after(delay_ms, tick)

        def on_close():
            if state["after_id"] is not None:
                win.after_cancel(state["after_id"])
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", on_close)
        state["after_id"] = win.after(delay_ms, tick)


def open_short_preview(
    parent: tk.Tk,
    src_path: Path,
    stretch: bool,
    per_frame: bool,
    color_mode: str,
    w: int,
    h: int,
    quant_mode: str = "Best (K-means)",
    dither_mode: str = "Bayer (sharp)",
    with_audio: bool = True,
    gain_mode: str = "Auto (loud)",
    denoise: str | bool = "Strong (clean)",
):
    ext = src_path.suffix.lower()
    if ext == ".bin":
        open_bin_preview(parent, src_path)
        return
    if ext == ".dat":
        open_dat_preview(parent, src_path)
        return
    if ext == ".dfpwm":
        open_dfpwm_preview(parent, src_path)
        return
    if ext in AUDIO_EXTS:
        try:
            key = hashlib.sha1(f"{src_path}|{gain_mode}|{denoise}".encode("utf-8")).hexdigest()[:12]
            tmp_dfpwm = _get_url_cache_dir() / f"audio_{key}.dfpwm"
            ffmpeg = ensure_ffmpeg()
            res = subprocess.run(
                [ffmpeg, "-y", "-i", str(src_path), "-vn", *audio_filter_args(gain_mode, denoise), "-ac", "1", "-ar", "48000", "-c:a", "dfpwm", "-f", "dfpwm", str(tmp_dfpwm)],
                capture_output=True,
                text=True,
                creationflags=NO_WINDOW,
            )
            if res.returncode != 0 or not tmp_dfpwm.is_file() or tmp_dfpwm.stat().st_size == 0:
                raise RuntimeError(f"Audio conversion error:\n{(res.stderr or '')[-500:]}")
            open_dfpwm_preview(parent, tmp_dfpwm)
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
        return

    if ext in IMAGE_EXTS:
        rgb, pal = _render_image_preview(src_path, w, h, stretch, quant_mode, dither_mode, color_mode)
        win = tk.Toplevel(parent)
        win.title(f"In-Game Preview: {src_path.name}")
        win.resizable(False, False)
        style_dark_window(win)
        disp_w, _ = _preview_display_size(w * 2, h * 3)
        photo = _rgb_to_photo(rgb)
        lbl = tk.Label(win, image=photo, bg="black")
        lbl.image = photo
        lbl.pack(padx=8, pady=(8, 4))
        pal_canvas = tk.Canvas(win, width=disp_w, height=18, highlightthickness=0, bg="black")
        pal_canvas.pack(padx=8, pady=(0, 6))
        pal_rects = _init_palette_canvas(pal_canvas, disp_w)
        _update_palette_canvas(pal_canvas, pal_rects, pal)
        ttk.Label(win, text=f"{w * 2}x{h * 3} px ({w}x{h} chars) | 16 colors").pack(padx=8, pady=(0, 8))
        return

    win = tk.Toplevel(parent)
    is_gif = ext == ".gif"
    win.title(f"In-Game Preview: {src_path.name}" if is_gif else f"Short Preview (5s): {src_path.name}")
    win.resizable(False, False)
    style_dark_window(win)

    disp_w, _ = _preview_display_size(w * 2, h * 3)
    img_lbl = tk.Label(win, text="Loading preview...", fg="white", bg="black", width=max(40, disp_w // 7), height=24)
    img_lbl.pack(padx=8, pady=(8, 4))

    pal_canvas = tk.Canvas(win, width=disp_w, height=18, highlightthickness=0, bg="black")
    pal_canvas.pack(padx=8, pady=(0, 6))
    pal_rects = _init_palette_canvas(pal_canvas, disp_w)

    ctrl = ttk.Frame(win)
    ctrl.pack(fill="x", padx=8, pady=(0, 4 if not is_gif else 8))

    devices = list_audio_output_devices()
    dev_names = [name for _, name in devices]
    dev_map = {name: did for did, name in devices}
    mute_var = tk.BooleanVar(value=False)
    dev_var = tk.StringVar(value=dev_names[0])
    audio_status_var = tk.StringVar(value="DFPWM audio" if with_audio else "Audio off")

    if not is_gif:
        audio_ctrl = ttk.Frame(win)
        audio_ctrl.pack(fill="x", padx=8, pady=(0, 8))

    state = {
        "frames": [],
        "fps": 20,
        "idx": 0,
        "playing": True,
        "after_id": None,
        "gen": 0,
        "dur": 0.0,
        "start_sec": 0.0,
        "origin_t": time.perf_counter(),
        "origin_idx": 0,
        "audio": None,
        "device_id": dev_map[dev_names[0]],
    }

    def stop_audio():
        if state["audio"] is not None:
            state["audio"].stop()

    def sync_audio(from_idx: int):
        player = state["audio"]
        if player is None or mute_var.get() or not state["playing"] or not state["frames"]:
            return
        try:
            player.set_device(state["device_id"])
            player.play_from(from_idx / max(1, state["fps"]))
        except Exception as exc:
            audio_status_var.set(f"Audio error: {exc}")

    def show_idx(idx: int):
        if not state["frames"] or not win.winfo_exists():
            return
        idx %= len(state["frames"])
        state["idx"] = idx
        photo, pal = state["frames"][idx]
        img_lbl.configure(image=photo, text="", width=0, height=0)
        _update_palette_canvas(pal_canvas, pal_rects, pal)

    def tick():
        if not state["playing"] or not win.winfo_exists():
            return
        if state["frames"]:
            if is_gif:
                show_idx(state["idx"] + 1)
                state["after_id"] = win.after(max(20, int(1000 / max(1, state["fps"]))), tick)
                return
            want = state["origin_idx"] + int((time.perf_counter() - state["origin_t"]) * state["fps"])
            if want >= len(state["frames"]):
                state["origin_t"] = time.perf_counter()
                state["origin_idx"] = 0
                show_idx(0)
                sync_audio(0)
            elif want != state["idx"]:
                show_idx(want)
        state["after_id"] = win.after(15, tick)

    def toggle_play():
        state["playing"] = not state["playing"]
        btn_play.configure(text="Pause" if state["playing"] else "Play")
        if state["playing"]:
            state["origin_t"] = time.perf_counter()
            state["origin_idx"] = state["idx"]
            sync_audio(state["idx"])
            tick()
        else:
            stop_audio()

    btn_play = ttk.Button(ctrl, text="Pause", width=8, command=toggle_play)
    btn_play.pack(side="left")

    info_var = tk.StringVar(value="Generating 5s preview...")
    if not is_gif:
        ttk.Label(ctrl, text="Time:").pack(side="left", padx=(8, 2))
        time_scale = tk.Scale(ctrl, from_=0, to=0, orient="horizontal", showvalue=False)
        style_dark_scale(time_scale)
        time_scale.pack(side="left", fill="x", expand=True, padx=4)
    else:
        time_scale = None
    ttk.Label(ctrl, textvariable=info_var).pack(side="right", padx=(6, 0))

    if not is_gif:
        def on_mute():
            if mute_var.get():
                stop_audio()
            elif state["playing"]:
                sync_audio(state["idx"])

        def on_dev_change(_evt=None):
            state["device_id"] = dev_map.get(dev_var.get(), WAVE_MAPPER)
            if state["playing"] and not mute_var.get():
                sync_audio(state["idx"])

        ttk.Checkbutton(audio_ctrl, text="Mute", variable=mute_var, command=on_mute).pack(side="left")
        ttk.Label(audio_ctrl, text="Output:").pack(side="left", padx=(10, 4))
        dev_cb = ttk.Combobox(audio_ctrl, textvariable=dev_var, values=dev_names, state="readonly", width=32)
        dev_cb.pack(side="left")
        dev_cb.bind("<<ComboboxSelected>>", on_dev_change)
        ttk.Label(audio_ctrl, textvariable=audio_status_var).pack(side="right")

    def load_clip(start_sec: float):
        state["gen"] += 1
        my_gen = state["gen"]
        state["start_sec"] = start_sec
        stop_audio()
        info_var.set("Generating preview..." if is_gif else f"Loading from {_fmt_mmss(start_sec)}...")

        def bg():
            pcm: bytes | None = None
            try:
                if is_gif:
                    rendered, fps = _render_gif_preview(src_path, stretch, quant_mode=quant_mode, dither_mode=dither_mode, color_mode=color_mode, w=w, h=h)
                else:
                    if state["dur"] <= 0.0:
                        state["dur"] = _probe_video_duration(ensure_ffmpeg(), src_path)
                    if with_audio:
                        with ThreadPoolExecutor(max_workers=2) as ex:
                            f_vid = ex.submit(_render_short_video_preview, src_path, start_sec, 5.0, stretch, per_frame, color_mode, quant_mode, dither_mode, w, h)
                            f_aud = ex.submit(_render_short_audio_preview, src_path, start_sec, 5.0, gain_mode, denoise)
                            rendered, fps = f_vid.result()
                            pcm = f_aud.result()
                    else:
                        rendered, fps = _render_short_video_preview(src_path, start_sec, 5.0, stretch, per_frame, color_mode, quant_mode, dither_mode, w, h)
            except Exception as exc:
                err_txt = str(exc)
                parent.after(0, lambda: win.winfo_exists() and info_var.set(f"Error: {err_txt[:60]}"))
                return

            def apply():
                if not win.winfo_exists() or my_gen != state["gen"]:
                    return
                if not rendered:
                    info_var.set("No frames at this position.")
                    return
                stop_audio()
                state["audio"] = PcmAudioPlayer(pcm, device_id=state["device_id"]) if pcm else None
                if not with_audio:
                    audio_status_var.set("Audio off")
                elif pcm:
                    audio_status_var.set("DFPWM audio")
                else:
                    audio_status_var.set("No audio")
                state["frames"] = [(_rgb_to_photo(rgb), pal) for rgb, pal in rendered]
                state["fps"] = fps
                state["idx"] = 0
                state["origin_t"] = time.perf_counter()
                state["origin_idx"] = 0
                if time_scale is not None and state["dur"] > 5.0:
                    time_scale.configure(to=max(0, int(state["dur"] - 5.0)))
                if is_gif:
                    info_var.set(f"GIF ({len(rendered)} frames @ {fps} FPS)")
                else:
                    info_var.set(f"5s clip from {_fmt_mmss(start_sec)} / {_fmt_mmss(state['dur'])} | {fps} FPS")
                show_idx(0)
                if state["playing"] and not is_gif:
                    sync_audio(0)

            parent.after(0, apply)

        threading.Thread(target=bg, daemon=True).start()

    if time_scale is not None:
        time_scale.bind("<ButtonRelease-1>", lambda _e: load_clip(float(time_scale.get())))

    def on_close():
        state["playing"] = False
        state["gen"] += 1
        stop_audio()
        if state["after_id"] is not None:
            win.after_cancel(state["after_id"])
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", on_close)
    load_clip(0.0)
    state["after_id"] = win.after(50 if is_gif else 15, tick)


def _settings_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "CCMediaConverter" / "settings.json"


def load_settings() -> dict:
    try:
        p = _settings_path()
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_settings(updates: dict) -> None:
    try:
        data = load_settings()
        data.update(updates)
        p = _settings_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def launch_gui():
    import customtkinter as ctk

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")

    UI = {
        "bg": "#12151C",
        "card": "#1A1F2B",
        "border": "#2A3142",
        "input": "#131722",
        "input_border": "#2C3548",
        "btn": "#232A3B",
        "btn_hover": "#2F3950",
        "btn_border": "#333E54",
        "accent": "#2563EB",
        "accent_hover": "#1D4ED8",
        "danger": "#B91C1C",
        "danger_hover": "#991B1B",
        "fg": "#F1F5F9",
        "muted": "#94A3B8",
    }

    root = ctk.CTk(fg_color=UI["bg"])
    root.title("CC Media Converter")
    root.resizable(False, False)
    setup_dark_theme(root)
    root.configure(fg_color=UI["bg"])

    saved_out = str(load_settings().get("output_dir", "")).strip()
    initial_out = saved_out if saved_out else DEFAULT_OUT_DIR

    frm = ctk.CTkFrame(root, fg_color=UI["bg"], corner_radius=0)
    frm.grid(row=0, column=0, sticky="nsew", padx=18, pady=16)
    frm.columnconfigure(0, weight=1)

    src_var = tk.StringVar()
    name_var = tk.StringVar()
    out_var = tk.StringVar(value=initial_out)
    audio_var = tk.BooleanVar(value=True)
    stretch_var = tk.BooleanVar(value=True)
    blocks_w_var = tk.StringVar(value="8")
    blocks_h_var = tk.StringVar(value="6")
    res_info_var = tk.StringVar()

    def get_monitor_chars() -> tuple[int, int]:
        try:
            bw = int(blocks_w_var.get().strip())
            bh = int(blocks_h_var.get().strip())
        except ValueError as exc:
            raise ValueError("Monitor width and height must be whole numbers (in blocks).") from exc
        if bw < 1 or bh < 1 or bw > 32 or bh > 32:
            raise ValueError("Monitor size must be between 1 and 32 blocks.")
        return blocks_to_chars(bw, bh)

    def update_res_label(*_):
        try:
            w, h = get_monitor_chars()
            res_info_var.set(f"({w}x{h} chars · {w * 2}x{h * 3} px)")
        except ValueError:
            res_info_var.set("(invalid: 1-32 blocks)")

    blocks_w_var.trace_add("write", update_res_label)
    blocks_h_var.trace_add("write", update_res_label)
    update_res_label()

    gain_var = tk.StringVar(value="Auto (loud)")
    denoise_var = tk.StringVar(value=DENOISE_MODES[0])
    per_frame_var = tk.BooleanVar(value=True)
    color_var = tk.StringVar(value="Vivid +25%")
    quant_var = tk.StringVar(value=QUANT_MODES[0])
    dither_var = tk.StringVar(value=DITHER_MODES[0])
    trim_from_var = tk.StringVar()
    trim_to_var = tk.StringVar()
    status_var = tk.StringVar(value="Select a file, paste a URL, or press Ctrl+V / Clipboard.")
    cancel_event = threading.Event()
    busy_state = [False]

    def persist_output_dir():
        val = out_var.get().strip()
        if val:
            save_settings({"output_dir": val})

    def apply_preset(label: str):
        mode = label.lower()
        if mode == "best":
            per_frame_var.set(True)
            color_var.set("Vivid +25%")
            quant_var.set(QUANT_MODES[0])
            dither_var.set(DITHER_MODES[0])
            denoise_var.set(DENOISE_MODES[0])
            status_var.set("Preset: Best quality (K-means + Bayer).")
        elif mode == "fast":
            per_frame_var.set(True)
            color_var.set("Vivid +25%")
            quant_var.set(QUANT_MODES[2])
            dither_var.set(DITHER_MODES[1])
            denoise_var.set(DENOISE_MODES[1])
            status_var.set("Preset: Fast conversion (Octree).")
        else:
            per_frame_var.set(False)
            color_var.set("Vivid +25%")
            quant_var.set(QUANT_MODES[1])
            dither_var.set(DITHER_MODES[1])
            denoise_var.set(DENOISE_MODES[0])
            status_var.set("Preset: Small file (global palette).")

    def browse_src():
        p = filedialog.askopenfilename(
            title="Select video, GIF, image, audio, or CC file",
            filetypes=[
                ("Media and CC files", "*.mp4 *.mkv *.webm *.mov *.avi *.gif *.png *.jpg *.jpeg *.webp *.bmp *.mp3 *.wav *.ogg *.flac *.m4a *.aac *.opus *.wma *.bin *.dat *.dfpwm"),
                ("CC files", "*.bin *.dat *.dfpwm"),
                ("All files", "*.*"),
            ],
        )
        if p:
            src_var.set(p)
            name_var.set(sanitize_name(Path(p).stem))

    def browse_out():
        cur = out_var.get().strip()
        init_dir = cur if (cur and Path(cur).is_dir()) else "."
        p = filedialog.askdirectory(title="Select CC computer folder", initialdir=init_dir)
        if p:
            out_var.set(p)
            save_settings({"output_dir": p})

    def paste_from_clipboard(require_media: bool = False) -> bool:
        ensure_media_libs()
        if require_media and isinstance(root.focus_get(), (tk.Entry, ttk.Entry)):
            try:
                clip = ImageGrab.grabclipboard()
            except Exception:
                clip = None
            if not isinstance(clip, (Image.Image, list)):
                return False

        res = load_clipboard_source(root)
        if res is None:
            if not require_media:
                messagebox.showinfo("Clipboard", "Clipboard does not contain an image, file, or URL.")
            return False
        src_val, suggested = res
        src_var.set(src_val)
        name_var.set(suggested)
        status_var.set("Pasted from clipboard.")
        return True

    font_title = ctk.CTkFont(family="Segoe UI", size=19, weight="bold")
    font_sub = ctk.CTkFont(family="Segoe UI", size=12)
    font_sec = ctk.CTkFont(family="Segoe UI", size=11, weight="bold")
    font_lbl = ctk.CTkFont(family="Segoe UI", size=12)
    font_btn = ctk.CTkFont(family="Segoe UI", size=12, weight="bold")

    # Header + Segmented Presets
    hdr = ctk.CTkFrame(frm, fg_color="transparent")
    hdr.grid(row=0, column=0, sticky="ew", pady=(0, 14))
    hdr.columnconfigure(1, weight=1)

    base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    icon_lbl = ctk.CTkLabel(hdr, text="", width=36, height=36)
    icon_lbl.grid(row=0, column=0, padx=(0, 10), sticky="w")
    icon_holder = [None]

    def _load_header_icon():
        if not root.winfo_exists():
            return
        for cand in (base_dir / "assets" / "icon.png", base_dir / "assets" / "icon.ico"):
            if cand.is_file():
                try:
                    pil_ic = Image.open(cand).convert("RGBA")
                    icon_holder[0] = ctk.CTkImage(light_image=pil_ic, dark_image=pil_ic, size=(36, 36))
                    icon_lbl.configure(image=icon_holder[0])
                    break
                except Exception:
                    pass

    title_box = ctk.CTkFrame(hdr, fg_color="transparent")
    title_box.grid(row=0, column=1, sticky="w")
    ctk.CTkLabel(title_box, text="CC Media Converter", font=font_title, text_color=UI["fg"]).pack(anchor="w")
    ctk.CTkLabel(
        title_box,
        text="CC:Tweaked  •  Teletext + DFPWM  •  YouTube / File / Clipboard",
        font=font_sub,
        text_color=UI["muted"],
    ).pack(anchor="w")

    preset_seg = ctk.CTkSegmentedButton(
        hdr,
        values=["Best", "Fast", "Small file"],
        command=apply_preset,
        fg_color=UI["card"],
        selected_color=UI["accent"],
        selected_hover_color=UI["accent_hover"],
        unselected_color=UI["card"],
        unselected_hover_color=UI["btn_hover"],
        text_color=UI["fg"],
        font=font_lbl,
        corner_radius=10,
        height=32,
    )
    preset_seg.set("Best")
    preset_seg.grid(row=0, column=2, sticky="e", padx=(16, 0))

    def make_card(row_idx: int, title: str, pady=(0, 10)):
        card = ctk.CTkFrame(
            frm,
            fg_color=UI["card"],
            border_width=1,
            border_color=UI["border"],
            corner_radius=14,
        )
        card.grid(row=row_idx, column=0, sticky="ew", pady=pady)
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=14, pady=12)
        ctk.CTkLabel(inner, text=title, font=font_sec, text_color=UI["muted"]).pack(anchor="w", pady=(0, 8))
        return inner

    def make_entry(parent, var, width=180, placeholder=""):
        return ctk.CTkEntry(
            parent,
            textvariable=var,
            width=width,
            height=34,
            corner_radius=8,
            fg_color=UI["input"],
            border_width=1,
            border_color=UI["input_border"],
            text_color=UI["fg"],
            placeholder_text=placeholder,
            placeholder_text_color="#64748B",
            font=font_lbl,
        )

    def make_sec_btn(parent, text, command, width=84):
        return ctk.CTkButton(
            parent,
            text=text,
            command=command,
            width=width,
            height=34,
            corner_radius=8,
            fg_color=UI["btn"],
            hover_color=UI["btn_hover"],
            border_width=1,
            border_color=UI["btn_border"],
            text_color=UI["fg"],
            font=font_lbl,
        )

    def make_opt(parent, var, values, width=165):
        return ctk.CTkOptionMenu(
            parent,
            variable=var,
            values=values,
            width=width,
            height=32,
            corner_radius=8,
            fg_color=UI["input"],
            button_color=UI["btn"],
            button_hover_color=UI["btn_hover"],
            dropdown_fg_color=UI["card"],
            dropdown_hover_color=UI["btn_hover"],
            dropdown_text_color=UI["fg"],
            text_color=UI["fg"],
            font=font_lbl,
        )

    # Card 1: Source & Output
    c_src = make_card(1, "SOURCE & OUTPUT")
    ctk.CTkLabel(c_src, text="Source / URL", font=font_lbl, text_color=UI["fg"]).pack(anchor="w", pady=(0, 3))
    r_src = ctk.CTkFrame(c_src, fg_color="transparent")
    r_src.pack(fill="x", pady=(0, 10))
    r_src.columnconfigure(0, weight=1)
    src_entry = make_entry(r_src, src_var, width=480, placeholder="Paste YouTube URL or browse a local video, GIF, image, or audio...")
    src_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
    make_sec_btn(r_src, "Browse", browse_src, width=82).grid(row=0, column=1, padx=(0, 6))
    make_sec_btn(r_src, "Clipboard", paste_from_clipboard, width=88).grid(row=0, column=2)

    r_out = ctk.CTkFrame(c_src, fg_color="transparent")
    r_out.pack(fill="x")
    r_out.columnconfigure(0, weight=1)
    r_out.columnconfigure(1, weight=2)

    col_name = ctk.CTkFrame(r_out, fg_color="transparent")
    col_name.grid(row=0, column=0, sticky="ew", padx=(0, 12))
    ctk.CTkLabel(col_name, text="Menu name", font=font_lbl, text_color=UI["fg"]).pack(anchor="w", pady=(0, 3))
    make_entry(col_name, name_var, width=210, placeholder="e.g. my_video").pack(fill="x")

    col_out = ctk.CTkFrame(r_out, fg_color="transparent")
    col_out.grid(row=0, column=1, sticky="ew")
    ctk.CTkLabel(col_out, text="Output folder", font=font_lbl, text_color=UI["fg"]).pack(anchor="w", pady=(0, 3))
    r_out_in = ctk.CTkFrame(col_out, fg_color="transparent")
    r_out_in.pack(fill="x")
    r_out_in.columnconfigure(0, weight=1)
    make_entry(r_out_in, out_var, width=320).grid(row=0, column=0, sticky="ew", padx=(0, 8))
    make_sec_btn(r_out_in, "Folder", browse_out, width=82).grid(row=0, column=1)

    # Card 2: Video & Quality
    c_vid = make_card(2, "VIDEO & QUALITY")

    r_opts = ctk.CTkFrame(c_vid, fg_color="transparent")
    r_opts.pack(fill="x", pady=(0, 10))
    for i in range(3):
        r_opts.columnconfigure(i, weight=1)

    for col_i, (lbl_txt, var, vals, w_opt) in enumerate([
        ("Colors", color_var, ["Vivid +25%", "Original", "Very vivid +50%"], 180),
        ("Quantization", quant_var, QUANT_MODES, 220),
        ("Dithering", dither_var, DITHER_MODES, 185),
    ]):
        box = ctk.CTkFrame(r_opts, fg_color="transparent")
        box.grid(row=0, column=col_i, sticky="ew", padx=(0 if col_i == 0 else 8, 0))
        ctk.CTkLabel(box, text=lbl_txt, font=font_lbl, text_color=UI["fg"]).pack(anchor="w", pady=(0, 3))
        make_opt(box, var, vals, width=w_opt).pack(fill="x")

    r_mid = ctk.CTkFrame(c_vid, fg_color="transparent")
    r_mid.pack(fill="x", pady=(0, 10))
    r_mid.columnconfigure(0, weight=1)
    r_mid.columnconfigure(1, weight=1)

    mon_box = ctk.CTkFrame(r_mid, fg_color="transparent")
    mon_box.grid(row=0, column=0, sticky="w")
    ctk.CTkLabel(mon_box, text="Monitor (blocks)", font=font_lbl, text_color=UI["fg"]).pack(anchor="w", pady=(0, 3))
    mon_in = ctk.CTkFrame(mon_box, fg_color="transparent")
    mon_in.pack(anchor="w")
    make_entry(mon_in, blocks_w_var, width=52).pack(side="left")
    ctk.CTkLabel(mon_in, text="×", font=font_lbl, text_color=UI["muted"]).pack(side="left", padx=6)
    make_entry(mon_in, blocks_h_var, width=52).pack(side="left")
    ctk.CTkLabel(mon_in, textvariable=res_info_var, font=font_sub, text_color=UI["muted"]).pack(side="left", padx=(8, 0))

    trim_box = ctk.CTkFrame(r_mid, fg_color="transparent")
    trim_box.grid(row=0, column=1, sticky="e")
    ctk.CTkLabel(trim_box, text="Trim video (empty = full)", font=font_lbl, text_color=UI["fg"]).pack(anchor="w", pady=(0, 3))
    trim_in = ctk.CTkFrame(trim_box, fg_color="transparent")
    trim_in.pack(anchor="w")
    ctk.CTkLabel(trim_in, text="From:", font=font_lbl, text_color=UI["muted"]).pack(side="left", padx=(0, 5))
    make_entry(trim_in, trim_from_var, width=82, placeholder="0:00").pack(side="left", padx=(0, 10))
    ctk.CTkLabel(trim_in, text="To:", font=font_lbl, text_color=UI["muted"]).pack(side="left", padx=(0, 5))
    make_entry(trim_in, trim_to_var, width=82, placeholder="1:45").pack(side="left")

    r_sw = ctk.CTkFrame(c_vid, fg_color="transparent")
    r_sw.pack(fill="x")
    ctk.CTkSwitch(
        r_sw,
        text="Stretch to fill",
        variable=stretch_var,
        progress_color=UI["accent"],
        fg_color="#334155",
        button_color="#F8FAFC",
        button_hover_color="#E2E8F0",
        text_color=UI["fg"],
        font=font_lbl,
    ).pack(side="left", padx=(0, 28))
    ctk.CTkSwitch(
        r_sw,
        text="Per-frame palette",
        variable=per_frame_var,
        progress_color=UI["accent"],
        fg_color="#334155",
        button_color="#F8FAFC",
        button_hover_color="#E2E8F0",
        text_color=UI["fg"],
        font=font_lbl,
    ).pack(side="left")

    # Card 3: Audio (.DFPWM)
    c_aud = make_card(3, "AUDIO (.DFPWM)", pady=(0, 12))
    ra = ctk.CTkFrame(c_aud, fg_color="transparent")
    ra.pack(fill="x")
    ctk.CTkSwitch(
        ra,
        text="Include audio (.dfpwm)",
        variable=audio_var,
        progress_color=UI["accent"],
        fg_color="#334155",
        button_color="#F8FAFC",
        button_hover_color="#E2E8F0",
        text_color=UI["fg"],
        font=font_lbl,
    ).pack(side="left", padx=(0, 22))
    ctk.CTkLabel(ra, text="Volume:", font=font_lbl, text_color=UI["muted"]).pack(side="left", padx=(0, 6))
    make_opt(ra, gain_var, ["Auto (loud)", "Original (0 dB)", "+6 dB", "+12 dB", "+18 dB"], width=150).pack(side="left", padx=(0, 16))
    ctk.CTkLabel(ra, text="Denoise:", font=font_lbl, text_color=UI["muted"]).pack(side="left", padx=(0, 6))
    make_opt(ra, denoise_var, DENOISE_MODES, width=155).pack(side="left")

    # Bottom progress + actions
    pbar = ctk.CTkProgressBar(
        frm,
        height=8,
        corner_radius=4,
        fg_color="#1E2433",
        progress_color=UI["accent"],
    )
    pbar.set(0.0)
    pbar.grid(row=4, column=0, sticky="ew", pady=(0, 10))

    act_row = ctk.CTkFrame(frm, fg_color="transparent")
    act_row.grid(row=5, column=0, sticky="ew")
    act_row.columnconfigure(0, weight=1)
    ctk.CTkLabel(act_row, textvariable=status_var, font=font_sub, text_color=UI["muted"]).grid(row=0, column=0, sticky="w", padx=(0, 10))

    btn_row = ctk.CTkFrame(act_row, fg_color="transparent")
    btn_row.grid(row=0, column=1, sticky="e")
    btn_cancel = ctk.CTkButton(
        btn_row,
        text="Cancel",
        width=82,
        height=36,
        corner_radius=8,
        fg_color=UI["danger"],
        hover_color=UI["danger_hover"],
        text_color=UI["fg"],
        font=font_btn,
        state="disabled",
    )
    btn_cancel.pack(side="left", padx=(0, 8))
    btn_preview = make_sec_btn(btn_row, "In-Game Preview", None, width=130)
    btn_preview.configure(height=36)
    btn_preview.pack(side="left", padx=(0, 8))
    btn_go = ctk.CTkButton(
        btn_row,
        text="Convert",
        width=110,
        height=36,
        corner_radius=8,
        fg_color=UI["accent"],
        hover_color=UI["accent_hover"],
        text_color="#FFFFFF",
        font=font_btn,
    )
    btn_go.pack(side="left")

    def set_progress(val, maximum, text):
        frac = 0.0 if not maximum or maximum <= 0 else max(0.0, min(1.0, float(val) / float(maximum)))
        root.after(0, lambda: (pbar.set(frac), status_var.set(text)))

    def set_busy(busy: bool):
        busy_state[0] = busy
        st = "disabled" if busy else "normal"
        btn_go.configure(state=st)
        btn_preview.configure(state=st)
        btn_cancel.configure(state="normal" if busy else "disabled")

    def on_cancel():
        cancel_event.set()
        btn_cancel.configure(state="disabled")
        status_var.set("Cancelling...")

    def on_preview():
        try:
            mon_w, mon_h = get_monitor_chars()
        except ValueError as exc:
            messagebox.showerror("Error", str(exc))
            return
        raw = src_var.get().strip()
        if is_url(raw):
            cancel_event.clear()
            set_busy(True)
            pbar.set(0.0)

            def dl_worker():
                try:
                    path, title = download_url_media(raw, set_progress, cancel_event)

                    def done():
                        if not name_var.get().strip():
                            name_var.set(sanitize_name(title))
                        set_busy(False)
                        pbar.set(0.0)
                        status_var.set("Downloaded for preview.")
                        open_short_preview(root, path, stretch_var.get(), per_frame_var.get(), color_var.get(), mon_w, mon_h, quant_var.get(), dither_var.get(), audio_var.get(), gain_var.get(), denoise_var.get())

                    root.after(0, done)
                except ConversionCancelled:
                    root.after(0, lambda: (pbar.set(0.0), status_var.set("Download cancelled."), set_busy(False)))
                except Exception as exc:
                    err_txt = str(exc)
                    root.after(0, lambda: (status_var.set("Download error."), set_busy(False), messagebox.showerror("Error", err_txt)))

            threading.Thread(target=dl_worker, daemon=True).start()
            return

        src_path = Path(raw)
        if not src_path.is_file():
            messagebox.showerror("Error", "Select a valid source file or enter a URL.")
            return
        if not _MEDIA_LIBS_READY.is_set():
            set_busy(True)
            status_var.set("Loading media libraries...")

            def _wait_and_preview():
                try:
                    ensure_media_libs()
                    root.after(0, lambda: (set_busy(False), status_var.set("Ready."), open_short_preview(root, src_path, stretch_var.get(), per_frame_var.get(), color_var.get(), mon_w, mon_h, quant_var.get(), dither_var.get(), audio_var.get(), gain_var.get(), denoise_var.get())))
                except Exception as exc:
                    err_txt = str(exc)
                    root.after(0, lambda: (set_busy(False), status_var.set("Error."), messagebox.showerror("Error", err_txt)))

            threading.Thread(target=_wait_and_preview, daemon=True).start()
            return
        open_short_preview(root, src_path, stretch_var.get(), per_frame_var.get(), color_var.get(), mon_w, mon_h, quant_var.get(), dither_var.get(), audio_var.get(), gain_var.get(), denoise_var.get())

    def show_done_dialog(msg: str, out_file: Path | None):
        dlg = ctk.CTkToplevel(root, fg_color=UI["bg"])
        dlg.title("Done")
        dlg.resizable(False, False)
        dlg.transient(root)
        dlg.grab_set()
        apply_dark_titlebar(dlg)
        _apply_window_icon(dlg)

        body = ctk.CTkFrame(dlg, fg_color=UI["card"], border_width=1, border_color=UI["border"], corner_radius=12)
        body.pack(fill="both", expand=True, padx=14, pady=14)
        ctk.CTkLabel(body, text=f"{msg}\n\nClick [REFRESH] in Minecraft.", justify="left", font=font_lbl, text_color=UI["fg"]).pack(anchor="w", padx=14, pady=(14, 14))

        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.pack(anchor="e", padx=14, pady=(0, 14))
        if out_file is not None and out_file.is_file():
            def open_full():
                dlg.destroy()
                if out_file.suffix.lower() == ".bin":
                    open_bin_preview(root, out_file)
                else:
                    open_dat_preview(root, out_file)

            make_sec_btn(btns, "Full Preview", open_full, width=106).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btns, text="OK", width=76, height=34, corner_radius=8, fg_color=UI["accent"], hover_color=UI["accent_hover"], text_color="#FFFFFF", font=font_btn, command=dlg.destroy).pack(side="left")

    def _convert_resolved(src_path: Path, out_path: Path, name: str, start_sec: float | None, end_sec: float | None, mon_w: int, mon_h: int) -> tuple[str, Path | None]:
        ext = src_path.suffix.lower()
        if ext == ".gif":
            return convert_gif(src_path, out_path, name, stretch_var.get(), set_progress, quant_var.get(), dither_var.get(), color_var.get(), cancel_event, w=mon_w, h=mon_h), out_path / f"{name}.dat"
        if ext in IMAGE_EXTS:
            return convert_image(src_path, out_path, name, mon_w, mon_h, stretch_var.get(), set_progress, quant_var.get(), dither_var.get(), color_var.get()), out_path / f"{name}.dat"
        if ext in AUDIO_EXTS:
            return convert_audio(src_path, out_path, name, set_progress, gain_var.get(), denoise_var.get(), start_sec, end_sec, cancel_event), None
        return convert_video(src_path, out_path, name, audio_var.get(), stretch_var.get(), set_progress, gain_var.get(), denoise_var.get(), per_frame_var.get(), color_var.get(), quant_var.get(), dither_var.get(), start_sec, end_sec, cancel_event, w=mon_w, h=mon_h), out_path / f"{name}.bin"

    def _run_convert_task(task_fn):
        cancel_event.clear()
        set_busy(True)
        pbar.set(0.0)

        def worker():
            try:
                if not _MEDIA_LIBS_READY.is_set():
                    set_progress(0, 100, "Loading media libraries...")
                    ensure_media_libs()
                msg, out_file = task_fn()
                root.after(0, lambda: (pbar.set(1.0), status_var.set(msg), set_busy(False), show_done_dialog(msg, out_file)))
            except ConversionCancelled:
                root.after(0, lambda: (pbar.set(0.0), status_var.set("Conversion cancelled."), set_busy(False)))
            except Exception as exc:
                err_txt = str(exc)
                root.after(0, lambda: (status_var.set("Conversion error."), set_busy(False), messagebox.showerror("Error", err_txt)))

        threading.Thread(target=worker, daemon=True).start()

    def on_convert():
        try:
            mon_w, mon_h = get_monitor_chars()
        except ValueError as exc:
            messagebox.showerror("Error", str(exc))
            return
        raw = src_var.get().strip()
        out_path = Path(out_var.get().strip())
        persist_output_dir()
        try:
            start_sec = parse_timecode(trim_from_var.get())
            end_sec = parse_timecode(trim_to_var.get())
            if end_sec is not None and end_sec <= (start_sec or 0.0):
                raise ValueError("End time ('To') must be greater than start time ('From').")
        except ValueError as exc:
            messagebox.showerror("Invalid Time", str(exc))
            return

        if is_url(raw):
            custom_name = name_var.get().strip()

            def url_task():
                src_path, title = download_url_media(raw, set_progress, cancel_event)
                name = sanitize_name(custom_name or title)
                root.after(0, lambda n=name: name_var.set(n))
                return _convert_resolved(src_path, out_path, name, start_sec, end_sec, mon_w, mon_h)

            _run_convert_task(url_task)
            return

        src_path = Path(raw)
        name = sanitize_name(name_var.get().strip() or src_path.stem)
        name_var.set(name)

        if not src_path.is_file():
            messagebox.showerror("Error", "Select a valid source file or enter a URL.")
            return
        if src_path.suffix.lower() in {".bin", ".dat", ".dfpwm"}:
            messagebox.showinfo("Info", "File is already in CC format. Click 'In-Game Preview' to play it.")
            return

        _run_convert_task(lambda: _convert_resolved(src_path, out_path, name, start_sec, end_sec, mon_w, mon_h))

    def _on_ctrl_v(_evt):
        if paste_from_clipboard(require_media=True):
            return "break"
        return None

    def _on_close():
        persist_output_dir()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", _on_close)
    root.bind("<Control-v>", _on_ctrl_v)
    root.bind("<Control-V>", _on_ctrl_v)
    btn_cancel.configure(command=on_cancel)
    btn_preview.configure(command=on_preview)
    btn_go.configure(command=on_convert)

    def _on_bg_ffmpeg_status(txt: str, _pct: float | None = None):
        if not busy_state[0] and root.winfo_exists():
            root.after(0, lambda t=txt: (not busy_state[0]) and status_var.set(t))

    def _start_warmup():
        threading.Thread(
            target=_warmup_background,
            kwargs={
                "on_libs_ready": lambda: root.winfo_exists() and root.after(0, _load_header_icon),
                "on_ffmpeg_status": _on_bg_ffmpeg_status,
            },
            daemon=True,
        ).start()

    root.after(10, _start_warmup)
    root.mainloop()


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        run_self_test()
    else:
        launch_gui()
