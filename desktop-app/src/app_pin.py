"""PIN de la app: envuelve un secreto con scrypt + AES-GCM (y DPAPI en quick_unlock)."""

from __future__ import annotations

import base64
import os
import re
from typing import Any, Dict

from Cryptodome.Cipher import AES
from Cryptodome.Protocol.KDF import scrypt

MAX_FAILS = 5
_SCRYPT_N = 2 ** 17
_AAD = b"mixcoara-app-pin-v1"


class PinError(Exception):
    pass


class PinWrongError(PinError):
    pass


def validate_pin(pin: str) -> None:
    if not re.fullmatch(r"\d{6,12}", pin or ""):
        raise PinError("El PIN debe tener entre 6 y 12 dígitos numéricos.")


def _derive(pin: str, salt: bytes) -> bytes:
    return scrypt(pin.encode("utf-8"), salt, 32, N=_SCRYPT_N, r=8, p=1)


def wrap(pin: str, secret: bytes) -> Dict[str, Any]:
    validate_pin(pin)
    salt = os.urandom(16)
    nonce = os.urandom(12)
    cipher = AES.new(_derive(pin, salt), AES.MODE_GCM, nonce=nonce)
    cipher.update(_AAD)
    data, tag = cipher.encrypt_and_digest(secret)
    return {
        "salt": base64.b64encode(salt).decode("ascii"),
        "blob": base64.b64encode(nonce + data + tag).decode("ascii"),
        "fails": 0,
    }


def unwrap(pin: str, rec: Dict[str, Any]) -> bytes:
    try:
        salt = base64.b64decode(rec["salt"])
        raw = base64.b64decode(rec["blob"])
        cipher = AES.new(_derive(pin, salt), AES.MODE_GCM, nonce=raw[:12])
        cipher.update(_AAD)
        return cipher.decrypt_and_verify(raw[12:-16], raw[-16:])
    except (ValueError, KeyError, TypeError) as exc:
        raise PinWrongError("PIN incorrecto.") from exc
