#!/usr/bin/env python3
"""
mixcoara_fechas.py - Preservación de fechas (fecha más antigua en audio y vídeo).

Basado en la lógica de limpia_nombre.py:
- Combina st_mtime, st_atime y st_birthtime (macOS/BSD) o st_ctime (Windows).
- Para archivos de audio y vídeo:
  * Consulta metadatos EXIF/QuickTime vía exiftool si está instalado en el sistema.
  * Además, para contenedores MP4/MOV/M4A/M4V/3GP, lee el átomo mvhd en Python puro
    (sin dependencias externas, útil en Android o Windows sin exiftool).
- Restaura fechas al archivo destino con os.utime y SetFileTime en Windows.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import struct
import subprocess
from datetime import datetime
from pathlib import Path
from typing import List

ES_WINDOWS = os.name == "nt"

EXTENSIONES_MEDIA = frozenset({
    # Vídeo
    ".mp4", ".m4v", ".mov", ".mkv", ".avi", ".wmv", ".flv", ".webm",
    ".ts", ".m2ts", ".mts", ".3gp", ".3g2", ".mpg", ".mpeg", ".vob", ".ogv",
    # Audio
    ".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".oga", ".opus",
    ".wma", ".aiff", ".aif", ".alac", ".amr", ".mka",
})

_ISOBMFF_EXTS = frozenset({".mp4", ".m4v", ".mov", ".m4a", ".3gp", ".3g2"})
# Diferencia en segundos entre época Mac/QuickTime (1904-01-01) y Unix (1970-01-01)
_MAC_EPOCH_OFFSET = 2082844800
_MIN_VALID_TS = 31536000.0  # > 1971-01-01
_EXIFTOOL_CHECKED = False
_EXIFTOOL_BIN: str | None = None


def _obtener_exiftool() -> str | None:
    global _EXIFTOOL_CHECKED, _EXIFTOOL_BIN
    if not _EXIFTOOL_CHECKED:
        _EXIFTOOL_BIN = shutil.which("exiftool")
        _EXIFTOOL_CHECKED = True
    return _EXIFTOOL_BIN


def es_audio_o_video(archivo: Path) -> bool:
    return archivo.suffix.lower() in EXTENSIONES_MEDIA


def _fechas_isobmff_mvhd(archivo: Path) -> List[float]:
    """Extrae creation_time / modification_time del átomo mvhd en MP4/MOV/M4A."""
    fechas: List[float] = []
    try:
        tam_archivo = archivo.stat().st_size
        with open(archivo, "rb") as f:
            def _buscar_mvhd(inicio: int, fin: int, profundidad: int) -> None:
                if profundidad > 4 or inicio >= fin:
                    return
                pos = inicio
                while pos + 8 <= fin:
                    f.seek(pos)
                    cab = f.read(8)
                    if len(cab) < 8:
                        break
                    size, box_type = struct.unpack(">I4s", cab)
                    hdr = 8
                    if size == 1:
                        ext = f.read(8)
                        if len(ext) < 8:
                            break
                        size = struct.unpack(">Q", ext)[0]
                        hdr = 16
                    elif size == 0:
                        size = fin - pos
                    if size < hdr or pos + size > fin:
                        break
                    if box_type == b"moov":
                        _buscar_mvhd(pos + hdr, pos + size, profundidad + 1)
                    elif box_type == b"mvhd":
                        ver_flags = f.read(4)
                        if len(ver_flags) == 4:
                            ver = ver_flags[0]
                            if ver == 0:
                                raw = f.read(8)
                                if len(raw) == 8:
                                    c_t, m_t = struct.unpack(">II", raw)
                                    for t in (c_t, m_t):
                                        ts = float(t - _MAC_EPOCH_OFFSET)
                                        if ts > _MIN_VALID_TS:
                                            fechas.append(ts)
                            elif ver == 1:
                                raw = f.read(16)
                                if len(raw) == 16:
                                    c_t, m_t = struct.unpack(">QQ", raw)
                                    for t in (c_t, m_t):
                                        ts = float(t - _MAC_EPOCH_OFFSET)
                                        if ts > _MIN_VALID_TS:
                                            fechas.append(ts)
                        return
                    pos += size

            _buscar_mvhd(0, tam_archivo, 0)
    except Exception:
        pass
    return fechas


def obtener_fecha_mas_antigua(archivo: Path) -> float:
    """
    Obtiene la fecha más antigua posible combinando:
      - st_mtime, st_atime
      - st_birthtime (macOS/BSD) o st_ctime (Windows)
      - Metadatos EXIF/QuickTime vía exiftool (si está disponible)
      - Átomo mvhd en contenedores MP4/MOV/M4A (Python puro)
    """
    try:
        st = archivo.stat()
    except Exception:
        return 0.0

    fechas_ts: List[float] = [st.st_mtime, st.st_atime]
    if hasattr(st, "st_birthtime"):
        fechas_ts.append(st.st_birthtime)
    elif ES_WINDOWS:
        fechas_ts.append(st.st_ctime)

    if archivo.suffix.lower() in _ISOBMFF_EXTS:
        fechas_ts.extend(_fechas_isobmff_mvhd(archivo))

    exiftool_bin = _obtener_exiftool()
    if exiftool_bin:
        try:
            cmd = [exiftool_bin, "-j", "-Time:All", "-fast", str(archivo)]
            kwargs = {
                "capture_output": True,
                "text": True,
                "errors": "ignore",
                "timeout": 15,
            }
            if ES_WINDOWS:
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            r = subprocess.run(cmd, **kwargs)
            if r.returncode == 0 and r.stdout.strip():
                datos = json.loads(r.stdout)[0]
                for _k, v in datos.items():
                    if isinstance(v, str) and len(v) >= 19 and ":" in v:
                        try:
                            dt = datetime.strptime(v[:19], "%Y:%m:%d %H:%M:%S")
                            if dt.year > 1971:
                                fechas_ts.append(dt.timestamp())
                        except Exception:
                            pass
        except Exception:
            pass

    validas = [f for f in fechas_ts if f and f > _MIN_VALID_TS]
    if validas:
        return min(validas)
    return float(st.st_mtime) if st.st_mtime and st.st_mtime > 0 else 0.0


def obtener_fecha_archivo(archivo: Path) -> float:
    """Para audio/vídeo obtiene la fecha más antigua; para el resto st_mtime."""
    try:
        if es_audio_o_video(archivo):
            return obtener_fecha_mas_antigua(archivo)
        st = archivo.stat()
        return float(st.st_mtime) if st.st_mtime and st.st_mtime > 0 else 0.0
    except Exception:
        return 0.0


def _aplicar_filetime_windows(path: Path, timestamp: float) -> None:
    """Aplica fecha de creación/modificación/acceso en Windows vía SetFileTime."""
    try:
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        GENERIC_WRITE = 0x40000000
        FILE_SHARE_READ = 0x00000001
        FILE_SHARE_WRITE = 0x00000002
        OPEN_EXISTING = 3
        FILE_ATTRIBUTE_NORMAL = 0x80
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        handle = kernel32.CreateFileW(
            str(path),
            GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            FILE_ATTRIBUTE_NORMAL,
            None,
        )
        if handle in (None, INVALID_HANDLE_VALUE, -1):
            return
        try:
            filetime_val = int(timestamp * 10_000_000) + 116444736000000000
            ft = wintypes.FILETIME(filetime_val & 0xFFFFFFFF, filetime_val >> 32)
            kernel32.SetFileTime(
                handle,
                ctypes.byref(ft),
                ctypes.byref(ft),
                ctypes.byref(ft),
            )
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        pass


def preservar_fechas(timestamp: float, destino: Path) -> None:
    """Aplica el timestamp dado al archivo destino."""
    if not timestamp or timestamp <= 0:
        return
    if not destino.exists():
        return
    try:
        os.utime(destino, (timestamp, timestamp))
    except Exception:
        pass

    if ES_WINDOWS:
        _aplicar_filetime_windows(destino, timestamp)
    else:
        try:
            dt = datetime.fromtimestamp(timestamp)
            ts_str = dt.strftime("%Y%m%d%H%M.%S")
            subprocess.run(
                ["touch", "-m", "-t", ts_str, str(destino)],
                capture_output=True,
                timeout=5,
            )
        except Exception:
            pass
