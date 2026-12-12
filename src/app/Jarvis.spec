# PyInstaller spec: folder (onedir) build. Run via build_app.ps1.
from PyInstaller.utils.hooks import collect_submodules

block_cipher = None

a = Analysis(
    ["run_localai.py"],
    pathex=["."],
    binaries=[],
    datas=[("localai/ui", "localai/ui")],
    hiddenimports=(collect_submodules("webview.platforms")
                   + collect_submodules("pystray")
                   + collect_submodules("keyboard")
                   + ["clr", "PIL.Image", "PIL.ImageDraw", "certifi"]),
    excludes=["tkinter", "matplotlib", "numpy", "huggingface_hub", "PyQt5", "PyQt6", "PySide6", "gi"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Jarvis",
    console=False,
    icon="localai.ico",
    version=None,
)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name="Jarvis")
