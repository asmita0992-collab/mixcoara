"""Windows Hello (KeyCredentialManager) para liberar una clave AES determinista.

Flujo: credencial RSA 'Mixcoara' -> request_sign_async(challenge fijo por bóveda) ->
firma PKCS#1 v1.5 determinista -> HKDF-SHA256 -> clave AES-GCM de 32 bytes.
Si winrt no está o Hello no está configurado, is_available() devuelve False
y el llamador usa el PIN de la app.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import sys

CRED_NAME = "Mixcoara"


class HelloError(Exception):
    pass


class HelloCancelled(HelloError):
    pass


def _challenge(vault_hash: str) -> bytes:
    return hashlib.sha256(("mixcoara-quick-unlock:" + vault_hash).encode("utf-8")).digest()


def _hkdf(ikm: bytes, info: bytes) -> bytes:
    prk = hmac.new(b"\x00" * 32, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()


def _imports():
    from winrt.windows.security.credentials import (  # type: ignore
        KeyCredentialCreationOption,
        KeyCredentialManager,
        KeyCredentialStatus,
    )
    from winrt.windows.storage.streams import DataReader, DataWriter  # type: ignore

    return KeyCredentialManager, KeyCredentialCreationOption, KeyCredentialStatus, DataReader, DataWriter


async def _supported_async() -> bool:
    manager = _imports()[0]
    return bool(await manager.is_supported_async())


def is_available() -> bool:
    if os.name != "nt" or sys.platform != "win32":
        return False
    try:
        return bool(asyncio.run(_supported_async()))
    except Exception:
        return False


async def _derive_async(vault_hash: str, create: bool) -> bytes:
    manager, options, status_enum, reader_cls, writer_cls = _imports()
    if create:
        res = await manager.request_create_async(CRED_NAME, options.REPLACE_EXISTING)
    else:
        res = await manager.open_async(CRED_NAME)
        if res.status == status_enum.NOT_FOUND:
            res = await manager.request_create_async(CRED_NAME, options.FAIL_IF_EXISTS)
    if res.status == status_enum.USER_CANCELED:
        raise HelloCancelled("Windows Hello cancelado.")
    if res.status != status_enum.SUCCESS:
        raise HelloError(f"Windows Hello no disponible ({res.status}).")
    writer = writer_cls()
    writer.write_bytes(_challenge(vault_hash))
    signed = await res.credential.request_sign_async(writer.detach_buffer())
    if signed.status == status_enum.USER_CANCELED:
        raise HelloCancelled("Windows Hello cancelado.")
    if signed.status != status_enum.SUCCESS:
        raise HelloError("Windows Hello no pudo firmar el desafío.")
    reader = reader_cls.from_buffer(signed.result)
    buf = bytearray(reader.unconsumed_buffer_length)
    reader.read_bytes(buf)
    return _hkdf(bytes(buf), b"mixcoara-hello-aes-gcm-v1")


def derive_key(vault_hash: str, create: bool = False) -> bytes:
    """Bloqueante: muestra el diálogo nativo. Llamar desde un hilo, no desde la UI."""
    try:
        return asyncio.run(_derive_async(vault_hash, create))
    except HelloError:
        raise
    except Exception as exc:
        raise HelloError(f"Windows Hello falló: {type(exc).__name__}") from exc
