"""Resolución de rutas en desarrollo y empaquetado con PyInstaller."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_root() -> Path:
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parents[1]


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def core_python_dir() -> Path:
    if is_frozen():
        return bundle_root()
    return repo_root() / "android-app" / "app" / "src" / "main" / "python"


def ensure_core_on_path() -> None:
    core = str(core_python_dir())
    if core not in sys.path:
        sys.path.insert(0, core)


def private_dir() -> Path:
    override = os.environ.get("MIXCOARA_PRIVATE_DIR")
    candidates = []
    if override:
        candidates.append(Path(override))
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Mixcoara" / "privado")
    candidates.append(Path.home() / "config_mixcoara" / "privado")
    candidates.append(bundle_root() / ".mixcoara_privado")
    for base in candidates:
        try:
            base.mkdir(parents=True, exist_ok=True)
            return base
        except OSError:
            continue
    return candidates[-1]


def _known_downloads_dir() -> Path | None:
    """Carpeta Descargas real del usuario (respeta redirecciones a OneDrive)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8),
            ]

        # FOLDERID_Downloads {374DE290-123F-4565-9164-39C4925E467B}
        guid = _GUID(0x374DE290, 0x123F, 0x4565,
                     (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
        ptr = ctypes.c_wchar_p()
        res = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(ptr))
        if res != 0 or not ptr.value:
            return None
        value = ptr.value
        ctypes.windll.ole32.CoTaskMemFree(ptr)
        return Path(value)
    except Exception:
        return None


def download_dir() -> Path:
    override = os.environ.get("MIXCOARA_DOWNLOAD_DIR")
    candidates = []
    if override:
        candidates.append(Path(override))
    known = _known_downloads_dir()
    if known:
        candidates.append(known)
    candidates.append(Path.home() / "Downloads")
    candidates.append(bundle_root() / "Descargas")
    for dl in candidates:
        try:
            dl.mkdir(parents=True, exist_ok=True)
            return dl
        except OSError:
            continue
    return candidates[-1]


def mixcoara_downloads_dir() -> Path:
    d = download_dir() / "Mixcoara"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def _sub(name: str) -> Path:
    d = mixcoara_downloads_dir() / name
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def decrypted_dir() -> Path:
    return _sub("Descifrados")


def reports_dir() -> Path:
    return _sub("reportes")


def temp_dir() -> Path:
    return _sub(".temporales")

def icon_image_path() -> Path:
    if is_frozen():
        return bundle_root() / "assets" / "icon.jpg"
    return repo_root() / "public" / "assets" / "icon.jpg"


def logo_image_path() -> Path:
    if is_frozen():
        return bundle_root() / "assets" / "logo.png"
    return repo_root() / "public" / "assets" / "logo.png"


def icon_ico_path() -> Path:
    if is_frozen():
        return bundle_root() / "assets" / "mixcoara.ico"
    return bundle_root() / "assets" / "mixcoara.ico"


def bundled_changelog_path() -> Path:
    if is_frozen():
        return bundle_root() / "assets" / "registro_cambios.txt"
    return repo_root() / "android-app" / "app" / "src" / "main" / "assets" / "registro_cambios.txt"
