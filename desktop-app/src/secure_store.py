"""Almacenamiento seguro en Windows usando DPAPI (CryptProtectData) + preferencias."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import paths

_DPAPI_FILE = "desktop_webdav.dpapi"
_PREFS_FILE = "desktop_prefs.json"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


@dataclass
class VaultConfig:
    url: str = ""
    username: str = ""
    password: str = ""
    folder: str = "Mixcoara"

    def to_bridge_json(self) -> str:
        return json.dumps(
            {
                "url": self.url.strip(),
                "usuario": self.username.strip(),
                "password": self.password,
                "carpeta": (self.folder.strip() or "Mixcoara"),
            },
            ensure_ascii=False,
        )

    def is_complete(self) -> bool:
        return bool(
            self.url.strip()
            and self.username.strip()
            and self.password
            and self.folder.strip()
        )


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_protect(data: bytes) -> bytes:
    if os.name != "nt":
        return data
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = ctypes.create_string_buffer(data, len(data))
    in_blob = _DATA_BLOB(len(data), in_buf)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "MixcoaraWebDAV",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("Windows DPAPI CryptProtectData falló.")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(data: bytes) -> bytes:
    if os.name != "nt":
        return data
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_buf = ctypes.create_string_buffer(data, len(data))
    in_blob = _DATA_BLOB(len(data), in_buf)
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("Windows DPAPI CryptUnprotectData falló.")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _atomic_write(target: Path, payload: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, target)


class DesktopStore:
    def __init__(self, base_dir: Optional[Path] = None) -> None:
        self.base_dir = base_dir or paths.private_dir()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._dpapi_path = self.base_dir / _DPAPI_FILE
        self._prefs_path = self.base_dir / _PREFS_FILE

    # --- Credenciales WebDAV cifradas con DPAPI ---
    def load_config(self) -> Optional[VaultConfig]:
        if not self._dpapi_path.is_file():
            return None
        try:
            raw = _dpapi_unprotect(self._dpapi_path.read_bytes())
            data = json.loads(raw.decode("utf-8"))
            cfg = VaultConfig(
                url=str(data.get("url", "")),
                username=str(data.get("username", "")),
                password=str(data.get("password", "")),
                folder=str(data.get("folder", "Mixcoara") or "Mixcoara"),
            )
            return cfg if cfg.url or cfg.username else None
        except Exception:
            return None

    def save_config(self, cfg: VaultConfig) -> None:
        payload = json.dumps(
            {
                "url": cfg.url.strip(),
                "username": cfg.username.strip(),
                "password": cfg.password,
                "folder": cfg.folder.strip() or "Mixcoara",
            },
            ensure_ascii=False,
        ).encode("utf-8")
        encrypted = _dpapi_protect(payload)
        _atomic_write(self._dpapi_path, encrypted)

    # --- Preferencias generales ---
    def _read_prefs(self) -> Dict[str, Any]:
        if not self._prefs_path.is_file():
            return {}
        try:
            data = json.loads(self._prefs_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_prefs(self, prefs: Dict[str, Any]) -> None:
        _atomic_write(
            self._prefs_path,
            json.dumps(prefs, ensure_ascii=False, indent=2).encode("utf-8"),
        )

    def load_theme(self) -> str:
        return str(self._read_prefs().get("theme_id", "mixco"))

    def save_theme(self, theme_id: str) -> None:
        prefs = self._read_prefs()
        prefs["theme_id"] = theme_id
        self._write_prefs(prefs)

    def load_prevent_sleep(self) -> bool:
        return bool(self._read_prefs().get("prevent_sleep", True))

    def save_prevent_sleep(self, enabled: bool) -> None:
        prefs = self._read_prefs()
        prefs["prevent_sleep"] = bool(enabled)
        self._write_prefs(prefs)

    def load_recent_local_vaults(self) -> List[str]:
        raw = self._read_prefs().get("recent_local_vaults", [])
        if not isinstance(raw, list):
            return []
        return sorted({str(p) for p in raw if isinstance(p, str) and p.strip()})

    def add_recent_local_vault(self, vault_path: str) -> None:
        current = set(self.load_recent_local_vaults())
        current.add(vault_path)
        prefs = self._read_prefs()
        prefs["recent_local_vaults"] = sorted(current)
        self._write_prefs(prefs)

    def remove_recent_local_vault(self, vault_path: str) -> None:
        current = [p for p in self.load_recent_local_vaults() if p != vault_path]
        prefs = self._read_prefs()
        prefs["recent_local_vaults"] = current
        self._write_prefs(prefs)

    def clear_recent_local_vaults(self) -> None:
        prefs = self._read_prefs()
        prefs["recent_local_vaults"] = []
        self._write_prefs(prefs)
