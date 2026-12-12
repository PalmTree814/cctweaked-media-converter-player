"""Build self-caching single-file CCMediaConverter.exe.

1. Runs PyInstaller (--onedir) using CCMediaConverter.spec -> dist/CCMediaConverter_app/
2. Zips dist/CCMediaConverter_app/ into build/payload.zip and computes a 12-char SHA-256 build ID.
3. Compiles launcher.cs with Windows built-in C# compiler (csc.exe) and embeds payload.zip as a
   managed resource -> dist/CCMediaConverter.exe.

First launch extracts the runtime once into %LOCALAPPDATA%/CCMediaConverter/runtime-<id>/;
subsequent launches start in ~1s with zero extraction overhead.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST_APP = ROOT / "dist" / "CCMediaConverter_app"
BUILD_DIR = ROOT / "build"
PAYLOAD_ZIP = BUILD_DIR / "payload.zip"
GEN_CS = BUILD_DIR / "launcher_gen.cs"
OUT_EXE = ROOT / "dist" / "CCMediaConverter.exe"


def find_csc() -> Path:
    candidates = [
        Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
        Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
    ]
    for c in candidates:
        if c.is_file():
            return c
    found = shutil.which("csc")
    if found:
        return Path(found)
    raise FileNotFoundError("Could not find Windows .NET C# compiler (csc.exe).")


def main() -> None:
    print("[1/3] Running PyInstaller (--onedir)...")
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", str(ROOT / "CCMediaConverter.spec")],
        cwd=str(ROOT),
        check=True,
    )
    if not (DIST_APP / "CCMediaConverter.exe").is_file():
        raise RuntimeError(f"Expected PyInstaller output not found: {DIST_APP / 'CCMediaConverter.exe'}")

    print("[2/3] Packing runtime payload.zip...")
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    if PAYLOAD_ZIP.exists():
        PAYLOAD_ZIP.unlink()

    files = sorted(p for p in DIST_APP.rglob("*") if p.is_file())
    with zipfile.ZipFile(PAYLOAD_ZIP, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for fp in files:
            rel = fp.relative_to(DIST_APP).as_posix()
            zf.write(fp, arcname=rel)

    hasher = hashlib.sha256()
    with PAYLOAD_ZIP.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    build_id = hasher.hexdigest()[:12]
    print(f"      payload.zip: {PAYLOAD_ZIP.stat().st_size / (1024 * 1024):.2f} MiB ({len(files)} files, id={build_id})")

    print("[3/3] Compiling native self-caching launcher -> dist/CCMediaConverter.exe...")
    csc = find_csc()
    src = (ROOT / "launcher.cs").read_text(encoding="utf-8").replace("__BUILD_ID__", build_id)
    GEN_CS.write_text(src, encoding="utf-8")

    if OUT_EXE.exists():
        OUT_EXE.unlink()

    cmd = [
        str(csc),
        "/nologo",
        "/target:winexe",
        "/optimize+",
        f"/win32icon:{ROOT / 'assets' / 'icon.ico'}",
        "/r:System.IO.Compression.dll",
        "/r:System.IO.Compression.FileSystem.dll",
        "/r:System.Windows.Forms.dll",
        f"/resource:{PAYLOAD_ZIP},payload.zip",
        f"/out:{OUT_EXE}",
        str(GEN_CS),
    ]
    subprocess.run(cmd, cwd=str(ROOT), check=True)
    print(f"DONE: {OUT_EXE} ({OUT_EXE.stat().st_size:,} B / {OUT_EXE.stat().st_size / (1024 * 1024):.2f} MiB)")


if __name__ == "__main__":
    main()
