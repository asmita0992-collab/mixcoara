"""Utilidades de Windows: evitar suspensión, abrir Explorador, formato e ícono."""

from __future__ import annotations

import ctypes
from datetime import datetime
import os
import subprocess
from pathlib import Path
from typing import Optional

from PIL import Image

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def set_prevent_sleep(prevent: bool) -> None:
    """Evita que Windows entre en suspensión durante transferencias largas."""
    if os.name != "nt":
        return
    try:
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if prevent else ES_CONTINUOUS
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def open_in_explorer(target: Path | str) -> None:
    """Abre una carpeta o selecciona un archivo en el Explorador de Windows."""
    path = Path(target)
    try:
        if os.name == "nt":
            if path.is_file():
                subprocess.Popen(["explorer", "/select,", str(path)])
            elif path.is_dir():
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif path.parent.is_dir():
                os.startfile(str(path.parent))  # type: ignore[attr-defined]
    except Exception:
        pass


def format_bytes(size: int | float) -> str:
    n = float(max(0, size))
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024.0 or unit == "TB":
            return f"{n:.1f} {unit}"
    return f"{n:.1f} TB"


def format_datetime(timestamp: float | int) -> str:
    try:
        ts = float(timestamp or 0)
        if ts <= 0:
            return ""
        return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M")
    except Exception:
        return ""


def format_file_meta(size: int | float, mtime: float | int = 0, is_dir: bool = False) -> str:
    dt_str = format_datetime(mtime)
    if is_dir:
        return f"Carpeta · {dt_str}" if dt_str else "Carpeta"
    sz_str = format_bytes(size)
    return f"{sz_str} · {dt_str}" if dt_str else sz_str


def format_seconds(seconds: float | int) -> str:
    total = int(max(0, seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h {m}m {s}s"
    if m > 0:
        return f"{m}m {s}s"
    return f"{s}s"


def ensure_ico(source_image: Path, target_ico: Path) -> Optional[Path]:
    """Genera un archivo .ico multi-resolución desde el ícono oficial."""
    try:
        if target_ico.is_file() and target_ico.stat().st_size > 0:
            return target_ico
        if not source_image.is_file():
            return None
        target_ico.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(source_image) as img:
            rgba = img.convert("RGBA")
            rgba.save(
                target_ico,
                format="ICO",
                sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
            )
        return target_ico
    except Exception:
        return None
