"""Bóveda local independiente MIXCOARA-DIRECTORY-1. No usa WebDAV."""
from __future__ import annotations
import base64
import copy
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import threading
import time
import uuid
try:
    import mixcoara_reporte_ops as _rep
except Exception:  # el reporte nunca debe impedir la operación
    _rep = None
try:
    import mixcoara_registro as _reg
except Exception:
    _reg = None
try:
    import mixcoara_fechas as _fechas
except Exception:
    _fechas = None
try:
    import mixcoara_reporte as _rep_boveda
except Exception:
    _rep_boveda = None

try:
    from Cryptodome.Cipher import AES
    from Cryptodome.Protocol.KDF import scrypt
    CRYPTO_BACKEND = "pycryptodomex"
except ModuleNotFoundError:
    # Backend opcional de escritorio para pruebas. Android ya incluye pycryptodomex.
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    CRYPTO_BACKEND = "cryptography"
    def scrypt(password, salt, key_len, N, r, p):
        return hashlib.scrypt(password, salt=salt, n=N, r=r, p=p, dklen=key_len, maxmem=128*1024*1024)
    class _GCM:
        def __init__(self, key, nonce): self.key=key; self.nonce=nonce; self.aad=b""; self.ctx=None
        def update(self, aad): self.aad=aad
        def _context(self, encrypt):
            if self.ctx is None:
                base=Cipher(algorithms.AES(self.key),modes.GCM(self.nonce))
                self.ctx=base.encryptor() if encrypt else base.decryptor()
                self.ctx.authenticate_additional_data(self.aad)
            return self.ctx
        def encrypt(self, data): return self._context(True).update(data)
        def decrypt(self, data): return self._context(False).update(data)
        def digest(self): self._context(True).finalize(); return self.ctx.tag
        def verify(self, tag):
            try: self._context(False).finalize_with_tag(tag)
            except Exception as exc: raise ValueError("La autenticación GCM no coincide.") from exc
        def encrypt_and_digest(self, data): return self.encrypt(data), self.digest()
        def decrypt_and_verify(self, data, tag):
            plain=self.decrypt(data); self.verify(tag); return plain
    class AES:
        MODE_GCM=1
        @staticmethod
        def new(key, mode, nonce): return _GCM(key,nonce)


FORMAT = "MIXCOARA-DIRECTORY-1"
# El archivo previo se lee SOLO para migrar bóvedas ya existentes.
LEGACY_HEADER = "mixcoara.local.json"
META_DIR = ".mixcoara"
HEADER = "metadata.enc"
META_MAGIC = b"MIXCOARA-META-2\x00"
INDEX = "index.gcm"
CHUNK = 256 * 1024
BATCH_SIZE = 50
_sessions = {}
_ops = {}
_guard = threading.RLock()

class VaultError(Exception): pass
class Cancelled(VaultError): pass

def _id(): return uuid.uuid4().hex

def _b64(b): return base64.b64encode(b).decode("ascii")

def _un64(s): return base64.b64decode(s, validate=True)

def _aad(vid, purpose): return (FORMAT + ":" + vid + ":" + purpose).encode()

def _safe(name):
    if not isinstance(name, str) or not name or name in (".", "..") or any(c in name for c in ("/", "\\", "\0")):
        raise VaultError("Nombre de archivo o carpeta no válido.")
    if len(name.encode("utf-8")) > 240:
        raise VaultError("Nombre demasiado largo para exportarlo de forma segura.")
    return name

