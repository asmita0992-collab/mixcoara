"""Adaptador directo hacia el núcleo Python de Mixcoara."""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import paths
from .secure_store import VaultConfig

# Asegura rutas y entorno antes de importar el motor compartido
paths.ensure_core_on_path()
os.environ["MIXCOARA_PRIVATE_DIR"] = str(paths.private_dir())
os.environ["MIXCOARA_DOWNLOAD_DIR"] = str(paths.download_dir())

import mixcoara_bridge as bridge  # noqa: E402
import mixcoara_info as info  # noqa: E402
import mixcoara_local_vault as local_vault  # noqa: E402
import mixcoara_nube as nube  # noqa: E402
import mixcoara_registro as registro  # noqa: E402

APP_VERSION: str = getattr(info, "VERSION", "3.0.0")
_CHANGELOG_HEADER_RE = re.compile(r"^\[\s*([^|\]]+?)\s*\|\s*([^\]]*?)\s*\]$")


@dataclass
class BridgeResponse:
    ok: bool
    code: str
    message: str
    data: Any


@dataclass
class ChangelogEntry:
    version: str
    date: str
    changes: List[str]


def _parse_bridge(raw_json: str) -> BridgeResponse:
    parsed = json.loads(raw_json)
    return BridgeResponse(
        ok=bool(parsed.get("ok")),
        code=str(parsed.get("code", "")),
        message=str(parsed.get("message", "")),
        data=parsed.get("data"),
    )


def _private_str() -> str:
    return str(paths.private_dir())


def _download_str() -> str:
    return str(paths.download_dir())


def new_op_id() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------------------
# Motor WebDAV (mixcoara_bridge)
# ---------------------------------------------------------------------------
def self_test() -> BridgeResponse:
    return _parse_bridge(bridge.self_test(_private_str(), _download_str()))


def cleanup_temp_files() -> Tuple[int, int]:
    return nube.limpiar_temporales()


def check_vault(cfg: VaultConfig) -> BridgeResponse:
    return _parse_bridge(
        bridge.comprobar_boveda(cfg.to_bridge_json(), _private_str(), _download_str())
    )


def open_vault(cfg: VaultConfig, passphrase: str) -> BridgeResponse:
    return _parse_bridge(
        bridge.abrir_boveda(
            cfg.to_bridge_json(), passphrase, _private_str(), _download_str()
        )
    )


def create_vault(cfg: VaultConfig, passphrase: str) -> BridgeResponse:
    return _parse_bridge(
        bridge.crear_boveda(
            cfg.to_bridge_json(), passphrase, _private_str(), _download_str()
        )
    )


def close_session(session_id: str) -> BridgeResponse:
    return _parse_bridge(bridge.cerrar_sesion(session_id))


def close_local_session(session_id: str) -> BridgeResponse:
    return _parse_bridge(bridge.cerrar_boveda_local(session_id))


def start_inbox_monitor(mode: str, session_id: str) -> BridgeResponse:
    return _parse_bridge(
        bridge.iniciar_monitor_entrada(mode, session_id, _download_str())
    )

def list_directory(session_id: str, directory_id: str = "") -> BridgeResponse:
    return _parse_bridge(bridge.listar(session_id, directory_id))


def log_info(event: str, **datos: Any) -> None:
    registro.info(event, **datos)


def log_error(event: str, exc: Optional[BaseException] = None, **datos: Any) -> None:
    registro.error(event, exc=exc, **datos)


def check_upload_existing(
    session_id: str,
    local_paths: List[str],
    target_dir_id: str = "",
) -> BridgeResponse:
    return _parse_bridge(
        bridge.comprobar_existentes_subida(
            session_id,
            json.dumps(local_paths, ensure_ascii=False),
            target_dir_id,
        )
    )


def start_check_upload_existing(
    session_id: str,
    local_paths: List[str],
    target_dir_id: str = "",
    op_id: str = "",
) -> BridgeResponse:
    return _parse_bridge(
        bridge.iniciar_comprobacion_subida(
            session_id,
            json.dumps(local_paths, ensure_ascii=False),
            target_dir_id,
            op_id or new_op_id(),
        )
    )


def upload_file(
    session_id: str,
    local_path: str,
    verify: bool,
    target_dir_id: str,
    op_id: str,
    delete_source: bool = False,
    delete_skipped: bool = False,
) -> BridgeResponse:
    return _parse_bridge(
        bridge.subir_archivo(
            session_id, local_path, verify, target_dir_id, op_id, delete_source, delete_skipped
        )
    )


def upload_files(
    session_id: str,
    local_paths: List[str],
    verify: bool,
    target_dir_id: str,
    op_id: str,
    delete_source: bool = False,
    delete_skipped: bool = False,
) -> BridgeResponse:
    return _parse_bridge(
        bridge.subir_archivos(
            session_id,
            json.dumps(local_paths, ensure_ascii=False),
            verify,
            target_dir_id,
            op_id,
            delete_source,
            delete_skipped,
        )
    )


def upload_folder(
    session_id: str,
    local_path: str,
    verify: bool,
    target_dir_id: str,
    op_id: str,
    delete_source: bool = False,
    delete_skipped: bool = False,
) -> BridgeResponse:
    return _parse_bridge(
        bridge.subir_carpeta(
            session_id, local_path, verify, target_dir_id, op_id, delete_source, delete_skipped
        )
    )


def upload_local_vault_raw(
    cfg: VaultConfig,
    local_vault_path: str,
    remote_folder: str,
    op_id: str,
) -> BridgeResponse:
    return _parse_bridge(
        bridge.subir_boveda_local_raw(
            cfg.to_bridge_json(),
            local_vault_path,
            remote_folder,
            _private_str(),
            _download_str(),
            op_id,
        )
    )


