"""Quiet-period monitor for plain files dropped into a Mixcoara inbox."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import threading
import time
from typing import Callable, Dict, Optional, Tuple

_LOG = logging.getLogger("mixcoara.inbox")
Signature = Tuple[int, int, int]
TreeSignature = Tuple[Tuple[str, Signature], ...]


def inbox_directory(download_dir: str | Path, mode: str) -> Path:
    if mode not in ("local", "cloud"):
        raise ValueError("El destino de la carpeta de entrada no es válido.")
    name = "Entrada local" if mode == "local" else "Entrada nube"
    path = Path(download_dir).expanduser() / "Mixcoara" / name
    path.mkdir(parents=True, exist_ok=True)
    return path


class InboxMonitor:
    """Wait for a continuous quiet period before importing direct child entries."""

    def __init__(
        self,
        path: str | Path,
        import_file: Callable[[Path], bool],
        *,
        quiet_seconds: float = 300,
        poll_seconds: float = 1,
        on_error: Optional[Callable[[Path, Exception], None]] = None,
    ) -> None:
        if quiet_seconds <= 0 or poll_seconds <= 0:
            raise ValueError("Los intervalos del monitor deben ser mayores que cero.")
        self.path = Path(path).expanduser().resolve()
        self.import_file = import_file
        self.quiet_seconds = quiet_seconds
        self.poll_seconds = poll_seconds
        self.on_error = on_error or self._log_error
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._handled: Dict[str, TreeSignature] = {}

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self.path.mkdir(parents=True, exist_ok=True)
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name=f"MixcoaraInbox-{self.path.name}",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: Optional[float] = None) -> bool:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    @staticmethod
    def _log_error(path: Path, error: Exception) -> None:
        _LOG.error(
            "No se pudo procesar archivo de entrada: %s (%s: %s)",
            path,
            type(error).__name__,
            error,
        )

    def _snapshot(self) -> Dict[str, Signature]:
        current: Dict[str, Signature] = {}
        pending = [self.path]
        while pending:
            directory = pending.pop()
            with os.scandir(directory) as entries:
                for entry in entries:
                    relative = Path(entry.path).relative_to(self.path).as_posix()
                    if directory == self.path and (
                        entry.name.startswith(".") or entry.name.endswith(".part")
                    ):
                        continue
                    try:
                        if not entry.is_file(follow_symlinks=False) and not entry.is_dir(
                            follow_symlinks=False
                        ):
                            continue
                        info = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    current[relative] = (
                        int(info.st_size),
                        int(info.st_mtime_ns),
                        int(getattr(info, "st_ino", 0)),
                    )
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(Path(entry.path))
        return current

    @staticmethod
    def _entry_signature(snapshot: Dict[str, Signature], name: str) -> TreeSignature:
        prefix = name + "/"
        return tuple(
            sorted(
                (relative, signature)
                for relative, signature in snapshot.items()
                if relative == name or relative.startswith(prefix)
            )
        )

    def _run(self) -> None:
        previous: Optional[Dict[str, Signature]] = None
        quiet_since: Optional[float] = None
        while not self._stop.is_set():
            try:
                current = self._snapshot()
                now = time.monotonic()
                if current != previous:
                    quiet_since = now if current else None
                    previous = current
                elif not current:
                    quiet_since = None
                elif quiet_since is not None and now - quiet_since >= self.quiet_seconds:
                    self._process_ready(current)
                    quiet_since = time.monotonic() if current else None
                self._stop.wait(self.poll_seconds)
            except Exception as error:
                try:
                    self.on_error(self.path, error)
                except Exception:
                    _LOG.exception("El callback de error del monitor falló.")
                self._stop.wait(self.poll_seconds)

    def _process_ready(self, snapshot: Dict[str, Signature]) -> None:
        names = [name for name in snapshot if "/" not in name]
        for name in names:
            if self._stop.is_set():
                return
            signature = self._entry_signature(snapshot, name)
            if self._handled.get(name) == signature:
                continue
            path = self.path / name
            try:
                if self._entry_signature(self._snapshot(), name) != signature:
                    continue
                imported = self.import_file(path)
                if not imported:
                    self._handled[name] = signature
                    self.on_error(
                        path,
                        RuntimeError(
                            "No se confirmó una importación nueva; el original se conservó."
                        ),
                    )
                    continue
                if self._entry_signature(self._snapshot(), name) != signature:
                    raise RuntimeError(
                        "El elemento cambió durante su importación; se conservó el original."
                    )
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            except FileNotFoundError:
                continue
            except Exception as error:
                self.on_error(path, error)
                if not path.exists():
                    self._handled[name] = signature
            else:
                self._handled.pop(name, None)
