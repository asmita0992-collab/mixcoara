"""Reporte TXT de operaciones de importación/exportación (local y WebDAV).

Siempre se escribe (incremental, tolerante a fallos) y nunca incluye secretos.
Ubicación: Descargas/Mixcoara/reportes/operaciones/
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

import mixcoara_config as cfgm
from mixcoara_info import VERSION

_TIPOS = ("importacion", "exportacion")
_ORIGENES = ("local", "webdav")


def carpeta_operaciones() -> Path:
    destino = cfgm.dir_descargas_mixcoara() / "reportes" / "operaciones"
    destino.mkdir(parents=True, exist_ok=True)
    return destino


def _limpio(texto: object) -> str:
    return str(texto if texto is not None else "").replace("\r", " ").replace("\n", " ")


class OperationReport:
    """Escribe el reporte de una operación. Usar con try/finally: cerrar() siempre."""

    def __init__(self, tipo: str, origen: str, op_id: str, boveda: str = "", destino: str = ""):
        if tipo not in _TIPOS or origen not in _ORIGENES:
            raise ValueError("Tipo u origen de reporte no válido.")
        self.tipo, self.origen = tipo, origen
        self.op_id = str(op_id)
        self.boveda, self.destino = boveda, destino
        self.inicio = time.time()
        self.contadores = {"OK": 0, "ERROR": 0, "OMITIDO": 0}
        self.bytes_ok = 0
        self.cerrado = False
        self._lock = threading.Lock()
        self.path: Optional[Path] = None
        self._f = None
        try:
            marca = datetime.fromtimestamp(self.inicio).strftime("%Y%m%d_%H%M%S")
            nombre = f"{tipo}_{origen}_{marca}_{self.op_id[:8]}.txt"
            self.path = carpeta_operaciones() / nombre
            self._f = open(self.path, "w", encoding="utf-8", newline="\n")
            self._escribir(
                "REPORTE DE OPERACIÓN MIXCOARA\n"
                f"Versión: {VERSION}\n"
                f"Tipo: {tipo}\n"
                f"Origen de la bóveda: {origen}\n"
                f"Bóveda: {_limpio(boveda) or '-'}\n"
                f"Destino: {_limpio(destino) or '-'}\n"
                f"Inicio: {datetime.fromtimestamp(self.inicio).isoformat(timespec='seconds')}\n"
                "Estado: EN CURSO\n"
                "--- Elementos (ESTADO | origen | destino | id físico | tamaño | mensaje) ---\n"
            )
        except OSError:
            self._f = None

    def _escribir(self, texto: str) -> None:
        if self._f is None:
            return
        try:
            self._f.write(texto)
            self._f.flush()
        except OSError:
            pass

    def item(self, estado: str, origen: str = "", destino: str = "", id_fisico: str = "",
             tamano: int = 0, mensaje: str = "") -> None:
        estado = estado if estado in self.contadores else "ERROR"
        with self._lock:
            self.contadores[estado] += 1
            if estado == "OK":
                self.bytes_ok += int(tamano or 0)
            self._escribir(
                f"{estado} | {_limpio(origen)} | {_limpio(destino)} | {_limpio(id_fisico)} | "
                f"{int(tamano or 0)} | {_limpio(mensaje)}\n"
            )

    def cerrar(self, estado: str, mensaje: str = "") -> Optional[str]:
        with self._lock:
            if self.cerrado:
                return str(self.path) if self.path else None
            self.cerrado = True
            fin = time.time()
            self._escribir(
                "--- Totales ---\n"
                f"OK: {self.contadores['OK']} | ERROR: {self.contadores['ERROR']} | "
                f"OMITIDO: {self.contadores['OMITIDO']} | Bytes OK: {self.bytes_ok}\n"
                f"Fin: {datetime.fromtimestamp(fin).isoformat(timespec='seconds')}\n"
                f"Duración: {fin - self.inicio:.1f} s\n"
                f"Estado final: {estado}\n"
                + (f"Mensaje: {_limpio(mensaje)}\n" if mensaje else "")
            )
            if self._f is not None:
                try:
                    self._f.close()
                except OSError:
                    pass
                self._f = None
            return str(self.path) if self.path else None