def integrate_local_vault(
    cloud_session_id: str,
    local_session_id: str,
    target_dir_id: str,
    root_folder_name: str,
    op_id: str,
) -> BridgeResponse:
    return _parse_bridge(
        bridge.integrar_boveda_local(
            cloud_session_id,
            local_session_id,
            target_dir_id,
            root_folder_name,
            op_id,
        )
    )


def download_selection(
    session_id: str, entries: List[Dict[str, Any]], output_dir: str, op_id: str
) -> BridgeResponse:
    return _parse_bridge(
        bridge.descargar_seleccion(
            session_id, json.dumps(entries, ensure_ascii=False), output_dir, op_id
        )
    )


def download_all(session_id: str, output_dir: str, op_id: str) -> BridgeResponse:
    return _parse_bridge(bridge.descargar_todo(session_id, output_dir, op_id))


def delete_selection(session_id: str, entries: List[Dict[str, Any]]) -> BridgeResponse:
    return _parse_bridge(
        bridge.borrar_seleccion(session_id, json.dumps(entries, ensure_ascii=False))
    )


def create_folder(session_id: str, parent_dir_id: str, name: str) -> BridgeResponse:
    return _parse_bridge(bridge.crear_carpeta(session_id, parent_dir_id, name))


def rename_entry(session_id: str, entry: Dict[str, Any], new_name: str) -> BridgeResponse:
    return _parse_bridge(
        bridge.renombrar_entrada(session_id, json.dumps(entry, ensure_ascii=False), new_name)
    )


def move_entries(
    session_id: str, entries: List[Dict[str, Any]], target_dir_id: str
) -> BridgeResponse:
    return _parse_bridge(
        bridge.mover_entradas(session_id, json.dumps(entries, ensure_ascii=False), target_dir_id)
    )


def list_folders(session_id: str) -> BridgeResponse:
    return _parse_bridge(bridge.listar_carpetas(session_id))


def encrypt_local_legacy(
    session_id: str, source_path: str, target_path: str, op_id: str
) -> BridgeResponse:
    return _parse_bridge(bridge.cifrar_local(session_id, source_path, target_path, op_id))


def decrypt_local_legacy(
    session_id: str, source_path: str, target_path: str, op_id: str
) -> BridgeResponse:
    return _parse_bridge(
        bridge.descifrar_local(session_id, source_path, target_path, op_id)
    )


def poll_progress(op_id: str) -> BridgeResponse:
    return _parse_bridge(bridge.obtener_progreso(op_id))


def cancel_operation(op_id: str) -> BridgeResponse:
    return _parse_bridge(bridge.cancelar_operacion(op_id))


def change_passphrase(
    session_id: str, current_pass: str, new_pass: str
) -> BridgeResponse:
    return _parse_bridge(bridge.cambiar_frase(session_id, current_pass, new_pass))


def regenerate_recovery_key(session_id: str, current_pass: str) -> BridgeResponse:
    return _parse_bridge(bridge.regenerar_clave_recuperacion(session_id, current_pass))


def move_cloud_vault(session_id: str, new_folder: str) -> BridgeResponse:
    return _parse_bridge(bridge.mover_boveda_nube(session_id, new_folder))


def read_logs(max_lines: int = 300) -> BridgeResponse:
    return _parse_bridge(bridge.leer_registro(max_lines))


def clear_logs() -> BridgeResponse:
    return _parse_bridge(bridge.limpiar_registro())


def export_logs() -> BridgeResponse:
    return _parse_bridge(bridge.exportar_registro())


def export_vault_report(session_id: str) -> BridgeResponse:
    return _parse_bridge(bridge.exportar_reporte_boveda(session_id))


# ---------------------------------------------------------------------------
# Bóvedas locales independientes (mixcoara_local_vault)
# ---------------------------------------------------------------------------
def local_dispatch(action: str, payload: Optional[Dict[str, Any]] = None) -> Tuple[bool, Dict[str, Any], str]:
    raw = local_vault.dispatch(action, json.dumps(payload or {}, ensure_ascii=False))
    parsed = json.loads(raw)
    if parsed.get("ok"):
        return True, parsed.get("data") or {}, ""
    return False, {}, str(parsed.get("message") or "No se pudo completar la operación.")


# ---------------------------------------------------------------------------
# Registro de cambios e información
# ---------------------------------------------------------------------------
def load_changelog() -> List[ChangelogEntry]:
    """Lee Descargas/Mixcoara/registro_cambios.txt si existe; si no, el incluido."""
    candidates = [
        paths.mixcoara_downloads_dir() / "registro_cambios.txt",
        paths.bundled_changelog_path(),
    ]
    text = ""
    for candidate in candidates:
        try:
            if candidate.is_file():
                text = candidate.read_text(encoding="utf-8")
                break
        except OSError:
            continue

    entries: List[ChangelogEntry] = []
    version_cur: Optional[str] = None
    date_cur = ""
    changes_cur: List[str] = []

    def flush() -> None:
        if version_cur is not None:
            entries.append(ChangelogEntry(version_cur, date_cur, list(changes_cur)))

    for raw_line in text.splitlines():
        line = raw_line.strip()
        match = _CHANGELOG_HEADER_RE.match(line)
        if match:
            flush()
            version_cur = match.group(1)
            date_cur = match.group(2)
            changes_cur = []
        elif line.startswith("- ") and version_cur is not None:
            changes_cur.append(line[2:].strip())
    flush()

    if not entries:
        for ver, fecha, cambios in getattr(info, "CAMBIOS", []):
            entries.append(ChangelogEntry(ver, fecha, list(cambios)))
    return entries
