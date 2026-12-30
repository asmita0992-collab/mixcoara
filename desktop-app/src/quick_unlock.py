"""Desbloqueo rápido (Windows Hello / PIN de la app). Opt-in y por bóveda.

La contraseña maestra sigue siendo la raíz: aquí solo se guarda una copia envuelta
(AES-GCM con clave de Hello o scrypt del PIN) y protegida además con DPAPI.
Archivo: %LOCALAPPDATA%\\Mixcoara\\privado\\quick_unlock.json (claves = SHA256 del id de bóveda).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from Cryptodome.Cipher import AES

from . import app_pin, paths, win_hello
from .secure_store import _dpapi_protect, _dpapi_unprotect

METHOD_HELLO = "hello"
METHOD_PIN = "pin"
_lock = threading.RLock()
_AAD = b"mixcoara-quick-unlock-v1"


class QuickUnlockError(Exception):
    pass


class QuickUnlockInvalid(QuickUnlockError):
    """El registro se borró: hay que usar la contraseña maestra."""


def vault_hash(vault_id: str) -> str:
    return hashlib.sha256(vault_id.encode("utf-8")).hexdigest()


def cloud_vault_id(url: str, username: str, folder: str) -> str:
    return f"webdav|{url.strip().rstrip('/').lower()}|{username.strip()}|{(folder or 'Mixcoara').strip()}"


def local_vault_id(path: str) -> str:
    """Id interno de la bóveda local (leído del encabezado, sin autenticar)."""
    import mixcoara_local_vault as lv

    return "local|" + str(lv._header(Path(path))["id"])


def _file() -> Path:
    return paths.private_dir() / "quick_unlock.json"


def _load() -> Dict[str, Any]:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(data: Dict[str, Any]) -> None:
    target = _file()
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, target)


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _seal(key: bytes, secret: bytes) -> str:
    nonce = os.urandom(12)
    c = AES.new(key, AES.MODE_GCM, nonce=nonce)
    c.update(_AAD)
    data, tag = c.encrypt_and_digest(secret)
    return _b64(nonce + data + tag)


def _open(key: bytes, blob: str) -> bytes:
    raw = base64.b64decode(blob)
    c = AES.new(key, AES.MODE_GCM, nonce=raw[:12])
    c.update(_AAD)
    return c.decrypt_and_verify(raw[12:-16], raw[-16:])


def _dpapi_wrap(text: str) -> str:
    return _b64(_dpapi_protect(text.encode("utf-8")))


def _dpapi_unwrap(text: str) -> str:
    return _dpapi_unprotect(base64.b64decode(text)).decode("utf-8")


def hello_available() -> bool:
    return win_hello.is_available()


def was_offered(vault_id: str) -> bool:
    with _lock:
        offered = _load().get("_offered")
    return isinstance(offered, list) and vault_hash(vault_id) in offered


def mark_offered(vault_id: str) -> None:
    h = vault_hash(vault_id)
    with _lock:
        data = _load()
        offered = data.get("_offered")
        if not isinstance(offered, list):
            offered = []
        if h not in offered:
            offered.append(h)
            data["_offered"] = offered
            _save(data)


def should_offer_hello(vault_id: str) -> bool:
    return hello_available() and method_for(vault_id) is None and not was_offered(vault_id)


def method_for(vault_id: str) -> Optional[str]:
    with _lock:
        rec = _load().get(vault_hash(vault_id))
    return rec.get("method") if isinstance(rec, dict) else None


def disable(vault_id: str) -> None:
    with _lock:
        data = _load()
        if data.pop(vault_hash(vault_id), None) is not None:
            _save(data)


invalidate = disable


def enable_hello(vault_id: str, master: str) -> None:
    """Bloqueante (muestra el diálogo de Windows Hello)."""
    h = vault_hash(vault_id)
    key = win_hello.derive_key(h, create=True)
    blob = _dpapi_wrap(_seal(key, master.encode("utf-8")))
    with _lock:
        data = _load()
        data[h] = {"method": METHOD_HELLO, "blob": blob}
        _save(data)


def enable_pin(vault_id: str, pin: str, master: str) -> None:
    rec = app_pin.wrap(pin, master.encode("utf-8"))
    rec["blob"] = _dpapi_wrap(rec["blob"])
    rec["method"] = METHOD_PIN
    with _lock:
        data = _load()
        data[vault_hash(vault_id)] = rec
        _save(data)


def unlock_hello(vault_id: str) -> str:
    """Bloqueante. Devuelve la contraseña maestra."""
    h = vault_hash(vault_id)
    with _lock:
        rec = _load().get(h)
    if not isinstance(rec, dict) or rec.get("method") != METHOD_HELLO:
        raise QuickUnlockInvalid("Windows Hello no está activado para esta bóveda.")
    key = win_hello.derive_key(h, create=False)
    try:
        return _open(key, _dpapi_unwrap(rec["blob"])).decode("utf-8")
    except Exception as exc:
        disable(vault_id)
        raise QuickUnlockInvalid("El desbloqueo rápido ya no es válido; usa la contraseña maestra.") from exc


def unlock_pin(vault_id: str, pin: str) -> str:
    """Bloqueante (scrypt n=2^17). 5 fallos borran el registro."""
    h = vault_hash(vault_id)
    with _lock:
        data = _load()
        rec = data.get(h)
        if not isinstance(rec, dict) or rec.get("method") != METHOD_PIN:
            raise QuickUnlockInvalid("El PIN no está activado para esta bóveda.")
        try:
            plain = dict(rec, blob=_dpapi_unwrap(rec["blob"]))
            secret = app_pin.unwrap(pin, plain).decode("utf-8")
        except app_pin.PinWrongError:
            rec["fails"] = int(rec.get("fails", 0)) + 1
            if rec["fails"] >= app_pin.MAX_FAILS:
                data.pop(h, None)
                _save(data)
                raise QuickUnlockInvalid(
                    "Demasiados intentos fallidos. Se borró el PIN; usa la contraseña maestra."
                )
            _save(data)
            left = app_pin.MAX_FAILS - rec["fails"]
            raise app_pin.PinWrongError(f"PIN incorrecto. Intentos restantes: {left}.")
        except Exception as exc:
            if isinstance(exc, app_pin.PinError):
                raise
            data.pop(h, None)
            _save(data)
            raise QuickUnlockInvalid("El desbloqueo rápido ya no es válido; usa la contraseña maestra.") from exc
        if rec.get("fails"):
            rec["fails"] = 0
            _save(data)
        return secret