def _uid(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise VaultError("Identificador de bóveda no válido.")
    return value

def _seal(key, plain, aad):
    nonce = os.urandom(12)
    c = AES.new(key, AES.MODE_GCM, nonce=nonce)
    c.update(aad)
    data, tag = c.encrypt_and_digest(plain)
    return nonce + data + tag

def _open(key, blob, aad):
    if len(blob) < 28: raise VaultError("Archivo cifrado incompleto.")
    c = AES.new(key, AES.MODE_GCM, nonce=blob[:12])
    c.update(aad)
    return c.decrypt_and_verify(blob[12:-16], blob[-16:])

def _atomic(path, data):
    tmp = path.with_name(path.name + "." + _id() + ".part")
    try:
        with open(tmp, "xb") as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        try:
            os.replace(tmp, path)
        except PermissionError:
            # En Windows, un archivo con atributo de solo lectura impide os.replace.
            if path.exists():
                try:
                    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _eliminar_origen_seguro(path: Path) -> None:
    """Elimina un archivo o carpeta origen (maneja atributos solo lectura en Windows)."""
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

def _json(data): return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()

def _derive(password, salt):
    return scrypt(password.encode("utf-8"), salt, 32, N=2**15, r=8, p=1)

def _wrapper(password, key, vid):
    salt = os.urandom(16)
    return {"salt": _b64(salt), "wrapped": _b64(_seal(_derive(password, salt), key, _aad(vid, "master")))}

def _unwrap(password, wrap, vid):
    salt = _un64(wrap["salt"])
    if len(salt) != 16: raise VaultError("Encabezado no válido.")
    key = _open(_derive(password, salt), _un64(wrap["wrapped"]), _aad(vid, "master"))
    if len(key) != 32: raise VaultError("Llave maestra no válida.")
    return key

def _meta_path(path):
    return path / META_DIR / HEADER


def _header(path):
    """Lee v2 cifrado o el encabezado histórico, sin migrar hasta autenticar."""
    meta_dir = path / META_DIR
    meta = _meta_path(path)
    old = path / LEGACY_HEADER
    if (path.is_symlink() or meta_dir.is_symlink() or meta.is_symlink() or
            old.is_symlink() or (path / INDEX).is_symlink() or (path / "d").is_symlink()):
        raise VaultError("No se admiten enlaces en la estructura de la bóveda.")
    if meta.exists():
        binary = meta.read_bytes()
        if not binary.startswith(META_MAGIC):
            raise VaultError("Metadatos cifrados no válidos.")
        try:
            envelope = json.loads(binary[len(META_MAGIC):])
            if envelope["format"] != FORMAT or envelope["kdf"] != "scrypt-32768-8-1":
                raise ValueError("Formato incompatible")
            _uid(envelope["id"])
            if not all(k in envelope for k in ("password", "recovery", "private")):
                raise ValueError("Faltan componentes cifrados")
        except (KeyError, ValueError, TypeError) as exc:
            raise VaultError("Metadatos cifrados alterados.") from exc
        return envelope
    if not old.is_file():
        raise VaultError("No se encontraron metadatos de esta bóveda.")
    h = json.loads(old.read_text(encoding="utf-8"))
    if h.get("format") != FORMAT or h.get("kdf") != "scrypt-32768-8-1":
        raise VaultError("No es una bóveda local compatible de Mixcoara.")
    _uid(h["id"])
    return h


def _write_header(path, h, key):
    """Formato 2: sobres cifrados para las dos credenciales y payload privado AES-GCM.

    Los salt y sobres siguen siendo necesarios para obtener la llave sin guardarla.
    Los metadatos internos se cifran con la llave maestra y se autentican.
    """
    folder = path / META_DIR
    if folder.is_symlink() or _meta_path(path).is_symlink():
        raise VaultError("Ruta de metadatos insegura.")
    folder.mkdir(mode=0o700, exist_ok=True)
    envelope = {
        "format": FORMAT, "kdf": "scrypt-32768-8-1", "id": h["id"],
        "password": h["password"], "recovery": h["recovery"],
        "private": _b64(_seal(key, _json({"format": FORMAT, "id": h["id"]}),
                              _aad(h["id"], "metadata"))),
    }
    _atomic(_meta_path(path), META_MAGIC + _json(envelope))
    # Solo después de escribir de forma atómica la nueva copia.
    (path / LEGACY_HEADER).unlink(missing_ok=True)


def _verify_private(h, key):
    if "private" in h:
        try:
            data = json.loads(_open(key, _un64(h["private"]), _aad(h["id"], "metadata")))
            if data != {"format": FORMAT, "id": h["id"]}:
                raise ValueError("Encabezado no coincide")
        except (ValueError, KeyError, TypeError) as exc:
            raise VaultError("Metadatos cifrados alterados.") from exc


def _index(path, key, vid):
    nodes = json.loads(_open(key, (path / INDEX).read_bytes(), _aad(vid, "index")))
    if not isinstance(nodes, list): raise VaultError("Índice no válido.")
    ids = set()
    for n in nodes:
        _uid(n["id"]); _safe(n["name"])
        if n["id"] in ids: raise VaultError("Índice duplicado.")
        ids.add(n["id"])
        if type(n["dir"]) is not bool or type(n["size"]) is not int or n["size"] < 0:
            raise VaultError("Entrada no válida.")
    mapping = {n["id"]: n for n in nodes}
    siblings = set()
    for n in nodes:
        chain = {n["id"]}; parent = n["parent"]
        while parent:
            if parent in chain or parent not in mapping or not mapping[parent]["dir"]:
                raise VaultError("Jerarquía no válida.")
            chain.add(parent); parent = mapping[parent]["parent"]
        k = (n["parent"], n["name"])
        if k in siblings: raise VaultError("Nombres duplicados en el índice.")
        siblings.add(k)
    return nodes

def _save(s, nodes):
    _atomic(s["path"] / INDEX, _seal(s["key"], _json(nodes), _aad(s["vid"], "index")))

def _register(path, key, h):
    if any(s["path"] == path for s in _sessions.values()):
        raise VaultError("Esta bóveda ya está abierta. Bloquéala antes de abrir otra sesión.")
    nodes = _index(path, key, h["id"])
    sid = _id()
    _sessions[sid] = {"path": path, "key": key, "vid": h["id"], "nodes": nodes, "busy": False}
    return {"session": sid, "vault_id": h["id"], "path": str(path)}

def create(path, password):
    if len(password) < 12: raise VaultError("Usa una contraseña de al menos 12 caracteres.")
    p = Path(path).expanduser()
    _safe(p.name)
    p.mkdir(parents=False, exist_ok=False)
    try:
        (p / "d").mkdir()
        vid = _id(); key = os.urandom(32)
        recovery = base64.b32encode(os.urandom(32)).decode().rstrip("=")
        h = {"format": FORMAT, "id": vid, "kdf": "scrypt-32768-8-1",
             "password": _wrapper(password, key, vid), "recovery": _wrapper(recovery, key, vid)}
        _atomic(p / INDEX, _seal(key, b"[]", _aad(vid, "index")))
        _write_header(p, h, key)
        data = _register(p.resolve(), key, h); data["recovery"] = recovery
        return data
    except BaseException:
        shutil.rmtree(p, ignore_errors=True)
        raise

def open_vault(path, password):
    p = Path(path).expanduser()
    h = _header(p)
    try: key = _unwrap(password, h["password"], h["id"])
    except (ValueError, KeyError): raise VaultError("Contraseña incorrecta o encabezado alterado.")
    _verify_private(h, key)
    _index(p, key, h["id"])
    if "private" not in h:
        # Migra tras validar contraseña e índice, antes de crear la sesión.
        _write_header(p, h, key)
    return _register(p.resolve(), key, h)

def recover(path, recovery, new_password):
    if len(new_password) < 12: raise VaultError("La contraseña nueva debe tener al menos 12 caracteres.")
    p = Path(path).expanduser(); h = _header(p)
    if any(s["path"] == p.resolve() for s in _sessions.values()):
        raise VaultError("Bloquea esta bóveda antes de usar la recuperación.")
    normalized = re.sub(r"[\s-]", "", recovery).upper()
    try: key = _unwrap(normalized, h["recovery"], h["id"])
    except (ValueError, KeyError): raise VaultError("Clave de recuperación incorrecta.")
    _verify_private(h, key)
    _index(p, key, h["id"])
    h["password"] = _wrapper(new_password, key, h["id"])
    _write_header(p, h, key)
    return _register(p.resolve(), key, h)

def _session(sid):
    s = _sessions.get(sid)
    if not s: raise VaultError("Bóveda bloqueada. Ábrela nuevamente.")
    return s

def _enrich_entry(s, n, include_rel=False, mapping=None):
    out = dict(n)
    mtime = out.get("mtime")
    if not mtime or mtime <= 0:
        if not out.get("dir"):
            try:
                blob = s["path"] / "d" / (out["id"] + ".gcm")
                if blob.is_file():
                    mtime = float(blob.stat().st_mtime)
            except OSError:
                mtime = 0.0
        else:
            mtime = 0.0
    out["mtime"] = float(mtime or 0.0)
    if include_rel and mapping is not None:
        parts = [str(out["name"])]
        p = out.get("parent") or ""
        seen = {out["id"]}
        while p and p in mapping and p not in seen:
            seen.add(p)
            parts.append(str(mapping[p]["name"]))
            p = mapping[p].get("parent") or ""
        out["rel_path"] = "/".join(reversed(parts))
    return out


def list_entries(sid, parent=""):
    s = _session(sid)
    raw = sorted([n for n in s["nodes"] if n["parent"] == parent], key=lambda n: (not n["dir"], n["name"].casefold()))
    return {"entries": [_enrich_entry(s, n) for n in raw]}


def search_entries(sid, query=""):
    s = _session(sid)
    q = (query or "").strip().casefold()
    if not q:
        return list_entries(sid, "")
    mapping = {n["id"]: n for n in s["nodes"]}
    matches = [n for n in s["nodes"] if q in str(n.get("name", "")).casefold()]
    matches.sort(key=lambda n: (not n["dir"], n["name"].casefold()))
    return {"entries": [_enrich_entry(s, n, include_rel=True, mapping=mapping) for n in matches]}


def export_report(sid):
    s = _session(sid)
    if _rep_boveda is None:
        raise VaultError("El módulo de reportes no está disponible.")
    salida = _rep_boveda.volcar_reporte_local(s["nodes"], s["path"], s["vid"], formato="arbol")
    if _reg is not None:
        _reg.info("local_reporte_ok", boveda=str(s["path"]), archivo=str(salida), entradas=len(s["nodes"]))
    return {"export_path": str(salida), "entries": len(s["nodes"])}


def _check_not_busy(s):
    if s["busy"]:
        raise VaultError("Espera a que termine la operación actual antes de modificar la bóveda.")


def list_dirs(sid):
    s = _session(sid)
    mapping = {n["id"]: n for n in s["nodes"] if n.get("dir")}
    dirs = [{"id": "", "path": "Raíz"}]
    for n in mapping.values():
        parts = [str(n["name"])]
        p = n.get("parent") or ""
        seen = {n["id"]}
        while p and p in mapping and p not in seen:
            seen.add(p)
            parts.append(str(mapping[p]["name"]))
            p = mapping[p].get("parent") or ""
        dirs.append({"id": n["id"], "path": "Raíz / " + " / ".join(reversed(parts))})
    dirs[1:] = sorted(dirs[1:], key=lambda d: d["path"].casefold())
    return {"dirs": dirs}


def mkdir(sid, parent="", name=""):
    s = _session(sid)
    _check_not_busy(s)
    clean = _safe((name or "").strip())
    if parent and not any(n["id"] == parent and n["dir"] for n in s["nodes"]):
        raise VaultError("Carpeta padre no válida.")
    if any(n["parent"] == parent and n["name"] == clean for n in s["nodes"]):
        raise VaultError(f"Ya existe un elemento llamado «{clean}» en esta carpeta.")
    nodes = copy.deepcopy(s["nodes"])
    ident = _id()
    nodes.append({"id": ident, "parent": parent, "name": clean, "dir": True, "size": 0, "mtime": time.time()})
    _save(s, nodes)
    s["nodes"] = nodes
    if _reg is not None:
        _reg.info("local_mkdir_ok", nombre=clean, padre=parent, id=ident)
    return {"id": ident, "name": clean}


def rename_entry(sid, entry="", new_name=""):
    s = _session(sid)
    _check_not_busy(s)
    clean = _safe((new_name or "").strip())
    nodes = copy.deepcopy(s["nodes"])
    target = next((n for n in nodes if n["id"] == entry), None)
    if target is None:
        raise VaultError("Elemento no encontrado.")
    if target["name"] == clean:
        return {"id": entry, "name": clean}
    if any(n["parent"] == target["parent"] and n["name"] == clean and n["id"] != entry for n in nodes):
        raise VaultError(f"Ya existe un elemento llamado «{clean}» en esta carpeta.")
    old_name = target["name"]
    target["name"] = clean
    _save(s, nodes)
    s["nodes"] = nodes
    if _reg is not None:
        _reg.info("local_rename_ok", id=entry, anterior=old_name, nuevo=clean)
    return {"id": entry, "name": clean}


def move_entries(sid, entry="", entries=None, target_parent=""):
    s = _session(sid)
    _check_not_busy(s)
    ids = list(entries) if entries else ([entry] if entry else [])
    if not ids:
        raise VaultError("Selecciona al menos un elemento para mover.")
    nodes = copy.deepcopy(s["nodes"])
    mapping = {n["id"]: n for n in nodes}
    if target_parent and (target_parent not in mapping or not mapping[target_parent]["dir"]):
        raise VaultError("Carpeta de destino no válida.")

    def _is_descendant(candidate_id, ancestor_id):
        cur = candidate_id
        seen = set()
        while cur and cur in mapping and cur not in seen:
            if cur == ancestor_id:
                return True
            seen.add(cur)
            cur = mapping[cur].get("parent") or ""
        return False

    moved = 0
    for eid in ids:
        node = mapping.get(eid)
        if node is None:
            raise VaultError("Elemento no encontrado.")
        if node["parent"] == target_parent:
            continue
        if node["dir"] and (target_parent == eid or _is_descendant(target_parent, eid)):
            raise VaultError(f"No puedes mover «{node['name']}» dentro de sí misma.")
        if any(n["parent"] == target_parent and n["name"] == node["name"] and n["id"] != eid for n in nodes):
            raise VaultError(f"Ya existe un elemento llamado «{node['name']}» en la carpeta de destino.")
        node["parent"] = target_parent
        moved += 1
    if moved > 0:
        _save(s, nodes)
        s["nodes"] = nodes
        if _reg is not None:
            _reg.info("local_move_ok", cantidad=moved, destino=target_parent or "raiz")
    return {"moved": moved}


def delete_entry(sid, entry="", entries=None):
    s = _session(sid)
    _check_not_busy(s)
    ids = list(entries) if entries else ([entry] if entry else [])
    if not ids:
        raise VaultError("Selecciona al menos un elemento para borrar.")
    nodes = copy.deepcopy(s["nodes"])
    by_id = {n["id"]: n for n in nodes}
    roots = [by_id[eid] for eid in dict.fromkeys(ids) if eid in by_id]
    if not roots:
        raise VaultError("Elemento no encontrado.")
    to_remove = set()
    children_by_parent = {}
    for n in nodes:
        children_by_parent.setdefault(n["parent"], []).append(n["id"])
    stack = [r["id"] for r in roots]
    while stack:
        nid = stack.pop()
        if nid in to_remove:
            continue
        to_remove.add(nid)
        for cid in children_by_parent.get(nid, ()):
            if cid not in to_remove:
                stack.append(cid)
    remaining = [n for n in nodes if n["id"] not in to_remove]
    removed_files = [n["id"] for n in nodes if n["id"] in to_remove and not n["dir"]]
    _save(s, remaining)
    s["nodes"] = remaining
    for idx_rm, fid in enumerate(removed_files, 1):
        try:
            (s["path"] / "d" / (fid + ".gcm")).unlink(missing_ok=True)
        except OSError:
            pass
        if idx_rm % BATCH_SIZE == 0:
            time.sleep(0.001)
    if _reg is not None:
        label = roots[0]["name"] if len(roots) == 1 else f"{len(roots)} elementos"
        _reg.info("local_delete_ok", nombre=label, eliminados=len(to_remove))
    return {"deleted": len(to_remove)}

def _relocate(s, new_parent="", new_name="", new_path="", op=None):
    """Mueve el directorio completo de una bóveda local abierta sin volver a cifrar archivos."""
    src = s["path"]
    if op is not None:
        _phase(op, "Moviendo bóveda local", 0)
        op["stage"] = "Validando origen y destino…"
        op["current"] = str(src)
        _check(op)

    if new_path and str(new_path).strip():
        raw_dst = Path(str(new_path).strip()).expanduser()
        folder_name = _safe(raw_dst.name)
        parent_raw = raw_dst.parent
    else:
        if not new_parent or not str(new_parent).strip():
            raise VaultError("Selecciona un directorio de destino válido.")
        parent_raw = Path(str(new_parent).strip()).expanduser()
        folder_name = _safe((new_name or src.name).strip())

    if parent_raw.is_symlink():
        raise VaultError("El directorio de destino no puede ser un enlace simbólico.")
    try:
        dst_parent = parent_raw.resolve(strict=True)
    except OSError as exc:
        raise VaultError("El directorio de destino no existe o no es accesible.") from exc
    if not dst_parent.is_dir():
        raise VaultError("El destino debe ser una carpeta existente.")

    dst = dst_parent / folder_name
    if dst == src:
        raise VaultError("La bóveda ya se encuentra en ese directorio.")
    if src in dst.parents or dst in src.parents:
        raise VaultError("El directorio de destino no puede estar dentro de la bóveda actual ni contenerla.")
    if dst.exists() or dst.is_symlink():
        raise VaultError(f"Ya existe un archivo o carpeta en el destino: {dst}")

    # Validar integridad mínima antes de mover
    _header(src)
    if not (src / INDEX).is_file():
        raise VaultError("No se encontró el índice cifrado de la bóveda actual.")

    moved_cross_device = False
    work = None
    try:
        if op is not None:
            _check(op)
            op["stage"] = "Intentando traslado directo en la misma unidad…"
            op["current"] = str(dst)
        try:
            os.rename(src, dst)
        except OSError as exc:
            # EXDEV (18 en POSIX, 17 en Windows / winerror 17) indica cambio de unidad o volumen.
            win_err = getattr(exc, "winerror", None)
            if exc.errno != errno.EXDEV and win_err != 17:
                raise VaultError(f"No se pudo mover la bóveda al nuevo directorio: {exc}") from exc
            moved_cross_device = True
            if op is not None:
                _phase(op, "Analizando bóveda local", 0)
                op["stage"] = "Calculando tamaño y archivos a copiar…"
                op["current"] = str(src)

            total_bytes = 0
            rel_dirs = []
            file_items = []
            for root_dir, dirs, files in os.walk(src):
                if op is not None:
                    _check(op)
                root_path = Path(root_dir)
                for dname in dirs:
                    dpath = root_path / dname
                    if dpath.is_symlink():
                        raise VaultError("No se admiten enlaces simbólicos dentro de la bóveda.")
                    rel_dirs.append(dpath.relative_to(src))
                for fname in files:
                    if op is not None:
                        _check(op)
                    fpath = root_path / fname
                    if fpath.is_symlink():
                        raise VaultError("No se admiten enlaces simbólicos dentro de la bóveda.")
                    try:
                        fsize = fpath.stat().st_size
                    except OSError:
                        fsize = 0
                    total_bytes += fsize
                    file_items.append((fpath, fpath.relative_to(src), fsize))
            if shutil.disk_usage(dst_parent).free < total_bytes + 2 * 1024 * 1024:
                raise VaultError("Espacio insuficiente en la unidad de destino para mover la bóveda.")

            work = dst_parent / (".mixcoara-move-" + _id())
            work.mkdir(parents=True, exist_ok=False)
            for rel_dir in rel_dirs:
                (work / rel_dir).mkdir(parents=True, exist_ok=True)

            if op is not None:
                _phase(op, "Moviendo bóveda local (sin recifrar)", total_bytes)
                op["stage"] = "Copiando archivos cifrados a la nueva unidad…"
                op["files"] = 0
                op["files_total"] = len(file_items)

            copy_chunk = 1024 * 1024
            total_move_batches = max(1, (len(file_items) + BATCH_SIZE - 1) // BATCH_SIZE)
            for offset_mv in range(0, len(file_items), BATCH_SIZE):
                batch_mv = file_items[offset_mv : offset_mv + BATCH_SIZE]
                batch_mv_num = (offset_mv // BATCH_SIZE) + 1
                if op is not None:
                    _check(op)
                    op["stage"] = f"Copiando lote {batch_mv_num}/{total_move_batches} ({len(batch_mv)} archivos)…"
                for src_file, rel_path, _fsize in batch_mv:
                    if op is not None:
                        _check(op)
                        op["current"] = str(rel_path)
                    dst_file = work / rel_path
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    with open(src_file, "rb") as fi, open(dst_file, "wb") as fo:
                        while True:
                            if op is not None:
                                _check(op)
                            buf = fi.read(copy_chunk)
                            if not buf:
                                break
                            fo.write(buf)
                            if op is not None:
                                op["done"] += len(buf)
                    try:
                        shutil.copystat(src_file, dst_file)
                    except OSError:
                        pass
                    if op is not None:
                        op["files"] += 1
                time.sleep(0.002)

            # Verificar encabezado, índice y existencia/tamaño de cada archivo cifrado .gcm
            if op is not None:
                _check(op)
                op["stage"] = "Verificando integridad de la bóveda copiada…"
                op["current"] = "Comprobando encabezado, índice y archivos cifrados…"
            h_new = _header(work)
            if h_new.get("id") != s["vid"]:
                raise VaultError("La verificación de metadatos tras copiar falló.")
            _index(work, s["key"], s["vid"])
            for n in s["nodes"]:
                if op is not None:
                    _check(op)
                if not n.get("dir"):
                    orig_blob = src / "d" / (n["id"] + ".gcm")
                    new_blob = work / "d" / (n["id"] + ".gcm")
                    if orig_blob.is_file():
                        if not new_blob.is_file() or new_blob.stat().st_size != orig_blob.stat().st_size:
                            raise VaultError(f"La copia del archivo cifrado {n['id']}.gcm quedó incompleta.")

            if op is not None:
                _check(op)
                op["stage"] = "Activando nueva ubicación…"
                op["current"] = str(dst)
            if dst.exists() or dst.is_symlink():
                raise VaultError(f"El destino «{dst}» fue creado durante el traslado; no se sobrescribe.")
            os.rename(work, dst)
            work = None
            if op is not None:
                op["stage"] = "Eliminando copia anterior en la unidad de origen…"
                op["current"] = str(src)
            try:
                _eliminar_origen_seguro(src)
            except Exception as rm_exc:
                if _reg is not None:
                    _reg.aviso("local_relocate_origen_no_borrado", anterior=str(src), nuevo=str(dst), causa=str(rm_exc))

        resolved_dst = dst.resolve()
        s["path"] = resolved_dst
        if _reg is not None:
            _reg.info("local_relocate_ok", anterior=str(src), nuevo=str(resolved_dst), otra_unidad=moved_cross_device)
        return {
            "old_path": str(src),
            "path": str(resolved_dst),
            "moved_cross_device": moved_cross_device,
            "message": f"La bóveda local se movió sin recifrar los archivos a:\n{resolved_dst}",
        }
    except BaseException:
        if work is not None and work.exists():
            shutil.rmtree(work, ignore_errors=True)
        raise


def relocate_vault(sid, new_parent="", new_name="", new_path=""):
    """Mueve el directorio completo de una bóveda local abierta sin volver a cifrar archivos."""
    s = _session(sid)
    _check_not_busy(s)
    if any(x["path"] == s["path"] and x["busy"] for x in _sessions.values()):
        raise VaultError("Ya hay una operación en curso sobre esta bóveda.")
    if sum(x["path"] == s["path"] for x in _sessions.values()) > 1:
        raise VaultError("Bloquea las otras sesiones de esta bóveda antes de cambiar su directorio.")
    s["busy"] = True
    try:
        return _relocate(s, new_parent=new_parent, new_name=new_name, new_path=new_path, op=None)
    finally:
        s["busy"] = False


def close(sid):
    s = _session(sid)
    if s["busy"]: raise VaultError("Espera a que termine la operación antes de bloquear.")
    s["key"] = b""; s["nodes"].clear(); _sessions.pop(sid, None)
    return {}

def _check(op):
    if op["cancel"]: raise Cancelled("Operación cancelada; los originales no se modificaron.")

def _phase(op, phase, total=0):
    op.update(phase=phase, stage="", done=0, total=total, start=time.monotonic(), current="")

def _crypt_file(s, src, dst, ident, op, decrypt=False):
    tmp = dst.with_name(dst.name + "." + _id() + ".part")
    try:
        with open(src, "rb") as fi, open(tmp, "xb") as fo:
            if decrypt:
                total = os.fstat(fi.fileno()).st_size
                if total < 28: raise VaultError("Contenido cifrado incompleto.")
                nonce = fi.read(12); fi.seek(-16, 2); tag = fi.read(16); fi.seek(12)
                remaining = total - 28
            else:
                nonce = os.urandom(12); fo.write(nonce); remaining = None
            c = AES.new(s["key"], AES.MODE_GCM, nonce=nonce)
            c.update(_aad(s["vid"], "file:" + ident))
            while remaining is None or remaining > 0:
                _check(op)
                chunk = fi.read(CHUNK if remaining is None else min(CHUNK, remaining))
                if not chunk:
                    if remaining: raise VaultError("Archivo incompleto.")
                    break
                fo.write(c.decrypt(chunk) if decrypt else c.encrypt(chunk))
                if remaining is not None: remaining -= len(chunk)
                op["done"] += len(chunk)
            _check(op)
            if decrypt: c.verify(tag)
            else: fo.write(c.digest())
            fo.flush(); os.fsync(fo.fileno())
        # Nunca reemplaza un destino existente.
        if dst.exists(): raise VaultError("El destino ya existe; no se sobrescribe.")
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)

def _rep_item(op, estado, origen="", destino="", ident="", tam=0, msg=""):
    r = op.get("_rep")
    if r is not None:
        try: r.item(estado, origen, destino, ident, tam, msg)
        except Exception: pass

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


def get_session_info(sid):
    """Devuelve (path, key, vid, nodes_copy) de una sesión local abierta (solo uso interno)."""
    with _guard:
        s = _session(sid)
        return s["path"], bytes(s["key"]), s["vid"], copy.deepcopy(s["nodes"])


def _resolve_import_sources(vault: Path, source="", sources=None):
    raw_sources = list(sources) if sources else ([source] if source else [])
    if not raw_sources:
        raise VaultError("Selecciona al menos un archivo o carpeta para importar.")
    resolved_sources = []
    for raw in raw_sources:
        p = Path(raw)
        if p.is_symlink():
            raise VaultError("No se importan enlaces simbólicos.")
        resolved = p.resolve(strict=True)
        if resolved == vault or resolved in vault.parents or vault in resolved.parents:
            raise VaultError("El origen no puede contener la bóveda ni estar dentro de ella.")
        resolved_sources.append(resolved)
    return resolved_sources


def _map_sources_lightweight(resolved_sources, parent: str, base_nodes: list, op=None):
    """Mapea carpetas y archivos de forma iterativa (os.scandir) sin abrir los archivos.

    Evita recursión profunda, búsquedas O(N^2) y lecturas pesadas de metadatos antes de
    procesar en lotes de BATCH_SIZE (50) archivos.
    """
    if parent and not any(n["id"] == parent and n["dir"] for n in base_nodes):
        raise VaultError("Carpeta de destino no válida.")

    by_parent_name = {(n["parent"], n["name"]): n for n in base_nodes}
    new_dir_nodes = []
    planned_files = []
    skipped = []
    mapped_entries = 0
    mapped_dirs = 0

    def _pulse(rel_label: str):
        nonlocal mapped_entries
        mapped_entries += 1
        if op is not None:
            _check(op)
            if mapped_entries == 1 or mapped_entries % BATCH_SIZE == 0:
                lote_map = ((mapped_entries - 1) // BATCH_SIZE) + 1
                op["files_total"] = len(planned_files)
                op["stage"] = (
                    f"Mapeando lote {lote_map} · {len(planned_files)} archivo(s), "
                    f"{mapped_dirs} carpeta(s)"
                )
                op["current"] = rel_label
        if mapped_entries % BATCH_SIZE == 0:
            time.sleep(0.001)

    # Pila iterativa en preorden: ("item", Path, DirEntry|None, parent_id, rel_prefix)
    # o ("expand_dir", Path, dir_id, rel_path)
    stack = []
    for src_item in reversed(resolved_sources):
        stack.append(("item", src_item, None, parent, ""))

    while stack:
        if op is not None:
            _check(op)
        kind_step = stack.pop()
        step_type = kind_step[0]

        if step_type == "expand_dir":
            _, dir_path, dir_id, rel_prefix = kind_step
            with os.scandir(dir_path) as it:
                entries = sorted(list(it), key=lambda e: e.name.casefold())
            for entry in reversed(entries):
                stack.append(("item", Path(entry.path), entry, dir_id, rel_prefix))
            continue

        _, path_obj, dir_entry, parent_id, rel_prefix = kind_step
        is_link = dir_entry.is_symlink() if dir_entry is not None else path_obj.is_symlink()
        if is_link:
            raise VaultError("Se detectó un enlace; no se importó la selección.")

        raw_name = dir_entry.name if dir_entry is not None else path_obj.name
        name = _safe(raw_name)
        rel_path = f"{rel_prefix}/{name}" if rel_prefix else name

        if dir_entry is not None:
            is_dir = dir_entry.is_dir(follow_symlinks=False)
            is_file = dir_entry.is_file(follow_symlinks=False)
            st = dir_entry.stat(follow_symlinks=False) if (is_dir or is_file) else None
        else:
            is_dir = path_obj.is_dir()
            is_file = path_obj.is_file()
            st = path_obj.stat() if (is_dir or is_file) else None

        if not is_dir and not is_file:
            raise VaultError("Tipo de archivo no admitido.")

        if is_dir:
            mapped_dirs += 1
        _pulse(rel_path)

        match = by_parent_name.get((parent_id, name))
        if match is not None:
            if is_dir and match["dir"]:
                stack.append(("expand_dir", path_obj, match["id"], rel_path))
            else:
                skipped.append({
                    "name": name,
                    "rel_path": rel_path,
                    "source": path_obj,
                    "is_dir": is_dir,
                    "existing_id": match["id"],
                })
            continue

        ident = _id()
        fast_mtime = float(st.st_mtime) if (st is not None and st.st_mtime and st.st_mtime > 0) else 0.0
        if is_dir:
            dir_node = {
                "id": ident,
                "parent": parent_id,
                "name": name,
                "dir": True,
                "size": 0,
                "mtime": fast_mtime,
            }
            by_parent_name[(parent_id, name)] = dir_node
            new_dir_nodes.append(dir_node)
            stack.append(("expand_dir", path_obj, ident, rel_path))
        else:
            fsize = int(st.st_size) if st is not None else 0
            placeholder = {
                "id": ident,
                "parent": parent_id,
                "name": name,
                "dir": False,
                "size": fsize,
                "mtime": fast_mtime,
            }
            by_parent_name[(parent_id, name)] = placeholder
            planned_files.append((path_obj, ident, parent_id, name, rel_path, fsize, fast_mtime))

    if op is not None:
        op["files_total"] = len(planned_files)
    return new_dir_nodes, planned_files, skipped


def _run_check_import(vault_path: Path, base_nodes: list, source="", parent="", sources=None, op=None):
    if op is not None:
        _phase(op, "Mapeando selección", 0)
        op["stage"] = f"Analizando estructura en lotes de {BATCH_SIZE}…"
    resolved_sources = _resolve_import_sources(vault_path, source=source, sources=sources)
    _new_dirs, planned_files, skipped = _map_sources_lightweight(
        resolved_sources, parent, base_nodes, op=op
    )
    existing = [
        {
            "name": item["name"],
            "rel_path": item["rel_path"],
            "source": str(item["source"]),
            "is_dir": item["is_dir"],
        }
        for item in skipped
    ]
    new_bytes = sum(item[5] for item in planned_files)
    return {
        "existing": existing,
        "existing_count": len(existing),
        "new_files": len(planned_files),
        "new_bytes": new_bytes,
    }


def check_import(sid, source="", parent="", sources=None):
    """Pre-escanea qué elementos ya existen en la bóveda antes de importar (sin bloquear el candado global)."""
    with _guard:
        s = _session(sid)
        vault_path = s["path"]
        base_nodes = copy.deepcopy(s["nodes"])
    return _run_check_import(vault_path, base_nodes, source=source, parent=parent, sources=sources, op=None)


def _import(s, source, parent, op, sources=None, delete_source=False, delete_skipped=False):
    vault = s["path"]
    resolved_sources = _resolve_import_sources(vault, source=source, sources=sources)
    with _guard:
        working_nodes = copy.deepcopy(s["nodes"])

    _phase(op, "Mapeando elementos" if len(resolved_sources) > 1 else "Mapeando carpeta")
    op["stage"] = f"Mapeando estructura sin cargar todo en memoria (lotes de {BATCH_SIZE})…"
    new_dir_nodes, planned_files, skipped = _map_sources_lightweight(
        resolved_sources, parent, working_nodes, op=op
    )

    for sk in skipped:
        _rep_item(op, "OMITIDO", str(sk["source"]), sk["rel_path"], sk["existing_id"], 0, "Ya existe en la bóveda")
        if _reg is not None:
            _reg.info("local_import_omitido", boveda=str(vault), elemento=sk["rel_path"])

    total = sum(item[5] for item in planned_files)
    if planned_files and shutil.disk_usage(vault).free < total + len(planned_files) * 28 + 2 * 1024 * 1024:
        raise VaultError("Espacio insuficiente para importar la selección.")

    _phase(op, "Cifrando e importando", total)
    op["files"] = 0
    op["files_total"] = len(planned_files)

    added_node_ids = {n["id"] for n in working_nodes}
    new_dir_by_id = {d["id"]: d for d in new_dir_nodes}

    def _ensure_dir_ancestors(dir_id: str) -> bool:
        chain = []
        cur = dir_id
        while cur and cur not in added_node_ids and cur in new_dir_by_id:
            chain.append(new_dir_by_id[cur])
            cur = new_dir_by_id[cur]["parent"]
        if not chain:
            return False
        for dnode in reversed(chain):
            working_nodes.append(dnode)
            added_node_ids.add(dnode["id"])
        return True

    total_batches = max(1, (len(planned_files) + BATCH_SIZE - 1) // BATCH_SIZE) if planned_files else 0
    for offset in range(0, len(planned_files), BATCH_SIZE):
        batch = planned_files[offset : offset + BATCH_SIZE]
        batch_num = (offset // BATCH_SIZE) + 1
        batch_created = []
        batch_nodes = []
        try:
            op["stage"] = f"Lote {batch_num}/{total_batches} ({len(batch)} archivos)"
            for path_obj, ident, parent_id, name, rel_path, est_size, fast_mtime in batch:
                _check(op)
                op["current"] = rel_path
                if _fechas is not None:
                    mtime = _fechas.obtener_fecha_archivo(path_obj)
                else:
                    mtime = fast_mtime
                actual_size = path_obj.stat().st_size
                if actual_size != est_size:
                    op["total"] = max(0, int(op["total"]) + (actual_size - est_size))
                blob = vault / "d" / (ident + ".gcm")
                _crypt_file(s, path_obj, blob, ident, op)
                if _fechas is not None and mtime:
                    _fechas.preservar_fechas(mtime, blob)
                batch_created.append(blob)
                if path_obj.stat().st_size != actual_size:
                    raise VaultError("El origen cambió durante la importación.")
                batch_nodes.append({
                    "id": ident,
                    "parent": parent_id,
                    "name": name,
                    "dir": False,
                    "size": actual_size,
                    "mtime": mtime,
                })
                op["files"] += 1
                _rep_item(op, "OK", str(path_obj), rel_path, ident, actual_size)

            _check(op)
            if batch_nodes:
                for fnode in batch_nodes:
                    _ensure_dir_ancestors(fnode["parent"])
                    working_nodes.append(fnode)
                    added_node_ids.add(fnode["id"])
                op["stage"] = f"Guardando índice del lote {batch_num}/{total_batches}…"
                _save(s, working_nodes)
                with _guard:
                    s["nodes"] = copy.deepcopy(working_nodes)
                batch_created.clear()
            time.sleep(0.002)
        except BaseException:
            for blob in batch_created:
                blob.unlink(missing_ok=True)
            raise

    # Registrar también subcarpetas vacías (que no contenían archivos)
    empty_dirs_added = False
    for dnode in new_dir_nodes:
        if _ensure_dir_ancestors(dnode["id"]):
            empty_dirs_added = True
    if empty_dirs_added:
        _check(op)
        op["phase"] = "Guardando índice cifrado"
        _save(s, working_nodes)
        with _guard:
            s["nodes"] = copy.deepcopy(working_nodes)

    deleted_errors = []
    if delete_source:
        op["phase"] = "Eliminando originales"
        has_unremoved_skipped = bool(skipped) and not bool(delete_skipped)
        if not has_unremoved_skipped:
            for src_item in resolved_sources:
                try:
                    _eliminar_origen_seguro(src_item)
                    if _reg is not None:
                        _reg.info("local_origen_eliminado", origen=str(src_item))
                except Exception as exc:
                    deleted_errors.append(f"{src_item.name}: {exc}")
                    if _reg is not None:
                        _reg.aviso("local_origen_no_eliminado", origen=str(src_item), causa=str(exc))
        else:
            # Eliminar en lotes de 50 solo los archivos recién importados y limpiar carpetas vacías.
            del_batches = max(1, (len(planned_files) + BATCH_SIZE - 1) // BATCH_SIZE)
            for off_del in range(0, len(planned_files), BATCH_SIZE):
                b_del = planned_files[off_del : off_del + BATCH_SIZE]
                op["stage"] = f"Eliminando originales · lote {(off_del // BATCH_SIZE) + 1}/{del_batches}"
                for item_del in b_del:
                    path_del = item_del[0]
                    try:
                        _eliminar_origen_seguro(path_del)
                        if _reg is not None:
                            _reg.info("local_origen_eliminado", origen=str(path_del))
                    except Exception as exc:
                        deleted_errors.append(f"{path_del.name}: {exc}")
                        if _reg is not None:
                            _reg.aviso("local_origen_no_eliminado", origen=str(path_del), causa=str(exc))
                time.sleep(0.001)
            for src_item in resolved_sources:
                if src_item.is_dir():
                    _prune_empty_dirs(src_item)

    skipped_names = [x["rel_path"] for x in skipped]
    skipped_note = ""
    if skipped_names:
        preview = ", ".join(skipped_names[:5])
        if len(skipped_names) > 5:
            preview += f" y {len(skipped_names) - 5} más"
        skipped_note = f"\nOmitidos por ya existir ({len(skipped_names)}): {preview}."

    imported_count = len(planned_files)
    if not imported_count and skipped_names:
        if delete_source and delete_skipped:
            if deleted_errors:
                msg = (
                    f"Todos los elementos ya existían y fueron omitidos ({len(skipped_names)}), "
                    f"pero no se pudieron eliminar algunos originales: {'; '.join(deleted_errors[:3])}"
                    + skipped_note
                )
            else:
                msg = (
                    f"Todos los elementos ya existían y fueron omitidos ({len(skipped_names)}). "
                    f"Los originales omitidos fueron eliminados tras tu confirmación."
                    + skipped_note
                )
        else:
            msg = (
                f"Todos los elementos ya existían en la bóveda y fueron omitidos ({len(skipped_names)}). "
                f"Los originales se conservaron."
                + skipped_note
            )
    elif delete_source:
        if deleted_errors:
            msg = (
                f"Importación terminada ({imported_count} archivos), pero no se pudieron eliminar "
                f"algunos originales: {'; '.join(deleted_errors[:3])}"
                + skipped_note
            )
        elif skipped_names and not delete_skipped:
            msg = (
                f"Importación terminada ({imported_count} archivos nuevos). "
                f"Los originales nuevos fueron eliminados; los {len(skipped_names)} omitidos se conservaron."
                + skipped_note
            )
        elif skipped_names and delete_skipped:
            msg = (
                f"Importación terminada ({imported_count} archivos nuevos, {len(skipped_names)} omitidos). "
                f"Todos los originales fueron eliminados."
                + skipped_note
            )
        else:
            msg = (
                f"Importación terminada ({imported_count} archivos). Los originales fueron eliminados."
                if imported_count != 1
                else "Importación terminada. El original fue eliminado."
            )
    else:
        msg = (
            f"Importación terminada ({imported_count} archivos). Los originales se conservaron."
            if imported_count != 1
            else "Importación terminada. Los originales se conservaron."
        ) + skipped_note

    if _reg is not None:
        _reg.info(
            "local_import_ok",
            boveda=str(vault),
            archivos=imported_count,
            omitidos=len(skipped_names),
            bytes=int(op.get("done") or total),
            lotes=total_batches,
            eliminar_origen=bool(delete_source),
            eliminar_omitidos=bool(delete_skipped),
        )
    return {
        "message": msg,
        "files": imported_count,
        "skipped": skipped_names,
        "skipped_count": len(skipped_names),
        "deleted": bool(delete_source and not deleted_errors),
        "deleted_skipped": bool(delete_source and delete_skipped and not deleted_errors),
    }

_WIN_BAD = set('<>:"|?*')
_WIN_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

def _safe_export(name):
    name = _safe(name)
    if os.name != "nt":
        return name
    clean = "".join("_" if (c in _WIN_BAD or ord(c) < 32) else c for c in name).rstrip(" .") or "_"
    if clean.split(".", 1)[0].upper() in _WIN_RESERVED:
        clean = "_" + clean
    return clean

def _export(s, ident, output, op, entries=None):
    nodes={n["id"]:n for n in s["nodes"]}
    raw_ids=list(entries) if entries else ([ident] if ident else [])
    if not raw_ids: raise VaultError("Selecciona al menos un elemento para exportar.")
    dedup_ids=list(dict.fromkeys(raw_ids))
    for eid in dedup_ids:
        if eid not in nodes: raise VaultError("Elemento no válido.")
    id_set=set(dedup_ids)
    def _has_selected_ancestor(eid):
        cur=nodes[eid].get("parent") or ""
        seen={eid}
        while cur and cur in nodes and cur not in seen:
            if cur in id_set: return True
            seen.add(cur)
            cur=nodes[cur].get("parent") or ""
        return False
    roots=[nodes[eid] for eid in dedup_ids if not _has_selected_ancestor(eid)]
    out=Path(output).expanduser().resolve(strict=True)
    if not out.is_dir() or out == s["path"] or s["path"] in out.parents:
        raise VaultError("El destino debe ser una carpeta fuera de la bóveda.")
    root_names=[]
    seen_names=set()
    for root in roots:
        rname=_safe_export(root["name"])
        if rname.casefold() in seen_names:
            raise VaultError(f"Hay más de un elemento llamado «{rname}» en la selección.")
        seen_names.add(rname.casefold())
        target=out/rname
        if target.exists():
            raise VaultError(f"El destino «{rname}» ya existe. Elige otra carpeta; no se sobrescribe.")
        root_names.append((root, rname, target))
    chosen_dirs=[]
    chosen_files=[]
    children_by_parent={}
    for node_item in s["nodes"]:
        children_by_parent.setdefault(node_item["parent"], []).append(node_item)
    for ch_list in children_by_parent.values():
        ch_list.sort(key=lambda x: (not x["dir"], x["name"].casefold()))

    stack_exp=[(root, Path()) for root, _rname, _target in reversed(root_names)]
    mapped_exp=0
    while stack_exp:
        _check(op)
        n, rel = stack_exp.pop()
        safe_n = _safe_export(n["name"])
        cur_rel = rel / safe_n
        mapped_exp += 1
        if mapped_exp % BATCH_SIZE == 0:
            time.sleep(0.001)
        if n["dir"]:
            chosen_dirs.append(cur_rel)
            for child in reversed(children_by_parent.get(n["id"], ())):
                stack_exp.append((child, cur_rel))
        else:
            chosen_files.append((n, cur_rel))

    total=sum(n["size"] for n,_ in chosen_files)
    if shutil.disk_usage(out).free < total+1024*1024: raise VaultError("Espacio insuficiente para exportar.")
    work=out/(".mixcoara-export-"+_id()); work.mkdir()
    _phase(op,"Descifrando y verificando",total)
    op["files"]=0
    op["files_total"]=len(chosen_files)
    try:
        for dir_rel in chosen_dirs:
            _check(op)
            (work/dir_rel).mkdir(parents=True,exist_ok=True)
        total_exp_batches = max(1, (len(chosen_files) + BATCH_SIZE - 1) // BATCH_SIZE) if chosen_files else 0
        for off_exp in range(0, len(chosen_files), BATCH_SIZE):
            batch_exp = chosen_files[off_exp : off_exp + BATCH_SIZE]
            batch_exp_num = (off_exp // BATCH_SIZE) + 1
            op["stage"] = f"Lote {batch_exp_num}/{total_exp_batches} ({len(batch_exp)} archivos)"
            for n,rel in batch_exp:
                _check(op); dest=work/rel
                dest.parent.mkdir(parents=True,exist_ok=True);op["current"]=str(rel)
                blob=s["path"]/"d"/(n["id"]+".gcm")
                if blob.is_symlink(): raise VaultError("Enlace no permitido en la bóveda.")
                _crypt_file(s,blob,dest,n["id"],op,True)
                if dest.stat().st_size != n["size"]: raise VaultError("Tamaño descifrado no válido.")
                if _fechas is not None and n.get("mtime"):
                    _fechas.preservar_fechas(float(n["mtime"]), dest)
                op["files"]+=1
                _rep_item(op,"OK",n["name"],str(out/rel),n["id"],n["size"])
            time.sleep(0.002)
        _check(op)
        for _root, rname, target in root_names:
            if target.exists(): raise VaultError(f"El destino «{rname}» ya existe; no se sobrescribe.")
        for _root, rname, target in root_names:
            os.replace(work/rname,target)
        dest_log = str(root_names[0][2]) if len(root_names) == 1 else str(out)
        if _reg is not None:
            _reg.info("local_export_ok", boveda=str(s["path"]), destino=dest_log, archivos=op["files"], elementos=len(root_names))
        if len(root_names) == 1:
            return {"message":"Copia descifrada exportada: "+str(root_names[0][2])}
        return {"message":f"Copia descifrada exportada ({len(root_names)} elementos, {op['files']} archivos): {out}"}
    finally:
        if work.exists(): shutil.rmtree(work)

def start(sid, kind, source="", parent="", entry="", output="", sources=None, entries=None, delete_source=False, delete_skipped=False, new_parent="", new_name="", new_path=""):
    s=_session(sid)
    if kind not in ("import","export","relocate","check_import"): raise VaultError("Operación no válida.")
    if any(x["path"]==s["path"] and x["busy"] for x in _sessions.values()):
        raise VaultError("Ya hay una operación sobre esta bóveda.")
    # No se permite una segunda sesión que pueda sobrescribir un índice obsoleto.
    if kind != "check_import" and sum(x["path"]==s["path"] for x in _sessions.values())>1:
        raise VaultError("Bloquea las otras sesiones de esta bóveda antes de modificarla.")
    s["busy"]=True; oid=_id()
    op={"report_path":"","phase":"Preparando","stage":"","done":0,"total":0,"files":0,"files_total":0,"current":"","start":time.monotonic(),"finished":False,"cancel":False,"error":"","result":{}}
    _ops[oid]=op
    if _rep is not None and kind in ("import", "export"):
        try:
            r=_rep.OperationReport("importacion" if kind=="import" else "exportacion","local",oid,
                                   boveda=s["path"].name,destino=(output if kind=="export" else s["path"].name))
            op["_rep"]=r; op["report_path"]=str(r.path or "")
        except Exception: pass
    def run():
        err=""
        try:
            if kind == "check_import":
                with _guard:
                    vpath = s["path"]
                    bnodes = copy.deepcopy(s["nodes"])
                op["result"]=_run_check_import(vpath,bnodes,source=source,parent=parent,sources=sources,op=op)
            elif kind == "import":
                op["result"]=_import(s,source,parent,op,sources=sources,delete_source=bool(delete_source),delete_skipped=bool(delete_skipped))
            elif kind == "export":
                op["result"]=_export(s,entry,output,op,entries=entries)
            else:
                op["result"]=_relocate(s,new_parent=new_parent,new_name=new_name,new_path=new_path,op=op)
        except Exception as e:
            err=str(e) or type(e).__name__; op["error"]=err
            if _reg is not None and not op["cancel"]:
                _reg.error("local_operacion_fallo", exc=e, tipo=kind, boveda=str(s["path"]))
        finally:
            r=op.get("_rep")
            if r is not None:
                try:
                    if err: r.item("ERROR","","","",0,err)
                    r.cerrar("CANCELADO" if op["cancel"] else ("ERROR" if err else "COMPLETADO"),err)
                except Exception: pass
            with _guard:
                op["phase"]="Finalizado"
                s["busy"]=False
                op["finished"]=True
    threading.Thread(target=run,daemon=True).start()
    return {"operation":oid}

def poll(oid):
    op=_ops.get(oid)
    if not op: raise VaultError("Operación no encontrada.")
    snap = {k: v for k, v in op.items() if not k.startswith("_")}
    elapsed = max(0.0, time.monotonic() - float(op.get("start") or 0.0))
    done = int(op.get("done") or 0)
    total = int(op.get("total") or 0)
    speed = (done / elapsed) if (elapsed > 0.05 and done > 0) else 0.0
    eta = ((total - done) / speed) if (speed > 0 and total > done) else None
    snap["elapsed"] = elapsed
    snap["speed"] = speed
    snap["eta"] = eta
    return snap

def cancel(oid):
    if oid in _ops: _ops[oid]["cancel"]=True
    return {}

def forget(oid):
    if oid in _ops and _ops[oid]["finished"]: del _ops[oid]
    return {}

def dispatch(action, payload="{}"):
    args = {}
    try:
        args=json.loads(payload)
        if action == "check_import":
            data=check_import(**args)
        else:
            with _guard:
                funcs={
                    "create":create,"open":open_vault,"recover":recover,"list":list_entries,
                    "search":search_entries,"report":export_report,"list_dirs":list_dirs,
                    "mkdir":mkdir,"rename":rename_entry,"move":move_entries,"delete":delete_entry,
                    "relocate":relocate_vault,
                    "close":close,"start":start,"poll":poll,"cancel":cancel,"forget":forget
                }
                if action not in funcs: raise VaultError("Acción no válida.")
                data=funcs[action](**args)
        if _reg is not None and action in ("create", "open", "recover", "close", "relocate"):
            _reg.info("local_vault_" + action + "_ok", ruta=args.get("path", ""), sid=data.get("session", args.get("sid", "")))
        return json.dumps({"ok":True,"data":data},ensure_ascii=False)
    except Exception as e:
        if _reg is not None:
            safe_ctx = {k: v for k, v in args.items() if k not in ("password", "new_password", "recovery")}
            _reg.error("local_vault_error", exc=e, accion=action, archivo_error=getattr(e, "filename", ""), **safe_ctx)
        return json.dumps({"ok":False,"message":str(e) or type(e).__name__},ensure_ascii=False)
