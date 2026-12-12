# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

datas = [('assets/icon.ico', 'assets'), ('assets/icon.png', 'assets')]
binaries = []
hiddenimports = []

# CustomTkinter themes, fonts, and JSON assets
tmp_ret = collect_all('customtkinter')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

# Leaner yt-dlp collection (skip test & pyinstaller hook modules)
datas += collect_data_files('yt_dlp')
hiddenimports += collect_submodules(
    'yt_dlp',
    filter=lambda name: '.test' not in name and '.__pyinstaller' not in name,
)

# Exclude heavy/unused stdlib, test, and unbundled FFmpeg wrapper packages
excludes = [
    'imageio_ffmpeg',
    'imageio',
    'PIL._avif',
    'pytest',
    'unittest',
    'pydoc',
    'doctest',
    'xmlrpc',
    'turtle',
    'turtledemo',
    'lib2to3',
    'pip',
    'wheel',
    'scipy',
    'matplotlib',
    'pandas',
    'IPython',
    'jupyter',
    'tkinter.test',
    'test',
]


a = Analysis(
    ['cc_media_converter.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# Strip unused PIL AVIF codec & Tcl/Tk tzdata/msgs/demos (~10 MB & hundreds of files)
def _keep_entry(entry):
    name = entry[0].replace('\\', '/').lower()
    if '_avif' in name:
        return False
    if '/tzdata/' in name or '/msgs/' in name or '/demos/' in name:
        return False
    return True

a.binaries = [b for b in a.binaries if _keep_entry(b)]
a.datas = [d for d in a.datas if _keep_entry(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='CCMediaConverter',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/icon.ico',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='CCMediaConverter_app',
)
