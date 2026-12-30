#!/usr/bin/env python3

"""
1.3.0
mixcoara_nube.py - Bóveda compartida cifrada sobre WebDAV (sin curl), con progreso.

Requiere: pycryptodomex  y  mixcoara_claves.py en la misma carpeta.

Estructura en la nube:
Boveda/
├── masterkey.vaultdav
└── d/
    ├── <uuid_raiz>/        dir.c9r + <nombre cifrado SIV>.c9r (contiene el uuid del hijo)
    └── <uuid_archivo>/     dir.c9r + <uuid_archivo>.bin (AES-256-GCM, bloques de 64 KB)
"""

import io
import os
import sys
import json
import stat
import time
import uuid
import base64
import shutil
import getpass
import threading
import requests
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from requests.auth import HTTPBasicAuth
from requests.utils import quote, unquote, urlparse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from Cryptodome.Cipher import AES
from Cryptodome.Random import get_random_bytes

import mixcoara_claves as mc
import mixcoara_config as cfgm
import mixcoara_fechas as fechas
import mixcoara_registro as reg
from mixcoara_claves import ErrorBoveda, Llaves

VAULT_DIR = "Mixcodir"

# Número de archivos que se cifran y suben en paralelo dentro de cada lote.
# 3-4 es un buen punto de partida; auméntalo si el servidor lo soporta.
WORKERS_SUBIDA = 3
# Tamaño de lote para mapeo y procesamiento progresivo sin saturar memoria ni bloquear la app.
LOTE_ARCHIVOS = 50
MAX_PARTES_EN_VUELO = 3


def _es_cancelacion(ex: Optional[BaseException] = None, prog: Optional["Progreso"] = None) -> bool:
    if prog is not None and bool(getattr(prog, "cancelado", False)):
        return True
    if ex is not None and type(ex).__name__ in ("OperacionCancelada", "Cancelled"):
        return True
    return False


def _checar_cancelacion(prog: Optional["Progreso"]) -> None:
    if prog is not None and bool(getattr(prog, "cancelado", False)):
        prog.refrescar(True)


# ===========================================================================
# Certificados TLS: ruta estable (certifi crea un temporal que Android puede borrar)
# ===========================================================================

def asegurar_certificados(forzar: bool = False) -> bool:
    """Garantiza que REQUESTS_CA_BUNDLE apunte a un archivo que existe.

    Devuelve False (y lo registra) si no se pudo preparar. Es barata: si el archivo
    ya existe, solo comprueba eso. Se llama antes de cada transferencia y de cada petición.
    """
    try:
        if not cfgm.es_android():
            return True
        actual = os.environ.get("REQUESTS_CA_BUNDLE", "")
        if not forzar and actual and os.path.isfile(actual) and os.path.getsize(actual) > 1000:
            return True

        origen = None
        try:
            import certifi
            p = Path(certifi.where())
            if p.is_file():
                origen = p
        except Exception as ex:
            reg.aviso("certificados_certifi_no_disponible", causa=f"{type(ex).__name__}: {ex}")

        candidatos = [cfgm.dir_datos_anterior()]
        try:
            candidatos.append(cfgm.dir_privado())
        except OSError:
            pass
        errores = []
        for d in candidatos:
            destino = d / "cacert.pem"
            try:
                d.mkdir(parents=True, exist_ok=True)
                vigente = destino.is_file() and destino.stat().st_size > 1000
                if origen is not None and (not vigente or origen.stat().st_mtime > destino.stat().st_mtime):
                    shutil.copy2(origen, destino)
                    vigente = destino.is_file() and destino.stat().st_size > 1000
                if vigente:
                    os.environ["REQUESTS_CA_BUNDLE"] = str(destino)
                    os.environ["SSL_CERT_FILE"] = str(destino)
                    reg.info("certificados_listos", ruta=destino)
                    return True
                errores.append(f"{destino}: sin copia válida y sin certifi de origen")
            except Exception as ex:
                errores.append(f"{destino}: {type(ex).__name__}: {ex}")
        reg.error("certificados_fallo", detalle=" | ".join(errores) or "sin candidatos")
        return False
    except Exception as ex:
        reg.error("certificados_fallo_inesperado", exc=ex)
        return False


asegurar_certificados()
CHUNK_SIZE = 64 * 1024
TAM_PARTE_BYTES = 25 * 1024 * 1024  # 25 MB para multipart en RAM
GCM_NONCE_SIZE = 12
GCM_TAG_SIZE = 16
MAX_NOMBRE_CIFRADO = 250
REINTENTOS = 3

# ---------------------------------------------------------------------------
# Error criptográfico: thread-local para que subidas paralelas no se pisen.
# ---------------------------------------------------------------------------
_tl = threading.local()


def _get_error_cripto() -> str:
    return getattr(_tl, "cripto", "")


def _set_error_cripto(val: str):
    global ULTIMO_ERROR_CRIPTO
    _tl.cripto = val
    ULTIMO_ERROR_CRIPTO = val


ULTIMO_ERROR_CRIPTO = ""


def directorio_mixcoara() -> Path:
    """Carpeta visible y estable para salidas y temporales controlados."""
    configurada = os.environ.get("MIXCOARA_DOWNLOAD_DIR")
    raiz_android = Path(configurada) if configurada else Path("/storage/emulated/0/Download")
    base = raiz_android if configurada or raiz_android.parent.is_dir() else Path.home() / "Downloads"
    destino = base / "Mixcoara"
    destino.mkdir(parents=True, exist_ok=True)
    return destino


def directorio_temporal() -> Path:
    destino = directorio_mixcoara() / ".temporales"
    destino.mkdir(parents=True, exist_ok=True)
    for residuo in destino.iterdir():
        try:
            if residuo.is_file() and time.time() - residuo.stat().st_mtime > 24 * 3600:
                residuo.unlink()
        except OSError:
            pass
    return destino


def limpiar_temporales() -> Tuple[int, int]:
    """Borra TODO lo que haya en .temporales. Solo debe llamarse cuando no hay una tarea en curso
    (al abrir Mixcoara y al terminar o fallar una tarea). Devuelve (archivos, bytes)."""
    cuantos, tam = 0, 0
    try:
        base = directorio_mixcoara() / ".temporales"
        if not base.is_dir():
            return 0, 0
        for residuo in base.iterdir():
            try:
                if residuo.is_file() or residuo.is_symlink():
                    tam += residuo.stat().st_size if residuo.is_file() else 0
                    residuo.unlink()
                    cuantos += 1
                elif residuo.is_dir():
                    shutil.rmtree(residuo, ignore_errors=True)
            except OSError as ex:
                reg.aviso("temporal_no_borrado", archivo=residuo, causa=f"{type(ex).__name__}: {ex}")
        if cuantos:
            reg.info("temporales_limpiados", archivos=cuantos, bytes=tam)
    except Exception as ex:
        reg.error("temporales_limpieza_fallo", exc=ex)
    return cuantos, tam


class ErrorRed(Exception):
    pass


# ===========================================================================
# Progreso (la misma clase servirá para la barra de consola y para Flet)
# ===========================================================================
def fmt_bytes(n: float) -> str:
    n = float(n)
    for unidad in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unidad == "TB":
            return f"{n:.0f} {unidad}" if unidad == "B" else f"{n:.1f} {unidad}"
        n /= 1024
    return f"{n:.1f} TB"


