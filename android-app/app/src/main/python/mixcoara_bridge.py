"""API estable y serializable entre Jetpack Compose y el núcleo de Mixcoara."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import mixcoara_claves as claves
import mixcoara_inbox as inbox
import mixcoara_info as info
import mixcoara_local_vault as local_vault
import mixcoara_menu as menu
import mixcoara_nube as nube
import mixcoara_registro as registro
import mixcoara_reporte as reporte
import mixcoara_reporte_ops as reporte_ops
import mixcoara_seguridad as seguridad

_sesiones: Dict[str, Dict[str, Any]] = {}
_lock = threading.RLock()
_operaciones: Dict[str, "ProgresoOperacion"] = {}
_op_lock = threading.RLock()
_inbox_monitors: Dict[tuple[str, str], inbox.InboxMonitor] = {}
_inbox_lock = threading.RLock()
_session_operation_locks: Dict[str, threading.RLock] = {}


class OperacionCancelada(Exception):
    """Señala que el usuario canceló la tarea en curso."""
    pass


class ProgresoOperacion(nube.Progreso):
    def __init__(self, op_id: str):
        self.cancelado = False
        self.terminado = False
        self.error: Optional[str] = None
        self.resultado: Any = None
        super().__init__()
        self.op_id = op_id
        self.reporte = None
        self._rep_hechos = 0
        self.report_path = ""

    def refrescar(self, forzar: bool = False):
        if self.cancelado:
            raise OperacionCancelada("Operación cancelada por el usuario.")
        super().refrescar(forzar)
        rep = getattr(self, "reporte", None)
        if rep is not None:
            try:
                hechos = int(self.archivos_hechos)
                while self._rep_hechos < hechos:
                    self._rep_hechos += 1
                    rep.item("OK", str(self.actual or ""), "", "", 0, "elemento completado")
            except Exception:
                pass

    def serializar(self) -> Dict[str, Any]:
        return {
            "op_id": self.op_id,
            "fase": self.fase or "",
            "estado": self.estado or "",
            "actual": self.actual or "",
            "fraccion": float(self.fraccion()),
            "archivos_hechos": int(self.archivos_hechos),
            "archivos_total": int(self.archivos_total),
            "carpetas_hechas": int(self.carpetas_hechas),
            "carpetas_total": int(self.carpetas_total),
            "bytes_hechos": int(self.bytes_hechos),
            "bytes_total": int(self.bytes_total),
            "velocidad": float(self.velocidad()),
            "velocidad_media": float(self.velocidad_media()),
            "transcurrido": float(self.transcurrido()),
            "segundos_preparacion": float(self.segundos_preparacion),
            "segundos_subida": float(self.transcurrido_subida()),
            "eta": float(self.eta()) if self.eta() is not None else None,
            "cancelado": bool(self.cancelado),
            "terminado": bool(self.terminado),
            "error": self.error,
            "resultado": self.resultado,
            "report_path": self.report_path,
        }


def _respuesta(ok: bool, code: str, message: str = "", data: Any = None) -> str:
    return json.dumps(
        {"ok": ok, "code": code, "message": message, "data": data},
        ensure_ascii=False,
    )


def _configurar_rutas(private_dir: str, download_dir: str) -> None:
    os.environ["MIXCOARA_PRIVATE_DIR"] = private_dir
    os.environ["MIXCOARA_DOWNLOAD_DIR"] = download_dir
    Path(private_dir).mkdir(parents=True, exist_ok=True)
    (Path(download_dir) / "Mixcoara").mkdir(parents=True, exist_ok=True)


def _cliente(config_json: str) -> nube.ClienteWebDAV:
    config = json.loads(config_json)
    return menu.ClienteWebDAVRobusto(
        str(config["url"]).strip(),
        str(config["usuario"]).strip(),
        str(config["password"]),
        str(config.get("carpeta") or "Mixcoara").strip(),
    )


def _sesion(session_id: str) -> Dict[str, Any]:
    with _lock:
        sesion = _sesiones.get(session_id)
    if sesion is None:
        raise claves.ErrorBoveda("La sesión expiró. Desbloquea nuevamente la bóveda.")
    return sesion


def _serializar_operacion(session_id: str, operation):
    with _lock:
        lock = _session_operation_locks.setdefault(session_id, threading.RLock())
    with lock:
        return operation()


def _validar_acceso(dav: nube.ClienteWebDAV) -> None:
    """Distingue una carpeta aún inexistente de autenticación rechazada."""
    respuesta = dav._abrir(
        "PROPFIND",
        "",
        data=b"",
        headers={"Depth": "0"},
        timeout=30,
    )
    try:
        codigo = respuesta.status_code
        if codigo in (401, 403):
            raise nube.ErrorRed(
                f"El servidor rechazó el usuario o la contraseña (HTTP {codigo})."
            )
        if codigo not in (200, 207, 404):
            raise nube.ErrorRed(
                f"El servidor WebDAV respondió HTTP {codigo} "
                f"{getattr(respuesta, 'reason', '') or ''}".strip()
            )
    finally:
        respuesta.close()


def self_test(private_dir: str, download_dir: str) -> str:
    """Prueba AES-GCM, AES-SIV, scrypt/HKDF y un archivo con formato local."""
    try:
        # El diagnóstico no necesita escribir en Descargas. Así puede ejecutarse
        # antes de que el usuario decida entre Local y WebDAV o autorice archivos.
        os.environ["MIXCOARA_PRIVATE_DIR"] = private_dir
        os.environ["MIXCOARA_DOWNLOAD_DIR"] = download_dir
        Path(private_dir).mkdir(parents=True, exist_ok=True)
        arch, llaves, recuperacion = claves.crear_boveda(
            "frase de compatibilidad mixcoara"
        )
        abiertas = claves.abrir_con_frase(arch, "frase de compatibilidad mixcoara")
        if abiertas.gcm != llaves.gcm or abiertas.siv != llaves.siv:
            raise RuntimeError("Las subclaves derivadas no coinciden.")
        if claves.abrir_con_recuperacion(arch, recuperacion).gcm != llaves.gcm:
            raise RuntimeError("La recuperación no produce la misma llave.")

        nombre = "Prueba áéíóú.txt"
        cifrado = nube.cifrar_nombre(nombre, llaves.siv, llaves.root_uuid)
        if nube.descifrar_nombre(cifrado, llaves.siv, llaves.root_uuid) != nombre:
            raise RuntimeError("AES-SIV no recuperó el nombre.")

        with tempfile.TemporaryDirectory(dir=private_dir) as temporal:
            base = Path(temporal)
            origen = base / nombre
            cifrado_local = base / "prueba.mixcoara"
            restaurado = base / "restaurado.txt"
            contenido = (b"Mixcoara Android compatibility test.\n" * 4096)
            origen.write_bytes(contenido)
            nube.cifrar_archivo_local(origen, llaves.gcm, cifrado_local)
            nube.descifrar_archivo_local(cifrado_local, llaves.gcm, restaurado)
            if restaurado.read_bytes() != contenido:
                raise RuntimeError("El contenido restaurado no coincide.")

        return _respuesta(
            True,
            "crypto_self_test_ok",
            data={
                "aes_gcm": True,
                "aes_siv": True,
                "scrypt_hkdf": True,
                "local_format": True,
            },
        )
    except Exception as ex:
        registro.error("self_test_fallo", exc=ex)
        return _respuesta(False, "crypto_self_test_failed", f"{type(ex).__name__}: {ex}")


def comprobar_boveda(
    config_json: str, private_dir: str, download_dir: str
) -> str:
    try:
        _configurar_rutas(private_dir, download_dir)
        dav = _cliente(config_json)
        _validar_acceso(dav)
        existe = nube.boveda_existe(dav)
        registro.info("webdav_comprobar_ok", carpeta=dav.carpeta, existe=existe)
        return _respuesta(
            True,
            "vault_found" if existe else "vault_missing",
            data={"exists": existe},
        )
    except Exception as ex:
        registro.error("webdav_comprobar_fallo", exc=ex)
        return _respuesta(False, "connection_failed", str(ex))


def abrir_boveda(
    config_json: str,
    frase: str,
    private_dir: str,
    download_dir: str,
) -> str:
    try:
        _configurar_rutas(private_dir, download_dir)
        dav = _cliente(config_json)
        _validar_acceso(dav)
        llaves = nube.abrir_boveda_nube(dav, frase=frase)
        session_id = str(uuid.uuid4())
        with _lock:
            _sesiones.clear()
            _sesiones[session_id] = {"dav": dav, "llaves": llaves}
        registro.info("webdav_abrir_ok", carpeta=dav.carpeta)
        return _respuesta(True, "vault_opened", data={"session_id": session_id})
    except Exception as ex:
        registro.error("webdav_abrir_fallo", exc=ex)
        return _respuesta(False, "unlock_failed", str(ex))


def crear_boveda(
    config_json: str,
    frase: str,
    private_dir: str,
    download_dir: str,
) -> str:
    try:
        _configurar_rutas(private_dir, download_dir)
        dav = _cliente(config_json)
        _validar_acceso(dav)
        llaves, recuperacion = nube.crear_boveda_nube(dav, frase)
        session_id = str(uuid.uuid4())
        with _lock:
            _sesiones.clear()
            _sesiones[session_id] = {"dav": dav, "llaves": llaves}
        registro.info("webdav_crear_ok", carpeta=dav.carpeta)
        return _respuesta(
            True,
            "vault_created",
            data={
                "session_id": session_id,
                "recovery_key": recuperacion,
            },
        )
    except Exception as ex:
        registro.error("webdav_crear_fallo", exc=ex)
        return _respuesta(False, "create_failed", str(ex))


def listar(session_id: str, directory_id: str = "") -> str:
    try:
        sesion = _sesion(session_id)
        llaves = sesion["llaves"]
        directory_id = directory_id or llaves.root_uuid
        entradas, errores = menu.listar_carpeta(
            sesion["dav"], llaves, directory_id
        )
        data = {
            "directory_id": directory_id,
            "entries": [
                {
                    "name": entrada.nombre,
                    "is_directory": entrada.es_dir,
                    "id": entrada.uuid,
                    "size": entrada.tamano,
                    "parent_id": entrada.padre,
                    "mtime": float(getattr(entrada, "mtime", 0.0) or 0.0),
                }
                for entrada in entradas
            ],
            "errors": [{"item": item, "message": error} for item, error in errores],
        }
        return _respuesta(True, "directory_listed", data=data)
    except Exception as ex:
        registro.error("webdav_listar_fallo", exc=ex, directory_id=directory_id)
        return _respuesta(False, "list_failed", str(ex))


def cerrar_sesion(session_id: str) -> str:
    stopped = json.loads(detener_monitor_entrada("cloud", session_id))
    if not stopped.get("ok"):
        return _respuesta(False, str(stopped.get("code") or "inbox_monitor_busy"), str(stopped.get("message") or "El monitor sigue ocupado."))
    with _lock:
        _sesiones.pop(session_id, None)
        _session_operation_locks.pop(session_id, None)
    return _respuesta(True, "session_closed")


def cerrar_boveda_local(session_id: str) -> str:
    stopped = json.loads(detener_monitor_entrada("local", session_id))
    if not stopped.get("ok"):
        return _respuesta(False, str(stopped.get("code") or "inbox_monitor_busy"), str(stopped.get("message") or "El monitor sigue ocupado."))
    try:
        local_vault.close(session_id)
        return _respuesta(True, "session_closed")
    except Exception as ex:
        registro.error("local_vault_close_fallo", exc=ex)
        return _respuesta(False, "session_close_failed", str(ex))


def _importar_elemento_entrada(mode: str, session_id: str, path: Path) -> bool:
    is_directory = path.is_dir()
    if mode == "local":
        started = local_vault.start(
            session_id,
            "import",
            source=str(path),
            parent="",
            delete_source=False,
        )
        operation_id = str(started["operation"])
        try:
            while True:
                progress = local_vault.poll(operation_id)
                if progress.get("finished"):
                    if progress.get("error"):
                        raise claves.ErrorBoveda(str(progress["error"]))
                    result = progress.get("result") or {}
                    imported = int(result.get("files", 0)) > 0 or is_directory
                    return imported and not result.get("skipped")
                time.sleep(0.1)
        finally:
            local_vault.forget(operation_id)

    session = _sesion(session_id)
    operation_id = str(uuid.uuid4())
    start_upload = subir_carpeta if is_directory else subir_archivo
    started = json.loads(
        start_upload(
            session_id,
            str(path),
            True,
            session["llaves"].root_uuid,
            operation_id,
            delete_source=False,
        )
    )
    if not started.get("ok"):
        raise claves.ErrorBoveda(str(started.get("message") or "No se pudo iniciar la subida."))
    while True:
        progress = json.loads(obtener_progreso(operation_id))
        if not progress.get("ok"):
            raise claves.ErrorBoveda(str(progress.get("message") or "No se pudo leer el progreso."))
        data = progress.get("data") or {}
        if data.get("terminado"):
            with _op_lock:
                _operaciones.pop(operation_id, None)
            if data.get("error"):
                raise claves.ErrorBoveda(str(data["error"]))
            result = data.get("resultado") or {}
            imported = int(result.get("ok", 0)) > 0 or (
                is_directory and int(result.get("carpetas", 0)) > 0
            )
            return imported and not result.get("fallidos") and not result.get("omitidos")
        time.sleep(0.1)


def iniciar_monitor_entrada(mode: str, session_id: str, download_dir: str) -> str:
    if mode not in ("local", "cloud"):
        return _respuesta(False, "invalid_inbox_mode", "El destino de la carpeta de entrada no es válido.")
    try:
        if mode == "local":
            local_vault.get_session_info(session_id)
        else:
            _sesion(session_id)
        path = inbox.inbox_directory(download_dir, mode)
        key = (mode, session_id)
        with _inbox_lock:
            current = _inbox_monitors.get(key)
            if current is not None:
                return _respuesta(True, "inbox_monitor_started", data={"path": str(path)})

            def on_error(source: Path, error: Exception) -> None:
                registro.error("inbox_import_fallo", exc=error, archivo=str(source), destino=mode)

            monitor = inbox.InboxMonitor(
                path,
                lambda source: _importar_elemento_entrada(mode, session_id, source),
                on_error=on_error,
            )
            _inbox_monitors[key] = monitor
            monitor.start()
        registro.info("inbox_monitor_iniciado", destino=mode, carpeta=str(path))
        return _respuesta(True, "inbox_monitor_started", data={"path": str(path)})
    except Exception as ex:
        registro.error("inbox_monitor_inicio_fallo", exc=ex, destino=mode)
        return _respuesta(False, "inbox_monitor_start_failed", str(ex))


def detener_monitor_entrada(
    mode: str, session_id: str, timeout: Optional[float] = None
) -> str:
    key = (mode, session_id)
    with _inbox_lock:
        monitor = _inbox_monitors.get(key)
    if monitor is None:
        return _respuesta(True, "inbox_monitor_stopped")
    stopped = monitor.stop(timeout)
    if stopped:
        with _inbox_lock:
            if _inbox_monitors.get(key) is monitor:
                _inbox_monitors.pop(key, None)
        registro.info("inbox_monitor_detenido", destino=mode)
        return _respuesta(True, "inbox_monitor_stopped")
    return _respuesta(False, "inbox_monitor_busy", "Espera a que termine el cifrado o la subida para detener la vigilancia.")


def _ejecutar_en_fondo(op_id: str, tarea, tipo_reporte: str = "", boveda: str = "", destino: str = ""):
    prog = ProgresoOperacion(op_id)
    if tipo_reporte:
        try:
            prog.reporte = reporte_ops.OperationReport(tipo_reporte, "webdav", op_id, boveda=boveda, destino=destino)
            prog.report_path = str(prog.reporte.path or "")
        except Exception:
            prog.reporte = None
    op_tmp_dir = nube.directorio_temporal() / f"op_{op_id}"
    op_tmp_dir.mkdir(parents=True, exist_ok=True)
    with _op_lock:
        _operaciones[op_id] = prog

    def ejecutor():
        try:
            res = tarea(prog, op_tmp_dir)
            prog.resultado = res
        except OperacionCancelada:
            prog.cancelado = True
            prog.error = "Operación cancelada."
        except Exception as ex:
            prog.error = f"{type(ex).__name__}: {ex}"
            registro.error("operacion_fondo_fallo", op_id=op_id, exc=ex)
        finally:
            if prog.reporte is not None:
                try:
                    if prog.error and not prog.cancelado:
                        prog.reporte.item("ERROR", str(prog.actual or ""), "", "", 0, prog.error)
                    prog.reporte.cerrar(
                        "CANCELADO" if prog.cancelado else ("ERROR" if prog.error else "COMPLETADO"),
                        prog.error or "",
                    )
                except Exception:
                    pass
            cancelado_previo = prog.cancelado
            try:
                prog.cancelado = False
                prog.fase = "Limpieza de temporales"
                prog.estado = "limpiando"
                prog.actual = op_tmp_dir.name
                prog.refrescar(True)
                shutil.rmtree(op_tmp_dir, ignore_errors=True)
            finally:
                prog.cancelado = cancelado_previo
            prog.terminado = True
            cancelado_final = prog.cancelado
            prog.cancelado = False
            try:
                prog.refrescar(True)
            finally:
                prog.cancelado = cancelado_final

    hilo = threading.Thread(target=ejecutor, name=f"MixcoaraOp-{op_id[:8]}", daemon=True)
    hilo.start()
    return _respuesta(True, "operation_started", data={"op_id": op_id})


def obtener_progreso(op_id: str) -> str:
    with _op_lock:
        prog = _operaciones.get(op_id)
    if prog is None:
        return _respuesta(False, "not_found", "No existe la operación solicitada.")
    return _respuesta(True, "progress_update", data=prog.serializar())


def cancelar_operacion(op_id: str) -> str:
    with _op_lock:
        prog = _operaciones.get(op_id)
    if prog is not None:
        prog.cancelado = True
    return _respuesta(True, "cancellation_requested")


def comprobar_existentes_subida(session_id: str, local_paths_json: str, target_dir_id: str = "") -> str:
    try:
        sesion = _sesion(session_id)
        dav = sesion["dav"]
        llaves = sesion["llaves"]
        rutas = [Path(p) for p in json.loads(local_paths_json)]
        uuid_dir = target_dir_id if target_dir_id else llaves.root_uuid
        data = nube.comprobar_existentes_subida(dav, llaves, rutas, uuid_dir=uuid_dir)
        return _respuesta(True, "upload_check_ok", data=data)
    except Exception as ex:
        registro.error("webdav_comprobar_subida_fallo", exc=ex)
        return _respuesta(False, "upload_check_failed", str(ex))


def iniciar_comprobacion_subida(
    session_id: str, local_paths_json: str, target_dir_id: str = "", op_id: str = ""
) -> str:
    """Ejecuta el mapeo y revisión de existentes en segundo plano con progreso y cancelación."""
    try:
        sesion = _sesion(session_id)
        dav = sesion["dav"]
        llaves = sesion["llaves"]
        rutas = [Path(p) for p in json.loads(local_paths_json)]
        uuid_dir = target_dir_id if target_dir_id else llaves.root_uuid
        oid = op_id or str(uuid.uuid4())

        def tarea(prog, _op_tmp_dir: Path):
            return nube.comprobar_existentes_subida(
                dav, llaves, rutas, uuid_dir=uuid_dir, prog=prog
            )

        return _ejecutar_en_fondo(oid, tarea)
    except Exception as ex:
        registro.error("webdav_iniciar_comprobacion_subida_fallo", exc=ex)
        return _respuesta(False, "upload_check_failed", str(ex))


def subir_archivo(session_id: str, local_path: str, verify: bool, target_dir_id: str, op_id: str, delete_source: bool = False, delete_skipped: bool = False) -> str:
    sesion = _sesion(session_id)
    dav = sesion["dav"]
    llaves = sesion["llaves"]
    ruta = Path(local_path)
    uuid_dir = target_dir_id if target_dir_id else llaves.root_uuid

    def tarea(prog, op_tmp_dir: Path):
        return _serializar_operacion(
            session_id,
            lambda: nube.subir_archivo(
                dav, llaves, ruta, verificar=verify, prog=prog, uuid_dir=uuid_dir,
                tmp_dir=op_tmp_dir, eliminar_origen=bool(delete_source),
                eliminar_omitidos=bool(delete_skipped),
            ),
        )

    return _ejecutar_en_fondo(op_id, tarea, "importacion", "WebDAV", str(ruta.name))


def subir_archivos(session_id: str, local_paths_json: str, verify: bool, target_dir_id: str, op_id: str, delete_source: bool = False, delete_skipped: bool = False) -> str:
    sesion = _sesion(session_id)
    dav = sesion["dav"]
    llaves = sesion["llaves"]
    rutas = [Path(p) for p in json.loads(local_paths_json)]
    uuid_dir = target_dir_id if target_dir_id else llaves.root_uuid

    def tarea(prog, op_tmp_dir: Path):
        return _serializar_operacion(
            session_id,
            lambda: nube.subir_archivos(
                dav, llaves, rutas, verificar=verify, prog=prog, uuid_dir=uuid_dir,
                tmp_dir=op_tmp_dir, eliminar_origen=bool(delete_source),
                eliminar_omitidos=bool(delete_skipped),
            ),
        )

    return _ejecutar_en_fondo(op_id, tarea, "importacion", "WebDAV", f"{len(rutas)} elemento(s)")


def subir_carpeta(session_id: str, local_path: str, verify: bool, target_dir_id: str, op_id: str, delete_source: bool = False, delete_skipped: bool = False) -> str:
    sesion = _sesion(session_id)
    dav = sesion["dav"]
    llaves = sesion["llaves"]
    carpeta = Path(local_path)
    uuid_dir = target_dir_id if target_dir_id else llaves.root_uuid

    def tarea(prog, op_tmp_dir: Path):
        return _serializar_operacion(
            session_id,
            lambda: nube.subir_carpeta(
                dav, llaves, carpeta, verificar=verify, prog=prog, uuid_dir=uuid_dir,
                tmp_dir=op_tmp_dir, eliminar_origen=bool(delete_source),
                eliminar_omitidos=bool(delete_skipped),
            ),
        )

    return _ejecutar_en_fondo(op_id, tarea, "importacion", "WebDAV", str(carpeta.name))


def subir_boveda_local_raw(
    config_json: str,
    local_vault_path: str,
    remote_folder: str,
    private_dir: str,
    download_dir: str,
    op_id: str,
) -> str:
    try:
        _configurar_rutas(private_dir, download_dir)
        cfg = json.loads(config_json)
        carpeta_remota = (remote_folder or Path(local_vault_path).name or "BovedaLocal").strip()
        cfg["carpeta"] = carpeta_remota
        dav = _cliente(json.dumps(cfg, ensure_ascii=False))
        _validar_acceso(dav)
        ruta = Path(local_vault_path)

        def tarea(prog, _op_tmp_dir: Path):
            return nube.subir_boveda_local_raw(dav, ruta, prog=prog)

        return _ejecutar_en_fondo(op_id, tarea, "importacion", "WebDAV (Directo)", carpeta_remota)
    except Exception as ex:
        registro.error("subir_boveda_local_raw_fallo", exc=ex)
        return _respuesta(False, "raw_upload_failed", str(ex))


def integrar_boveda_local(
    cloud_session_id: str,
    local_session_id: str,
    target_dir_id: str,
    root_folder_name: str,
    op_id: str,
) -> str:
    try:
        sesion = _sesion(cloud_session_id)
        dav = sesion["dav"]
        llaves = sesion["llaves"]
        local_path, local_key, local_vid, nodes = local_vault.get_session_info(local_session_id)
        uuid_dir = target_dir_id if target_dir_id else llaves.root_uuid
        nombre = (root_folder_name or local_path.name or "BovedaLocal").strip()

        def tarea(prog, _op_tmp_dir: Path):
            return nube.integrar_boveda_local_en_nube(
                dav,
                llaves,
                local_path,
                local_key,
                local_vid,
                nodes,
                target_dir_id=uuid_dir,
                root_folder_name=nombre,
                prog=prog,
            )

        return _ejecutar_en_fondo(op_id, tarea, "importacion", "WebDAV (Integrar Local)", nombre)
    except Exception as ex:
        registro.error("integrar_boveda_local_fallo", exc=ex)
        return _respuesta(False, "integrate_local_failed", str(ex))


def descargar_seleccion(session_id: str, entries_json: str, output_dir: str, op_id: str) -> str:
    sesion = _sesion(session_id)
    dav = sesion["dav"]
    llaves = sesion["llaves"]
    datos = json.loads(entries_json)
    entradas = [
        menu.Entrada(
            nombre=d["name"],
            es_dir=bool(d["is_directory"]),
            uuid=d["id"],
            tamano=int(d.get("size") or 0),
            padre=d.get("parent_id") or llaves.root_uuid,
        )
        for d in datos
    ]
    destino = Path(output_dir) if output_dir else (nube.directorio_mixcoara() / "Descifrados")

    def tarea(prog, op_tmp_dir: Path):
        return menu.descargar_entradas(dav, llaves, entradas, destino, prog=prog, tmp_dir=op_tmp_dir)

    return _ejecutar_en_fondo(op_id, tarea, "exportacion", "WebDAV", str(destino))


def descargar_todo(session_id: str, output_dir: str, op_id: str) -> str:
    sesion = _sesion(session_id)
    dav = sesion["dav"]
    llaves = sesion["llaves"]
    destino = Path(output_dir) if output_dir else (nube.directorio_mixcoara() / "Descifrados")

    def tarea(prog, op_tmp_dir: Path):
        return menu.descargar_todo(dav, llaves, destino, prog=prog, tmp_dir=op_tmp_dir)

    return _ejecutar_en_fondo(op_id, tarea, "exportacion", "WebDAV", str(destino))


def borrar_seleccion(session_id: str, entries_json: str) -> str:
    try:
        sesion = _sesion(session_id)
        dav = sesion["dav"]
        llaves = sesion["llaves"]
        fallidos = []
        for d in json.loads(entries_json):
            entrada = menu.Entrada(
                nombre=d["name"],
                es_dir=bool(d["is_directory"]),
                uuid=d["id"],
                tamano=int(d.get("size") or 0),
                padre=d.get("parent_id") or llaves.root_uuid,
            )
            motivo = _serializar_operacion(
                session_id, lambda: menu.borrar_entrada(dav, llaves, entrada)
            )
            if motivo:
                fallidos.append({"item": entrada.nombre, "message": motivo})
        if fallidos:
            registro.aviso("webdav_borrar_parcial", fallidos=len(fallidos))
            return _respuesta(False, "delete_partial", "Algunos elementos no se borraron.", data={"errors": fallidos})
        registro.info("webdav_borrar_ok")
        return _respuesta(True, "delete_done", data={"errors": []})
    except Exception as ex:
        registro.error("webdav_borrar_fallo", exc=ex)
        return _respuesta(False, "delete_failed", str(ex))


def crear_carpeta(session_id: str, parent_dir_id: str, name: str) -> str:
    try:
        sesion = _sesion(session_id)
        dav = sesion["dav"]
        llaves = sesion["llaves"]
        uuid_padre = parent_dir_id or llaves.root_uuid
        nuevo_id = _serializar_operacion(
            session_id, lambda: menu.crear_carpeta(dav, llaves, uuid_padre, name)
        )
        return _respuesta(True, "folder_created", data={"id": nuevo_id, "name": name.strip()})
    except Exception as ex:
        registro.error("webdav_mkdir_fallo", exc=ex, nombre=name)
        return _respuesta(False, "mkdir_failed", str(ex))


def renombrar_entrada(session_id: str, entry_json: str, new_name: str) -> str:
    try:
        sesion = _sesion(session_id)
        dav = sesion["dav"]
        llaves = sesion["llaves"]
        d = json.loads(entry_json)
        entrada = menu.Entrada(
            nombre=d["name"],
            es_dir=bool(d["is_directory"]),
            uuid=d["id"],
            tamano=int(d.get("size") or 0),
            padre=d.get("parent_id") or llaves.root_uuid,
        )
        _serializar_operacion(
            session_id, lambda: menu.renombrar_entrada(dav, llaves, entrada, new_name)
        )
        return _respuesta(True, "entry_renamed", data={"id": entrada.uuid, "name": new_name.strip()})
    except Exception as ex:
        registro.error("webdav_rename_fallo", exc=ex, nuevo_nombre=new_name)
        return _respuesta(False, "rename_failed", str(ex))


def mover_entradas(session_id: str, entries_json: str, target_dir_id: str) -> str:
    try:
        sesion = _sesion(session_id)
        dav = sesion["dav"]
        llaves = sesion["llaves"]
        destino = target_dir_id or llaves.root_uuid
        fallidos = []
        movidos = 0
        for d in json.loads(entries_json):
            entrada = menu.Entrada(
                nombre=d["name"],
                es_dir=bool(d["is_directory"]),
                uuid=d["id"],
                tamano=int(d.get("size") or 0),
                padre=d.get("parent_id") or llaves.root_uuid,
            )
            motivo = _serializar_operacion(
                session_id, lambda: menu.mover_entrada(dav, llaves, entrada, destino)
            )
            if motivo:
                fallidos.append({"item": entrada.nombre, "message": motivo})
            else:
                movidos += 1
        if fallidos:
            return _respuesta(False, "move_partial", "Algunos elementos no se pudieron mover.", data={"errors": fallidos, "moved": movidos})
        return _respuesta(True, "move_done", data={"moved": movidos, "errors": []})
    except Exception as ex:
        registro.error("webdav_move_fallo", exc=ex, destino=target_dir_id)
        return _respuesta(False, "move_failed", str(ex))


def listar_carpetas(session_id: str) -> str:
    try:
        sesion = _sesion(session_id)
        dirs = menu.listar_todas_carpetas(sesion["dav"], sesion["llaves"])
        return _respuesta(True, "dirs_listed", data={"dirs": dirs})
    except Exception as ex:
        registro.error("webdav_list_dirs_fallo", exc=ex)
        return _respuesta(False, "list_dirs_failed", str(ex))


def cifrar_local(session_id: str, source_path: str, target_path: str, op_id: str) -> str:
    sesion = _sesion(session_id)
    llaves = sesion["llaves"]
    origen = Path(source_path)
    if not target_path:
        destino_dir = nube.directorio_mixcoara() / "BovedaLocal"
        destino = destino_dir / f"{origen.name}.mixcoara"
    else:
        destino = Path(target_path)

    def tarea(prog, _op_tmp_dir: Path):
        prog.iniciar("Cifrando archivo local", 1, 0, origen.stat().st_size)
        prog.poner("cifrando", origen.name)
        resultado = nube.cifrar_archivo_local(origen, llaves.gcm, destino)
        prog.archivo_listo()
        return {"destino": str(resultado), "bytes": destino.stat().st_size}

    return _ejecutar_en_fondo(op_id, tarea)


def descifrar_local(session_id: str, source_path: str, target_path: str, op_id: str) -> str:
    sesion = _sesion(session_id)
    llaves = sesion["llaves"]
    origen = Path(source_path)
    if not target_path:
        destino_dir = nube.directorio_mixcoara() / "Descifrados"
        nombre = origen.name
        if nombre.endswith(".mixcoara"):
            nombre = nombre[:-9]
        else:
            nombre = f"{nombre}.descifrado"
        destino = destino_dir / nombre
    else:
        destino = Path(target_path)

    def tarea(prog, _op_tmp_dir: Path):
        prog.iniciar("Descifrando archivo local", 1, 0, origen.stat().st_size)
        prog.poner("descifrando", origen.name)
        resultado = nube.descifrar_archivo_local(origen, llaves.gcm, destino)
        prog.archivo_listo()
        return {"destino": str(resultado), "bytes": destino.stat().st_size}

    return _ejecutar_en_fondo(op_id, tarea)


def cambiar_frase(session_id: str, frase_actual: str, frase_nueva: str) -> str:
    try:
        sesion = _sesion(session_id)
        dav = sesion["dav"]
        seguridad.cambiar_frase_segura(dav, frase_actual, frase_nueva)
        registro.info("webdav_cambiar_frase_ok")
        return _respuesta(True, "passphrase_changed", "Frase cambiada exitosamente.")
    except Exception as ex:
        registro.error("webdav_cambiar_frase_fallo", exc=ex)
        return _respuesta(False, "change_passphrase_failed", f"{type(ex).__name__}: {ex}")


def regenerar_clave_recuperacion(session_id: str, frase_actual: str) -> str:
    try:
        sesion = _sesion(session_id)
        dav = sesion["dav"]
        nueva_clave = seguridad.regenerar_clave_recuperacion_nube(dav, frase_actual)
        registro.info("webdav_regenerar_recuperacion_ok")
        return _respuesta(True, "recovery_key_regenerated", data={"recovery_key": nueva_clave})
    except Exception as ex:
        registro.error("webdav_regenerar_recuperacion_fallo", exc=ex)
        return _respuesta(False, "regenerate_key_failed", f"{type(ex).__name__}: {ex}")


def mover_boveda_nube(session_id: str, new_folder: str) -> str:
    try:
        sesion = _sesion(session_id)
        dav = sesion["dav"]
        nueva = nube.mover_boveda_nube(dav, new_folder)
        registro.info("webdav_mover_boveda_ok", nueva_carpeta=nueva)
        return _respuesta(
            True,
            "vault_moved",
            f"Directorio de la bóveda cambiado a «{nueva}» sin volver a cifrar.",
            data={"folder": nueva},
        )
    except Exception as ex:
        registro.error("webdav_mover_boveda_fallo", exc=ex, destino=new_folder)
        return _respuesta(False, "move_vault_failed", str(ex))


def leer_registro(max_lineas: int = 250) -> str:
    try:
        texto = registro.leer(max_lineas)
        return _respuesta(True, "logs_read", data={"log_text": texto})
    except Exception as ex:
        return _respuesta(False, "read_logs_failed", str(ex))


def limpiar_registro() -> str:
    try:
        registro.limpiar()
        return _respuesta(True, "logs_cleared")
    except Exception as ex:
        return _respuesta(False, "clear_logs_failed", str(ex))


def exportar_registro() -> str:
    try:
        salida = registro.exportar(getattr(info, "VERSION", "2.0.0"))
        return _respuesta(True, "logs_exported", data={"export_path": str(salida)})
    except Exception as ex:
        registro.error("exportar_registro_fallo", exc=ex)
        return _respuesta(False, "export_logs_failed", str(ex))


def exportar_reporte_boveda(session_id: str) -> str:
    """Genera el reporte .txt de la bóveda y devuelve la ruta del archivo.

    Formatos disponibles:
      * "arbol"      → árbol visual + tabla UUID (por defecto).
      * "tabla"      → solo tabla UUID\tTIPO\tTAMAÑO\tRUTA.
      * "solo_rutas" → solo una ruta por línea.
    """
    try:
        sesion = _sesion(session_id)
        dav = sesion["dav"]
        llaves = sesion["llaves"]
        salida = reporte.volcar_reporte_completo(dav, llaves, formato="arbol")
        registro.info("webdav_reporte_ok", archivo=str(salida))
        return _respuesta(
            True, "report_exported",
            data={
                "export_path": str(salida),
                "format": "arbol",
                "entries": 1,  # el conteo real está en el archivo
            },
        )
    except Exception as ex:
        registro.error("webdav_reporte_fallo", exc=ex)
        return _respuesta(False, "export_report_failed", f"{type(ex).__name__}: {ex}")
