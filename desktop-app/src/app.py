"""Ventana principal de Mixcoara Desktop (CustomTkinter + 5 pestañas + 8 temas)."""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

import customtkinter as ctk
from PIL import Image

from . import backend, paths
from .secure_store import DesktopStore, VaultConfig
from .tabs.about_tab import AboutTab
from .tabs.local_tab import LocalTab
from .tabs.logs_tab import LogsTab
from .tabs.settings_tab import SettingsTab
from .tabs.vault_tab import VaultTab
from .themes import ThemePalette, get_theme
from .widgets import (
    MessageModal,
    ProgressModal,
    font_body,
    font_small,
    font_title,
    make_primary_button,
    make_secondary_button,
)
from .win_helpers import ensure_ico, set_prevent_sleep

TABS: List[Tuple[str, str, str]] = [
    ("EXPLORER", "Bóveda", "Explorador en la nube (WebDAV)"),
    ("LOCAL_VAULT", "Local", "Bóvedas locales independientes"),
    ("CONFIGURACION", "Configuración", "Conexión, bóveda, almacenamiento y temas"),
    ("LOGS", "Bitácora", "Registro técnico de actividad"),
    ("ABOUT", "Acerca de", "Información y registro de cambios"),
]


class MixcoaraDesktopApp(ctk.CTk):
    def __init__(self) -> None:
        self.store = DesktopStore()
        self.theme: ThemePalette = get_theme(self.store.load_theme())
        ctk.set_appearance_mode(self.theme.appearance_mode)

        super().__init__()
        self.title(f"Mixcoara v{backend.APP_VERSION}")
        self.geometry("1040x720")
        self.minsize(820, 580)
        self.configure(fg_color=self.theme.background)

        # Ícono de ventana (.ico)
        ico = ensure_ico(paths.icon_image_path(), paths.icon_ico_path())
        if ico is not None:
            try:
                self.iconbitmap(default=str(ico))
            except Exception:
                pass

        # Caché de imágenes (CTkImage por tamaño)
        self._icon_cache: Dict[int, ctk.CTkImage] = {}
        self._logo_cache: Dict[int, ctk.CTkImage] = {}

        # Estado general
        self.section: str = "home"  # "home" | "workspace"
        self.active_tab: str = "LOCAL_VAULT"
        self.settings_subtab: str = "config"
        self.prevent_sleep: bool = self.store.load_prevent_sleep()
        self._busy_ops: int = 0
        self._status_text: str = ""
        self._inbox_monitor_paths: Dict[str, str] = {}

        # Estado WebDAV
        saved_cfg = self.store.load_config()
        self.cloud_config: VaultConfig = saved_cfg or VaultConfig()
        self.pending_saved_check: bool = saved_cfg is not None
        self.crypto_ready: bool = False
        self.crypto_error: str = ""
        self.cloud_screen: str = "CHECKING"
        self.cloud_session_id: Optional[str] = None
        self.cloud_verified_password: Optional[str] = None
        self.cloud_recovery_key: str = ""
        self.cloud_root_uuid: str = ""
        self.cloud_breadcrumbs: List[Tuple[str, str]] = []
        self.cloud_entries: List[Dict[str, Any]] = []
        self.cloud_selected_ids: set[str] = set()
        self.cloud_visible: bool = False
        self.cloud_search_query: str = ""

        # Transferencia WebDAV activa
        self._active_webdav_op_id: str = ""
        self._webdav_progress_modal: Optional[ProgressModal] = None

        # Estado Bóveda local
        self.local_session_id: str = ""
        self.local_verified_password: Optional[str] = None
        self.local_path: str = ""
        self.local_parent: str = ""
        self.local_crumbs: List[Tuple[str, str]] = []
        self.local_entries: List[Dict[str, Any]] = []
        self.local_selected_ids: set[str] = set()
        self.local_visible: bool = False
        self.local_legacy_mode: bool = False
        self.local_search_query: str = ""

        # Bitácora
        self.log_text: str = ""

        # Cola thread-safe para actualizar la UI desde hilos de fondo
        self._ui_queue: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._draining_ui: bool = False
        self._closing: bool = False

        # Referencias UI
        self._status_lbl: Optional[ctk.CTkLabel] = None
        self._content_frame: Optional[ctk.CTkFrame] = None
        self._current_tab_widget: Optional[ctk.CTkFrame] = None

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._render_root()
        self.after(30, self._drain_ui_queue)
        self.after(60, self._run_startup_tasks)

    def run_on_ui(self, fn: Callable[[], None]) -> None:
        """Encola un callback para ejecutarlo de forma segura en el hilo principal de Tk."""
        if not self._closing:
            self._ui_queue.put(fn)

    def _drain_ui_queue(self) -> None:
        if self._closing or self._draining_ui:
            return
        self._draining_ui = True
        try:
            while not self._closing:
                try:
                    fn = self._ui_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    fn()
                except Exception as exc:
                    backend.log_error("ui_callback_error", exc=exc)
        finally:
            self._draining_ui = False
            if not self._closing:
                self.after(30, self._drain_ui_queue)

    # ------------------------------------------------------------------
    # Recursos gráficos
    # ------------------------------------------------------------------
    def icon_image(self, size: int = 48) -> Optional[ctk.CTkImage]:
        if size in self._icon_cache:
            return self._icon_cache[size]
        p = paths.icon_image_path()
        if not p.is_file():
            return None
        try:
            with Image.open(p) as im:
                rgba = im.convert("RGBA")
                img = ctk.CTkImage(light_image=rgba, dark_image=rgba, size=(size, size))
                self._icon_cache[size] = img
                return img
        except Exception:
            return None

    def logo_image(self, height: int = 140) -> Optional[ctk.CTkImage]:
        if height in self._logo_cache:
            return self._logo_cache[height]
        p = paths.logo_image_path()
        if not p.is_file():
            return self.icon_image(height)
        try:
            with Image.open(p) as im:
                rgba = im.convert("RGBA")
                w, h = rgba.size
                target_w = max(1, int(round(w * (height / max(1, h)))))
                img = ctk.CTkImage(light_image=rgba, dark_image=rgba, size=(target_w, height))
                self._logo_cache[height] = img
                return img
        except Exception:
            return self.icon_image(height)

    # ------------------------------------------------------------------
    # Diagnóstico criptográfico inicial + limpieza de temporales
    # ------------------------------------------------------------------
    def _run_startup_tasks(self) -> None:
        self.cloud_screen = "CHECKING"
        self.crypto_ready = False
        self.crypto_error = ""

        def _worker() -> None:
            try:
                backend.cleanup_temp_files()
            except Exception:
                pass
            res = backend.self_test()

            def _done() -> None:
                if res.ok:
                    self.crypto_ready = True
                    self.crypto_error = ""
                    self.cloud_screen = "CONNECTION"
                else:
                    self.crypto_ready = False
                    self.crypto_error = res.message or "Falló la prueba criptográfica."
                    self.cloud_screen = "CHECKING"
                if self.section == "workspace" and self.active_tab == "EXPLORER":
                    self._mount_active_tab()

            self.run_on_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def retry_self_test(self) -> None:
        self._run_startup_tasks()
        if self.section == "workspace" and self.active_tab == "EXPLORER":
            self._mount_active_tab()

    # ------------------------------------------------------------------
    # Estado global, tema y barra de estado
    # ------------------------------------------------------------------
    def is_busy(self) -> bool:
        return self._busy_ops > 0 or bool(self._active_webdav_op_id)

    def set_busy(self, busy: bool) -> None:
        if busy:
            self._busy_ops += 1
        else:
            self._busy_ops = max(0, self._busy_ops - 1)

    def set_status(self, text: str) -> None:
        self._status_text = text
        if self._status_lbl is not None and self._status_lbl.winfo_exists():
            self._status_lbl.configure(text=text or f"Mixcoara v{backend.APP_VERSION} · Listo")

    def set_theme(self, theme_id: str) -> None:
        self.theme = get_theme(theme_id)
        self.store.save_theme(self.theme.id)
        ctk.set_appearance_mode(self.theme.appearance_mode)
        self.configure(fg_color=self.theme.background)
        self._render_root()

    def set_prevent_sleep_pref(self, enabled: bool) -> None:
        self.prevent_sleep = bool(enabled)
        self.store.save_prevent_sleep(self.prevent_sleep)

    def start_inbox_monitor(self, mode: str, session_id: str) -> None:
        self._inbox_monitor_paths[mode] = "iniciando"

        def _worker() -> None:
            res = backend.start_inbox_monitor(mode, session_id)

            def _done() -> None:
                if res.ok:
                    path = str((res.data or {}).get("path") or "")
                    self._inbox_monitor_paths[mode] = path
                    if path:
                        self.set_status(
                            f"Entrada {mode}: {path} · importa tras 5 minutos sin cambios"
                        )
                else:
                    self._inbox_monitor_paths.pop(mode, None)
                    MessageModal(
                        self,
                        self.theme,
                        "No se pudo vigilar la carpeta de entrada",
                        res.message or "No se pudo iniciar el monitor de entrada.",
                        is_error=True,
                    )

            self.run_on_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Render raíz: Inicio vs Espacio de trabajo (5 pestañas)
    # ------------------------------------------------------------------
    def _render_root(self) -> None:
        for child in self.winfo_children():
            child.destroy()
        self._status_lbl = None
        self._content_frame = None
        self._current_tab_widget = None

        if self.section == "home":
            self._render_home()
        else:
            self._render_workspace()

    def _render_home(self) -> None:
        theme = self.theme
        outer = ctk.CTkFrame(self, fg_color=theme.background, corner_radius=0)
        outer.pack(fill="both", expand=True)

        center = ctk.CTkFrame(
            outer,
            fg_color=theme.surface,
            corner_radius=22,
            border_width=1,
            border_color=theme.border_color,
            width=480,
        )
        center.place(relx=0.5, rely=0.5, anchor="center")

        inner = ctk.CTkFrame(center, fg_color="transparent")
        inner.pack(padx=38, pady=34)

        icon = self.icon_image(92)
        if icon is not None:
            ctk.CTkLabel(inner, image=icon, text="").pack(pady=(0, 12))

        ctk.CTkLabel(
            inner,
            text="Mixcoara",
            text_color=theme.on_surface,
            font=font_title(28, bold=True),
        ).pack()
        ctk.CTkLabel(
            inner,
            text="Tu espacio de archivos cifrados",
            text_color=theme.primary,
            font=font_body(15, bold=True),
        ).pack(pady=(4, 8))
        ctk.CTkLabel(
            inner,
            text="Elige cómo quieres trabajar. Puedes cambiar de modalidad en cualquier momento desde la barra de navegación.",
            text_color=theme.on_surface_variant,
            font=font_body(12),
            wraplength=390,
            justify="center",
        ).pack(pady=(0, 22))

        make_primary_button(
            inner,
            theme,
            text="Trabajar en local · sin conexión",
            height=46,
            width=360,
            command=lambda: self._enter_workspace("LOCAL_VAULT"),
        ).pack(pady=(0, 10))

        make_secondary_button(
            inner,
            theme,
            text="Conectar a la nube · WebDAV",
            height=46,
            width=360,
            command=lambda: self._enter_workspace("EXPLORER"),
        ).pack(pady=(0, 16))

        ctk.CTkLabel(
            inner,
            text="Las bóvedas locales no requieren una cuenta ni conexión WebDAV.",
            text_color=theme.on_surface_variant,
            font=font_small(11),
            wraplength=360,
            justify="center",
        ).pack()

    def _enter_workspace(self, tab_id: str) -> None:
        self.active_tab = tab_id
        self.section = "workspace"
        self._render_root()

    def _render_workspace(self) -> None:
        theme = self.theme

        # Contenedor principal: barra lateral izquierda + área derecha
        shell = ctk.CTkFrame(self, fg_color=theme.background, corner_radius=0)
        shell.pack(fill="both", expand=True)

        # --- Sidebar izquierda (5 pestañas + Inicio) ---
        sidebar = ctk.CTkFrame(
            shell,
            width=220,
            fg_color=theme.surface,
            corner_radius=0,
            border_width=0,
        )
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        brand_row = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand_row.pack(fill="x", padx=16, pady=(18, 14))
        small_icon = self.icon_image(36)
        if small_icon is not None:
            ctk.CTkLabel(brand_row, image=small_icon, text="").pack(side="left", padx=(0, 10))
        brand_col = ctk.CTkFrame(brand_row, fg_color="transparent")
        brand_col.pack(side="left", fill="x")
        ctk.CTkLabel(
            brand_col,
            text="Mixcoara",
            text_color=theme.on_surface,
            font=font_title(17, bold=True),
            anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            brand_col,
            text=f"v{backend.APP_VERSION} · Windows",
            text_color=theme.on_surface_variant,
            font=font_small(10),
            anchor="w",
        ).pack(fill="x")

        ctk.CTkFrame(sidebar, height=1, fg_color=theme.border_color).pack(fill="x", padx=14, pady=(0, 12))

        for tab_id, label, _subtitle in TABS:
            is_sel = tab_id == self.active_tab
            btn = ctk.CTkButton(
                sidebar,
                text=f"  {'●' if is_sel else '○'}   {label}",
                anchor="w",
                height=42,
                corner_radius=10,
                fg_color=theme.primary_container if is_sel else "transparent",
                hover_color=theme.surface_hover,
                text_color=theme.on_primary_container if is_sel else theme.on_surface,
                font=font_body(13, bold=is_sel),
                command=lambda tid=tab_id: self.switch_tab(tid),
            )
            btn.pack(fill="x", padx=12, pady=3)

        # Separador y botón Volver a Inicio abajo
        bottom_side = ctk.CTkFrame(sidebar, fg_color="transparent")
        bottom_side.pack(side="bottom", fill="x", padx=12, pady=14)
        ctk.CTkFrame(bottom_side, height=1, fg_color=theme.border_color).pack(fill="x", pady=(0, 10))
        make_secondary_button(
            bottom_side,
            theme,
            text="← Volver a Inicio",
            height=36,
            command=self.go_home,
        ).pack(fill="x")

        # Línea divisoria vertical
        ctk.CTkFrame(shell, width=1, fg_color=theme.border_color).pack(side="left", fill="y")

        # --- Área principal derecha ---
        right = ctk.CTkFrame(shell, fg_color=theme.background, corner_radius=0)
        right.pack(side="left", fill="both", expand=True)

        # Cabecera de pestaña
        sub_map = {tid: (lbl, sub) for tid, lbl, sub in TABS}
        cur_lbl, cur_sub = sub_map.get(self.active_tab, ("Mixcoara", ""))
        header = ctk.CTkFrame(right, fg_color=theme.background, corner_radius=0)
        header.pack(fill="x", padx=24, pady=(14, 6))
        ctk.CTkLabel(
            header,
            text=cur_lbl,
            text_color=theme.on_surface,
            font=font_title(19, bold=True),
            anchor="w",
        ).pack(side="left")
        ctk.CTkLabel(
            header,
            text=f"  ·  {cur_sub}",
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
        ).pack(side="left", pady=(3, 0))

        # Contenedor dinámico de la pestaña
        self._content_frame = ctk.CTkFrame(right, fg_color=theme.background, corner_radius=0)
        self._content_frame.pack(fill="both", expand=True)

        # Barra de estado inferior
        status_bar = ctk.CTkFrame(right, height=28, fg_color=theme.surface, corner_radius=0)
        status_bar.pack(fill="x", side="bottom")
        status_bar.pack_propagate(False)
        self._status_lbl = ctk.CTkLabel(
            status_bar,
            text=self._status_text or f"Mixcoara v{backend.APP_VERSION} · Listo",
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
        )
        self._status_lbl.pack(fill="x", padx=16, pady=4)

        self._mount_active_tab()

    def _mount_active_tab(self) -> None:
        if self._content_frame is None or not self._content_frame.winfo_exists():
            return
        for child in self._content_frame.winfo_children():
            child.destroy()

        if self.active_tab == "EXPLORER":
            widget = VaultTab(self._content_frame, self)
        elif self.active_tab == "LOCAL_VAULT":
            widget = LocalTab(self._content_frame, self)
        elif self.active_tab == "CONFIGURACION":
            widget = SettingsTab(self._content_frame, self)
        elif self.active_tab == "LOGS":
            widget = LogsTab(self._content_frame, self)
        else:
            widget = AboutTab(self._content_frame, self)

        self._current_tab_widget = widget
        widget.pack(fill="both", expand=True)

    # ------------------------------------------------------------------
    # Navegación y bloqueo de sesiones
    # ------------------------------------------------------------------
    def switch_tab(self, tab_id: str) -> None:
        if self.is_busy():
            MessageModal(
                self,
                self.theme,
                "Operación en curso",
                "Espera a que termine o cancela la operación actual antes de cambiar de pestaña.",
            )
            return
        if tab_id != "EXPLORER":
            self.cloud_visible = False
            self.cloud_selected_ids.clear()
        if tab_id != "LOCAL_VAULT":
            self.local_visible = False
            self.local_selected_ids.clear()
        self.active_tab = tab_id
        self._render_root()

    def go_home(self) -> None:
        if self.is_busy():
            MessageModal(
                self,
                self.theme,
                "Operación en curso",
                "Espera a que termine la operación actual antes de volver a Inicio.",
            )
            return
        self.lock_local_vault(rerender=False)
        self.lock_cloud_vault(go_unlock=False, rerender=False)
        self.section = "home"
        self._render_root()

    def open_edit_connection(self) -> None:
        if self.is_busy():
            return
        self.lock_cloud_vault(go_unlock=False, rerender=False)
        self.cloud_screen = "CONNECTION"
        self.active_tab = "EXPLORER"
        self.section = "workspace"
        self._render_root()

    def lock_cloud_vault(self, go_unlock: bool = True, rerender: bool = True) -> None:
        sid = self.cloud_session_id
        if sid:
            def _close_cloud() -> None:
                res = backend.close_session(sid)
                if res.ok:
                    self.run_on_ui(lambda: self._inbox_monitor_paths.pop("cloud", None))
                else:
                    self.run_on_ui(
                        lambda: MessageModal(
                            self,
                            self.theme,
                            "No se pudo detener el monitor",
                            res.message or "La bóveda sigue abierta mientras termina la importación.",
                            is_error=True,
                        )
                    )

            threading.Thread(target=_close_cloud, daemon=True).start()
        self.cloud_session_id = None
        self.cloud_verified_password = None
        self.cloud_visible = False
        self.cloud_entries = []
        self.cloud_breadcrumbs = []
        self.cloud_selected_ids.clear()
        self.cloud_search_query = ""
        self.local_legacy_mode = False
        if go_unlock:
            self.cloud_screen = "UNLOCK"
        elif self.cloud_screen == "VAULT":
            self.cloud_screen = "UNLOCK" if self.cloud_config.is_complete() else "CONNECTION"
        if rerender and self.section == "workspace":
            self._mount_active_tab()

    def lock_local_vault(self, rerender: bool = True) -> None:
        sid = self.local_session_id
        if sid:
            def _close_local() -> None:
                res = backend.close_local_session(sid)
                if res.ok:
                    self.run_on_ui(lambda: self._inbox_monitor_paths.pop("local", None))
                else:
                    self.run_on_ui(
                        lambda: MessageModal(
                            self,
                            self.theme,
                            "No se pudo detener el monitor",
                            res.message or "La bóveda sigue abierta mientras termina la importación.",
                            is_error=True,
                        )
                    )

            threading.Thread(target=_close_local, daemon=True).start()
        self.local_session_id = ""
        self.local_verified_password = None
        self.local_path = ""
        self.local_parent = ""
        self.local_crumbs = []
        self.local_entries = []
        self.local_selected_ids.clear()
        self.local_visible = False
        self.local_search_query = ""
        if rerender and self.section == "workspace":
            self._mount_active_tab()

    # ------------------------------------------------------------------
    # Motor unificado de transferencias WebDAV / .mixcoara con progreso
    # ------------------------------------------------------------------
    def run_webdav_transfer(
        self,
        title: str,
        launch_fn: Callable[[str], backend.BridgeResponse],
        on_completed: Callable[[Optional[dict]], None],
    ) -> None:
        if self.is_busy():
            return
        op_id = backend.new_op_id()
        self._active_webdav_op_id = op_id
        if self.prevent_sleep:
            set_prevent_sleep(True)

        self._webdav_progress_modal = ProgressModal(
            self,
            self.theme,
            title=title,
            on_cancel=self._cancel_webdav_op,
        )
        self.set_status(f"{title}…")

        def _launch() -> None:
            try:
                res = launch_fn(op_id)
            except Exception as exc:
                res = backend.BridgeResponse(False, "launch_error", str(exc), None)

            def _after() -> None:
                if not res.ok:
                    self._finish_webdav_transfer(
                        error=res.message or "No se pudo iniciar la operación.",
                        result=None,
                        on_completed=on_completed,
                    )
                    return
                self.after(180, lambda: self._poll_webdav_op(op_id, on_completed, 0))

            self.run_on_ui(_after)

        threading.Thread(target=_launch, daemon=True).start()

    def _cancel_webdav_op(self) -> None:
        op_id = self._active_webdav_op_id
        if op_id:
            threading.Thread(
                target=lambda: backend.cancel_operation(op_id), daemon=True
            ).start()

    def _poll_webdav_op(
        self,
        op_id: str,
        on_completed: Callable[[Optional[dict]], None],
        failures: int,
    ) -> None:
        if self._active_webdav_op_id != op_id:
            return

        def _worker() -> None:
            res = backend.poll_progress(op_id)

            def _ui() -> None:
                if not res.ok or not isinstance(res.data, dict):
                    if failures + 1 >= 8:
                        self._finish_webdav_transfer(
                            error="No se pudo leer el progreso de la operación.",
                            result=None,
                            on_completed=on_completed,
                        )
                    else:
                        self.after(200, lambda: self._poll_webdav_op(op_id, on_completed, failures + 1))
                    return

                p = res.data
                if self._webdav_progress_modal is not None:
                    self._webdav_progress_modal.update_webdav(p)

                if p.get("terminado"):
                    err = p.get("error")
                    rpath = str(p.get("report_path") or "")
                    if isinstance(err, str) and err.strip():
                        self._finish_webdav_transfer(err, None, on_completed, rpath)
                    else:
                        self._finish_webdav_transfer(None, p.get("resultado"), on_completed, rpath)
                else:
                    self.after(180, lambda: self._poll_webdav_op(op_id, on_completed, 0))

            self.run_on_ui(_ui)

        threading.Thread(target=_worker, daemon=True).start()

    def _finish_webdav_transfer(
        self,
        error: Optional[str],
        result: Any,
        on_completed: Callable[[Optional[dict]], None],
        report_path: str = "",
    ) -> None:
        self._active_webdav_op_id = ""
        set_prevent_sleep(False)
        self.set_status("")
        if self._webdav_progress_modal is not None:
            self._webdav_progress_modal.safe_close()
            self._webdav_progress_modal = None

        if error:
            extra = f"\n\nReporte guardado: {report_path}" if report_path else ""
            MessageModal(
                self, self.theme, "Operación interrumpida", error + extra, is_error=True,
                open_path=report_path or None,
            )
        else:
            on_completed(result if isinstance(result, dict) else None)
            if report_path:
                MessageModal(
                    self, self.theme, "Reporte guardado",
                    f"Se guardó el reporte de la operación:\n{report_path}",
                    open_path=report_path,
                )

    # ------------------------------------------------------------------
    # Cierre seguro de la aplicación
    # ------------------------------------------------------------------
    def _on_close(self) -> None:
        if self.is_busy():
            MessageModal(
                self,
                self.theme,
                "Operación en curso",
                "Cancela o espera a que termine la operación actual antes de cerrar Mixcoara.",
            )
            return
        if self._inbox_monitor_paths:
            self.iconify()
            self.set_status("Monitor de entrada activo; Mixcoara permanece abierta en segundo plano.")
            return
        self._closing = True
        self.cloud_verified_password = None
        self.local_verified_password = None
        set_prevent_sleep(False)
        try:
            if self.cloud_session_id:
                backend.close_session(self.cloud_session_id)
            if self.local_session_id:
                backend.close_local_session(self.local_session_id)
        except Exception:
            pass
        self.destroy()
