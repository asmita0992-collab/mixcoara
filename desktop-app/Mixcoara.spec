# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec para generar Mixcoara.exe (carpeta --onedir recomendada en Windows)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

SPEC_DIR = Path(SPECPATH).resolve()
REPO_ROOT = SPEC_DIR.parent
CORE_PY = REPO_ROOT / "android-app" / "app" / "src" / "main" / "python"
ASSETS_PUBLIC = REPO_ROOT / "public" / "assets"
CHANGELOG = REPO_ROOT / "android-app" / "app" / "src" / "main" / "assets" / "registro_cambios.txt"
ICO_FILE = SPEC_DIR / "assets" / "mixcoara.ico"
VERSION_FILE = SPEC_DIR / "version_info.txt"

datas = [
    (str(ASSETS_PUBLIC / "icon.jpg"), "assets"),
    (str(ASSETS_PUBLIC / "logo.png"), "assets"),
    (str(CHANGELOG), "assets"),
]
if ICO_FILE.is_file():
    datas.append((str(ICO_FILE), "assets"))

datas += collect_data_files("customtkinter")
datas += collect_data_files("certifi")

hiddenimports = [
    "mixcoara_bridge",
    "mixcoara_claves",
    "mixcoara_config",
    "mixcoara_fechas",
    "mixcoara_info",
    "mixcoara_local_vault",
    "mixcoara_menu",
    "mixcoara_nube",
    "mixcoara_registro",
    "mixcoara_reporte",
    "mixcoara_reporte_ops",
    "src.win_hello",
    "src.app_pin",
    "src.quick_unlock",
    "src.quick_unlock_ui",
    "win_hello",
    "app_pin",
    "quick_unlock",
    "quick_unlock_ui",
    "mixcoara_seguridad",
    "Cryptodome.Cipher.AES",
    "Cryptodome.Protocol.KDF",
    "Cryptodome.Hash.SHA256",
    "Cryptodome.Random",
    "PIL._tkinter_finder",
]

try:
    hiddenimports += collect_submodules("winrt")
except Exception:
    pass

a = Analysis(
    [str(SPEC_DIR / "run.py")],
    pathex=[str(SPEC_DIR), str(CORE_PY)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "numpy", "scipy", "pandas", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Mixcoara",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ICO_FILE) if ICO_FILE.is_file() else None,
    version=str(VERSION_FILE) if VERSION_FILE.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Mixcoara",
)