def fmt_tiempo(seg: float) -> str:
    seg = int(max(0, seg))
    h, r = divmod(seg, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class Progreso:
    """Lleva los contadores de una fase y separa el tiempo de preparación/cifrado del tiempo de subida."""

    def __init__(self, al_cambiar: Optional[Callable[["Progreso"], None]] = None):
        self.al_cambiar = al_cambiar
        self._ult = 0.0
        self._tiempo_lock = threading.Lock()
        self.segundos_preparacion = 0.0
        self.t_inicio_subida: Optional[float] = None
        self.segundos_validacion = 0.0
        self.iniciar("")

    def iniciar(self, fase: str, archivos: int = 0, carpetas: int = 0, bytes_: int = 0):
        self.fase = fase
        self.archivos_total, self.archivos_hechos = archivos, 0
        self.carpetas_total, self.carpetas_hechas = carpetas, 0
        self.bytes_total, self.bytes_hechos = bytes_, 0
        self.estado, self.actual = "", ""
        self.t0 = time.monotonic()
        self.t_inicio_subida = None
        self._muestras = [(self.t0, 0)]
        self.refrescar(True)

    def sumar_preparacion(self, seg: float):
        if seg > 0:
            with self._tiempo_lock:
                self.segundos_preparacion += seg
        self.refrescar()

    def marcar_inicio_subida(self):
        with self._tiempo_lock:
            if self.t_inicio_subida is None:
                self.t_inicio_subida = time.monotonic()

    def transcurrido_subida(self) -> float:
        with self._tiempo_lock:
            if self.t_inicio_subida is None:
                return 0.0
            return max(0.0, time.monotonic() - self.t_inicio_subida - self.segundos_validacion)

    def poner(self, estado: str, actual: str = ""):
        self.estado, self.actual = estado, actual or self.actual
        self.refrescar()

    def avanzar_bytes(self, n: int):
        if n > 0:
            self.marcar_inicio_subida()
        self.bytes_hechos = max(0, self.bytes_hechos + n)
        ahora = time.monotonic()
        if ahora - self._muestras[-1][0] >= 0.3:
            self._muestras.append((ahora, self.bytes_hechos))
            if len(self._muestras) > 40:
                self._muestras.pop(0)
        self.refrescar()

    def archivo_listo(self):
        self.archivos_hechos += 1
        self.refrescar()

    def carpeta_lista(self):
        self.carpetas_hechas += 1
        self.refrescar()

    def refrescar(self, forzar: bool = False):
        ahora = time.monotonic()
        if self.al_cambiar and (forzar or ahora - self._ult >= 0.1):
            self._ult = ahora
            self.al_cambiar(self)

    def transcurrido(self) -> float:
        t_sub = self.transcurrido_subida()
        if t_sub > 0:
            return t_sub
        return max(0.0, time.monotonic() - self.t0)

    def velocidad(self) -> float:
        """Bytes por segundo, promediados en los últimos ~6 s."""
        ahora = time.monotonic()
        base = self._muestras[0]
        for m in self._muestras:
            if ahora - m[0] <= 6:
                base = m
                break
        dt = ahora - base[0]
        return (self.bytes_hechos - base[1]) / dt if dt > 0.5 else 0.0

    def velocidad_media(self) -> float:
        t = self.transcurrido()
        return self.bytes_hechos / t if t > 0 else 0.0

    def eta(self) -> Optional[float]:
        v = self.velocidad()
        if v <= 0 or self.bytes_total <= 0:
            return None
        return max(0.0, (self.bytes_total - self.bytes_hechos) / v)

    def fraccion(self) -> float:
        if self.bytes_total > 0:
            f = self.bytes_hechos / self.bytes_total
        elif self.archivos_total > 0:
            f = self.archivos_hechos / self.archivos_total
        elif self.carpetas_total > 0:
            f = self.carpetas_hechas / self.carpetas_total
        else:
            f = 0.0
        return min(1.0, max(0.0, f))


class BarraConsola:
    """Dibuja una sola línea que se actualiza en su lugar."""

    def __init__(self):
        self._fase = None
        self._largo = 0

    def __call__(self, p: Progreso):
        if p.fase != self._fase:
            self.terminar()
            self._fase = p.fase
            if not p.fase:
                return
        fr = p.fraccion()
        n = 18
        lleno = int(n * fr)
        partes = [f"{p.fase} {'█' * lleno}{'░' * (n - lleno)} {int(fr * 100):3d}%"]
        if p.archivos_total:
            partes.append(f"{p.archivos_hechos}/{p.archivos_total} arch")
        elif p.archivos_hechos:
            partes.append(f"{p.archivos_hechos} arch")
        if p.carpetas_total:
            partes.append(f"{p.carpetas_hechas}/{p.carpetas_total} carp")
        elif p.carpetas_hechas:
            partes.append(f"{p.carpetas_hechas} carp")
        if p.bytes_total:
            partes.append(f"{fmt_bytes(p.bytes_hechos)}/{fmt_bytes(p.bytes_total)}")
            partes.append(f"{fmt_bytes(p.velocidad())}/s")
        partes.append(f"t {fmt_tiempo(p.transcurrido())}")
        eta = p.eta()
        if eta is not None:
            partes.append(f"faltan {fmt_tiempo(eta)}")
        if p.estado:
            partes.append(f"{p.estado} {p.actual}".strip())
        ancho = shutil.get_terminal_size((110, 20)).columns - 1
        linea = " | ".join(partes)[:ancho]
        sys.stdout.write("\r" + linea.ljust(self._largo))
        sys.stdout.flush()
        self._largo = len(linea)

    def terminar(self):
        if self._largo:
            sys.stdout.write("\n")
            sys.stdout.flush()
        self._largo = 0
        self._fase = None


class _LectorProgreso:
    """Envuelve un archivo para contar los bytes que se van enviando."""

    def __init__(self, f, prog: Optional[Progreso]):
        self.f, self.prog, self.enviado = f, prog, 0

    def read(self, n=-1):
        d = self.f.read(n)
        if d:
            self.enviado += len(d)
            if self.prog:
                self.prog.avanzar_bytes(len(d))
        return d


# ===========================================================================
# .env (solo URL, usuario y contraseña de WebDAV)
# ===========================================================================
def cargar_env(ruta_env: Path):
    if not ruta_env.is_file():
        return
    for linea in ruta_env.read_text(encoding="utf-8-sig").splitlines():
        linea = linea.strip()
        if linea.startswith("export "):
            linea = linea[7:].strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        k, v = (x.strip() for x in linea.split("=", 1))
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        else:
            v = v.split(" #", 1)[0].rstrip()
        os.environ[k] = v


# ===========================================================================
# Cliente WebDAV con requests (streaming en Windows y Android)
# ===========================================================================
def normalizar_carpeta_webdav(carpeta: str) -> str:
    """Normaliza una ruta relativa de carpeta WebDAV (soporta subcarpetas con '/')."""
    if not isinstance(carpeta, str):
        raise ErrorBoveda("Directorio remoto no válido.")
    partes = [p.strip() for p in carpeta.replace("\\", "/").split("/") if p.strip()]
    if not partes:
        raise ErrorBoveda("El nombre del directorio en la nube no puede estar vacío.")
    for p in partes:
        if p in (".", "..") or "\x00" in p or any(ord(c) < 32 for c in p):
            raise ErrorBoveda(f"Nombre de carpeta no válido: «{p}».")
    return "/".join(partes)


class ClienteWebDAV:
    def __init__(self, url: str, usuario: str, password: str, carpeta: str = VAULT_DIR):
        self.base = url.rstrip("/")
        self.carpeta = normalizar_carpeta_webdav(carpeta) if (carpeta and carpeta.strip()) else VAULT_DIR
        self._usuario, self._password = usuario, password
        self._session = requests.Session()
        self._session.auth = HTTPBasicAuth(usuario, password)
        self.ultimo_error = ""

    def url_para_carpeta(self, carpeta_remota: str, rel: str = "") -> str:
        partes_base = [p for p in carpeta_remota.replace("\\", "/").split("/") if p]
        partes_rel = [p for p in rel.replace("\\", "/").split("/") if p]
        partes = partes_base + partes_rel
        return self.base + "/" + "/".join(quote(p, safe="") for p in partes)

    def url(self, rel: str = "") -> str:
        return self.url_para_carpeta(self.carpeta, rel)

    def _abrir_url(self, metodo, target_url: str, data=None, headers=None, timeout=60):
        if not asegurar_certificados():
            raise ErrorRed("No se encontró el paquete de certificados TLS y no se pudo recrear. "
                           "Revisa el permiso «Acceso a todos los archivos» (detalles en el registro).")
        try:
            return self._session.request(
                metodo, target_url, data=data, headers=headers or {},
                timeout=timeout, stream=True, allow_redirects=True)
        except requests.RequestException as e:
            self.ultimo_error = f"{type(e).__name__}: {e}"
            raise ErrorRed(f"No se pudo conectar con el servidor WebDAV: {type(e).__name__}: {e}") from e

    def _abrir(self, metodo, rel, data=None, headers=None, timeout=60):
        return self._abrir_url(metodo, self.url(rel), data=data, headers=headers, timeout=timeout)

    def _detalle_http(self, resp) -> str:
        razon = getattr(resp, "reason", "") or ""
        return f"HTTP {resp.status_code} {razon}".strip()

    @staticmethod
    def _codigo(resp) -> int:
        return resp.status_code

    def mkcol(self, rel: str) -> bool:
        r = self._abrir("MKCOL", rel, data=b"", timeout=30)
        try:
            ok = self._codigo(r) in (200, 201, 204, 405)
            if not ok:
                self.ultimo_error = f"MKCOL {rel}: {self._detalle_http(r)}"
                reg.error("mkcol_fallo", rel=rel, http=self._detalle_http(r))
            return ok
        finally:
            r.close()

    def asegurar_padres_remotos(self, carpeta_remota: str) -> bool:
        """Crea las carpetas padre de carpeta_remota si tiene niveles anidados (ej. A/B/C -> crea A y A/B)."""
        partes = [p for p in carpeta_remota.replace("\\", "/").split("/") if p]
        for i in range(1, len(partes)):
            sub = "/".join(partes[:i])
            r = self._abrir_url("MKCOL", self.url_para_carpeta(sub), data=b"", timeout=30)
            try:
                ok = self._codigo(r) in (200, 201, 204, 405)
                if not ok:
                    self.ultimo_error = f"MKCOL {sub}: {self._detalle_http(r)}"
                    reg.error("mkcol_padre_fallo", rel=sub, http=self._detalle_http(r))
                    return False
            finally:
                r.close()
        return True

    def asegurar(self, rel: str) -> bool:
        """Crea la jerarquía (una llamada MKCOL por nivel), incluida Boveda/."""
        if not self.asegurar_padres_remotos(self.carpeta):
            return False
        partes = [p for p in rel.replace("\\", "/").split("/") if p]
        if not self.mkcol(""):
            return False
        for i in range(1, len(partes) + 1):
            if not self.mkcol("/".join(partes[:i])):
                return False
        return True

    def put_archivo(self, rel: str, ruta_local: Path, prog: Optional[Progreso] = None) -> bool:
        tam = os.path.getsize(ruta_local)
        t0 = time.monotonic()
        if prog:
            prog.marcar_inicio_subida()
        for intento in range(REINTENTOS):
            lector = None
            causa = ""
            try:
                with open(ruta_local, "rb") as f:
                    lector = _LectorProgreso(f, prog)
                    r = self._abrir("PUT", rel, data=lector, timeout=3600, headers={
                        "Content-Length": str(tam),
                        "Content-Type": "application/octet-stream"})
                    try:
                        cod = self._codigo(r)
                        detalle = self._detalle_http(r)
                    finally:
                        r.close()
                if cod in (200, 201, 204):
                    reg.info("put_archivo_ok", rel=rel, bytes=tam, intento=intento + 1,
                             segundos_subida_red=round(time.monotonic() - t0, 2))
                    return True
                causa = detalle
                self.ultimo_error = f"PUT: {detalle}"
                if cod < 500:
                    reg.error("put_archivo_rechazado", rel=rel, bytes=tam, http=detalle,
                              intento=intento + 1)
                    return False
            except ErrorRed as ex:
                causa = str(ex)
                self.ultimo_error = causa
            reg.aviso("put_archivo_reintento", rel=rel, bytes=tam, intento=intento + 1,
                      de=REINTENTOS, enviado=getattr(lector, "enviado", 0), causa=causa)
            if prog and lector:
                prog.avanzar_bytes(-lector.enviado)
            time.sleep(2 * (intento + 1))
        reg.error("put_archivo_agotado", rel=rel, bytes=tam, reintentos=REINTENTOS,
                  ultima_causa=self.ultimo_error)
        return False

    def put_stream(self, rel: str, stream, tam: int, prog: Optional[Progreso] = None) -> Tuple[bool, float]:
        """Sube un archivo desde la RAM de forma progresiva y devuelve (éxito, segundos_red)."""
        if prog:
            prog.marcar_inicio_subida()
        for intento in range(REINTENTOS):
            lector = None
            causa = ""
            t_intento = time.monotonic()
            try:
                stream.seek(0)
                lector = _LectorProgreso(stream, prog)
                r = self._abrir("PUT", rel, data=lector, timeout=3600, headers={
                    "Content-Length": str(tam),
                    "Content-Type": "application/octet-stream"})
                try:
                    cod = self._codigo(r)
                    detalle = self._detalle_http(r)
                finally:
                    r.close()
                if cod in (200, 201, 204):
                    return True, time.monotonic() - t_intento
                causa = detalle
                self.ultimo_error = f"PUT: {detalle}"
                if cod < 500:
                    reg.error("put_stream_rechazado", rel=rel, bytes=tam, http=detalle,
                              intento=intento + 1)
                    return False, time.monotonic() - t_intento
            except ErrorRed as ex:
                causa = str(ex)
                self.ultimo_error = causa
            reg.aviso("put_stream_reintento", rel=rel, bytes=tam, intento=intento + 1,
                      de=REINTENTOS, enviado=getattr(lector, "enviado", 0), causa=causa)
            if prog and lector:
                prog.avanzar_bytes(-lector.enviado)
            time.sleep(2 * (intento + 1))
        reg.error("put_stream_agotado", rel=rel, bytes=tam, reintentos=REINTENTOS,
                  ultima_causa=self.ultimo_error)
        return False, 0.0

    def put_bytes(self, rel: str, datos: bytes) -> bool:
        for intento in range(REINTENTOS):
            causa = ""
            try:
                r = self._abrir("PUT", rel, data=datos, timeout=120, headers={
                    "Content-Type": "application/octet-stream"})
                try:
                    cod = self._codigo(r)
                    detalle = self._detalle_http(r)
                finally:
                    r.close()
                if cod in (200, 201, 204):
                    return True
                causa = detalle
                self.ultimo_error = f"PUT {rel}: {detalle}"
                if cod < 500:
                    reg.error("put_bytes_rechazado", rel=rel, bytes=len(datos), http=detalle)
                    return False
            except ErrorRed as ex:
                causa = str(ex)
                self.ultimo_error = causa
            reg.aviso("put_bytes_reintento", rel=rel, intento=intento + 1, de=REINTENTOS, causa=causa)
            time.sleep(2 * (intento + 1))
        reg.error("put_bytes_agotado", rel=rel, bytes=len(datos), ultima_causa=self.ultimo_error)
        return False

    def get_a_archivo(self, rel: str, destino: Path, prog: Optional[Progreso] = None) -> bool:
        destino.parent.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        if prog:
            prog.marcar_inicio_subida()
        for intento in range(REINTENTOS):
            recibido = 0
            causa = ""
            try:
                r = self._abrir("GET", rel, timeout=3600)
                try:
                    if self._codigo(r) != 200:
                        detalle = self._detalle_http(r)
                        self.ultimo_error = f"GET {rel}: {detalle}"
                        if self._codigo(r) < 500:
                            reg.error("get_archivo_rechazado", rel=rel, http=detalle)
                            return False
                        raise ErrorRed(f"error del servidor ({detalle})")
                    with open(destino, "wb") as f:
                        while True:
                            bloque = r.raw.read(CHUNK_SIZE)
                            if not bloque:
                                break
                            f.write(bloque)
                            recibido += len(bloque)
                            if prog:
                                prog.avanzar_bytes(len(bloque))
                    reg.info("get_archivo_ok", rel=rel, bytes=recibido, intento=intento + 1,
                             segundos_descarga_red=round(time.monotonic() - t0, 2))
                    return True
                finally:
                    r.close()
            except (ErrorRed, OSError) as ex:
                causa = f"{type(ex).__name__}: {ex}"
                self.ultimo_error = causa
                reg.aviso("get_archivo_reintento", rel=rel, intento=intento + 1, de=REINTENTOS,
                          recibido=recibido, causa=causa)
                if prog and recibido:
                    prog.avanzar_bytes(-recibido)
                time.sleep(2 * (intento + 1))
        reg.error("get_archivo_agotado", rel=rel, destino=destino, reintentos=REINTENTOS,
                  ultima_causa=self.ultimo_error)
        return False

    def get_bytes(self, rel: str) -> Optional[bytes]:
        for intento in range(REINTENTOS):
            try:
                r = self._abrir("GET", rel, timeout=120)
                try:
                    cod = self._codigo(r)
                    if cod == 200:
                        return r.content
                    if cod != 404:
                        self.ultimo_error = f"GET {rel}: {self._detalle_http(r)}"
                        reg.aviso("get_bytes_codigo", rel=rel, http=self._detalle_http(r))
                    if cod < 500:
                        return None
                finally:
                    r.close()
            except (ErrorRed, OSError) as ex:
                self.ultimo_error = f"{type(ex).__name__}: {ex}"
                reg.aviso("get_bytes_reintento", rel=rel, intento=intento + 1, causa=self.ultimo_error)
            time.sleep(2 * (intento + 1))
        return None

    def existe(self, rel: str) -> bool:
        r = self._abrir("HEAD", rel, timeout=30)
        try:
            return self._codigo(r) == 200
        finally:
            r.close()

    def listar_detalle(self, rel: str) -> List[Tuple[str, bool, int]]:
        """Devuelve [(nombre, es_dir, tamaño)] del contenido de una carpeta."""
        return [(n, d, t) for n, d, t, _m in self.listar_detalle_con_fecha(rel)]

    def listar_detalle_con_fecha(self, rel: str) -> List[Tuple[str, bool, int, float]]:
        """Devuelve [(nombre, es_dir, tamaño, mtime_ts)] del contenido de una carpeta."""
        r = self._abrir("PROPFIND", rel, data=b"", headers={"Depth": "1"}, timeout=60)
        try:
            if self._codigo(r) not in (200, 207):
                return []
            cuerpo = r.content
        finally:
            r.close()
        try:
            raiz = ET.fromstring(cuerpo)
        except ET.ParseError:
            return []
        propia = unquote(urlparse(self.url(rel)).path).rstrip("/")
        salida = []
        for resp in raiz.findall(".//{DAV:}response"):
            href = resp.find("{DAV:}href")
            if href is None or not href.text:
                continue
            ruta = unquote(urlparse(href.text).path).rstrip("/")
            if ruta == propia:
                continue
            nombre = os.path.basename(ruta)
            if not nombre:
                continue
            es_dir = resp.find(".//{DAV:}resourcetype/{DAV:}collection") is not None
            tam_el = resp.find(".//{DAV:}getcontentlength")
            try:
                tam = int(tam_el.text) if tam_el is not None and tam_el.text else 0
            except ValueError:
                tam = 0
            mtime_ts = 0.0
            lm_el = resp.find(".//{DAV:}getlastmodified")
            if lm_el is not None and lm_el.text:
                try:
                    mtime_ts = float(parsedate_to_datetime(lm_el.text.strip()).timestamp())
                except Exception:
                    mtime_ts = 0.0
            salida.append((nombre, es_dir, tam, mtime_ts))
        return salida

    def borrar(self, rel: str) -> bool:
        r = self._abrir("DELETE", rel, timeout=120)
        try:
            return self._codigo(r) in (200, 204, 404)
        finally:
            r.close()


# ===========================================================================
# Nombres (AES-SIV) y contenido (AES-256-GCM)
# ===========================================================================
def _b64url_sin_padding(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_con_padding(texto: str) -> bytes:
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def cifrar_nombre(nombre: str, clave_siv: bytes, uuid_padre: str) -> str:
    c = AES.new(clave_siv, AES.MODE_SIV)
    c.update(uuid_padre.encode("utf-8"))
    ct, tag = c.encrypt_and_digest(nombre.encode("utf-8"))
    res = _b64url_sin_padding(ct + tag) + ".c9r"
    if len(res) > MAX_NOMBRE_CIFRADO:
        raise ErrorBoveda(f"Nombre demasiado largo para cifrar: {nombre[:40]}...")
    return res


def descifrar_nombre(nombre_cifrado: str, clave_siv: bytes, uuid_padre: str) -> str:
    if nombre_cifrado.endswith(".c9r"):
        nombre_cifrado = nombre_cifrado[:-4]
    datos = _b64url_con_padding(nombre_cifrado)
    ct, tag = datos[:-16], datos[-16:]
    c = AES.new(clave_siv, AES.MODE_SIV)
    c.update(uuid_padre.encode("utf-8"))
    return c.decrypt_and_verify(ct, tag).decode("utf-8")


def cifrar_contenido(origen: Path, clave_gcm: bytes, destino: Path, id_archivo: str, prog: Optional[Progreso] = None) -> bool:
    """Formato: [nonce 12][ciphertext][tag 16]. El uuid del archivo va como AAD."""
    _set_error_cripto("")
    nonce = get_random_bytes(GCM_NONCE_SIZE)
    c = AES.new(clave_gcm, AES.MODE_GCM, nonce=nonce)
    c.update(id_archivo.encode("utf-8"))
    escritos = 0
    t0 = time.monotonic()
    try:
        with open(origen, "rb") as fi, open(destino, "wb") as fo:
            fo.write(nonce)
            while True:
                bloque = fi.read(CHUNK_SIZE)
                if not bloque:
                    break
                fo.write(c.encrypt(bloque))
                escritos += len(bloque)
                if prog:
                    prog.poner("cifrando", origen.name)
            fo.write(c.digest())
        dt = time.monotonic() - t0
        if prog:
            prog.sumar_preparacion(dt)
        reg.info("cifrado_ok", origen=origen, bytes=escritos, segundos_cifrado=round(dt, 2))
        return True
    except (OSError, ValueError) as ex:
        _set_error_cripto(f"{type(ex).__name__}: {ex}")
        reg.error("cifrado_fallo", exc=ex, origen=origen, destino=destino, bytes_procesados=escritos)
        destino.unlink(missing_ok=True)
        return False
    except BaseException:
        # Cancelación u otra señal: se limpia el temporal y se deja pasar la excepción.
        destino.unlink(missing_ok=True)
        raise


def descifrar_contenido(blob: Path, clave_gcm: bytes, destino: Path, id_archivo: str) -> bool:
    """Descifra a un temporal y solo lo mueve al destino si la etiqueta es válida."""
    _set_error_cripto("")
    tmp = destino.with_name(destino.name + ".parcial")
    t0 = time.monotonic()
    try:
        tam = blob.stat().st_size
        if tam < GCM_NONCE_SIZE + GCM_TAG_SIZE:
            _set_error_cripto(f"el archivo cifrado es demasiado corto ({tam} bytes)")
            reg.error("descifrado_corto", blob=blob, bytes=tam)
            return False
        with open(blob, "rb") as fi:
            nonce = fi.read(GCM_NONCE_SIZE)
            fi.seek(tam - GCM_TAG_SIZE)
            tag = fi.read(GCM_TAG_SIZE)
            fi.seek(GCM_NONCE_SIZE)
            c = AES.new(clave_gcm, AES.MODE_GCM, nonce=nonce)
            c.update(id_archivo.encode("utf-8"))
            restante = tam - GCM_NONCE_SIZE - GCM_TAG_SIZE
            destino.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as fo:
                while restante > 0:
                    bloque = fi.read(min(CHUNK_SIZE, restante))
                    if not bloque:
                        break
                    fo.write(c.decrypt(bloque))
                    restante -= len(bloque)
            c.verify(tag)
        os.replace(tmp, destino)
        reg.info("descifrado_ok", destino=destino, bytes=tam, segundos_descifrado=round(time.monotonic() - t0, 2))
        return True
    except ValueError as ex:
        _set_error_cripto("la etiqueta GCM no coincide (archivo alterado, incompleto o llave distinta)")
        reg.error("descifrado_gcm_invalido", exc=ex, blob=blob, destino=destino, bytes=blob.stat().st_size
                  if blob.exists() else -1)
        tmp.unlink(missing_ok=True)
        return False
    except Exception as ex:
        _set_error_cripto(f"{type(ex).__name__}: {ex}")
        reg.error("descifrado_fallo", exc=ex, blob=blob, destino=destino)
        tmp.unlink(missing_ok=True)
        return False


# ===========================================================================
# Bóveda: crear, abrir, cambiar frase
# ===========================================================================
def boveda_existe(dav: ClienteWebDAV) -> bool:
    return dav.existe(mc.NOMBRE_ARCHIVO_LLAVE)


def crear_boveda_nube(dav: ClienteWebDAV, frase: str) -> Tuple[Llaves, str]:
    if boveda_existe(dav):
        raise ErrorBoveda("Ya existe una bóveda en la nube. No se sobrescribe.")
    arch, llaves, rec = mc.crear_boveda(frase)
    if not dav.asegurar(f"d/{llaves.root_uuid}"):
        raise ErrorBoveda("No se pudo crear la estructura de carpetas en la nube.")
    if not dav.put_bytes(f"d/{llaves.root_uuid}/dir.c9r", (llaves.root_uuid + "\n").encode()):
        raise ErrorBoveda("No se pudo subir dir.c9r de la raíz.")
    contenido = json.dumps(arch, indent=2).encode("utf-8")
    if not dav.put_bytes(mc.NOMBRE_ARCHIVO_LLAVE, contenido):
        raise ErrorBoveda(f"No se pudo subir {mc.NOMBRE_ARCHIVO_LLAVE}.")
    if dav.get_bytes(mc.NOMBRE_ARCHIVO_LLAVE) != contenido:
        raise ErrorBoveda(f"{mc.NOMBRE_ARCHIVO_LLAVE} no coincide tras subirlo.")
    return llaves, rec


def _leer_arch(dav: ClienteWebDAV) -> dict:
    datos = dav.get_bytes(mc.NOMBRE_ARCHIVO_LLAVE)
    if datos is None:
        raise ErrorBoveda(f"No hay bóveda en la nube (falta {mc.NOMBRE_ARCHIVO_LLAVE}).")
    try:
        return json.loads(datos.decode("utf-8"))
    except Exception:
        raise ErrorBoveda(f"{mc.NOMBRE_ARCHIVO_LLAVE} está dañado.")


def abrir_boveda_nube(dav: ClienteWebDAV, frase: Optional[str] = None,
                      recuperacion: Optional[str] = None) -> Llaves:
    arch = _leer_arch(dav)
    if recuperacion:
        return mc.abrir_con_recuperacion(arch, recuperacion)
    return mc.abrir_con_frase(arch, frase or "")


def mover_boveda_nube(dav: ClienteWebDAV, nueva_carpeta: str) -> str:
    """Cambia el directorio raíz de la bóveda en WebDAV (MOVE / COPY+DELETE) sin recifrar nada."""
    origen = normalizar_carpeta_webdav(dav.carpeta)
    destino = normalizar_carpeta_webdav(nueva_carpeta)
    if destino == origen:
        raise ErrorBoveda("La bóveda ya se encuentra en ese directorio en la nube.")
    if destino.startswith(origen + "/") or origen.startswith(destino + "/"):
        raise ErrorBoveda(
            "El directorio de destino no puede estar dentro de la bóveda actual ni contenerla."
        )
    if not boveda_existe(dav):
        raise ErrorBoveda(f"No se encontró {mc.NOMBRE_ARCHIVO_LLAVE} en el directorio actual («{origen}»).")

    dest_url = dav.url_para_carpeta(destino)
    # Comprobar que el destino no exista ya
    r_check = dav._abrir_url("PROPFIND", dest_url, data=b"", headers={"Depth": "0"}, timeout=30)
    try:
        cod_check = dav._codigo(r_check)
        if cod_check in (200, 207):
            raise ErrorBoveda(f"Ya existe un archivo o carpeta en «{destino}». Elige otro directorio.")
        if cod_check in (401, 403):
            raise ErrorRed(f"El servidor rechazó el acceso al destino (HTTP {cod_check}).")
    finally:
        r_check.close()

    # Crear carpetas padre si el destino es una ruta anidada (p. ej. Respaldos/MiBoveda)
    if not dav.asegurar_padres_remotos(destino):
        raise ErrorRed(
            f"No se pudieron crear las carpetas padre de «{destino}»: {dav.ultimo_error}"
        )

    # Mover toda la colección en el servidor WebDAV (instantáneo, sin recifrar ni resubir)
    src_url = dav.url("")
    r_move = dav._abrir_url(
        "MOVE",
        src_url,
        data=b"",
        headers={"Destination": dest_url, "Overwrite": "F"},
        timeout=300,
    )
    try:
        cod = dav._codigo(r_move)
        detalle = dav._detalle_http(r_move)
    finally:
        r_move.close()

    usado_copy = False
    if cod in (200, 201, 204):
        pass
    elif cod == 412:
        raise ErrorBoveda(f"Ya existe un elemento en «{destino}»; no se sobrescribe.")
    elif cod in (405, 501):
        # Respaldo server-side: COPY (Depth: infinity) + verificación + DELETE
        r_copy = dav._abrir_url(
            "COPY",
            src_url,
            data=b"",
            headers={"Destination": dest_url, "Overwrite": "F", "Depth": "infinity"},
            timeout=300,
        )
        try:
            cod_copy = dav._codigo(r_copy)
            detalle_copy = dav._detalle_http(r_copy)
        finally:
            r_copy.close()
        if cod_copy not in (200, 201, 204):
            raise ErrorRed(
                f"El servidor WebDAV no permite mover ni copiar la carpeta de la bóveda "
                f"(MOVE: {detalle}; COPY: {detalle_copy})."
            )
        usado_copy = True
    else:
        raise ErrorRed(f"No se pudo mover la bóveda en WebDAV ({detalle}).")

    # Verificar que masterkey.vaultdav exista en el nuevo directorio
    llave_nueva_url = dav.url_para_carpeta(destino, mc.NOMBRE_ARCHIVO_LLAVE)
    r_ver = dav._abrir_url("HEAD", llave_nueva_url, timeout=30)
    try:
        existe_en_destino = dav._codigo(r_ver) == 200
    finally:
        r_ver.close()
    if not existe_en_destino:
        raise ErrorBoveda(
            f"El servidor no confirmó {mc.NOMBRE_ARCHIVO_LLAVE} en el nuevo directorio «{destino}»."
        )

    if usado_copy:
        r_del = dav._abrir_url("DELETE", src_url, timeout=180)
        try:
            if dav._codigo(r_del) not in (200, 204, 404):
                reg.aviso(
                    "webdav_mover_copy_origen_no_borrado",
                    anterior=origen,
                    nuevo=destino,
                    http=dav._detalle_http(r_del),
                )
        finally:
            r_del.close()

    dav.carpeta = destino
    reg.info("webdav_mover_boveda_ok", anterior=origen, nuevo=destino, metodo="COPY+DELETE" if usado_copy else "MOVE")
    return destino


def cambiar_frase_nube(dav: ClienteWebDAV, frase_actual: Optional[str],
                       frase_nueva: str, recuperacion: Optional[str] = None):
    arch = _leer_arch(dav)
    if recuperacion:
        nuevo = mc.restablecer_frase_con_recuperacion(arch, recuperacion, frase_nueva)
    else:
        nuevo = mc.cambiar_frase(arch, frase_actual or "", frase_nueva)
    dav.put_bytes(mc.NOMBRE_ARCHIVO_LLAVE + ".bak", json.dumps(arch, indent=2).encode())
    if not dav.put_bytes(mc.NOMBRE_ARCHIVO_LLAVE, json.dumps(nuevo, indent=2).encode()):
        raise ErrorBoveda(f"No se pudo subir el nuevo {mc.NOMBRE_ARCHIVO_LLAVE}.")


# ===========================================================================
# Subir carpeta (mapeo ligero + lotes de 50 archivos + multipart acotado)
# ===========================================================================
def _bytes_cifrados_estimados(tam_archivo: int) -> int:
    tam = max(0, int(tam_archivo))
    partes = max(1, (tam + TAM_PARTE_BYTES - 1) // TAM_PARTE_BYTES)
    return tam + partes * (GCM_NONCE_SIZE + GCM_TAG_SIZE)


def mapear_origen_por_lotes(carpeta: Path, prog: Optional[Progreso] = None) -> dict:
    """Mapea de forma iterativa (os.scandir) la estructura de carpetas y archivos sin abrirlos.

    No usa recursión profunda ni carga metadatos pesados de golpe; cede el hilo y refresca
    progreso cada LOTE_ARCHIVOS (50) elementos.
    """
    t0_scan = time.monotonic()
    r = {
        "carpetas": 1,
        "archivos": 0,
        "bytes": 0,
        "bytes_cifrados": 0,
        "omitidos": 0,
        "errores": [],
        "subcarpetas": [],
        "archivos_lista": [],
    }
    if prog:
        prog.iniciar("Mapeando estructura")

    vistos = 0
    stack: list = [("dir", carpeta, "")]

    while stack:
        _checar_cancelacion(prog)
        paso = stack.pop()
        if paso[0] == "dir":
            _, dir_actual, rel_dir = paso
            try:
                with os.scandir(dir_actual) as it:
                    entradas = sorted(list(it), key=lambda x: x.name.lower())
            except OSError as e:
                r["errores"].append((str(dir_actual), f"no se puede leer: {e}"))
                continue
            for ent in reversed(entradas):
                stack.append(("entry", ent, rel_dir))
            continue

        _, ent, rel_dir = paso
        if ent.name.startswith(".") or ent.is_symlink():
            r["omitidos"] += 1
            continue
        try:
            if ent.is_dir(follow_symlinks=False):
                r["carpetas"] += 1
                sub_rel = f"{rel_dir}/{ent.name}" if rel_dir else ent.name
                r["subcarpetas"].append(sub_rel)
                stack.append(("dir", Path(ent.path), sub_rel))
            elif ent.is_file(follow_symlinks=False):
                tam = int(ent.stat(follow_symlinks=False).st_size)
                r["archivos"] += 1
                r["bytes"] += tam
                r["bytes_cifrados"] += _bytes_cifrados_estimados(tam)
                rel_inside = f"{rel_dir}/{ent.name}" if rel_dir else ent.name
                rel_label = f"{carpeta.name}/{rel_inside}"
                r["archivos_lista"].append((Path(ent.path), rel_dir, rel_label, tam))
            vistos += 1
            if prog and (vistos == 1 or vistos % LOTE_ARCHIVOS == 0):
                prog.archivos_hechos, prog.carpetas_hechas = r["archivos"], r["carpetas"]
                lote_map = ((vistos - 1) // LOTE_ARCHIVOS) + 1
                prog.poner(
                    f"mapeando lote {lote_map} ({r['archivos']} arch, {r['carpetas']} carp)",
                    ent.name,
                )
            if vistos % LOTE_ARCHIVOS == 0:
                time.sleep(0.001)
        except OSError as ex:
            r["errores"].append((ent.path, str(ex)))

    dt_scan = time.monotonic() - t0_scan
    if prog:
        prog.archivos_hechos, prog.carpetas_hechas = r["archivos"], r["carpetas"]
        prog.sumar_preparacion(dt_scan)
        prog.refrescar(True)
    return r


def escanear_origen(carpeta: Path, prog: Optional[Progreso] = None) -> dict:
    """Cuenta carpetas, archivos y bytes que se van a subir (omite ocultos y enlaces)."""
    mapa = mapear_origen_por_lotes(carpeta, prog)
    return {
        "carpetas": mapa["carpetas"],
        "archivos": mapa["archivos"],
        "bytes": mapa["bytes"],
        "omitidos": mapa["omitidos"],
        "errores": mapa["errores"],
        "_mapa": mapa,
    }


def _tam_seguro(ruta: Path) -> int:
    try:
        return ruta.stat().st_size
    except OSError:
        return -1


def _detalle(dav) -> str:
    e = getattr(dav, "ultimo_error", "")
    return f" ({e})" if e else ""


def _eliminar_origen_seguro(path: Path) -> None:
    """Elimina archivo o carpeta origen tras subida exitosa (maneja solo lectura en Windows)."""
    def _onerror(func, p, _exc_info):
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
            func(p)
        except OSError:
            raise

    if path.is_dir():
        shutil.rmtree(path, onerror=_onerror)
    elif path.exists():
        try:
            path.unlink()
        except PermissionError:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            path.unlink()


def subir_meta_archivo(dav: ClienteWebDAV, llaves: Llaves, id_arch: str, mtime: float) -> None:
    """Guarda d/<id_arch>/meta.gcm cifrado con la fecha original del archivo."""
    if not mtime or mtime <= 0:
        return
    try:
        payload = json.dumps({"mtime": float(mtime)}, separators=(",", ":")).encode("utf-8")
        nonce = get_random_bytes(GCM_NONCE_SIZE)
        c = AES.new(llaves.gcm, AES.MODE_GCM, nonce=nonce)
        c.update(f"{id_arch}:meta".encode("utf-8"))
        ct, tag = c.encrypt_and_digest(payload)
        dav.put_bytes(f"d/{id_arch}/meta.gcm", nonce + ct + tag)
    except Exception as ex:
        reg.aviso("subida_meta_fallo", id=id_arch, causa=f"{type(ex).__name__}: {ex}")


def leer_meta_archivo(dav: ClienteWebDAV, llaves: Llaves, id_arch: str) -> float:
    """Lee d/<id_arch>/meta.gcm si existe y devuelve el timestamp mtime (o 0.0)."""
    try:
        blob = dav.get_bytes(f"d/{id_arch}/meta.gcm")
        if not blob or len(blob) < GCM_NONCE_SIZE + GCM_TAG_SIZE:
            return 0.0
        nonce = blob[:GCM_NONCE_SIZE]
        ct = blob[GCM_NONCE_SIZE:-GCM_TAG_SIZE]
        tag = blob[-GCM_TAG_SIZE:]
        c = AES.new(llaves.gcm, AES.MODE_GCM, nonce=nonce)
        c.update(f"{id_arch}:meta".encode("utf-8"))
        data = json.loads(c.decrypt_and_verify(ct, tag).decode("utf-8"))
        return float(data.get("mtime") or 0.0)
    except Exception:
        return 0.0


def _prune_empty_dirs(root: Path) -> None:
    """Elimina subcarpetas vacías de abajo hacia arriba, incluyendo root si queda vacía."""
    if not root.is_dir():
        return
    for dirpath, _dirnames, _filenames in os.walk(str(root), topdown=False):
        p = Path(dirpath)
        try:
            if not any(p.iterdir()):
                p.rmdir()
        except OSError:
            pass


def _leer_uuid_remoto(dav: ClienteWebDAV, rel_c9r: str) -> Optional[str]:
    datos = dav.get_bytes(rel_c9r)
    if datos is None:
        return None
    val = datos.decode("utf-8", errors="ignore").strip()
    try:
        uuid.UUID(val)
        return val
    except Exception:
        return None


def _es_carpeta_remota(dav: ClienteWebDAV, uuid_nodo: str) -> bool:
    entradas = dav.listar_detalle(f"d/{uuid_nodo}")
    for n, d, _t in entradas:
        if not d and (n == f"{uuid_nodo}.bin" or n.endswith(".part") or n == "local.gcm"):
            return False
    return True


def comprobar_existentes_subida(
    dav: ClienteWebDAV,
    llaves: Llaves,
    rutas: List[Path],
    uuid_dir: Optional[str] = None,
    prog: Optional[Progreso] = None,
) -> dict:
    """Pre-escanea qué archivos/carpetas ya existen en el destino WebDAV.

    Optimizado para carpetas grandes: usa un único PROPFIND por carpeta remota existente
    y recorre las carpetas locales de forma iterativa con os.scandir en lotes de 50.
    """
    destino_padre = uuid_dir or llaves.root_uuid
    existing = []
    new_files = 0
    new_bytes = 0
    remotos_cache: dict[str, set[str]] = {}
    revisados = 0
    carpetas_vistas = 0

    if prog:
        prog.iniciar("Mapeando selección")

    def _pulso(etiqueta: str) -> None:
        nonlocal revisados
        revisados += 1
        _checar_cancelacion(prog)
        if prog and (revisados == 1 or revisados % LOTE_ARCHIVOS == 0):
            lote_num = ((revisados - 1) // LOTE_ARCHIVOS) + 1
            prog.archivos_hechos = new_files + len(existing)
            prog.carpetas_hechas = carpetas_vistas
            prog.poner(
                f"mapeando lote {lote_num} ({new_files} nuevos, {len(existing)} existentes)",
                etiqueta,
            )
        if revisados % LOTE_ARCHIVOS == 0:
            time.sleep(0.001)

    def _c9r_en_carpeta_remota(rem_uuid: str) -> set[str]:
        if rem_uuid not in remotos_cache:
            _checar_cancelacion(prog)
            remotos_cache[rem_uuid] = {
                n
                for n, es_d, _t in dav.listar_detalle(f"d/{rem_uuid}")
                if not es_d and n != "dir.c9r" and n.endswith(".c9r")
            }
        return remotos_cache[rem_uuid]

    def _contar_nuevos_en_dir(carpeta: Path) -> None:
        nonlocal new_files, new_bytes, carpetas_vistas
        pila_local = [carpeta]
        while pila_local:
            _checar_cancelacion(prog)
            d_act = pila_local.pop()
            try:
                with os.scandir(d_act) as it:
                    items = sorted(list(it), key=lambda x: x.name.lower())
            except OSError:
                continue
            subdirs = []
            for ent in items:
                if ent.name.startswith(".") or ent.is_symlink():
                    continue
                try:
                    if ent.is_dir(follow_symlinks=False):
                        carpetas_vistas += 1
                        subdirs.append(Path(ent.path))
                        _pulso(ent.name)
                    elif ent.is_file(follow_symlinks=False):
                        new_files += 1
                        sz = int(ent.stat(follow_symlinks=False).st_size)
                        if sz > 0:
                            new_bytes += sz
                        _pulso(ent.name)
                except OSError:
                    continue
            for sd in reversed(subdirs):
                pila_local.append(sd)

    stack: list = []
    for ruta in reversed(rutas):
        stack.append(("check", ruta, None, destino_padre, ""))

    while stack:
        _checar_cancelacion(prog)
        paso = stack.pop()
        if paso[0] == "expand":
            _, dir_path, rem_uuid, rel_prefix = paso
            try:
                with os.scandir(dir_path) as it:
                    hijos = sorted(list(it), key=lambda x: x.name.lower())
            except OSError:
                continue
            for h in reversed(hijos):
                stack.append(("check", Path(h.path), h, rem_uuid, rel_prefix))
            continue

        _, path_obj, dir_entry, padre_uuid, rel_prefix = paso
        nombre = dir_entry.name if dir_entry is not None else path_obj.name
        es_enlace = dir_entry.is_symlink() if dir_entry is not None else path_obj.is_symlink()
        if nombre.startswith(".") or es_enlace:
            continue
        try:
            es_dir = dir_entry.is_dir(follow_symlinks=False) if dir_entry is not None else path_obj.is_dir()
            es_arch = dir_entry.is_file(follow_symlinks=False) if dir_entry is not None else path_obj.is_file()
        except OSError:
            continue
        if not es_dir and not es_arch:
            continue

        rel_path = f"{rel_prefix}/{nombre}" if rel_prefix else nombre
        if es_dir:
            carpetas_vistas += 1
        _pulso(rel_path)

        nombre_cif = cifrar_nombre(nombre, llaves.siv, padre_uuid)
        presentes = _c9r_en_carpeta_remota(padre_uuid)
        rel_c9r = f"d/{padre_uuid}/{nombre_cif}"

        if es_dir:
            if nombre_cif in presentes:
                hijo_uuid = _leer_uuid_remoto(dav, rel_c9r)
                if hijo_uuid and _es_carpeta_remota(dav, hijo_uuid):
                    stack.append(("expand", path_obj, hijo_uuid, rel_path))
                else:
                    existing.append({
                        "name": nombre,
                        "rel_path": rel_path,
                        "source": str(path_obj),
                        "is_dir": True,
                    })
            else:
                _contar_nuevos_en_dir(path_obj)
        elif es_arch:
            if nombre_cif in presentes:
                existing.append({
                    "name": nombre,
                    "rel_path": rel_path,
                    "source": str(path_obj),
                    "is_dir": False,
                })
            else:
                new_files += 1
                try:
                    sz = (
                        int(dir_entry.stat(follow_symlinks=False).st_size)
                        if dir_entry is not None
                        else _tam_seguro(path_obj)
                    )
                except OSError:
                    sz = 0
                if sz > 0:
                    new_bytes += sz

    if prog:
        prog.archivos_hechos = new_files + len(existing)
        prog.carpetas_hechas = carpetas_vistas
        prog.poner("", "")
        prog.refrescar(True)

    return {
        "existing": existing,
        "existing_count": len(existing),
        "new_files": new_files,
        "new_bytes": new_bytes,
    }


def subir_carpeta(dav: ClienteWebDAV, llaves: Llaves, carpeta: Path,
                  verificar: bool = False, prog: Optional[Progreso] = None,
                  resumen: Optional[dict] = None,
                  uuid_dir: Optional[str] = None,
                  tmp_dir: Optional[Path] = None,
                  eliminar_origen: bool = False,
                  eliminar_omitidos: bool = False) -> dict:
    prog = prog or Progreso()
    t0_prep_init = time.monotonic()
    if not carpeta.is_dir():
        raise ErrorBoveda(f"No es una carpeta válida: {carpeta}")
    destino_padre = uuid_dir or llaves.root_uuid
    prog.sumar_preparacion(time.monotonic() - t0_prep_init)

    mapa = resumen.get("_mapa") if (isinstance(resumen, dict) and "_mapa" in resumen) else None
    if mapa is None:
        mapa = mapear_origen_por_lotes(carpeta, prog)
        if resumen is None:
            resumen = mapa
    if resumen["errores"]:
        r0 = resumen["errores"][0]
        raise ErrorBoveda(f"No se puede leer parte de la carpeta ({r0[0]}: {r0[1]}).")

    archivos_lista: List[Tuple[Path, str, str, int]] = mapa["archivos_lista"]
    subcarpetas: List[str] = mapa["subcarpetas"]
    total_bytes = int(mapa.get("bytes_cifrados") or 0)
    prog.iniciar("Subiendo", len(archivos_lista), resumen["carpetas"], total_bytes)
    res = {
        "ok": 0,
        "carpetas": 0,
        "fallidos": [],
        "omitidos": (
            [f"{resumen['omitidos']} elemento(s) oculto(s) o no admitido(s)"]
            if resumen.get("omitidos")
            else []
        ),
        "verificados": 0,
        "segundos_validacion": 0.0,
        "segundos_preparacion": 0.0,
        "segundos_subida_red": 0.0,
    }
    tmp_dir = tmp_dir or directorio_temporal()
    subidos_rutas: List[Path] = []
    omitidos_rutas: List[Path] = []

    # Locks para proteger el estado compartido y la caché de directorios desde hilos paralelos.
    _lock = threading.Lock()
    _dir_lock = threading.RLock()
    dir_uuid_cache: dict[str, Optional[str]] = {}
    dir_c9r_cache: dict[str, set[str]] = {}

    def _c9r_en_remoto(u_dir: str) -> set[str]:
        with _dir_lock:
            existente_set = dir_c9r_cache.get(u_dir)
        if existente_set is not None:
            return existente_set
        listado = {
            n
            for n, es_d, _t in dav.listar_detalle(f"d/{u_dir}")
            if not es_d and n != "dir.c9r" and n.endswith(".c9r")
        }
        with _dir_lock:
            return dir_c9r_cache.setdefault(u_dir, listado)

    def _ya_existe_c9r(u_dir: str, nombre_cif: str) -> bool:
        conjunto = _c9r_en_remoto(u_dir)
        with _dir_lock:
            return nombre_cif in conjunto

    def _registrar_c9r_cache(u_dir: str, nombre_cif: str) -> None:
        with _dir_lock:
            dir_c9r_cache.setdefault(u_dir, set()).add(nombre_cif)

    def _nueva_carpeta(uuid_padre: str, nombre: str, rel_etiqueta: str = "") -> Optional[str]:
        _checar_cancelacion(prog)
        t0_c = time.monotonic()
        try:
            cif = cifrar_nombre(nombre, llaves.siv, uuid_padre)
        except ErrorBoveda as ex:
            with _lock:
                res["fallidos"].append((rel_etiqueta or nombre, str(ex)))
            return None
        rel_c9r = f"d/{uuid_padre}/{cif}"
        if _ya_existe_c9r(uuid_padre, cif):
            existente = _leer_uuid_remoto(dav, rel_c9r)
            if existente and _es_carpeta_remota(dav, existente):
                prog.sumar_preparacion(time.monotonic() - t0_c)
                prog.carpeta_lista()
                return existente
            with _lock:
                res["omitidos"].append(rel_etiqueta or nombre)
            prog.carpeta_lista()
            return None
        hijo = str(uuid.uuid4())
        marca = (hijo + "\n").encode()
        if (dav.mkcol(f"d/{hijo}") and dav.put_bytes(f"d/{hijo}/dir.c9r", marca)
                and dav.put_bytes(rel_c9r, marca)):
            with _dir_lock:
                dir_c9r_cache[hijo] = set()
                dir_c9r_cache.setdefault(uuid_padre, set()).add(cif)
            dt_c = time.monotonic() - t0_c
            prog.sumar_preparacion(dt_c)
            with _lock:
                res["carpetas"] += 1
            prog.carpeta_lista()
            return hijo
        dav.borrar(f"d/{hijo}")
        with _lock:
            res["fallidos"].append((rel_etiqueta or nombre, "no se pudo crear la carpeta en la nube" + _detalle(dav)))
        reg.error("subida_carpeta_nube_fallo", carpeta=rel_etiqueta or nombre, ultima_causa=getattr(dav, "ultimo_error", ""))
        return None

    def _asegurar_dir_rel(rel_dir: str) -> Optional[str]:
        with _dir_lock:
            if rel_dir in dir_uuid_cache:
                return dir_uuid_cache[rel_dir]
        partes = [p for p in rel_dir.split("/") if p]
        actual_rel = ""
        actual_uuid = dir_uuid_cache.get("")
        if not actual_uuid:
            return None
        for parte in partes:
            sig_rel = f"{actual_rel}/{parte}" if actual_rel else parte
            with _dir_lock:
                 en_cache = sig_rel in dir_uuid_cache
                 val_cache = dir_uuid_cache.get(sig_rel)
            if en_cache:
                if not val_cache:
                    return None
                actual_uuid = val_cache
                actual_rel = sig_rel
                continue
            creado = _nueva_carpeta(actual_uuid, parte, f"{carpeta.name}/{sig_rel}")
            with _dir_lock:
                dir_uuid_cache[sig_rel] = creado
            if not creado:
                return None
            actual_uuid = creado
            actual_rel = sig_rel
        return actual_uuid

    def _subir_archivo(ruta: Path, u_dir: str, rel_label: str = "", tam_est: int = 0, tag_lote: str = ""):
        _checar_cancelacion(prog)
        id_arch = str(uuid.uuid4())
        motivo = None
        logrado = False
        omitido = False
        nodo_creado = False
        cancelado_en_arch = False
        t_prep_arch = 0.0
        t_red_arch = 0.0
        pref_estado = f"{tag_lote} · " if tag_lote else ""
        try:
            t0_meta = time.monotonic()
            try:
                nombre_cif = cifrar_nombre(ruta.name, llaves.siv, u_dir)
            except ErrorBoveda as ex:
                motivo = str(ex)
                return

            if _ya_existe_c9r(u_dir, nombre_cif):
                omitido = True
                etiqueta = rel_label or ruta.name
                with _lock:
                    res["omitidos"].append(etiqueta)
                    omitidos_rutas.append(ruta)
                    if prog and prog.bytes_total > 0:
                        prog.bytes_total = max(prog.bytes_hechos, prog.bytes_total - _bytes_cifrados_estimados(tam_est))
                reg.info("subida_archivo_omitido", archivo=ruta, etiqueta=etiqueta)
                return

            tam_archivo = _tam_seguro(ruta)
            mtime_archivo = fechas.obtener_fecha_archivo(ruta)
            prog.poner(f"{pref_estado}preparando y cifrando", ruta.name)

            if not dav.mkcol(f"d/{id_arch}") or not dav.put_bytes(f"d/{id_arch}/dir.c9r", (id_arch + "\n").encode()):
                motivo = "falló la creación de carpeta de archivo" + _detalle(dav)
                dav.borrar(f"d/{id_arch}")
                return
            nodo_creado = True
            dt_meta = time.monotonic() - t0_meta
            t_prep_arch += dt_meta
            prog.sumar_preparacion(dt_meta)

            hubo_error = []
            _lock_partes = threading.Lock()

            def procesar_parte(indice: int, datos: bytes):
                nonlocal t_prep_arch, t_red_arch
                _checar_cancelacion(prog)
                if hubo_error:
                    return
                try:
                    t0_cif = time.monotonic()
                    prog.poner(f"{pref_estado}cifrando parte", ruta.name)
                    aad = f"{id_arch}:{indice}".encode("utf-8")
                    nonce = get_random_bytes(GCM_NONCE_SIZE)
                    c = AES.new(llaves.gcm, AES.MODE_GCM, nonce=nonce)
                    c.update(aad)
                    ct, tag = c.encrypt_and_digest(datos)
                    blob = nonce + ct + tag
                    dt_cif = time.monotonic() - t0_cif
                    with _lock_partes:
                        t_prep_arch += dt_cif
                    prog.sumar_preparacion(dt_cif)

                    prog.poner(f"{pref_estado}subiendo a la nube", ruta.name)
                    rel_part = f"d/{id_arch}/{indice:04d}.part"
                    stream = io.BytesIO(blob)
                    ok_part, dt_red = dav.put_stream(rel_part, stream, len(blob), prog)
                    with _lock_partes:
                        t_red_arch += dt_red
                    if not ok_part:
                        with _lock_partes:
                            hubo_error.append(f"falló la subida de la parte {indice}")
                except BaseException as ex:
                    if _es_cancelacion(ex, prog):
                        raise
                    with _lock_partes:
                        hubo_error.append(f"error cifrando parte {indice}: {ex}")

            with open(ruta, "rb") as f:
                with ThreadPoolExecutor(max_workers=MAX_PARTES_EN_VUELO) as exec_partes:
                    en_vuelo = []
                    indice = 0
                    while True:
                        _checar_cancelacion(prog)
                        if hubo_error:
                            break
                        while len(en_vuelo) >= MAX_PARTES_EN_VUELO:
                            en_vuelo.pop(0).result()
                            if hubo_error:
                                break
                        if hubo_error:
                            break
                        t0_read = time.monotonic()
                        bloque = f.read(TAM_PARTE_BYTES)
                        dt_read = time.monotonic() - t0_read
                        with _lock_partes:
                            t_prep_arch += dt_read
                        prog.sumar_preparacion(dt_read)
                        if not bloque and indice > 0:
                            break
                        en_vuelo.append(exec_partes.submit(procesar_parte, indice, bloque))
                        indice += 1
                        if not bloque:  # Para archivos vacíos de 0 bytes
                            break
                    for fut in en_vuelo:
                        fut.result()

            if hubo_error:
                motivo = hubo_error[0]
                dav.borrar(f"d/{id_arch}")
                nodo_creado = False
                return

            if verificar:
                t_validacion = time.monotonic()
                prog.poner(f"{pref_estado}validando partes", ruta.name)
                error_verif = False
                for idx in range(indice):
                    _checar_cancelacion(prog)
                    rel_part = f"d/{id_arch}/{idx:04d}.part"
                    bajado = tmp_dir / f"v_{id_arch}_{idx}.part"
                    if not dav.get_a_archivo(rel_part, bajado, None):
                        motivo = f"no se pudo descargar para verificar la parte {idx}"
                        error_verif = True
                        break
                    try:
                        tam_parte = bajado.stat().st_size
                        with open(bajado, "rb") as fi:
                            nonce = fi.read(GCM_NONCE_SIZE)
                            fi.seek(tam_parte - GCM_TAG_SIZE)
                            tag = fi.read(GCM_TAG_SIZE)
                            fi.seek(GCM_NONCE_SIZE)
                            ct = fi.read(tam_parte - GCM_NONCE_SIZE - GCM_TAG_SIZE)
                        aad = f"{id_arch}:{idx}".encode("utf-8")
                        c = AES.new(llaves.gcm, AES.MODE_GCM, nonce=nonce)
                        c.update(aad)
                        c.decrypt_and_verify(ct, tag)
                    except Exception:
                        motivo = f"la verificación GCM falló en parte {idx}"
                        error_verif = True
                        break
                    finally:
                        bajado.unlink(missing_ok=True)

                if error_verif:
                    dav.borrar(f"d/{id_arch}")
                    nodo_creado = False
                    return
                else:
                    dt_val = time.monotonic() - t_validacion
                    with _lock:
                        res["verificados"] += 1
                        res["segundos_validacion"] += dt_val
                    with prog._tiempo_lock:
                        prog.segundos_validacion += dt_val

            _checar_cancelacion(prog)
            t0_reg = time.monotonic()
            if mtime_archivo > 0:
                subir_meta_archivo(dav, llaves, id_arch, mtime_archivo)
            ok_reg = dav.put_bytes(f"d/{u_dir}/{nombre_cif}", (id_arch + "\n").encode())
            dt_reg = time.monotonic() - t0_reg
            t_red_arch += dt_reg
            if not ok_reg:
                motivo = "no se pudo registrar el nombre" + _detalle(dav)
                dav.borrar(f"d/{id_arch}")
                nodo_creado = False
                return

            _registrar_c9r_cache(u_dir, nombre_cif)
            with _lock:
                res["ok"] += 1
                res["segundos_subida_red"] += t_red_arch
                subidos_rutas.append(ruta)
            logrado = True

        except BaseException as ex:
            if _es_cancelacion(ex, prog):
                cancelado_en_arch = True
                if nodo_creado and not logrado:
                    try:
                        dav.borrar(f"d/{id_arch}")
                    except Exception:
                        pass
                raise
            motivo = f"{type(ex).__name__}: {ex}"
            if nodo_creado and not logrado:
                try:
                    dav.borrar(f"d/{id_arch}")
                except Exception:
                    pass
        finally:
            if cancelado_en_arch:
                pass
            elif omitido:
                prog.archivo_listo()
            elif motivo:
                with _lock:
                    res["fallidos"].append((str(ruta), motivo))
                reg.error("subida_archivo_fallo", archivo=ruta, motivo=motivo, id=id_arch,
                          tam=_tam_seguro(ruta), verificar=verificar,
                          segundos_preparacion_cifrado=round(t_prep_arch, 2),
                          segundos_subida_exclusiva=round(t_red_arch, 2))
                prog.archivo_listo()
            elif logrado:
                reg.info("subida_archivo_ok", archivo=ruta, bytes=_tam_seguro(ruta), id=id_arch,
                         segundos_preparacion_cifrado=round(t_prep_arch, 2),
                         segundos_subida_exclusiva=round(t_red_arch, 2))
                # Reporte incremental
                try:
                    import mixcoara_reporte as _rep
                    _rep.anotar_en_reporte(ruta, id_arch, "file", _tam_seguro(ruta))
                except Exception:
                    pass
                prog.archivo_listo()
            else:
                reg.aviso("subida_archivo_interrumpida", archivo=ruta, id=id_arch,
                          segundos_preparacion_cifrado=round(t_prep_arch, 2),
                          segundos_subida_exclusiva=round(t_red_arch, 2))
                prog.archivo_listo()

    top = _nueva_carpeta(destino_padre, carpeta.name, carpeta.name)
    if top:
        dir_uuid_cache[""] = top
        total_lotes = max(1, (len(archivos_lista) + LOTE_ARCHIVOS - 1) // LOTE_ARCHIVOS) if archivos_lista else 0
        if archivos_lista:
            with ThreadPoolExecutor(max_workers=WORKERS_SUBIDA) as executor:
                for offset in range(0, len(archivos_lista), LOTE_ARCHIVOS):
                    _checar_cancelacion(prog)
                    lote = archivos_lista[offset : offset + LOTE_ARCHIVOS]
                    num_lote = (offset // LOTE_ARCHIVOS) + 1
                    etiqueta_lote = f"lote {num_lote}/{total_lotes}"
                    prog.poner(f"{etiqueta_lote} ({len(lote)} archivos)", lote[0][0].name)
                    futures_lote = []
                    for ruta_arch, rel_dir, rel_lbl, tam_est in lote:
                        _checar_cancelacion(prog)
                        u_dest = _asegurar_dir_rel(rel_dir)
                        if not u_dest:
                            with _lock:
                                res["fallidos"].append((rel_lbl, "carpeta padre omitida o no disponible en la nube"))
                                if prog and prog.bytes_total > 0:
                                    prog.bytes_total = max(
                                        prog.bytes_hechos,
                                        prog.bytes_total - _bytes_cifrados_estimados(tam_est),
                                    )
                            prog.archivo_listo()
                            continue
                        futures_lote.append(
                            executor.submit(_subir_archivo, ruta_arch, u_dest, rel_lbl, tam_est, etiqueta_lote)
                        )
                    for fut in futures_lote:
                        fut.result()
                    futures_lote.clear()
                    time.sleep(0.005)

        # Crear cualquier subcarpeta vacía que no tuviera archivos dentro, también en lotes de 50
        carpetas_restantes = [sd for sd in subcarpetas if sd not in dir_uuid_cache]
        for off_dir in range(0, len(carpetas_restantes), LOTE_ARCHIVOS):
            _checar_cancelacion(prog)
            for sd in carpetas_restantes[off_dir : off_dir + LOTE_ARCHIVOS]:
                _asegurar_dir_rel(sd)
            time.sleep(0.002)

    prog.poner("", "")
    prog.refrescar(True)
    if eliminar_origen and not res["fallidos"]:
        tiene_omitidos_conservados = bool(omitidos_rutas) and not bool(eliminar_omitidos)
        if not tiene_omitidos_conservados and (res["ok"] > 0 or (omitidos_rutas and eliminar_omitidos)):
            try:
                _eliminar_origen_seguro(carpeta)
                res["origen_eliminado"] = True
                reg.info("subida_origen_eliminado", origen=str(carpeta))
            except Exception as ex:
                res["fallidos"].append((str(carpeta), f"No se pudo eliminar carpeta original: {ex}"))
                reg.aviso("subida_origen_no_eliminado", origen=str(carpeta), causa=str(ex))
        elif subidos_rutas:
            for off_rm in range(0, len(subidos_rutas), LOTE_ARCHIVOS):
                for r_ok in subidos_rutas[off_rm : off_rm + LOTE_ARCHIVOS]:
                    try:
                        _eliminar_origen_seguro(r_ok)
                        reg.info("subida_origen_eliminado", origen=str(r_ok))
                    except Exception as ex:
                        res["fallidos"].append((str(r_ok), f"No se pudo eliminar original: {ex}"))
                time.sleep(0.001)
            _prune_empty_dirs(carpeta)
    res["bytes"] = prog.bytes_hechos
    t_subida_exclusiva = prog.transcurrido_subida()
    if t_subida_exclusiva <= 0:
        t_subida_exclusiva = res["segundos_subida_red"]
    res["segundos"] = max(0.001, t_subida_exclusiva)
    res["segundos_preparacion"] = round(prog.segundos_preparacion, 2)
    res["vel_media"] = res["bytes"] / res["segundos"]
    reg.info(
        "subida_carpeta_fin",
        carpeta=carpeta.name,
        archivos_ok=res["ok"],
        carpetas_ok=res["carpetas"],
        fallidos=len(res["fallidos"]),
        bytes=res["bytes"],
        segundos_preparacion_cifrado=res["segundos_preparacion"],
        segundos_subida_exclusiva=round(res["segundos"], 2),
        velocidad_media_Bps=round(res["vel_media"], 1),
    )
    return res


def subir_archivo(dav: ClienteWebDAV, llaves: Llaves, ruta: Path,
                  verificar: bool = False, prog: Optional[Progreso] = None,
                  uuid_dir: Optional[str] = None,
                  tmp_dir: Optional[Path] = None,
                  eliminar_origen: bool = False,
                  eliminar_omitidos: bool = False) -> dict:
    """Sube UN archivo suelto a la raíz de la bóveda usando multipart en RAM."""
    prog = prog or Progreso()
    t0_prep = time.monotonic()
    if not ruta.is_file():
        raise ErrorBoveda(f"No es un archivo válido: {ruta}")

    destino_dir = uuid_dir or llaves.root_uuid
    nombre_cif = cifrar_nombre(ruta.name, llaves.siv, destino_dir)
    if dav.existe(f"d/{destino_dir}/{nombre_cif}"):
        res_om = {
            "ok": 0,
            "verificados": 0,
            "fallidos": [],
            "omitidos": [ruta.name],
            "bytes": 0,
            "segundos": 0.001,
            "vel_media": 0.0,
            "segundos_validacion": 0.0,
            "segundos_preparacion": round(time.monotonic() - t0_prep, 2),
            "segundos_subida_red": 0.0,
        }
        reg.info("subida_archivo_omitido", archivo=ruta, etiqueta=ruta.name)
        if eliminar_origen and eliminar_omitidos:
            try:
                _eliminar_origen_seguro(ruta)
                res_om["origen_eliminado"] = True
                reg.info("subida_origen_eliminado", origen=str(ruta))
            except Exception as ex:
                res_om["fallidos"].append((str(ruta), f"Omitido por ya existir, pero no se pudo eliminar el original: {ex}"))
        prog.iniciar("Subiendo", 1, 0, 0)
        prog.archivo_listo()
        prog.poner("", "")
        prog.refrescar(True)
        return res_om

    tam_archivo = _tam_seguro(ruta)
    mtime_archivo = fechas.obtener_fecha_archivo(ruta)
    partes_estimadas = max(1, (tam_archivo + TAM_PARTE_BYTES - 1) // TAM_PARTE_BYTES)
    dt_init = time.monotonic() - t0_prep
    prog.iniciar("Subiendo", 1, 0, tam_archivo + partes_estimadas * (GCM_NONCE_SIZE + GCM_TAG_SIZE))
    prog.sumar_preparacion(dt_init)

    res = {
        "ok": 0,
        "verificados": 0,
        "fallidos": [],
        "omitidos": [],
        "segundos_validacion": 0.0,
        "segundos_preparacion": 0.0,
        "segundos_subida_red": 0.0,
    }
    id_arch = str(uuid.uuid4())
    tmp_dir = tmp_dir or directorio_temporal()
    motivo = None
    t_prep_arch = dt_init
    t_red_arch = 0.0
    reg.info("subida_archivo_inicio", archivo=ruta, bytes=tam_archivo, id=id_arch, verificar=verificar)

    try:
        prog.poner("preparando y cifrando", ruta.name)
        t0_mk = time.monotonic()
        if not dav.mkcol(f"d/{id_arch}") or not dav.put_bytes(f"d/{id_arch}/dir.c9r", (id_arch + "\n").encode()):
            motivo = "falló la creación de carpeta de archivo" + _detalle(dav)
            dav.borrar(f"d/{id_arch}")
            return res
        dt_mk = time.monotonic() - t0_mk
        t_prep_arch += dt_mk
        prog.sumar_preparacion(dt_mk)

        hubo_error = []
        _lock_partes = threading.Lock()

        def procesar_parte(indice: int, datos: bytes):
            nonlocal t_prep_arch, t_red_arch
            if hubo_error:
                return
            try:
                t0_cif = time.monotonic()
                prog.poner("cifrando parte", ruta.name)
                aad = f"{id_arch}:{indice}".encode("utf-8")
                nonce = get_random_bytes(GCM_NONCE_SIZE)
                c = AES.new(llaves.gcm, AES.MODE_GCM, nonce=nonce)
                c.update(aad)
                ct, tag = c.encrypt_and_digest(datos)
                blob = nonce + ct + tag
                dt_cif = time.monotonic() - t0_cif
                with _lock_partes:
                    t_prep_arch += dt_cif
                prog.sumar_preparacion(dt_cif)

                prog.poner("subiendo a la nube", ruta.name)
                rel_part = f"d/{id_arch}/{indice:04d}.part"
                stream = io.BytesIO(blob)
                ok_part, dt_red = dav.put_stream(rel_part, stream, len(blob), prog)
                with _lock_partes:
                    t_red_arch += dt_red
                if not ok_part:
                    with _lock_partes:
                        hubo_error.append(f"falló la subida de la parte {indice}")
            except BaseException as ex:
                if _es_cancelacion(ex, prog):
                    raise
                with _lock_partes:
                    hubo_error.append(f"error cifrando parte {indice}: {ex}")

        with open(ruta, "rb") as f:
            with ThreadPoolExecutor(max_workers=MAX_PARTES_EN_VUELO) as exec_partes:
                en_vuelo = []
                indice = 0
                while True:
                    _checar_cancelacion(prog)
                    if hubo_error:
                        break
                    while len(en_vuelo) >= MAX_PARTES_EN_VUELO:
                        en_vuelo.pop(0).result()
                        if hubo_error:
                            break
                    if hubo_error:
                        break
                    t0_read = time.monotonic()
                    bloque = f.read(TAM_PARTE_BYTES)
                    dt_read = time.monotonic() - t0_read
                    with _lock_partes:
                        t_prep_arch += dt_read
                    prog.sumar_preparacion(dt_read)
                    if not bloque and indice > 0:
                        break
                    en_vuelo.append(exec_partes.submit(procesar_parte, indice, bloque))
                    indice += 1
                    if not bloque:
                        break
                for fut in en_vuelo:
                    fut.result()

        if hubo_error:
            motivo = hubo_error[0]
            dav.borrar(f"d/{id_arch}")
        else:
            if verificar:
                t_validacion = time.monotonic()
                prog.poner("validando partes", ruta.name)
                error_verif = False
                for idx in range(indice):
                    rel_part = f"d/{id_arch}/{idx:04d}.part"
                    bajado = tmp_dir / f"v_{id_arch}_{idx}.part"
                    if not dav.get_a_archivo(rel_part, bajado, None):
                        motivo = f"no se pudo descargar para verificar la parte {idx}"
                        error_verif = True
                        break
                    try:
                        tam_parte = bajado.stat().st_size
                        with open(bajado, "rb") as fi:
                            nonce = fi.read(GCM_NONCE_SIZE)
                            fi.seek(tam_parte - GCM_TAG_SIZE)
                            tag = fi.read(GCM_TAG_SIZE)
                            fi.seek(GCM_NONCE_SIZE)
                            ct = fi.read(tam_parte - GCM_NONCE_SIZE - GCM_TAG_SIZE)
                        aad = f"{id_arch}:{idx}".encode("utf-8")
                        c = AES.new(llaves.gcm, AES.MODE_GCM, nonce=nonce)
                        c.update(aad)
                        c.decrypt_and_verify(ct, tag)
                    except Exception:
                        motivo = f"la verificación GCM falló en parte {idx}"
                        error_verif = True
                        break
                    finally:
                        bajado.unlink(missing_ok=True)

                if error_verif:
                    dav.borrar(f"d/{id_arch}")
                else:
                    dt_val = time.monotonic() - t_validacion
                    res["verificados"] += 1
                    res["segundos_validacion"] += dt_val
                    with prog._tiempo_lock:
                        prog.segundos_validacion += dt_val

            if not motivo:
                t0_reg = time.monotonic()
                if mtime_archivo > 0:
                    subir_meta_archivo(dav, llaves, id_arch, mtime_archivo)
                ok_reg = dav.put_bytes(f"d/{destino_dir}/{nombre_cif}", (id_arch + "\n").encode())
                dt_reg = time.monotonic() - t0_reg
                t_red_arch += dt_reg
                if not ok_reg:
                    motivo = "no se pudo registrar el nombre" + _detalle(dav)
                    dav.borrar(f"d/{id_arch}")
                else:
                    res["ok"] += 1
                    if eliminar_origen:
                        try:
                            _eliminar_origen_seguro(ruta)
                            res["origen_eliminado"] = True
                            reg.info("subida_origen_eliminado", origen=str(ruta))
                        except Exception as ex:
                            res["fallidos"].append((str(ruta), f"Subido, pero no se pudo eliminar el original: {ex}"))
                            reg.aviso("subida_origen_no_eliminado", origen=str(ruta), causa=str(ex))
    finally:
        res["segundos_preparacion"] = round(t_prep_arch, 2)
        res["segundos_subida_red"] = round(t_red_arch, 2)
        if motivo:
            res["fallidos"].append((str(ruta), motivo))
            reg.error("subida_archivo_fallo", archivo=ruta, motivo=motivo, id=id_arch,
                      tam=tam_archivo, verificar=verificar,
                      segundos_preparacion_cifrado=round(t_prep_arch, 2),
                      segundos_subida_exclusiva=round(t_red_arch, 2))
        elif res["ok"]:
            reg.info("subida_archivo_ok", archivo=ruta, bytes=tam_archivo, id=id_arch,
                     verificado=bool(res["verificados"]),
                     segundos_preparacion_cifrado=round(t_prep_arch, 2),
                     segundos_subida_exclusiva=round(t_red_arch, 2))
            # Reporte incremental (nuevo)
            try:
                import mixcoara_reporte as _rep
                _rep.anotar_en_reporte(ruta, id_arch, "file", tam_archivo)
            except Exception:
                pass
        else:
            reg.aviso("subida_archivo_interrumpida", archivo=ruta, id=id_arch,
                      segundos_preparacion_cifrado=round(t_prep_arch, 2),
                      segundos_subida_exclusiva=round(t_red_arch, 2))
        prog.archivo_listo()
        prog.poner("", "")
        prog.refrescar(True)

    res["bytes"] = prog.bytes_hechos
    t_subida_exclusiva = prog.transcurrido_subida()
    if t_subida_exclusiva <= 0:
        t_subida_exclusiva = t_red_arch
    res["segundos"] = max(0.001, t_subida_exclusiva)
    res["vel_media"] = res["bytes"] / res["segundos"]
    return res


def subir_archivos(dav: ClienteWebDAV, llaves: Llaves, rutas: List[Path],
                   verificar: bool = False, prog: Optional[Progreso] = None,
                   uuid_dir: Optional[str] = None,
                   tmp_dir: Optional[Path] = None,
                   eliminar_origen: bool = False,
                   eliminar_omitidos: bool = False) -> dict:
    """Sube VARIOS archivos sueltos a la carpeta indicada en lotes de 50 sin saturar memoria."""
    prog = prog or Progreso()
    t0_prep = time.monotonic()
    if not rutas:
        raise ErrorBoveda("Selecciona al menos un archivo para subir.")

    destino_dir = uuid_dir or llaves.root_uuid
    tmp_dir = tmp_dir or directorio_temporal()

    validadas: List[tuple[Path, int]] = []
    total_estimado = 0
    for idx_v, ruta in enumerate(rutas, 1):
        _checar_cancelacion(prog)
        if not ruta.is_file():
            raise ErrorBoveda(f"No es un archivo válido: {ruta}")
        tam = _tam_seguro(ruta)
        total_estimado += _bytes_cifrados_estimados(tam)
        validadas.append((ruta, tam))
        if idx_v % LOTE_ARCHIVOS == 0:
            time.sleep(0.001)

    existentes_destino = {
        n
        for n, es_d, _t in dav.listar_detalle(f"d/{destino_dir}")
        if not es_d and n != "dir.c9r" and n.endswith(".c9r")
    }

    dt_init = time.monotonic() - t0_prep
    prog.iniciar("Subiendo archivos", len(validadas), 0, total_estimado)
    prog.sumar_preparacion(dt_init)

    res = {
        "ok": 0,
        "carpetas": 0,
        "verificados": 0,
        "fallidos": [],
        "omitidos": [],
        "segundos_validacion": 0.0,
        "segundos_preparacion": 0.0,
        "segundos_subida_red": 0.0,
    }
    t_prep_total = dt_init
    t_red_total = 0.0
    total_lotes = max(1, (len(validadas) + LOTE_ARCHIVOS - 1) // LOTE_ARCHIVOS)

    for off_lote in range(0, len(validadas), LOTE_ARCHIVOS):
        _checar_cancelacion(prog)
        lote_arch = validadas[off_lote : off_lote + LOTE_ARCHIVOS]
        num_lote = (off_lote // LOTE_ARCHIVOS) + 1
        pref_lote = f"lote {num_lote}/{total_lotes} · " if total_lotes > 1 else ""

        for ruta, tam_archivo in lote_arch:
            prog.refrescar(True)
            nombre_cif = cifrar_nombre(ruta.name, llaves.siv, destino_dir)
            if nombre_cif in existentes_destino:
                res["omitidos"].append(ruta.name)
                if prog and prog.bytes_total > 0:
                    prog.bytes_total = max(prog.bytes_hechos, prog.bytes_total - _bytes_cifrados_estimados(tam_archivo))
                reg.info("subida_archivo_omitido", archivo=ruta, etiqueta=ruta.name)
                if eliminar_origen and eliminar_omitidos:
                    try:
                        _eliminar_origen_seguro(ruta)
                        reg.info("subida_origen_eliminado", origen=str(ruta))
                    except Exception as ex:
                        res["fallidos"].append((str(ruta), f"Omitido por ya existir, pero no se pudo eliminar el original: {ex}"))
                prog.archivo_listo()
                prog.refrescar(True)
                continue

            id_arch = str(uuid.uuid4())
            mtime_archivo = fechas.obtener_fecha_archivo(ruta)
            motivo = None
            subido_ok = False
            cancelado_arch = False
            nodo_creado = False
            t_prep_arch = 0.0
            t_red_arch = 0.0
            reg.info("subida_archivo_inicio", archivo=ruta, bytes=tam_archivo, id=id_arch, verificar=verificar)

            try:
                prog.poner(f"{pref_lote}preparando y cifrando", ruta.name)
                t0_mk = time.monotonic()
                if not dav.mkcol(f"d/{id_arch}") or not dav.put_bytes(f"d/{id_arch}/dir.c9r", (id_arch + "\n").encode()):
                    motivo = "falló la creación de carpeta de archivo" + _detalle(dav)
                    dav.borrar(f"d/{id_arch}")
                else:
                    nodo_creado = True
                    dt_mk = time.monotonic() - t0_mk
                    t_prep_arch += dt_mk
                    prog.sumar_preparacion(dt_mk)

                    hubo_error = []
                    _lock_partes = threading.Lock()

                    def procesar_parte(indice: int, datos: bytes):
                        nonlocal t_prep_arch, t_red_arch
                        _checar_cancelacion(prog)
                        if hubo_error:
                            return
                        try:
                            t0_cif = time.monotonic()
                            prog.poner(f"{pref_lote}cifrando parte", ruta.name)
                            aad = f"{id_arch}:{indice}".encode("utf-8")
                            nonce = get_random_bytes(GCM_NONCE_SIZE)
                            c = AES.new(llaves.gcm, AES.MODE_GCM, nonce=nonce)
                            c.update(aad)
                            ct, tag = c.encrypt_and_digest(datos)
                            blob = nonce + ct + tag
                            dt_cif = time.monotonic() - t0_cif
                            with _lock_partes:
                                t_prep_arch += dt_cif
                            prog.sumar_preparacion(dt_cif)

                            prog.poner(f"{pref_lote}subiendo a la nube", ruta.name)
                            rel_part = f"d/{id_arch}/{indice:04d}.part"
                            stream = io.BytesIO(blob)
                            ok_part, dt_red = dav.put_stream(rel_part, stream, len(blob), prog)
                            with _lock_partes:
                                t_red_arch += dt_red
                            if not ok_part:
                                with _lock_partes:
                                    hubo_error.append(f"falló la subida de la parte {indice}")
                        except BaseException as ex:
                            if _es_cancelacion(ex, prog):
                                raise
                            with _lock_partes:
                                hubo_error.append(f"error cifrando parte {indice}: {ex}")

                    with open(ruta, "rb") as f:
                        with ThreadPoolExecutor(max_workers=MAX_PARTES_EN_VUELO) as exec_partes:
                            en_vuelo = []
                            indice = 0
                            while True:
                                _checar_cancelacion(prog)
                                if hubo_error:
                                    break
                                while len(en_vuelo) >= MAX_PARTES_EN_VUELO:
                                    en_vuelo.pop(0).result()
                                    if hubo_error:
                                        break
                                if hubo_error:
                                    break
                                t0_read = time.monotonic()
                                bloque = f.read(TAM_PARTE_BYTES)
                                dt_read = time.monotonic() - t0_read
                                with _lock_partes:
                                    t_prep_arch += dt_read
                                prog.sumar_preparacion(dt_read)
                                if not bloque and indice > 0:
                                    break
                                en_vuelo.append(exec_partes.submit(procesar_parte, indice, bloque))
                                indice += 1
                                if not bloque:
                                    break
                            for fut in en_vuelo:
                                fut.result()

                    if hubo_error:
                        motivo = hubo_error[0]
                        dav.borrar(f"d/{id_arch}")
                        nodo_creado = False
                    else:
                        if verificar:
                            t_validacion = time.monotonic()
                            prog.poner(f"{pref_lote}validando partes", ruta.name)
                            error_verif = False
                            for idx in range(indice):
                                _checar_cancelacion(prog)
                                rel_part = f"d/{id_arch}/{idx:04d}.part"
                                bajado = tmp_dir / f"v_{id_arch}_{idx}.part"
                                if not dav.get_a_archivo(rel_part, bajado, None):
                                    motivo = f"no se pudo descargar para verificar la parte {idx}"
                                    error_verif = True
                                    break
                                try:
                                    tam_parte = bajado.stat().st_size
                                    with open(bajado, "rb") as fi:
                                        nonce = fi.read(GCM_NONCE_SIZE)
                                        fi.seek(tam_parte - GCM_TAG_SIZE)
                                        tag = fi.read(GCM_TAG_SIZE)
                                        fi.seek(GCM_NONCE_SIZE)
                                        ct = fi.read(tam_parte - GCM_NONCE_SIZE - GCM_TAG_SIZE)
                                    aad = f"{id_arch}:{idx}".encode("utf-8")
                                    c = AES.new(llaves.gcm, AES.MODE_GCM, nonce=nonce)
                                    c.update(aad)
                                    c.decrypt_and_verify(ct, tag)
                                except Exception:
                                    motivo = f"la verificación GCM falló en parte {idx}"
                                    error_verif = True
                                    break
                                finally:
                                    bajado.unlink(missing_ok=True)

                            if error_verif:
                                dav.borrar(f"d/{id_arch}")
                                nodo_creado = False
                            else:
                                dt_val = time.monotonic() - t_validacion
                                res["verificados"] += 1
                                res["segundos_validacion"] += dt_val
                                with prog._tiempo_lock:
                                    prog.segundos_validacion += dt_val

                        if not motivo:
                            _checar_cancelacion(prog)
                            t0_reg = time.monotonic()
                            if mtime_archivo > 0:
                                subir_meta_archivo(dav, llaves, id_arch, mtime_archivo)
                            ok_reg = dav.put_bytes(f"d/{destino_dir}/{nombre_cif}", (id_arch + "\n").encode())
                            dt_reg = time.monotonic() - t0_reg
                            t_red_arch += dt_reg
                            if not ok_reg:
                                motivo = "no se pudo registrar el nombre" + _detalle(dav)
                                dav.borrar(f"d/{id_arch}")
                                nodo_creado = False
                            else:
                                existentes_destino.add(nombre_cif)
                                res["ok"] += 1
                                subido_ok = True
                                if eliminar_origen:
                                    try:
                                        _eliminar_origen_seguro(ruta)
                                        reg.info("subida_origen_eliminado", origen=str(ruta))
                                    except Exception as ex:
                                        res["fallidos"].append((str(ruta), f"Subido, pero no se pudo eliminar el original: {ex}"))
                                        reg.aviso("subida_origen_no_eliminado", origen=str(ruta), causa=str(ex))
            except BaseException as ex:
                if _es_cancelacion(ex, prog):
                    cancelado_arch = True
                    if nodo_creado and not subido_ok:
                        try:
                            dav.borrar(f"d/{id_arch}")
                        except Exception:
                            pass
                    raise
                motivo = f"{type(ex).__name__}: {ex}"
            finally:
                t_prep_total += t_prep_arch
                t_red_total += t_red_arch
                if cancelado_arch:
                    pass
                elif motivo:
                    if nodo_creado and not subido_ok:
                        dav.borrar(f"d/{id_arch}")
                    res["fallidos"].append((str(ruta), motivo))
                    reg.error("subida_archivo_fallo", archivo=ruta, motivo=motivo, id=id_arch,
                              tam=tam_archivo, verificar=verificar,
                              segundos_preparacion_cifrado=round(t_prep_arch, 2),
                              segundos_subida_exclusiva=round(t_red_arch, 2))
                    prog.archivo_listo()
                    prog.refrescar(True)
                elif subido_ok:
                    reg.info("subida_archivo_ok", archivo=ruta, bytes=tam_archivo, id=id_arch,
                             verificado=verificar,
                             segundos_preparacion_cifrado=round(t_prep_arch, 2),
                             segundos_subida_exclusiva=round(t_red_arch, 2))
                    try:
                        import mixcoara_reporte as _rep
                        _rep.anotar_en_reporte(ruta, id_arch, "file", tam_archivo)
                    except Exception:
                        pass
                    prog.archivo_listo()
                    prog.refrescar(True)
                else:
                    if nodo_creado:
                        dav.borrar(f"d/{id_arch}")
                    reg.aviso("subida_archivo_interrumpida", archivo=ruta, id=id_arch,
                              segundos_preparacion_cifrado=round(t_prep_arch, 2),
                              segundos_subida_exclusiva=round(t_red_arch, 2))
                    prog.archivo_listo()
                    prog.refrescar(True)
        time.sleep(0.005)

    prog.poner("", "")
    prog.refrescar(True)
    res["segundos_preparacion"] = round(t_prep_total, 2)
    res["segundos_subida_red"] = round(t_red_total, 2)
    res["bytes"] = prog.bytes_hechos
    t_subida_exclusiva = prog.transcurrido_subida()
    if t_subida_exclusiva <= 0:
        t_subida_exclusiva = t_red_total
    res["segundos"] = max(0.001, t_subida_exclusiva)
    res["vel_media"] = res["bytes"] / res["segundos"]
    return res


# ===========================================================================
# Cifrado local portátil
# ===========================================================================
LOCAL_MAGIC = b"Mixcoara-LOCAL-1\n"


def cifrar_archivo_local(origen: Path, clave_gcm: bytes, destino: Path) -> Path:
    """Cifra un archivo local; el identificador autenticado queda en la cabecera."""
    if not origen.is_file():
        raise ErrorBoveda(f"No es un archivo válido: {origen}")
    destino.parent.mkdir(parents=True, exist_ok=True)
    identificador = str(uuid.uuid4())
    temporal = destino.with_name(destino.name + ".parcial")
    nonce = get_random_bytes(GCM_NONCE_SIZE)
    cifrador = AES.new(clave_gcm, AES.MODE_GCM, nonce=nonce)
    cifrador.update(identificador.encode("ascii"))
    t0 = time.monotonic()
    mtime_orig = fechas.obtener_fecha_archivo(origen)
    try:
        with origen.open("rb") as entrada, temporal.open("wb") as salida:
            salida.write(LOCAL_MAGIC)
            salida.write(identificador.encode("ascii") + b"\n")
            salida.write(nonce)
            while bloque := entrada.read(CHUNK_SIZE):
                salida.write(cifrador.encrypt(bloque))
            salida.write(cifrador.digest())
        os.replace(temporal, destino)
        if mtime_orig > 0:
            fechas.preservar_fechas(mtime_orig, destino)
        reg.info("cifrado_local_ok", origen=origen, destino=destino,
                 bytes=destino.stat().st_size, segundos_cifrado=round(time.monotonic() - t0, 2))
        return destino
    except Exception as ex:
        temporal.unlink(missing_ok=True)
        reg.error("cifrado_local_fallo", exc=ex, origen=origen, destino=destino)
        raise ErrorBoveda(f"No se pudo cifrar el archivo local: {type(ex).__name__}: {ex}") from ex


def descifrar_archivo_local(origen: Path, clave_gcm: bytes, destino: Path) -> Path:
    """Descifra un archivo .Mixcoara y no conserva salida si falla GCM."""
    temporal = destino.with_name(destino.name + ".parcial")
    t0 = time.monotonic()
    mtime_orig = fechas.obtener_fecha_archivo(origen)
    try:
        with origen.open("rb") as entrada:
            if entrada.readline() != LOCAL_MAGIC:
                raise ErrorBoveda("El archivo no tiene el formato local de Mixcoara.")
            identificador = entrada.readline().strip().decode("ascii")
            uuid.UUID(identificador)
            nonce = entrada.read(GCM_NONCE_SIZE)
            inicio = entrada.tell()
            entrada.seek(0, os.SEEK_END)
            fin = entrada.tell()
            if fin - inicio < GCM_TAG_SIZE:
                raise ErrorBoveda("El archivo cifrado está incompleto.")
            entrada.seek(fin - GCM_TAG_SIZE)
            tag = entrada.read(GCM_TAG_SIZE)
            entrada.seek(inicio)
            restante = fin - inicio - GCM_TAG_SIZE
            cifrador = AES.new(clave_gcm, AES.MODE_GCM, nonce=nonce)
            cifrador.update(identificador.encode("ascii"))
            destino.parent.mkdir(parents=True, exist_ok=True)
            with temporal.open("wb") as salida:
                while restante:
                    bloque = entrada.read(min(CHUNK_SIZE, restante))
                    if not bloque:
                        raise ErrorBoveda("El archivo cifrado está incompleto.")
                    salida.write(cifrador.decrypt(bloque))
                    restante -= len(bloque)
            cifrador.verify(tag)
        os.replace(temporal, destino)
        if mtime_orig > 0:
            fechas.preservar_fechas(mtime_orig, destino)
        reg.info("descifrado_local_ok", origen=origen, destino=destino,
                 bytes=destino.stat().st_size, segundos_descifrado=round(time.monotonic() - t0, 2))
        return destino
    except ErrorBoveda as ex:
        temporal.unlink(missing_ok=True)
        reg.error("descifrado_local_fallo", exc=ex, origen=origen, destino=destino)
        raise
    except Exception as ex:
        temporal.unlink(missing_ok=True)
        reg.error("descifrado_local_fallo", exc=ex, origen=origen, destino=destino)
        raise ErrorBoveda(f"No se pudo descifrar o la validación GCM falló: {type(ex).__name__}: {ex}") from ex


# ===========================================================================
# Restaurar (primero lee la estructura para conocer totales y soporta multipart)
# ===========================================================================
_WIN_INVALID_CHARS = set('<>:"|?*')
_WIN_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _nombre_seguro(n: str) -> bool:
    return n not in ("", ".", "..") and "/" not in n and "\\" not in n and "\0" not in n


def sanitizar_nombre_local(n: str) -> str:
    """En Windows reemplaza caracteres y nombres reservados inválidos al guardar en disco."""
    if os.name != "nt":
        return n
    limpio = "".join("_" if (c in _WIN_INVALID_CHARS or ord(c) < 32) else c for c in n)
    limpio = limpio.rstrip(" .")
    if not limpio:
        limpio = "_"
    base = limpio.split(".", 1)[0].upper()
    if base in _WIN_RESERVED_NAMES:
        limpio = f"_{limpio}"
    return limpio


def planificar_restauracion(dav: ClienteWebDAV, llaves: Llaves, prog: Progreso):
    t0_plan = time.monotonic()
    prog.iniciar("Mapeando estructura")
    dirs: List[Path] = []
    archivos: List[Tuple[str, Path, int]] = []
    errores: List[Tuple[str, str]] = []

    pila: list = [(llaves.root_uuid, Path("."), dav.listar_detalle(f"d/{llaves.root_uuid}"))]
    vistos = 0
    while pila:
        _checar_cancelacion(prog)
        uuid_dir, rel, entradas = pila.pop()
        subdirs_pila = []
        for nombre_cif, es_dir, _t in entradas:
            _checar_cancelacion(prog)
            if nombre_cif == "dir.c9r" or es_dir or not nombre_cif.endswith(".c9r"):
                continue
            datos = dav.get_bytes(f"d/{uuid_dir}/{nombre_cif}")
            if datos is None:
                errores.append((nombre_cif, "no se pudo bajar el .c9r"))
                continue
            uuid_hijo = datos.decode("utf-8", errors="ignore").strip()
            try:
                uuid.UUID(uuid_hijo)
                nombre = descifrar_nombre(nombre_cif, llaves.siv, uuid_dir)
            except Exception as e:
                errores.append((nombre_cif, f"nombre inválido: {e}"))
                continue
            if not _nombre_seguro(nombre):
                errores.append((nombre_cif, "nombre con caracteres peligrosos"))
                continue
            hijo_entradas = dav.listar_detalle(f"d/{uuid_hijo}")

            # Sumar tamaños del legado, multipart y local.gcm (integrado sin recifrar)
            tam = None
            for n, d, t in hijo_entradas:
                if (n == f"{uuid_hijo}.bin" or n.endswith(".part") or n == "local.gcm") and not d:
                    tam = (tam or 0) + t

            rel_hijo = rel / sanitizar_nombre_local(nombre)
            if tam is not None:
                archivos.append((uuid_hijo, rel_hijo, tam))
            else:
                dirs.append(rel_hijo)
                subdirs_pila.append((uuid_hijo, rel_hijo, hijo_entradas))
            vistos += 1
            prog.archivos_hechos, prog.carpetas_hechas = len(archivos), len(dirs)
            prog.refrescar()
            if vistos % LOTE_ARCHIVOS == 0:
                time.sleep(0.001)
        for sd_item in reversed(subdirs_pila):
            pila.append(sd_item)

    prog.sumar_preparacion(time.monotonic() - t0_plan)
    prog.refrescar(True)
    return dirs, archivos, errores


def restaurar(dav: ClienteWebDAV, llaves: Llaves, destino: Path,
              prog: Optional[Progreso] = None) -> dict:
    prog = prog or Progreso()
    dirs, archivos, errores = planificar_restauracion(dav, llaves, prog)
    destino.mkdir(parents=True, exist_ok=True)
    total_bytes = sum(t for _, _, t in archivos)
    prog.iniciar("Restaurando", len(archivos), len(dirs), total_bytes)
    res = {"dirs": 0, "archivos": 0, "errores": list(errores)}
    tmp_dir = directorio_temporal()

    for d in dirs:
        (destino / d).mkdir(parents=True, exist_ok=True)
        res["dirs"] += 1
        prog.carpeta_lista()

    total_lotes_rest = max(1, (len(archivos) + LOTE_ARCHIVOS - 1) // LOTE_ARCHIVOS) if archivos else 0
    for off_rest in range(0, len(archivos), LOTE_ARCHIVOS):
        _checar_cancelacion(prog)
        lote_rest = archivos[off_rest : off_rest + LOTE_ARCHIVOS]
        num_lote_rest = (off_rest // LOTE_ARCHIVOS) + 1
        pref_rest = f"lote {num_lote_rest}/{total_lotes_rest} · " if total_lotes_rest > 1 else ""
        for uuid_h, rel, _tam in lote_rest:
            _checar_cancelacion(prog)
            prog.poner(f"{pref_rest}descargando", rel.name)
            entradas = dav.listar_detalle(f"d/{uuid_h}")
            partes = sorted([n for n, d, t in entradas if n.endswith(".part") and not d])
            es_local_integrado = any(n == "local.gcm" and not d for n, d, _t in entradas)

            if es_local_integrado:
                causa = descifrar_local_en_nube(dav, llaves, uuid_h, destino / rel, tmp_dir, prog)
                if causa:
                    res["errores"].append((str(rel), causa))
                else:
                    mtime_meta = leer_meta_archivo(dav, llaves, uuid_h)
                    if mtime_meta > 0:
                        fechas.preservar_fechas(mtime_meta, destino / rel)
                    res["archivos"] += 1
            elif partes:
                try:
                    destino_arch = destino / rel
                    destino_arch.parent.mkdir(parents=True, exist_ok=True)
                    with open(destino_arch, "wb") as f_out:
                        error_descarga = False
                        for parte in partes:
                            _checar_cancelacion(prog)
                            prog.poner(f"{pref_rest}descargando parte", f"{rel.name} ({parte})")
                            tmp_parte = tmp_dir / f"desc_{uuid_h}_{parte}"
                            if not dav.get_a_archivo(f"d/{uuid_h}/{parte}", tmp_parte, prog):
                                res["errores"].append((str(rel), f"falló la descarga de {parte}"))
                                error_descarga = True
                                break

                            t0_dec = time.monotonic()
                            try:
                                tam_parte = tmp_parte.stat().st_size
                                with open(tmp_parte, "rb") as fi:
                                    nonce = fi.read(GCM_NONCE_SIZE)
                                    fi.seek(tam_parte - GCM_TAG_SIZE)
                                    tag = fi.read(GCM_TAG_SIZE)
                                    fi.seek(GCM_NONCE_SIZE)
                                    ct = fi.read(tam_parte - GCM_NONCE_SIZE - GCM_TAG_SIZE)

                                indice = int(parte.split(".")[0])
                                aad = f"{uuid_h}:{indice}".encode("utf-8")
                                c = AES.new(llaves.gcm, AES.MODE_GCM, nonce=nonce)
                                c.update(aad)
                                claro = c.decrypt_and_verify(ct, tag)
                                f_out.write(claro)
                                prog.sumar_preparacion(time.monotonic() - t0_dec)
                            except BaseException as e:
                                if _es_cancelacion(e, prog):
                                    raise
                                res["errores"].append((str(rel), f"falló descifrado de la parte {parte}: {e}"))
                                error_descarga = True
                                break
                            finally:
                                tmp_parte.unlink(missing_ok=True)

                    if error_descarga:
                        (destino / rel).unlink(missing_ok=True)
                    else:
                        mtime_meta = leer_meta_archivo(dav, llaves, uuid_h)
                        if mtime_meta > 0:
                            fechas.preservar_fechas(mtime_meta, destino / rel)
                        res["archivos"] += 1
                except BaseException as e:
                    (destino / rel).unlink(missing_ok=True)
                    if _es_cancelacion(e, prog):
                        raise
                    res["errores"].append((str(rel), f"error general de restauración multipart: {e}"))

            else:
                tmp = tmp_dir / f"desc_{uuid_h}.bin"
                try:
                    if not dav.get_a_archivo(f"d/{uuid_h}/{uuid_h}.bin", tmp, prog):
                        res["errores"].append((str(rel), "no se pudo descargar (archivo legado)"))
                    else:
                        t0_dec = time.monotonic()
                        prog.poner(f"{pref_rest}descifrando legado", rel.name)
                        if descifrar_contenido(tmp, llaves.gcm, destino / rel, uuid_h):
                            mtime_meta = leer_meta_archivo(dav, llaves, uuid_h)
                            if mtime_meta > 0:
                                fechas.preservar_fechas(mtime_meta, destino / rel)
                            res["archivos"] += 1
                        else:
                            res["errores"].append((str(rel), "falló el descifrado (GCM legado)"))
                        prog.sumar_preparacion(time.monotonic() - t0_dec)
                finally:
                    tmp.unlink(missing_ok=True)

            prog.archivo_listo()
        time.sleep(0.003)

    prog.poner("", "")
    prog.refrescar(True)
    res["bytes"] = prog.bytes_hechos
    res["segundos"] = prog.transcurrido()
    res["segundos_preparacion"] = round(prog.segundos_preparacion, 2)
    res["vel_media"] = prog.velocidad_media()
    return res


# ===========================================================================
# Envío de bóveda local a la nube SIN volver a cifrar los archivos
# ===========================================================================
def descifrar_local_en_nube(
    dav: ClienteWebDAV,
    llaves: Llaves,
    uuid_h: str,
    destino: Path,
    tmp_dir: Path,
    prog: Optional[Progreso] = None,
) -> Optional[str]:
    """Descarga y descifra un archivo local.gcm integrado en la bóveda WebDAV."""
    tmp_blob = tmp_dir / f"desc_{uuid_h}_local.gcm"
    tmp_out = destino.with_name(destino.name + ".parcial")
    try:
        key_blob = dav.get_bytes(f"d/{uuid_h}/local.key.gcm")
        if not key_blob or len(key_blob) < GCM_NONCE_SIZE + GCM_TAG_SIZE:
            return "falta local.key.gcm o está incompleto"
        nonce_k = key_blob[:GCM_NONCE_SIZE]
        ct_k = key_blob[GCM_NONCE_SIZE:-GCM_TAG_SIZE]
        tag_k = key_blob[-GCM_TAG_SIZE:]
        ck = AES.new(llaves.gcm, AES.MODE_GCM, nonce=nonce_k)
        ck.update(f"{uuid_h}:localkey".encode("utf-8"))
        meta = json.loads(ck.decrypt_and_verify(ct_k, tag_k).decode("utf-8"))
        local_key = base64.b64decode(meta["key"])
        local_vid = str(meta["vid"])
        local_id = str(meta["local_id"])
        fmt = str(meta.get("format") or "MIXCOARA-DIRECTORY-1")

        if not dav.get_a_archivo(f"d/{uuid_h}/local.gcm", tmp_blob, prog):
            return "no se pudo descargar local.gcm" + _detalle(dav)

        tam = tmp_blob.stat().st_size
        if tam < GCM_NONCE_SIZE + GCM_TAG_SIZE:
            return "archivo local.gcm incompleto"
        t0 = time.monotonic()
        destino.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_blob, "rb") as fi:
            nonce = fi.read(GCM_NONCE_SIZE)
            fi.seek(tam - GCM_TAG_SIZE)
            tag = fi.read(GCM_TAG_SIZE)
            fi.seek(GCM_NONCE_SIZE)
            c = AES.new(local_key, AES.MODE_GCM, nonce=nonce)
            c.update(f"{fmt}:{local_vid}:file:{local_id}".encode("utf-8"))
            restante = tam - GCM_NONCE_SIZE - GCM_TAG_SIZE
            with open(tmp_out, "wb") as fo:
                while restante > 0:
                    bloque = fi.read(min(CHUNK_SIZE, restante))
                    if not bloque:
                        break
                    fo.write(c.decrypt(bloque))
                    restante -= len(bloque)
            c.verify(tag)
        os.replace(tmp_out, destino)
        if prog:
            prog.sumar_preparacion(time.monotonic() - t0)
        return None
    except BaseException as ex:
        tmp_out.unlink(missing_ok=True)
        if _es_cancelacion(ex, prog):
            raise
        return f"error descifrando local.gcm ({ex})"
    finally:
        tmp_blob.unlink(missing_ok=True)


def subir_boveda_local_raw(
    dav: ClienteWebDAV,
    local_vault_path: Path,
    prog: Optional[Progreso] = None,
) -> dict:
    """Sube una bóveda local MIXCOARA-DIRECTORY-1 tal cual a WebDAV SIN recifrar.

    Omite los blobs d/*.gcm que ya existan en el servidor con el mismo tamaño,
    y actualiza los metadatos (.mixcoara/metadata.enc e index.gcm) al final.
    """
    prog = prog or Progreso()
    vault_dir = Path(local_vault_path).expanduser().resolve(strict=True)
    if not vault_dir.is_dir():
        raise ErrorBoveda(f"No es una bóveda local válida: {vault_dir}")

    meta_file = vault_dir / ".mixcoara" / "metadata.enc"
    legacy_file = vault_dir / "mixcoara.local.json"
    index_file = vault_dir / "index.gcm"
    data_dir = vault_dir / "d"
    if not index_file.is_file() or not (meta_file.is_file() or legacy_file.is_file()):
        raise ErrorBoveda("La carpeta seleccionada no contiene una bóveda local válida de Mixcoara.")

    blobs: List[Path] = []
    if data_dir.is_dir():
        blobs = sorted([p for p in data_dir.iterdir() if p.is_file() and p.name.endswith(".gcm")], key=lambda p: p.name)

    prog.iniciar("Preparando subida directa", len(blobs) + 2, 2, 0)
    prog.poner("verificando servidor", dav.carpeta)

    if not dav.asegurar("d"):
        raise ErrorBoveda("No se pudo crear la carpeta de destino en WebDAV" + _detalle(dav))
    if meta_file.is_file() and not dav.asegurar(".mixcoara"):
        raise ErrorBoveda("No se pudo crear .mixcoara en WebDAV" + _detalle(dav))

    # Consultar una sola vez qué blobs ya están en la nube para omitirlos (sincronización incremental).
    remotos_d = {n: t for n, es_dir, t in dav.listar_detalle("d") if not es_dir}

    a_subir: List[Tuple[str, Path, int]] = []
    omitidos: List[str] = []
    for b in blobs:
        tam = _tam_seguro(b)
        if b.name in remotos_d and remotos_d[b.name] == tam:
            omitidos.append(b.name)
        else:
            a_subir.append((f"d/{b.name}", b, max(0, tam)))

    if meta_file.is_file():
        a_subir.append((".mixcoara/metadata.enc", meta_file, max(0, _tam_seguro(meta_file))))
    elif legacy_file.is_file():
        a_subir.append(("mixcoara.local.json", legacy_file, max(0, _tam_seguro(legacy_file))))
    a_subir.append(("index.gcm", index_file, max(0, _tam_seguro(index_file))))

    total_bytes = sum(t for _, _, t in a_subir)
    prog.iniciar("Enviando bóveda local (sin recifrar)", len(a_subir) + len(omitidos), 2, total_bytes)
    for _ in omitidos:
        prog.archivo_listo()

    res = {
        "ok": 0,
        "carpetas": 2,
        "omitidos": omitidos,
        "fallidos": [],
        "bytes": 0,
        "segundos": 0.001,
        "vel_media": 0.0,
        "destino": dav.carpeta,
    }
    _lock = threading.Lock()

    # Primero subir blobs d/*.gcm en paralelo (sin recifrar)
    blobs_pendientes = [(rel, p, t) for rel, p, t in a_subir if rel.startswith("d/")]
    meta_pendientes = [(rel, p, t) for rel, p, t in a_subir if not rel.startswith("d/")]

    def _enviar_uno(rel: str, ruta: Path):
        prog.poner("enviando sin recifrar", ruta.name)
        ok = dav.put_archivo(rel, ruta, prog)
        with _lock:
            if ok:
                res["ok"] += 1
            else:
                res["fallidos"].append((ruta.name, "no se pudo subir" + _detalle(dav)))
        prog.archivo_listo()

    if blobs_pendientes:
        total_lotes_raw = max(1, (len(blobs_pendientes) + LOTE_ARCHIVOS - 1) // LOTE_ARCHIVOS)
        with ThreadPoolExecutor(max_workers=WORKERS_SUBIDA) as ex:
            for off_raw in range(0, len(blobs_pendientes), LOTE_ARCHIVOS):
                _checar_cancelacion(prog)
                lote_raw = blobs_pendientes[off_raw : off_raw + LOTE_ARCHIVOS]
                num_lote_raw = (off_raw // LOTE_ARCHIVOS) + 1
                prog.poner(f"enviando lote {num_lote_raw}/{total_lotes_raw}", lote_raw[0][1].name)
                futs = [ex.submit(_enviar_uno, rel, p) for rel, p, _ in lote_raw]
                for fut in futs:
                    fut.result()
                futs.clear()
                time.sleep(0.005)

    # Subir metadata e index al final solo si los blobs no fallaron
    if not res["fallidos"]:
        for rel, p, _ in meta_pendientes:
            _enviar_uno(rel, p)

    prog.poner("", "")
    prog.refrescar(True)
    res["bytes"] = prog.bytes_hechos
    res["segundos"] = max(0.001, prog.transcurrido())
    res["vel_media"] = res["bytes"] / res["segundos"]
    reg.info(
        "subida_boveda_local_raw_fin",
        origen=str(vault_dir),
        destino=dav.carpeta,
        ok=res["ok"],
        omitidos=len(omitidos),
        fallidos=len(res["fallidos"]),
        bytes=res["bytes"],
    )
    return res


def integrar_boveda_local_en_nube(
    dav: ClienteWebDAV,
    llaves: Llaves,
    local_path: Path,
    local_key: bytes,
    local_vid: str,
    nodes: list,
    target_dir_id: Optional[str] = None,
    root_folder_name: Optional[str] = None,
    prog: Optional[Progreso] = None,
) -> dict:
    """Integra los archivos ya cifrados de una bóveda local en la bóveda WebDAV SIN recifrar.

    Cada archivo se sube como d/<uuid>/local.gcm junto con d/<uuid>/local.key.gcm
    (que envuelve la llave local con llaves.gcm de WebDAV).
    """
    prog = prog or Progreso()
    vault_dir = Path(local_path).expanduser().resolve(strict=True)
    destino_padre = target_dir_id or llaves.root_uuid
    nombre_raiz = (root_folder_name or vault_dir.name or "BovedaLocal").strip()
    if not _nombre_seguro(nombre_raiz):
        raise ErrorBoveda("Nombre de carpeta destino no válido.")

    archivos_nodos = [n for n in nodes if not n.get("dir")]
    carpetas_nodos = [n for n in nodes if n.get("dir")]
    total_bytes = 0
    for n in archivos_nodos:
        blob = vault_dir / "d" / (n["id"] + ".gcm")
        if blob.is_file():
            total_bytes += max(0, _tam_seguro(blob))

    prog.iniciar("Integrando bóveda local (sin recifrar)", len(archivos_nodos), len(carpetas_nodos) + 1, total_bytes)
    res = {
        "ok": 0,
        "carpetas": 0,
        "omitidos": [],
        "fallidos": [],
        "bytes": 0,
        "segundos": 0.001,
        "vel_media": 0.0,
    }
    _lock = threading.Lock()
    local_key_b64 = base64.b64encode(local_key).decode("ascii")

    _dir_c9r_lock = threading.RLock()
    dir_c9r_cache: dict[str, set[str]] = {}

    def _c9r_remotos_int(u_dir: str) -> set[str]:
        with _dir_c9r_lock:
            existente = dir_c9r_cache.get(u_dir)
        if existente is not None:
            return existente
        listado = {
            n
            for n, es_d, _t in dav.listar_detalle(f"d/{u_dir}")
            if not es_d and n != "dir.c9r" and n.endswith(".c9r")
        }
        with _dir_c9r_lock:
            return dir_c9r_cache.setdefault(u_dir, listado)

    def _obtener_o_crear_dir(uuid_padre: str, nombre: str) -> Optional[str]:
        _checar_cancelacion(prog)
        try:
            cif = cifrar_nombre(nombre, llaves.siv, uuid_padre)
        except ErrorBoveda as ex:
            with _lock:
                res["fallidos"].append((nombre, str(ex)))
            return None
        rel_c9r = f"d/{uuid_padre}/{cif}"
        presentes_p = _c9r_remotos_int(uuid_padre)
        with _dir_c9r_lock:
            ya_esta = cif in presentes_p
        if ya_esta:
            existente = _leer_uuid_remoto(dav, rel_c9r)
            if existente and _es_carpeta_remota(dav, existente):
                prog.carpeta_lista()
                return existente
            with _lock:
                res["omitidos"].append(nombre)
            prog.carpeta_lista()
            return None
        hijo = str(uuid.uuid4())
        marca = (hijo + "\n").encode()
        if dav.mkcol(f"d/{hijo}") and dav.put_bytes(f"d/{hijo}/dir.c9r", marca) and dav.put_bytes(rel_c9r, marca):
            with _dir_c9r_lock:
                dir_c9r_cache[hijo] = set()
                dir_c9r_cache.setdefault(uuid_padre, set()).add(cif)
            with _lock:
                res["carpetas"] += 1
            prog.carpeta_lista()
            return hijo
        dav.borrar(f"d/{hijo}")
        with _lock:
            res["fallidos"].append((nombre, "no se pudo crear carpeta en la nube" + _detalle(dav)))
        return None

    top_uuid = _obtener_o_crear_dir(destino_padre, nombre_raiz)
    if not top_uuid:
        prog.poner("", "")
        prog.refrescar(True)
        return res

    # Mapear cada carpeta local -> UUID en WebDAV en orden topológico (padres antes que hijos)
    dir_map: dict = {"": top_uuid}
    pendientes_dirs = list(carpetas_nodos)
    progreso_topo = True
    while pendientes_dirs and progreso_topo:
        _checar_cancelacion(prog)
        progreso_topo = False
        siguientes = []
        for dnode in pendientes_dirs:
            _checar_cancelacion(prog)
            p_local = dnode.get("parent") or ""
            if p_local in dir_map:
                remoto_id = _obtener_o_crear_dir(dir_map[p_local], str(dnode["name"]))
                if remoto_id:
                    dir_map[dnode["id"]] = remoto_id
                progreso_topo = True
            else:
                siguientes.append(dnode)
        pendientes_dirs = siguientes

    def _integrar_archivo(node: dict, pref_lote: str = ""):
        _checar_cancelacion(prog)
        p_local = node.get("parent") or ""
        uuid_dir = dir_map.get(p_local)
        nombre = str(node["name"])
        if not uuid_dir:
            with _lock:
                res["fallidos"].append((nombre, "carpeta padre no creada en WebDAV"))
            prog.archivo_listo()
            return
        blob_path = vault_dir / "d" / (node["id"] + ".gcm")
        if not blob_path.is_file():
            with _lock:
                res["fallidos"].append((nombre, "falta el archivo cifrado local (.gcm)"))
            prog.archivo_listo()
            return

        try:
            nombre_cif = cifrar_nombre(nombre, llaves.siv, uuid_dir)
        except ErrorBoveda as ex:
            with _lock:
                res["fallidos"].append((nombre, str(ex)))
            prog.archivo_listo()
            return

        presentes_dir = _c9r_remotos_int(uuid_dir)
        with _dir_c9r_lock:
            existe_arch = nombre_cif in presentes_dir
        if existe_arch:
            with _lock:
                res["omitidos"].append(nombre)
            prog.archivo_listo()
            return

        id_arch = str(uuid.uuid4())
        prog.poner(f"{pref_lote}enviando sin recifrar", nombre)
        cancelado_int = False
        try:
            if not dav.mkcol(f"d/{id_arch}") or not dav.put_bytes(f"d/{id_arch}/dir.c9r", (id_arch + "\n").encode()):
                dav.borrar(f"d/{id_arch}")
                with _lock:
                    res["fallidos"].append((nombre, "no se pudo crear nodo de archivo" + _detalle(dav)))
                return
            if not dav.put_archivo(f"d/{id_arch}/local.gcm", blob_path, prog):
                dav.borrar(f"d/{id_arch}")
                with _lock:
                    res["fallidos"].append((nombre, "no se pudo subir local.gcm" + _detalle(dav)))
                return
            # Envolver la llave local con llaves.gcm de WebDAV
            meta_payload = json.dumps({
                "format": "MIXCOARA-DIRECTORY-1",
                "vid": local_vid,
                "local_id": str(node["id"]),
                "key": local_key_b64,
                "size": int(node.get("size") or 0),
            }, separators=(",", ":")).encode("utf-8")
            nonce_k = get_random_bytes(GCM_NONCE_SIZE)
            ck = AES.new(llaves.gcm, AES.MODE_GCM, nonce_k)
            ck.update(f"{id_arch}:localkey".encode("utf-8"))
            ct_k, tag_k = ck.encrypt_and_digest(meta_payload)
            if not dav.put_bytes(f"d/{id_arch}/local.key.gcm", nonce_k + ct_k + tag_k):
                dav.borrar(f"d/{id_arch}")
                with _lock:
                    res["fallidos"].append((nombre, "no se pudo guardar local.key.gcm" + _detalle(dav)))
                return
            mtime_val = float(node.get("mtime") or 0.0)
            if mtime_val > 0:
                subir_meta_archivo(dav, llaves, id_arch, mtime_val)
            if not dav.put_bytes(f"d/{uuid_dir}/{nombre_cif}", (id_arch + "\n").encode()):
                dav.borrar(f"d/{id_arch}")
                with _lock:
                    res["fallidos"].append((nombre, "no se pudo registrar el nombre" + _detalle(dav)))
                return
            with _dir_c9r_lock:
                dir_c9r_cache.setdefault(uuid_dir, set()).add(nombre_cif)
            with _lock:
                res["ok"] += 1
        except BaseException as ex:
            if _es_cancelacion(ex, prog):
                cancelado_int = True
                try:
                    dav.borrar(f"d/{id_arch}")
                except Exception:
                    pass
                raise
            with _lock:
                res["fallidos"].append((nombre, f"{type(ex).__name__}: {ex}"))
        finally:
            if not cancelado_int:
                prog.archivo_listo()

    if archivos_nodos:
        total_lotes_int = max(1, (len(archivos_nodos) + LOTE_ARCHIVOS - 1) // LOTE_ARCHIVOS)
        with ThreadPoolExecutor(max_workers=WORKERS_SUBIDA) as ex:
            for off_int in range(0, len(archivos_nodos), LOTE_ARCHIVOS):
                _checar_cancelacion(prog)
                lote_int = archivos_nodos[off_int : off_int + LOTE_ARCHIVOS]
                num_lote_int = (off_int // LOTE_ARCHIVOS) + 1
                pref_int = f"lote {num_lote_int}/{total_lotes_int} · " if total_lotes_int > 1 else ""
                futs = [ex.submit(_integrar_archivo, n, pref_int) for n in lote_int]
                for fut in futs:
                    fut.result()
                futs.clear()
                time.sleep(0.005)

    prog.poner("", "")
    prog.refrescar(True)
    res["bytes"] = prog.bytes_hechos
    res["segundos"] = max(0.001, prog.transcurrido())
    res["vel_media"] = res["bytes"] / res["segundos"]
    reg.info(
        "integrar_boveda_local_fin",
        origen=str(vault_dir),
        carpeta_nube=nombre_raiz,
        ok=res["ok"],
        carpetas=res["carpetas"],
        omitidos=len(res["omitidos"]),
        fallidos=len(res["fallidos"]),
        bytes=res["bytes"],
    )
    return res


# ===========================================================================
# Menú de consola (para probar en la PC antes de pasar a Flet)
# ===========================================================================
def _si_no(pregunta: str, defecto: bool = False) -> bool:
    sufijo = "[S/n]" if defecto else "[s/N]"
    try:
        r = input(f"{pregunta} {sufijo}: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return defecto if not r else r in ("s", "si", "sí", "y", "yes")


def _pedir_frase_nueva() -> str:
    while True:
        f1 = getpass.getpass("Frase nueva (mínimo 12 caracteres): ")
        f2 = getpass.getpass("Repite la frase: ")
        if f1 != f2:
            print("❌ No coinciden.")
        elif len(f1) < 12:
            print("❌ Muy corta.")
        else:
            return f1


def _crear_cliente() -> ClienteWebDAV:
    cargar_env(Path(__file__).resolve().parent / ".env")
    url = os.environ.get("WEBDAV_URL", "").strip()
    usr = os.environ.get("WEBDAV_USER", "").strip()
    pwd = os.environ.get("WEBDAV_PASSWORD", "")
    carpeta = os.environ.get("VAULT_DIR", VAULT_DIR).strip() or VAULT_DIR
    if not (url and usr and pwd):
        print("❌ Faltan WEBDAV_URL, WEBDAV_USER o WEBDAV_PASSWORD en el archivo .env")
        sys.exit(1)
    return ClienteWebDAV(url, usr, pwd, carpeta)


def _desbloquear(dav: ClienteWebDAV) -> Llaves:
    if not boveda_existe(dav):
        print("ℹ Aún no hay bóveda en la nube.")
        if not _si_no("¿Crear una bóveda nueva?", True):
            sys.exit(0)
        frase = _pedir_frase_nueva()
        print("Creando bóveda...")
        llaves, rec = crear_boveda_nube(dav, frase)
        print("\n" + "=" * 62)
        print(" CLAVE DE RECUPERACIÓN (guárdala AHORA en lugar seguro):")
        print(f"\n   {rec}\n")
        print(" Sin la frase y sin esta clave, los datos no se pueden recuperar.")
        print("=" * 62)
        input("Presiona Enter cuando la hayas guardado...")
        return llaves
    for _ in range(3):
        frase = getpass.getpass("Frase de la bóveda (o escribe R para usar la clave de recuperación): ")
        try:
            if frase.strip().upper() == "R":
                rec = input("Clave de recuperación: ")
                return abrir_boveda_nube(dav, recuperacion=rec)
            return abrir_boveda_nube(dav, frase=frase)
        except ErrorBoveda as e:
            print(f"❌ {e}")
    sys.exit(1)


def _resumen_final(res: dict):
    if "segundos_preparacion" in res:
        print(f"   Prep/cifrado : {fmt_tiempo(res['segundos_preparacion'])}")
    print(f"   Tiempo subida: {fmt_tiempo(res['segundos'])}")
    print(f"   Transferido  : {fmt_bytes(res['bytes'])}")
    mbps = res["vel_media"] * 8 / 1_000_000
    print(f"   Velocidad    : {fmt_bytes(res['vel_media'])}/s promedio ({mbps:.1f} Mbps)")


def menu():
    print("=" * 60)
    print(" Mixcoara - Bóveda compartida cifrada sobre WebDAV")
    print("=" * 60)
    dav = _crear_cliente()
    try:
        llaves = _desbloquear(dav)
    except (ErrorBoveda, ErrorRed) as e:
        print(f"❌ {e}")
        return
    print(f"✅ Bóveda abierta (id {llaves.vault_id[:8]}...)")
    barra = BarraConsola()
    prog = Progreso(barra)

    while True:
        print("\n [1] Subir carpeta a la bóveda")
        print(" [2] Restaurar toda la bóveda en una carpeta")
        print(" [3] Cambiar frase")
        print(" [0] Salir")
        op = input("Opción [0]: ").strip() or "0"
        try:
            if op == "1":
                ruta = input("Ruta de la carpeta a subir: ").strip().strip('"')
                if not ruta:
                    continue
                carpeta = Path(ruta).expanduser()
                if not carpeta.is_dir():
                    print(f"❌ No es una carpeta válida: {carpeta}")
                    continue
                resumen = escanear_origen(carpeta, prog)
                barra.terminar()
                print(f"Se subirán {resumen['archivos']} archivos en {resumen['carpetas']} carpetas "
                      f"({fmt_bytes(resumen['bytes'])}). Omitidos (ocultos/enlaces): {resumen['omitidos']}.")
                if not _si_no("¿Continuar?", True):
                    continue
                verificar = _si_no("¿Verificar cada archivo tras subirlo?", True)
                res = subir_carpeta(dav, llaves, carpeta, verificar, prog, resumen)
                barra.terminar()
                print(f"\n📊 Subidos: {res['ok']} | Carpetas: {res['carpetas']} | "
                      f"Verificados: {res['verificados']} | Fallidos: {len(res['fallidos'])}")
                _resumen_final(res)
                for r, e in res["fallidos"][:10]:
                    print(f"   ⚠ {r}: {e}")
            elif op == "2":
                dest = input("Carpeta destino [./restaurado]: ").strip().strip('"') or "./restaurado"
                destino = Path(dest).expanduser()
                if destino.exists() and any(destino.iterdir()):
                    print("⚠ La carpeta destino ya tiene contenido; los archivos con el mismo nombre se reemplazarán.")
                    if not _si_no("¿Continuar?", False):
                        continue
                res = restaurar(dav, llaves, destino, prog)
                barra.terminar()
                print(f"\n📊 Carpetas: {res['dirs']} | Archivos: {res['archivos']} | "
                      f"Errores: {len(res['errores'])}")
                _resumen_final(res)
                for r, e in res["errores"][:10]:
                    print(f"   ⚠ {r}: {e}")
            elif op == "3":
                actual = getpass.getpass("Frase actual: ")
                nueva = _pedir_frase_nueva()
                cambiar_frase_nube(dav, actual, nueva)
                print("✅ Frase cambiada. La clave de recuperación sigue igual.")
            elif op == "0":
                print("👋 Hasta luego.")
                return
        except (ErrorBoveda, ErrorRed) as e:
            barra.terminar()
            print(f"❌ {e}")
        except KeyboardInterrupt:
            barra.terminar()
            print("\n⛔ Operación interrumpida. Lo ya subido queda en la nube; puedes reintentar.")


if __name__ == "__main__":
    menu()
