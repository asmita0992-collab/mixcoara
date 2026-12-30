"""Pestaña 1: Bóveda WebDAV (Conexión, Desbloqueo, Creación, Explorador)."""

from __future__ import annotations

import threading
from pathlib import Path
from tkinter import filedialog
from typing import Any, Callable, Dict, List, Optional, Tuple, TYPE_CHECKING

import customtkinter as ctk

from .. import backend, paths, quick_unlock
from ..quick_unlock_ui import attempt_quick_unlock, offer_hello_if_needed
from ..selection_helpers import (
    ExplorerSelectionController,
    is_text_input_focused,
    popup_context_menu,
)
from ..secure_store import VaultConfig
from ..widgets import (
    BaseModal,
    ConfirmModal,
    ExistingItemsModal,
    FolderPickerModal,
    HeroCard,
    MessageModal,
    PasswordEntry,
    ProgressModal,
    SummaryModal,
    TextPromptModal,
    font_body,
    font_mono,
    font_small,
    font_title,
    make_accent_button,
    make_card,
    make_danger_button,
    make_entry,
    make_primary_button,
    make_scrollable,
    make_secondary_button,
    make_section_label,
)
from ..win_helpers import format_bytes, format_file_meta

if TYPE_CHECKING:
    from ..app import MixcoaraDesktopApp


def _parse_errors(raw: Any) -> List[str]:
    out: List[str] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if isinstance(item, list) and len(item) >= 2:
            out.append(f"{item[0]}: {item[1]}")
        elif isinstance(item, dict):
            out.append(f"{item.get('item', '')}: {item.get('message', '')}")
        else:
            out.append(str(item))
    return out


class _UploadModal(BaseModal):
    def __init__(
        self,
        master,
        app: "MixcoaraDesktopApp",
        is_folder: bool,
        on_submit: Callable[[str, bool, bool], None],
    ) -> None:
        title = "Subir carpeta completa" if is_folder else "Subir archivo a la bóveda"
        super().__init__(master, app.theme, title, width=520, height=360)
        theme = app.theme

        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box, text=title, text_color=theme.primary, font=font_title(17, bold=True), anchor="w"
        ).pack(fill="x")
        ctk.CTkLabel(
            box,
            text=(
                "Cifra y replica la jerarquía de carpetas conservando nombres cifrados con AES-SIV."
                if is_folder
                else "Cifra y sube un archivo a la carpeta actual de la bóveda."
            ),
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
            justify="left",
            wraplength=470,
        ).pack(fill="x", pady=(4, 12))

        path_row = ctk.CTkFrame(box, fg_color="transparent")
        path_row.pack(fill="x", pady=(0, 10))
        entry = make_entry(
            path_row,
            theme,
            placeholder=r"C:\Users\...\carpeta" if is_folder else r"C:\Users\...\archivo.ext",
        )
        entry.pack(side="left", fill="x", expand=True)

        def _browse() -> None:
            picked = (
                filedialog.askdirectory(parent=self, title="Seleccionar carpeta")
                if is_folder
                else filedialog.askopenfilename(parent=self, title="Seleccionar archivo")
            )
            if picked:
                entry.delete(0, "end")
                entry.insert(0, picked)

        make_secondary_button(
            path_row, theme, text="Examinar…", width=105, height=38, command=_browse
        ).pack(side="left", padx=(8, 0))

        verify_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            box,
            text="Validar por separado después de subir (descargar y verificar GCM)",
            variable=verify_var,
            text_color=theme.on_surface,
            fg_color=theme.primary,
            hover_color=theme.primary_hover,
            checkmark_color=theme.on_primary,
            border_color=theme.border_color,
            font=font_body(12),
        ).pack(anchor="w", pady=(6, 8))

        delete_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            box,
            text="Destruir (eliminar) el original tras subir correctamente",
            variable=delete_var,
            text_color=theme.on_surface,
            fg_color=theme.danger_bg,
            hover_color=theme.danger_hover,
            checkmark_color="#FFFFFF",
            border_color=theme.border_color,
            font=font_body(12),
        ).pack(anchor="w", pady=(0, 14))

        btn_row = ctk.CTkFrame(box, fg_color="transparent")
        btn_row.pack(side="bottom", fill="x")

        def _go() -> None:
            raw = entry.get().strip().strip('"')
            p = Path(raw)
            if not raw or (is_folder and not p.is_dir()) or (not is_folder and not p.is_file()):
                MessageModal(
                    self,
                    theme,
                    "Ruta no válida",
                    f"Selecciona una {'carpeta' if is_folder else 'ruta de archivo'} existente.",
                    is_error=True,
                )
                return
            verify = bool(verify_var.get())
            delete_src = bool(delete_var.get())
            self.destroy()
            on_submit(str(p), verify, delete_src)

        make_secondary_button(btn_row, theme, text="Cancelar", width=110, command=self.destroy).pack(
            side="right", padx=(8, 0)
        )
        make_primary_button(
            btn_row,
            theme,
            text="Escanear y subir" if is_folder else "Subir archivo",
            width=160,
            command=_go,
        ).pack(side="right")


class _MultiUploadModal(BaseModal):
    def __init__(
        self,
        master,
        app: "MixcoaraDesktopApp",
        on_submit: Callable[[List[str], bool, bool], None],
    ) -> None:
        title = "Subir varios archivos a la bóveda"
        super().__init__(master, app.theme, title, width=560, height=520)
        theme = app.theme
        self._selected: List[str] = []
        self._size_cache: Dict[str, int] = {}
        self._render_gen: int = 0
        self._preview_limit: int = 50

        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box, text=title, text_color=theme.primary, font=font_title(17, bold=True), anchor="w"
        ).pack(fill="x")
        ctk.CTkLabel(
            box,
            text="Cifra y sube varios archivos a la carpeta actual de la bóveda (puedes añadir desde distintas carpetas).",
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
            justify="left",
            wraplength=510,
        ).pack(fill="x", pady=(4, 12))

        actions = ctk.CTkFrame(box, fg_color="transparent")
        actions.pack(fill="x", pady=(0, 8))

        def _browse() -> None:
            picked = filedialog.askopenfilenames(parent=self, title="Seleccionar archivos")
            if not picked:
                return
            existing = {str(Path(p)) for p in self._selected}
            for item in picked:
                norm = str(Path(item))
                if norm not in existing:
                    self._selected.append(norm)
                    existing.add(norm)
            _render_list()

        def _clear() -> None:
            self._selected.clear()
            self._size_cache.clear()
            self._preview_limit = 50
            _render_list()

        make_secondary_button(
            actions, theme, text="Seleccionar archivos…", width=175, height=36, command=_browse
        ).pack(side="left")
        make_secondary_button(
            actions, theme, text="Limpiar lista", width=110, height=36, command=_clear
        ).pack(side="left", padx=(8, 0))

        summary_lbl = ctk.CTkLabel(
            actions,
            text="0 archivos",
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="e",
        )
        summary_lbl.pack(side="right", fill="x", expand=True)

        list_card = make_card(box, theme, alt=True)
        list_card.pack(fill="both", expand=True, pady=(0, 10))
        list_scroll = make_scrollable(list_card, theme)
        list_scroll.pack(fill="both", expand=True, padx=6, pady=6)

        def _remove_idx(idx: int) -> None:
            if 0 <= idx < len(self._selected):
                removed = self._selected.pop(idx)
                self._size_cache.pop(removed, None)
                _render_list()

        def _file_size(fpath: str) -> int:
            if fpath not in self._size_cache:
                p = Path(fpath)
                try:
                    self._size_cache[fpath] = p.stat().st_size if p.is_file() else 0
                except OSError:
                    self._size_cache[fpath] = 0
            return self._size_cache[fpath]

        def _render_batch(start_idx: int, end_limit: int, gen: int, more_ref: List[Optional[ctk.CTkFrame]]) -> None:
            if gen != self._render_gen or not self.winfo_exists() or not list_scroll.winfo_exists():
                return
            if more_ref[0] is not None and more_ref[0].winfo_exists():
                more_ref[0].destroy()
                more_ref[0] = None

            stop_idx = min(start_idx + 50, end_limit, len(self._selected))
            for idx in range(start_idx, stop_idx):
                fpath = self._selected[idx]
                p = Path(fpath)
                sz = _file_size(fpath)
                row_card = make_card(list_scroll, theme)
                row_card.pack(fill="x", pady=3, padx=2)
                r = ctk.CTkFrame(row_card, fg_color="transparent")
                r.pack(fill="x", padx=10, pady=6)

                info = ctk.CTkFrame(r, fg_color="transparent")
                info.pack(side="left", fill="x", expand=True)
                ctk.CTkLabel(
                    info,
                    text=p.name,
                    text_color=theme.on_surface,
                    font=font_body(12, bold=True),
                    anchor="w",
                ).pack(fill="x")
                ctk.CTkLabel(
                    info,
                    text=f"{format_bytes(sz)} · {p.parent}",
                    text_color=theme.on_surface_variant,
                    font=font_small(10),
                    anchor="w",
                ).pack(fill="x")

                make_secondary_button(
                    r,
                    theme,
                    text="✕",
                    width=30,
                    height=28,
                    command=lambda i=idx: _remove_idx(i),
                ).pack(side="right", padx=(8, 0))

            if stop_idx < min(end_limit, len(self._selected)):
                self.after(8, lambda: _render_batch(stop_idx, end_limit, gen, more_ref))
            elif stop_idx < len(self._selected):
                rem = len(self._selected) - stop_idx
                mf = ctk.CTkFrame(list_scroll, fg_color="transparent")
                mf.pack(fill="x", pady=(6, 4), padx=2)
                more_ref[0] = mf

                def _load_more() -> None:
                    self._preview_limit = stop_idx + 50
                    _render_batch(stop_idx, self._preview_limit, gen, more_ref)

                make_secondary_button(
                    mf,
                    theme,
                    text=f"Mostrar siguientes {min(50, rem)} archivos (faltan {rem})…",
                    height=32,
                    command=_load_more,
                ).pack(fill="x")

        def _render_list() -> None:
            self._render_gen += 1
            gen = self._render_gen
            for child in list_scroll.winfo_children():
                child.destroy()
            if not self._selected:
                ctk.CTkLabel(
                    list_scroll,
                    text="Ningún archivo seleccionado todavía.\nPulsa «Seleccionar archivos…» para elegir varios a la vez.",
                    text_color=theme.on_surface_variant,
                    font=font_small(12),
                    justify="center",
                ).pack(pady=46)
                summary_lbl.configure(text="0 archivos")
                return
            total_bytes = sum(_file_size(fp) for fp in self._selected)
            summary_lbl.configure(
                text=f"{len(self._selected)} archivo(s) · {format_bytes(total_bytes)}"
            )
            _render_batch(0, max(50, self._preview_limit), gen, [None])

        _render_list()

        verify_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            box,
            text="Validar por separado después de subir (descargar y verificar GCM)",
            variable=verify_var,
            text_color=theme.on_surface,
            fg_color=theme.primary,
            hover_color=theme.primary_hover,
            checkmark_color=theme.on_primary,
            border_color=theme.border_color,
            font=font_body(12),
        ).pack(anchor="w", pady=(2, 6))

        delete_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            box,
            text="Destruir (eliminar) los originales tras subir correctamente",
            variable=delete_var,
            text_color=theme.on_surface,
            fg_color=theme.danger_bg,
            hover_color=theme.danger_hover,
            checkmark_color="#FFFFFF",
            border_color=theme.border_color,
            font=font_body(12),
        ).pack(anchor="w", pady=(0, 10))

        btn_row = ctk.CTkFrame(box, fg_color="transparent")
        btn_row.pack(side="bottom", fill="x")

        def _go() -> None:
            if not self._selected:
                MessageModal(
                    self,
                    theme,
                    "Sin archivos",
                    "Selecciona al menos un archivo para subir.",
                    is_error=True,
                )
                return
            valid: List[str] = []
            seen_names: set[str] = set()
            for raw in self._selected:
                p = Path(raw)
                if not p.is_file():
                    MessageModal(
                        self,
                        theme,
                        "Archivo no válido",
                        f"El archivo ya no existe o no es válido:\n{raw}",
                        is_error=True,
                    )
                    return
                if p.name in seen_names:
                    MessageModal(
                        self,
                        theme,
                        "Nombres duplicados",
                        f"Hay más de un archivo llamado «{p.name}». Quita el duplicado o súbelo en otra carpeta.",
                        is_error=True,
                    )
                    return
                seen_names.add(p.name)
                valid.append(str(p))
            verify = bool(verify_var.get())
            delete_src = bool(delete_var.get())
            self.destroy()
            on_submit(valid, verify, delete_src)

        make_secondary_button(btn_row, theme, text="Cancelar", width=110, command=self.destroy).pack(
            side="right", padx=(8, 0)
        )
        make_primary_button(
            btn_row,
            theme,
            text="Subir archivos",
            width=160,
            command=_go,
        ).pack(side="right")


class _DownloadDestModal(BaseModal):
    def __init__(
        self,
        master,
        app: "MixcoaraDesktopApp",
        title: str,
        subtitle: str,
        on_submit: Callable[[str], None],
    ) -> None:
        super().__init__(master, app.theme, title, width=520, height=260)
        theme = app.theme
        default_dir = str(paths.decrypted_dir())

        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box, text=title, text_color=theme.primary, font=font_title(17, bold=True), anchor="w"
        ).pack(fill="x")
        ctk.CTkLabel(
            box,
            text=subtitle,
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
            justify="left",
            wraplength=470,
        ).pack(fill="x", pady=(4, 12))

        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", pady=(0, 14))
        entry = make_entry(row, theme, placeholder=default_dir)
        entry.insert(0, default_dir)
        entry.pack(side="left", fill="x", expand=True)

        def _browse() -> None:
            picked = filedialog.askdirectory(parent=self, title="Carpeta de destino")
            if picked:
                entry.delete(0, "end")
                entry.insert(0, picked)

        make_secondary_button(
            row, theme, text="Elegir…", width=100, height=38, command=_browse
        ).pack(side="left", padx=(8, 0))

        btn_row = ctk.CTkFrame(box, fg_color="transparent")
        btn_row.pack(side="bottom", fill="x")

        def _go() -> None:
            target = entry.get().strip().strip('"') or default_dir
            self.destroy()
            on_submit(target)

        make_secondary_button(btn_row, theme, text="Cancelar", width=110, command=self.destroy).pack(
            side="right", padx=(8, 0)
        )
        make_primary_button(btn_row, theme, text="Descargar aquí", width=150, command=_go).pack(
            side="right"
        )


class VaultTab(ctk.CTkFrame):
    _UI_BATCH_SIZE = 50
    _UI_AUTO_LIMIT = 200

    def __init__(self, master, app: "MixcoaraDesktopApp") -> None:
        super().__init__(master, fg_color=app.theme.background, corner_radius=0)
        self.app = app
        self._busy_local = False
        self._list_render_gen: int = 0
        self._sel = ExplorerSelectionController(
            self.app.cloud_selected_ids, on_change=self._refresh_selection_bar
        )
        self._sel_bar_holder: Optional[ctk.CTkFrame] = None
        self._bound_shortcuts: List[Tuple[str, str]] = []
        self.bind("<Destroy>", self._on_destroy)
        self.render()
        # Si ya hay una conexión guardada y nunca se ha verificado en esta sesión,
        # ofrece/verifica al entrar en la pestaña Bóveda igual que en Android.
        if (
            self.app.crypto_ready
            and self.app.pending_saved_check
            and self.app.cloud_screen == "CONNECTION"
            and self.app.cloud_config.is_complete()
        ):
            self.app.pending_saved_check = False
            self._check_vault(self.app.cloud_config, persist=False)

    def _on_destroy(self, event=None) -> None:
        if event is not None and event.widget is not self:
            return
        self._unbind_shortcuts()

    def _unbind_shortcuts(self) -> None:
        for seq, funcid in self._bound_shortcuts:
            try:
                self.app.unbind(seq, funcid)
            except Exception:
                pass
        self._bound_shortcuts.clear()

    def _bind_explorer_shortcuts(self) -> None:
        self._unbind_shortcuts()
        bindings = [
            ("<Control-a>", self._on_key_select_all),
            ("<Control-A>", self._on_key_select_all),
            ("<Escape>", self._on_key_escape),
            ("<Delete>", self._on_key_delete),
            ("<F2>", self._on_key_rename),
        ]
        for seq, fn in bindings:
            try:
                fid = self.app.bind(seq, fn, add="+")
                if fid:
                    self._bound_shortcuts.append((seq, fid))
            except Exception:
                pass

    def _can_handle_shortcut(self) -> bool:
        if not self.winfo_exists() or self._busy_local or self.app.is_busy():
            return False
        if self.app.cloud_screen != "VAULT" or not self.app.cloud_visible:
            return False
        return not is_text_input_focused(self.app)

    def _on_key_select_all(self, _event=None):
        if not self._can_handle_shortcut():
            return None
        self._sel.select_all(self.app.theme)
        return "break"

    def _on_key_escape(self, _event=None):
        if not self._can_handle_shortcut():
            return None
        if self.app.cloud_selected_ids:
            self._sel.clear(self.app.theme)
            return "break"
        return None

    def _on_key_delete(self, _event=None):
        if not self._can_handle_shortcut():
            return None
        if self.app.cloud_selected_ids:
            self._confirm_delete()
            return "break"
        return None

    def _on_key_rename(self, _event=None):
        if not self._can_handle_shortcut():
            return None
        if len(self.app.cloud_selected_ids) == 1:
            self._rename_selected()
            return "break"
        return None

    def render(self) -> None:
        self._unbind_shortcuts()
        self._sel_bar_holder = None
        for child in self.winfo_children():
            child.destroy()

        screen = self.app.cloud_screen
        if screen == "CHECKING":
            self._render_checking()
        elif screen == "CONNECTION":
            self._render_connection()
        elif screen == "UNLOCK":
            self._render_unlock()
        elif screen == "CREATE":
            self._render_create()
        elif screen == "RECOVERY_KEY":
            self._render_recovery_key()
        else:
            self._render_explorer()

    # ------------------------------------------------------------------
    # Pantalla CHECKING
    # ------------------------------------------------------------------
    def _render_checking(self) -> None:
        theme = self.app.theme
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(expand=True, padx=32, pady=32)

        icon = self.app.icon_image(64)
        if icon is not None:
            ctk.CTkLabel(box, image=icon, text="").pack(pady=(0, 12))

        if not self.app.crypto_error:
            ctk.CTkLabel(
                box,
                text="Comprobando el motor criptográfico…",
                text_color=theme.on_surface,
                font=font_title(17, bold=True),
            ).pack(pady=(0, 10))
            bar = ctk.CTkProgressBar(
                box, width=280, mode="indeterminate", progress_color=theme.primary
            )
            bar.pack()
            bar.start()
        else:
            ctk.CTkLabel(
                box,
                text="Diagnóstico criptográfico fallido",
                text_color=theme.error,
                font=font_title(18, bold=True),
            ).pack(pady=(0, 8))
            ctk.CTkLabel(
                box,
                text=self.app.crypto_error,
                text_color=theme.on_surface_variant,
                font=font_body(12),
                wraplength=460,
                justify="center",
            ).pack(pady=(0, 16))
            make_primary_button(
                box, theme, text="Repetir prueba", width=180, command=self.app.retry_self_test
            ).pack()

    # ------------------------------------------------------------------
    # Pantalla CONNECTION
    # ------------------------------------------------------------------
    def _render_connection(self) -> None:
        theme = self.app.theme
        cfg = self.app.cloud_config
        scroll = make_scrollable(self, theme)
        scroll.pack(fill="both", expand=True)

        body = ctk.CTkFrame(scroll, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)

        HeroCard(
            body,
            theme,
            title="Conecta tu nube",
            body="Tus credenciales WebDAV se guardan cifradas con Windows DPAPI en tu perfil local.",
            icon_image=self.app.icon_image(56),
        ).pack(fill="x", pady=(0, 16))

        make_section_label(body, theme, "SERVIDOR WEBDAV").pack(fill="x", pady=(0, 8))
        card = make_card(body, theme)
        card.pack(fill="x")
        form = ctk.CTkFrame(card, fg_color="transparent")
        form.pack(fill="x", padx=18, pady=16)

        ctk.CTkLabel(
            form, text="URL de WebDAV", text_color=theme.on_surface_variant,
            font=font_small(12, bold=True), anchor="w"
        ).pack(fill="x", pady=(0, 4))
        url_e = make_entry(form, theme, placeholder="https://servidor/remote.php/dav/files/usuario/")
        url_e.insert(0, cfg.url)
        url_e.pack(fill="x", pady=(0, 10))

        ctk.CTkLabel(
            form, text="Usuario", text_color=theme.on_surface_variant,
            font=font_small(12, bold=True), anchor="w"
        ).pack(fill="x", pady=(0, 4))
        user_e = make_entry(form, theme, placeholder="usuario")
        user_e.insert(0, cfg.username)
        user_e.pack(fill="x", pady=(0, 10))

        pw_e = PasswordEntry(form, theme, "Contraseña WebDAV", initial=cfg.password)
        pw_e.pack(fill="x", pady=(0, 10))

        ctk.CTkLabel(
            form, text="Carpeta de la bóveda", text_color=theme.on_surface_variant,
            font=font_small(12, bold=True), anchor="w"
        ).pack(fill="x", pady=(0, 4))
        folder_e = make_entry(form, theme, placeholder="Mixcoara")
        folder_e.insert(0, cfg.folder or "Mixcoara")
        folder_e.pack(fill="x")
        ctk.CTkLabel(
            form,
            text="Usa otro nombre para crear una bóveda independiente en el mismo servidor.",
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
        ).pack(fill="x", pady=(3, 14))

        def _submit() -> None:
            new_cfg = VaultConfig(
                url=url_e.get().strip(),
                username=user_e.get().strip(),
                password=pw_e.get(),
                folder=folder_e.get().strip() or "Mixcoara",
            )
            self._check_vault(new_cfg, persist=True)

        self._conn_btn = make_primary_button(
            form,
            theme,
            text="Conectando…" if self._busy_local else "Guardar y continuar",
            command=_submit,
            state="disabled" if self._busy_local else "normal",
        )
        self._conn_btn.pack(fill="x")

    def _check_vault(self, cfg: VaultConfig, persist: bool) -> None:
        if not cfg.is_complete():
            MessageModal(
                self.app,
                self.app.theme,
                "Datos incompletos",
                "Completa la URL, usuario, contraseña y carpeta de la bóveda.",
                is_error=True,
            )
            return
        self.app.cloud_config = cfg
        self._busy_local = True
        self.app.set_status("Conectando con WebDAV…")
        if hasattr(self, "_conn_btn") and self._conn_btn.winfo_exists():
            self._conn_btn.configure(state="disabled", text="Conectando…")

        def _worker() -> None:
            res = backend.check_vault(cfg)

            def _done() -> None:
                self._busy_local = False
                self.app.set_status("")
                if not res.ok:
                    self.app.cloud_screen = "CONNECTION"
                    self.render()
                    MessageModal(
                        self.app,
                        self.app.theme,
                        "Error de conexión",
                        res.message or "No se pudo conectar con WebDAV.",
                        is_error=True,
                    )
                    return
                if persist:
                    try:
                        self.app.store.save_config(cfg)
                    except Exception:
                        pass
                exists = bool((res.data or {}).get("exists"))
                self.app.cloud_screen = "UNLOCK" if exists else "CREATE"
                self.render()

            self.app.run_on_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Pantalla UNLOCK
    # ------------------------------------------------------------------
    def _render_unlock(self) -> None:
        theme = self.app.theme
        scroll = make_scrollable(self, theme)
        scroll.pack(fill="both", expand=True)

        body = ctk.CTkFrame(scroll, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)

        HeroCard(
            body,
            theme,
            title=self.app.cloud_config.folder or "Mixcoara",
            body="La frase se transforma con scrypt para abrir la llave maestra de la bóveda en la nube.",
            icon_image=self.app.icon_image(56),
        ).pack(fill="x", pady=(0, 16))

        make_section_label(body, theme, "ACCESO SEGURO").pack(fill="x", pady=(0, 8))
        card = make_card(body, theme)
        card.pack(fill="x")
        form = ctk.CTkFrame(card, fg_color="transparent")
        form.pack(fill="x", padx=18, pady=16)

        pw_e = PasswordEntry(
            form,
            theme,
            "Contraseña actual de la bóveda",
            on_return=lambda: _unlock(),
        )
        pw_e.pack(fill="x", pady=(0, 14))

        quick_state = {"used": False}
        _cfg = self.app.cloud_config
        _vid = quick_unlock.cloud_vault_id(_cfg.url, _cfg.username, _cfg.folder)

        def _unlock(phrase_override: Optional[str] = None) -> None:
            phrase = phrase_override if isinstance(phrase_override, str) else pw_e.get()
            if not phrase:
                MessageModal(
                    self.app, theme, "Falta la frase", "Escribe la frase de la bóveda.", is_error=True
                )
                return
            quick_state["used"] = isinstance(phrase_override, str)
            self._busy_local = True
            self.app.set_status("Derivando llaves y abriendo bóveda…")
            unlock_btn.configure(state="disabled", text="Abriendo bóveda…")

            def _worker() -> None:
                res = backend.open_vault(self.app.cloud_config, phrase)

                def _done() -> None:
                    self._busy_local = False
                    if not res.ok:
                        if quick_state["used"]:
                            quick_unlock.invalidate(_vid)
                        self.app.set_status("")
                        if unlock_btn.winfo_exists():
                            unlock_btn.configure(state="normal", text="Abrir bóveda")
                        MessageModal(
                            self.app,
                            self.app.theme,
                            "No se pudo abrir la bóveda",
                            res.message or "Frase incorrecta o error de red.",
                            is_error=True,
                        )
                        return
                    sid = (res.data or {}).get("session_id", "")
                    self.app.cloud_session_id = sid
                    self.app.cloud_verified_password = phrase
                    self.app.cloud_visible = False
                    self.app.cloud_search_query = ""
                    self.app.cloud_selected_ids.clear()
                    self.app.cloud_screen = "VAULT"
                    self.app.start_inbox_monitor("cloud", sid)
                    self._load_directory(sid, "", is_root=True)
                    if not quick_state["used"]:
                        self.app.after(250, lambda v=_vid, pw=phrase: offer_hello_if_needed(self.app, v, pw))

                self.app.run_on_ui(_done)

            threading.Thread(target=_worker, daemon=True).start()

        unlock_btn = make_primary_button(form, theme, text="Abrir bóveda", command=_unlock)
        unlock_btn.pack(fill="x", pady=(0, 10))

        _method = quick_unlock.method_for(_vid)
        if _method:
            make_secondary_button(
                form,
                theme,
                text="Desbloqueo rápido (Windows Hello)" if _method == quick_unlock.METHOD_HELLO else "Desbloqueo rápido (PIN)",
                command=lambda: attempt_quick_unlock(
                    self.app, _vid, lambda s: _unlock(s), lambda: pw_e.entry.focus_set()
                ),
            ).pack(fill="x", pady=(0, 10))

        make_secondary_button(
            form, theme, text="← Editar conexión WebDAV", command=self.app.open_edit_connection
        ).pack(fill="x")

        self.after(50, lambda: pw_e.entry.focus_set())

    # ------------------------------------------------------------------
    # Pantalla CREATE
    # ------------------------------------------------------------------
    def _render_create(self) -> None:
        theme = self.app.theme
        scroll = make_scrollable(self, theme)
        scroll.pack(fill="both", expand=True)

        body = ctk.CTkFrame(scroll, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)

        HeroCard(
            body,
            theme,
            title=f"Crear {self.app.cloud_config.folder or 'Mixcoara'}",
            body="No existe una bóveda en esta carpeta. Se generará una llave maestra y una clave de recuperación.",
            icon_image=self.app.icon_image(56),
        ).pack(fill="x", pady=(0, 16))

        make_section_label(body, theme, "PROTECCIÓN DE LA BÓVEDA").pack(fill="x", pady=(0, 8))
        card = make_card(body, theme)
        card.pack(fill="x")
        form = ctk.CTkFrame(card, fg_color="transparent")
        form.pack(fill="x", padx=18, pady=16)

        pw1 = PasswordEntry(form, theme, "Frase nueva (mínimo 12 caracteres)")
        pw1.pack(fill="x", pady=(0, 10))
        pw2 = PasswordEntry(form, theme, "Repite la frase", on_return=lambda: _create())
        pw2.pack(fill="x", pady=(0, 14))

        def _create() -> None:
            p1, p2 = pw1.get(), pw2.get()
            if len(p1) < 12:
                MessageModal(
                    self.app, theme, "Frase muy corta", "La frase debe tener al menos 12 caracteres.", is_error=True
                )
                return
            if p1 != p2:
                MessageModal(
                    self.app, theme, "No coinciden", "Las frases no coinciden.", is_error=True
                )
                return
            self._busy_local = True
            self.app.set_status("Creando bóveda cifrada en WebDAV…")
            btn.configure(state="disabled", text="Creando bóveda…")

            def _worker() -> None:
                res = backend.create_vault(self.app.cloud_config, p1)

                def _done() -> None:
                    self._busy_local = False
                    self.app.set_status("")
                    if not res.ok:
                        if btn.winfo_exists():
                            btn.configure(state="normal", text="Crear bóveda")
                        MessageModal(
                            self.app, self.app.theme, "Error al crear", res.message, is_error=True
                        )
                        return
                    data = res.data or {}
                    self.app.cloud_session_id = data.get("session_id")
                    self.app.cloud_verified_password = p1
                    self.app.cloud_recovery_key = data.get("recovery_key", "")
                    self.app.cloud_screen = "RECOVERY_KEY"
                    self.render()

                self.app.run_on_ui(_done)

            threading.Thread(target=_worker, daemon=True).start()

        btn = make_primary_button(form, theme, text="Crear bóveda", command=_create)
        btn.pack(fill="x", pady=(0, 10))
        make_secondary_button(
            form, theme, text="← Editar conexión WebDAV", command=self.app.open_edit_connection
        ).pack(fill="x")

    # ------------------------------------------------------------------
    # Pantalla RECOVERY_KEY
    # ------------------------------------------------------------------
    def _render_recovery_key(self) -> None:
        theme = self.app.theme
        key = self.app.cloud_recovery_key
        scroll = make_scrollable(self, theme)
        scroll.pack(fill="both", expand=True)

        body = ctk.CTkFrame(scroll, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)

        HeroCard(
            body,
            theme,
            title="Guarda esta clave ahora",
            body="Sin la frase y sin esta clave de recuperación, tus archivos no se pueden recuperar.",
            icon_image=self.app.icon_image(56),
            accent_color=theme.secondary,
        ).pack(fill="x", pady=(0, 16))

        key_card = make_card(body, theme, alt=True)
        key_card.pack(fill="x", pady=(0, 14))

        tb = ctk.CTkTextbox(
            key_card,
            height=74,
            fg_color="transparent",
            text_color=theme.secondary,
            font=ctk.CTkFont(family="Consolas", size=15, weight="bold"),
            wrap="word",
        )
        tb.pack(fill="x", padx=16, pady=(14, 6))
        tb.insert("1.0", key)
        tb.configure(state="disabled")

        copy_row = ctk.CTkFrame(key_card, fg_color="transparent")
        copy_row.pack(fill="x", padx=16, pady=(0, 14))
        copied_lbl = ctk.CTkLabel(copy_row, text="", text_color=theme.primary, font=font_small(11))
        copied_lbl.pack(side="right")

        def _copy() -> None:
            self.app.clipboard_clear()
            self.app.clipboard_append(key)
            copied_lbl.configure(text="Copiada al portapapeles")

        make_secondary_button(
            copy_row, theme, text="Copiar clave", width=130, height=34, command=_copy
        ).pack(side="left")

        chk_var = ctk.BooleanVar(value=False)

        def _sync() -> None:
            cont_btn.configure(state="normal" if chk_var.get() else "disabled")

        ctk.CTkCheckBox(
            body,
            text="Ya la guardé en un lugar seguro",
            variable=chk_var,
            command=_sync,
            text_color=theme.on_surface,
            fg_color=theme.primary,
            hover_color=theme.primary_hover,
            checkmark_color=theme.on_primary,
            border_color=theme.border_color,
            font=font_body(13),
        ).pack(anchor="w", pady=(0, 14))

        def _continue() -> None:
            self.app.cloud_recovery_key = ""
            self.app.cloud_screen = "VAULT"
            self.app.cloud_visible = False
            if self.app.cloud_session_id:
                self.app.start_inbox_monitor("cloud", self.app.cloud_session_id)
                self._load_directory(self.app.cloud_session_id, "", is_root=True)

        cont_btn = make_primary_button(
            body, theme, text="Continuar a la bóveda", command=_continue, state="disabled"
        )
        cont_btn.pack(fill="x")

    # ------------------------------------------------------------------
    # Pantalla VAULT (Explorador completo)
    # ------------------------------------------------------------------
    def _current_dir_id(self) -> str:
        if self.app.cloud_breadcrumbs:
            return self.app.cloud_breadcrumbs[-1][0]
        return self.app.cloud_root_uuid

    def _load_directory(self, session_id: str, dir_id: str, is_root: bool = False) -> None:
        self._busy_local = True
        self.app.set_status("Leyendo carpeta de la bóveda…")
        self.render()

        def _worker() -> None:
            res = backend.list_directory(session_id, dir_id)

            def _done() -> None:
                self._busy_local = False
                self.app.set_status("")
                if not res.ok:
                    self.render()
                    MessageModal(
                        self.app,
                        self.app.theme,
                        "Error al leer la bóveda",
                        res.message or "No se pudo listar el directorio.",
                        is_error=True,
                    )
                    return
                data = res.data or {}
                actual_dir_id = str(data.get("directory_id") or dir_id)
                if is_root:
                    self.app.cloud_root_uuid = actual_dir_id
                    self.app.cloud_breadcrumbs = [
                        (actual_dir_id, self.app.cloud_config.folder or "Mixcoara")
                    ]
                self.app.cloud_entries = list(data.get("entries") or [])
                self.app.cloud_selected_ids.clear()
                self.app.cloud_search_query = ""
                self.render()

            self.app.run_on_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _render_explorer(self) -> None:
        theme = self.app.theme
        visible = self.app.cloud_visible
        entries = self.app.cloud_entries
        selected = self.app.cloud_selected_ids

        # Barra superior del explorador
        toolbar = ctk.CTkFrame(self, fg_color=theme.surface, corner_radius=0)
        toolbar.pack(fill="x")
        tb_in = ctk.CTkFrame(toolbar, fg_color="transparent")
        tb_in.pack(fill="x", padx=20, pady=10)

        if len(self.app.cloud_breadcrumbs) > 1:
            make_secondary_button(
                tb_in,
                theme,
                text="↑ Subir nivel",
                width=110,
                height=34,
                command=self._navigate_up,
                state="disabled" if self._busy_local else "normal",
            ).pack(side="left", padx=(0, 8))

        title_lbl = ctk.CTkLabel(
            tb_in,
            text=f"Bóveda: {self.app.cloud_config.folder or 'Mixcoara'}",
            text_color=theme.on_surface,
            font=font_body(14, bold=True),
        )
        title_lbl.pack(side="left")

        # Botones a la derecha: Mostrar/Ocultar, Actualizar, Bloquear
        make_danger_button(
            tb_in,
            theme,
            text="Bloquear",
            width=96,
            height=34,
            command=self._lock_vault,
            state="disabled" if self._busy_local else "normal",
        ).pack(side="right", padx=(6, 0))

        make_secondary_button(
            tb_in,
            theme,
            text="↻ Actualizar",
            width=105,
            height=34,
            command=self.refresh_directory,
            state="disabled" if self._busy_local else "normal",
        ).pack(side="right", padx=6)

        make_secondary_button(
            tb_in,
            theme,
            text="Ocultar lista" if visible else "Mostrar lista",
            width=116,
            height=34,
            command=self._toggle_visibility,
        ).pack(side="right", padx=6)

        # Barra de selección fija (estilo explorador de archivos)
        if visible:
            self._sel_bar_holder = ctk.CTkFrame(self, fg_color=theme.background, corner_radius=0)
            self._sel_bar_holder.pack(fill="x", padx=24, pady=(10, 0))
            self._bind_explorer_shortcuts()

        scroll = make_scrollable(self, theme)
        scroll.pack(fill="both", expand=True)
        body = ctk.CTkFrame(scroll, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=16)

        # Breadcrumbs (solo cuando el contenido está visible)
        if visible and self.app.cloud_breadcrumbs:
            bc_row = ctk.CTkFrame(body, fg_color="transparent")
            bc_row.pack(fill="x", pady=(0, 12))
            for idx, (_cid, cname) in enumerate(self.app.cloud_breadcrumbs):
                is_last = idx == len(self.app.cloud_breadcrumbs) - 1
                btn = ctk.CTkButton(
                    bc_row,
                    text=cname,
                    height=30,
                    width=20,
                    corner_radius=8,
                    fg_color=theme.primary_container if is_last else theme.card_alt_bg,
                    hover_color=theme.surface_hover,
                    text_color=theme.on_primary_container if is_last else theme.on_surface,
                    font=font_small(12, bold=is_last),
                    command=lambda i=idx: self._navigate_breadcrumb(i),
                )
                btn.pack(side="left")
                if not is_last:
                    ctk.CTkLabel(
                        bc_row, text=" / ", text_color=theme.on_surface_variant, font=font_small(12)
                    ).pack(side="left")

        # Botones Subir archivo / Subir varios archivos / Subir carpeta / Nueva carpeta
        up_row = ctk.CTkFrame(body, fg_color="transparent")
        up_row.pack(fill="x", pady=(0, 12))
        make_primary_button(
            up_row,
            theme,
            text="Subir archivo",
            command=lambda: self._open_upload(is_folder=False),
            state="disabled" if self._busy_local else "normal",
        ).pack(side="left", fill="x", expand=True, padx=(0, 5))
        make_secondary_button(
            up_row,
            theme,
            text="Varios archivos",
            height=40,
            command=self._open_upload_multiple,
            state="disabled" if self._busy_local else "normal",
        ).pack(side="left", fill="x", expand=True, padx=5)
        make_secondary_button(
            up_row,
            theme,
            text="Subir carpeta",
            height=40,
            command=lambda: self._open_upload(is_folder=True),
            state="disabled" if self._busy_local else "normal",
        ).pack(side="left", fill="x", expand=True, padx=5)
        make_secondary_button(
            up_row,
            theme,
            text="+ Nueva carpeta",
            height=40,
            command=self._create_cloud_folder,
            state="disabled" if self._busy_local else "normal",
        ).pack(side="left", fill="x", expand=True, padx=(5, 0))

        if self._busy_local:
            pb = ctk.CTkProgressBar(body, mode="indeterminate", progress_color=theme.primary)
            pb.pack(fill="x", pady=(0, 12))
            pb.start()

        # Vista oculta por defecto (privacidad)
        if not visible:
            HeroCard(
                body,
                theme,
                title="Contenido de la bóveda protegido",
                body="Los nombres y la lista están ocultos en esta pantalla. Pulsa «Mostrar contenido» para verlos. Esto no borra ni modifica tus archivos.",
                icon_image=self.app.icon_image(54),
                accent_color=theme.secondary,
            ).pack(fill="x", pady=(4, 12))
            make_secondary_button(
                body, theme, text="Mostrar contenido", height=42, command=self._toggle_visibility
            ).pack(fill="x")
            return

        # Barra de búsqueda en la carpeta actual (WebDAV)
        search_row = ctk.CTkFrame(body, fg_color="transparent")
        search_row.pack(fill="x", pady=(0, 12))
        search_var = ctk.StringVar(value=self.app.cloud_search_query)
        search_entry = make_entry(
            search_row,
            theme,
            placeholder="Buscar archivos o carpetas en esta carpeta…",
            textvariable=search_var,
        )
        search_entry.pack(side="left", fill="x", expand=True)

        self._cloud_list_holder = ctk.CTkFrame(body, fg_color="transparent")
        self._cloud_list_holder.pack(fill="both", expand=True)

        def _apply_filter(*_args) -> None:
            q = search_var.get().strip()
            self.app.cloud_search_query = q
            self._render_cloud_entries_list()

        def _clear_filter() -> None:
            search_var.set("")
            _apply_filter()

        search_entry.bind("<KeyRelease>", _apply_filter)
        make_secondary_button(
            search_row, theme, text="✕", width=36, height=38, command=_clear_filter
        ).pack(side="left", padx=(6, 0))

        self._render_cloud_entries_list()

        # Botón "Descargar todo"
        if entries:
            ctk.CTkFrame(body, height=8, fg_color="transparent").pack()
            make_secondary_button(
                body,
                theme,
                text="Descargar todo (restaurar bóveda completa)",
                height=42,
                command=self._download_all,
                state="disabled" if self._busy_local else "normal",
            ).pack(fill="x", pady=(4, 10))

    def _refresh_selection_bar(self) -> None:
        holder = self._sel_bar_holder
        if holder is None or not holder.winfo_exists():
            return
        for child in holder.winfo_children():
            child.destroy()

        theme = self.app.theme
        selected = self._sel.selected_items()
        count = len(selected)
        has_items = bool(self._sel.ordered_ids)

        if count > 0:
            bar = ctk.CTkFrame(
                holder,
                fg_color=theme.secondary_container,
                corner_radius=12,
                border_width=1,
                border_color=theme.secondary,
            )
            bar.pack(fill="x")
            row = ctk.CTkFrame(bar, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=8)

            all_var = ctk.BooleanVar(value=self._sel.all_selected())
            ctk.CTkCheckBox(
                row,
                text="",
                width=24,
                variable=all_var,
                command=lambda: self._sel.toggle_select_all(theme),
                fg_color=theme.primary,
                hover_color=theme.primary_hover,
                checkmark_color=theme.on_primary,
                border_color=theme.border_color,
            ).pack(side="left", padx=(0, 8))

            ctk.CTkLabel(
                row,
                text=self._sel.summary_text(),
                text_color=theme.on_secondary_container,
                font=font_body(13, bold=True),
            ).pack(side="left")

            make_accent_button(
                row, theme, text="Descargar", width=102, height=32, command=self._download_selected
            ).pack(side="right", padx=(6, 0))
            make_danger_button(
                row, theme, text="Borrar", width=74, height=32, command=self._confirm_delete
            ).pack(side="right", padx=4)
            make_secondary_button(
                row, theme, text="Mover", width=72, height=32, command=self._move_selected
            ).pack(side="right", padx=4)
            if count == 1:
                make_secondary_button(
                    row, theme, text="Renombrar", width=88, height=32, command=self._rename_selected
                ).pack(side="right", padx=4)
            make_secondary_button(
                row, theme, text="Todo", width=62, height=32, command=self._select_all
            ).pack(side="right", padx=4)
            make_secondary_button(
                row, theme, text="Limpiar", width=70, height=32, command=self._clear_selection
            ).pack(side="right", padx=4)
        elif has_items:
            bar = ctk.CTkFrame(
                holder,
                fg_color=theme.card_alt_bg,
                corner_radius=10,
                border_width=1,
                border_color=theme.border_color,
            )
            bar.pack(fill="x")
            row = ctk.CTkFrame(bar, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=6)

            all_var = ctk.BooleanVar(value=False)
            ctk.CTkCheckBox(
                row,
                text="Seleccionar todo",
                variable=all_var,
                command=lambda: self._sel.toggle_select_all(theme),
                text_color=theme.on_surface,
                fg_color=theme.primary,
                hover_color=theme.primary_hover,
                checkmark_color=theme.on_primary,
                border_color=theme.border_color,
                font=font_small(12, bold=True),
            ).pack(side="left")

            ctk.CTkLabel(
                row,
                text=f"  ·  {self._sel.summary_text()}",
                text_color=theme.on_surface_variant,
                font=font_small(11),
            ).pack(side="left")

            ctk.CTkLabel(
                row,
                text="Clic · Ctrl+Clic · Shift+Clic · Clic derecho",
                text_color=theme.on_surface_variant,
                font=font_small(11),
            ).pack(side="right")

    def _render_cloud_entries_list(self) -> None:
        holder = getattr(self, "_cloud_list_holder", None)
        if holder is None or not holder.winfo_exists():
            return
        self._list_render_gen += 1
        gen = self._list_render_gen
        for child in holder.winfo_children():
            child.destroy()
        theme = self.app.theme
        entries = self.app.cloud_entries
        q = self.app.cloud_search_query.strip().casefold()
        filtered = [e for e in entries if q in str(e.get("name", "")).casefold()] if q else entries
        self._sel.reset_list(filtered)
        self._refresh_selection_bar()

        # Carpeta vacía o sin coincidencias
        if not self._busy_local and not filtered:
            empty = make_card(holder, theme, alt=True)
            empty.pack(fill="x", pady=8)
            ctk.CTkLabel(
                empty,
                text="Sin coincidencias" if q else "Carpeta vacía",
                text_color=theme.on_surface,
                font=font_title(16, bold=True),
            ).pack(pady=(22, 4))
            ctk.CTkLabel(
                empty,
                text=(
                    "No se encontraron elementos que coincidan con tu búsqueda."
                    if q
                    else "Sube archivos o carpetas usando los botones superiores."
                ),
                text_color=theme.on_surface_variant,
                font=font_body(12),
            ).pack(pady=(0, 22))
            return

        # Lista de elementos en lotes no bloqueantes de 50
        more_holder: List[Optional[ctk.CTkFrame]] = [None]

        def _render_chunk(start_idx: int, limit_idx: int) -> None:
            if gen != self._list_render_gen or not self.winfo_exists() or not holder.winfo_exists():
                return
            if more_holder[0] is not None and more_holder[0].winfo_exists():
                more_holder[0].destroy()
                more_holder[0] = None

            end_idx = min(start_idx + self._UI_BATCH_SIZE, limit_idx, len(filtered))
            for entry in filtered[start_idx:end_idx]:
                self._render_entry_row(holder, entry)

            if end_idx < min(limit_idx, len(filtered)):
                self.after(8, lambda: _render_chunk(end_idx, limit_idx))
            elif end_idx < len(filtered):
                remaining = len(filtered) - end_idx
                footer = make_card(holder, theme, alt=True)
                footer.pack(fill="x", pady=(8, 6))
                more_holder[0] = footer
                f_row = ctk.CTkFrame(footer, fg_color="transparent")
                f_row.pack(fill="x", padx=14, pady=10)
                ctk.CTkLabel(
                    f_row,
                    text=f"Mostrando {end_idx} de {len(filtered)} elementos (en lotes de {self._UI_BATCH_SIZE})",
                    text_color=theme.on_surface_variant,
                    font=font_small(12),
                    anchor="w",
                ).pack(side="left", fill="x", expand=True)
                if remaining > self._UI_BATCH_SIZE:
                    make_secondary_button(
                        f_row,
                        theme,
                        text=f"Mostrar {min(250, remaining)} más",
                        height=32,
                        width=145,
                        command=lambda: _render_chunk(end_idx, end_idx + 250),
                    ).pack(side="right", padx=(6, 0))
                make_primary_button(
                    f_row,
                    theme,
                    text=f"Mostrar {min(self._UI_BATCH_SIZE, remaining)} más",
                    height=32,
                    width=145,
                    command=lambda: _render_chunk(end_idx, end_idx + self._UI_BATCH_SIZE),
                ).pack(side="right")

        _render_chunk(0, self._UI_AUTO_LIMIT)

    def _render_entry_row(self, parent: ctk.CTkFrame, entry: Dict[str, Any]) -> None:
        theme = self.app.theme
        eid = str(entry["id"])
        is_dir = bool(entry["is_directory"])
        is_sel = eid in self.app.cloud_selected_ids

        card = ctk.CTkFrame(
            parent,
            fg_color=theme.secondary_container if is_sel else theme.card_bg,
            corner_radius=12,
            border_width=1,
            border_color=theme.secondary if is_sel else theme.border_color,
        )
        card.pack(fill="x", pady=4)

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=10)

        var = ctk.BooleanVar(value=is_sel)
        chk = ctk.CTkCheckBox(
            row,
            text="",
            width=24,
            variable=var,
            command=lambda i=eid: self._sel.handle_checkbox_toggle(i, self.app.theme),
            fg_color=theme.primary,
            hover_color=theme.primary_hover,
            checkmark_color=theme.on_primary,
            border_color=theme.border_color,
        )
        chk.pack(side="left", padx=(0, 8))
        self._sel.register_row(eid, card, var)

        badge = ctk.CTkLabel(
            row,
            text="DIR" if is_dir else "FILE",
            width=44,
            height=34,
            corner_radius=8,
            fg_color=theme.secondary_container if is_dir else theme.primary_container,
            text_color=theme.secondary if is_dir else theme.primary,
            font=font_mono(11),
        )
        badge.pack(side="left", padx=(0, 12))

        info = ctk.CTkFrame(row, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True)

        name_lbl = ctk.CTkLabel(
            info,
            text=str(entry["name"]),
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
            anchor="w",
        )
        name_lbl.pack(fill="x")
        sub_lbl = ctk.CTkLabel(
            info,
            text=format_file_meta(int(entry.get("size") or 0), float(entry.get("mtime") or 0), is_dir=is_dir),
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
        )
        sub_lbl.pack(fill="x")

        if is_dir:
            make_secondary_button(
                row,
                theme,
                text="Abrir ▸",
                width=82,
                height=32,
                command=lambda e=entry: self._open_folder(e),
            ).pack(side="right", padx=(8, 0))

        for w in (card, row, info, name_lbl, sub_lbl, badge):
            w.bind("<Button-1>", lambda e, i=eid: self._sel.handle_row_click(i, e, self.app.theme))
            w.bind("<Button-3>", lambda e, i=eid: self._show_item_context_menu(i, e))
            if is_dir:
                w.bind("<Double-Button-1>", lambda _e, it=entry: self._open_folder(it))
            w.configure(cursor="hand2")

    def _show_item_context_menu(self, eid: str, event) -> None:
        self._sel.handle_right_click(eid, self.app.theme)
        selected = self._sel.selected_items()
        if not selected:
            return
        menu_items: List[Any] = []
        if len(selected) == 1 and bool(selected[0].get("is_directory")):
            menu_items.append(("Abrir carpeta", lambda it=selected[0]: self._open_folder(it)))
            menu_items.append(None)
        suffix = "" if len(selected) == 1 else f" ({len(selected)})"
        menu_items.append((f"Descargar{suffix}", self._download_selected))
        menu_items.append((f"Mover{suffix}", self._move_selected))
        if len(selected) == 1:
            menu_items.append(("Renombrar (F2)", self._rename_selected))
        menu_items.append((f"Borrar{suffix} (Supr)", self._confirm_delete))
        menu_items.append(None)
        menu_items.append(("Seleccionar todo (Ctrl+A)", self._select_all))
        menu_items.append(("Limpiar selección (Esc)", self._clear_selection))
        popup_context_menu(self, event, self.app.theme, menu_items)

    # ------------------------------------------------------------------
    # Acciones del explorador
    # ------------------------------------------------------------------
    def refresh_directory(self) -> None:
        if self.app.cloud_session_id:
            self._load_directory(self.app.cloud_session_id, self._current_dir_id(), is_root=False)

    def _toggle_visibility(self) -> None:
        self.app.cloud_visible = not self.app.cloud_visible
        self.app.cloud_selected_ids.clear()
        self.render()

    def _toggle_select(self, entry_id: str) -> None:
        self._sel.handle_checkbox_toggle(entry_id, self.app.theme)

    def _select_all(self) -> None:
        self._sel.select_all(self.app.theme)

    def _clear_selection(self) -> None:
        self._sel.clear(self.app.theme)

    def _open_folder(self, entry: Dict[str, Any]) -> None:
        sid = self.app.cloud_session_id
        if not sid or self._busy_local:
            return
        self.app.cloud_breadcrumbs.append((str(entry["id"]), str(entry["name"])))
        self._load_directory(sid, str(entry["id"]), is_root=False)

    def _navigate_up(self) -> None:
        if len(self.app.cloud_breadcrumbs) <= 1:
            return
        self._navigate_breadcrumb(len(self.app.cloud_breadcrumbs) - 2)

    def _navigate_breadcrumb(self, index: int) -> None:
        sid = self.app.cloud_session_id
        if not sid or self._busy_local or index < 0 or index >= len(self.app.cloud_breadcrumbs):
            return
        self.app.cloud_breadcrumbs = self.app.cloud_breadcrumbs[: index + 1]
        self._load_directory(sid, self.app.cloud_breadcrumbs[-1][0], is_root=False)

    def _lock_vault(self) -> None:
        self.app.lock_cloud_vault(go_unlock=True)

    def _create_cloud_folder(self) -> None:
        sid = self.app.cloud_session_id
        if not sid or self._busy_local:
            return
        parent_id = self._current_dir_id()

        def _submit(name: str) -> None:
            self._busy_local = True
            self.app.set_status("Creando carpeta en la nube…")
            self.render()

            def _worker() -> None:
                res = backend.create_folder(sid, parent_id, name)

                def _done() -> None:
                    self._busy_local = False
                    self.app.set_status("")
                    if not res.ok:
                        self.render()
                        MessageModal(
                            self.app, self.app.theme, "No se pudo crear la carpeta", res.message, is_error=True
                        )
                    else:
                        self.refresh_directory()

                self.app.run_on_ui(_done)

            threading.Thread(target=_worker, daemon=True).start()

        TextPromptModal(
            self.app,
            self.app.theme,
            title="Nueva carpeta en la nube",
            message="Se creará cifrada dentro de la carpeta actual de la bóveda WebDAV.",
            label="Nombre de la carpeta",
            confirm_text="Crear",
            on_submit=_submit,
        )

    def _rename_selected(self) -> None:
        sid = self.app.cloud_session_id
        selected = [e for e in self.app.cloud_entries if str(e["id"]) in self.app.cloud_selected_ids]
        if not sid or len(selected) != 1 or self._busy_local:
            return
        entry = selected[0]

        def _submit(new_name: str) -> None:
            self._busy_local = True
            self.app.set_status("Renombrando elemento en la nube…")
            self.render()

            def _worker() -> None:
                res = backend.rename_entry(sid, entry, new_name)

                def _done() -> None:
                    self._busy_local = False
                    self.app.set_status("")
                    if not res.ok:
                        self.render()
                        MessageModal(self.app, self.app.theme, "No se pudo renombrar", res.message, is_error=True)
                    else:
                        self.app.cloud_selected_ids.clear()
                        self.refresh_directory()

                self.app.run_on_ui(_done)

            threading.Thread(target=_worker, daemon=True).start()

        TextPromptModal(
            self.app,
            self.app.theme,
            title="Renombrar elemento",
            message=f"Nuevo nombre para «{entry['name']}»:",
            label="Nombre",
            initial=str(entry["name"]),
            confirm_text="Renombrar",
            on_submit=_submit,
        )

    def _move_selected(self) -> None:
        sid = self.app.cloud_session_id
        selected = [e for e in self.app.cloud_entries if str(e["id"]) in self.app.cloud_selected_ids]
        if not sid or not selected or self._busy_local:
            return

        self._busy_local = True
        self.app.set_status("Leyendo carpetas de la bóveda…")
        self.render()

        def _worker_dirs() -> None:
            res = backend.list_folders(sid)

            def _show_picker() -> None:
                self._busy_local = False
                self.app.set_status("")
                self.render()
                if not res.ok:
                    MessageModal(self.app, self.app.theme, "Error", res.message, is_error=True)
                    return
                dirs = list((res.data or {}).get("dirs") or [])
                excl = {str(e["id"]) for e in selected if e.get("is_directory")}

                def _do_move(target_dir_id: str) -> None:
                    self._busy_local = True
                    self.app.set_status("Moviendo elementos en la nube…")
                    self.render()

                    def _w() -> None:
                        mres = backend.move_entries(sid, selected, target_dir_id)

                        def _done_m() -> None:
                            self._busy_local = False
                            self.app.set_status("")
                            errs = _parse_errors((mres.data or {}).get("errors") if isinstance(mres.data, dict) else [])
                            if not mres.ok or errs:
                                msg = "\n".join(errs) if errs else (mres.message or "No se pudo mover la selección.")
                                MessageModal(self.app, self.app.theme, "Movimiento incompleto", msg, is_error=True)
                            self.app.cloud_selected_ids.clear()
                            self.refresh_directory()

                        self.app.run_on_ui(_done_m)

                    threading.Thread(target=_w, daemon=True).start()

                FolderPickerModal(
                    self.app,
                    self.app.theme,
                    title=f"Mover {len(selected)} elemento(s)",
                    subtitle="Elige la carpeta destino dentro de la bóveda (instantáneo, sin volver a subir):",
                    dirs=dirs,
                    exclude_ids=excl,
                    on_select=_do_move,
                )

            self.app.run_on_ui(_show_picker)

        threading.Thread(target=_worker_dirs, daemon=True).start()

    def _check_and_run_upload(
        self,
        paths_to_check: List[str],
        delete_source: bool,
        on_ready: Callable[[bool], None],
    ) -> None:
        sid = self.app.cloud_session_id
        if not sid or self._busy_local or self.app.is_busy():
            return
        target_dir = self._current_dir_id()
        op_id = backend.new_op_id()
        self._busy_local = True
        self.app.set_busy(True)
        self.app.set_status("Mapeando selección y revisando existentes en lotes de 50…")

        check_state: Dict[str, Any] = {
            "done": False,
            "cancelled": False,
            "modal": None,
            "timer_id": None,
            "last_progress": None,
            "polls": 0,
        }

        def _cancel_timer() -> None:
            tid = check_state.get("timer_id")
            check_state["timer_id"] = None
            if tid:
                try:
                    self.after_cancel(tid)
                except Exception:
                    pass

        def _close_check_modal() -> None:
            modal_ref: Optional[ProgressModal] = check_state.get("modal")
            check_state["modal"] = None
            if modal_ref is not None:
                modal_ref.safe_close()

        def _cancel_check() -> None:
            check_state["cancelled"] = True
            threading.Thread(
                target=lambda: backend.cancel_operation(op_id),
                daemon=True,
            ).start()
            if check_state["done"]:
                _close_check_modal()

        def _open_delayed_modal() -> None:
            check_state["timer_id"] = None
            if check_state["done"] or check_state["cancelled"] or not self.winfo_exists():
                return
            modal = ProgressModal(
                self.app,
                self.app.theme,
                title="Mapeando selección…",
                on_cancel=_cancel_check,
                note="Analizando estructura local y WebDAV en lotes de 50 archivos.",
            )
            # Re-verificar tras construir CTkToplevel (en Windows puede bombear eventos Tk).
            if check_state["done"] or check_state["cancelled"] or not self.winfo_exists():
                modal.safe_close()
                return
            check_state["modal"] = modal
            last_p = check_state.get("last_progress")
            if isinstance(last_p, dict):
                modal.update_webdav(last_p)

        check_state["timer_id"] = self.after(350, _open_delayed_modal)

        def _finish_check(ok_res: bool, result_data: Optional[dict], was_cancelled: bool) -> None:
            if check_state["done"]:
                return
            check_state["done"] = True
            _cancel_timer()
            had_modal = check_state.get("modal") is not None
            _close_check_modal()
            self._busy_local = False
            self.app.set_busy(False)
            self.app.set_status("")

            if was_cancelled or check_state["cancelled"]:
                return

            def _continue_after_check() -> None:
                if not self.winfo_exists():
                    return
                if not ok_res or not isinstance(result_data, dict):
                    # Si falla la comprobación previa sin haberse cancelado, el motor igualmente omite existentes.
                    on_ready(False)
                    return
                existing = list(result_data.get("existing") or [])
                new_files = int(result_data.get("new_files") or 0)
                if not existing:
                    on_ready(False)
                    return
                names = [str(item.get("rel_path") or item.get("name") or "") for item in existing]
                ExistingItemsModal(
                    self.app,
                    self.app.theme,
                    existing_names=names,
                    new_files=new_files,
                    delete_source=delete_source,
                    on_proceed=on_ready,
                )

            if had_modal:
                self.app.after(15, _continue_after_check)
            else:
                _continue_after_check()

        def _poll_check(failures: int = 0) -> None:
            if check_state["done"]:
                return

            def _poll_worker() -> None:
                pres = backend.poll_progress(op_id)

                def _poll_ui() -> None:
                    if check_state["done"]:
                        return
                    if not pres.ok or not isinstance(pres.data, dict):
                        if failures + 1 >= 8:
                            _finish_check(False, None, check_state["cancelled"])
                        else:
                            self.app.after(160, lambda: _poll_check(failures + 1))
                        return
                    p = pres.data
                    check_state["last_progress"] = p
                    modal_ref: Optional[ProgressModal] = check_state.get("modal")
                    if modal_ref is not None:
                        modal_ref.update_webdav(p)
                    if p.get("terminado"):
                        was_canc = bool(p.get("cancelado")) or check_state["cancelled"]
                        err = p.get("error")
                        has_err = isinstance(err, str) and bool(err.strip())
                        _finish_check(not has_err, p.get("resultado"), was_canc)
                    else:
                        check_state["polls"] = int(check_state.get("polls") or 0) + 1
                        delay_ms = 50 if check_state["polls"] <= 2 else 150
                        self.app.after(delay_ms, lambda: _poll_check(0))

                self.app.run_on_ui(_poll_ui)

            threading.Thread(target=_poll_worker, daemon=True).start()

        def _launch_worker() -> None:
            try:
                res = backend.start_check_upload_existing(sid, paths_to_check, target_dir, op_id)
            except Exception as exc:
                backend.log_error("webdav_check_upload_error", exc=exc)
                res = backend.BridgeResponse(False, "check_error", str(exc), None)

            def _after_start() -> None:
                if not res.ok:
                    _finish_check(False, None, check_state["cancelled"])
                    return
                if check_state["cancelled"]:
                    _cancel_check()
                _poll_check(0)

            self.app.run_on_ui(_after_start)

        threading.Thread(target=_launch_worker, daemon=True).start()

    def _open_upload(self, is_folder: bool) -> None:
        sid = self.app.cloud_session_id
        if not sid:
            return
        target_dir = self._current_dir_id()

        def _start(local_path: str, verify: bool, delete_source: bool) -> None:
            def _launch(delete_skipped: bool) -> None:
                if is_folder:
                    self.app.run_webdav_transfer(
                        title="Subiendo carpeta",
                        launch_fn=lambda op_id: backend.upload_folder(
                            sid, local_path, verify, target_dir, op_id,
                            delete_source=delete_source, delete_skipped=delete_skipped,
                        ),
                        on_completed=lambda res: self._show_upload_summary(res, is_folder=True),
                    )
                else:
                    self.app.run_webdav_transfer(
                        title="Subiendo archivo",
                        launch_fn=lambda op_id: backend.upload_file(
                            sid, local_path, verify, target_dir, op_id,
                            delete_source=delete_source, delete_skipped=delete_skipped,
                        ),
                        on_completed=lambda res: self._show_upload_summary(res, is_folder=False),
                    )

            self._check_and_run_upload([local_path], delete_source, _launch)

        _UploadModal(self.app, self.app, is_folder=is_folder, on_submit=_start)

    def _open_upload_multiple(self) -> None:
        sid = self.app.cloud_session_id
        if not sid:
            return
        target_dir = self._current_dir_id()

        def _start(local_paths: List[str], verify: bool, delete_source: bool) -> None:
            self._check_and_run_upload(
                local_paths,
                delete_source,
                lambda delete_skipped: self.app.run_webdav_transfer(
                    title=f"Subiendo {len(local_paths)} archivo(s)",
                    launch_fn=lambda op_id: backend.upload_files(
                        sid, local_paths, verify, target_dir, op_id,
                        delete_source=delete_source, delete_skipped=delete_skipped,
                    ),
                    on_completed=lambda res: self._show_upload_summary(
                        res, is_folder=False, is_multiple=True
                    ),
                ),
            )

        _MultiUploadModal(self.app, self.app, on_submit=_start)

    def _show_upload_summary(
        self, res: Optional[dict], is_folder: bool, is_multiple: bool = False
    ) -> None:
        r = res or {}
        if is_folder:
            title = "Subida de carpeta completada"
        elif is_multiple:
            title = "Subida de archivos completada"
        else:
            title = "Subida de archivo completada"
        SummaryModal(
            self.app,
            self.app.theme,
            title=title,
            files_count=int(r.get("ok") or 0),
            folders_count=int(r.get("carpetas") or 0),
            bytes_count=int(r.get("bytes") or 0),
            elapsed_sec=float(r.get("segundos") or 0.0),
            destination=self.app.cloud_config.folder or "Mixcoara",
            errors=_parse_errors(r.get("fallidos")),
            skipped=list(r.get("omitidos") or []),
        )
        self.refresh_directory()

    def _download_selected(self) -> None:
        sid = self.app.cloud_session_id
        selected = [e for e in self.app.cloud_entries if str(e["id"]) in self.app.cloud_selected_ids]
        if not sid or not selected:
            return

        def _start(dest_dir: str) -> None:
            self.app.run_webdav_transfer(
                title=f"Descargando selección ({len(selected)})",
                launch_fn=lambda op_id: backend.download_selection(sid, selected, dest_dir, op_id),
                on_completed=lambda res: self._show_download_summary(
                    res, dest_dir, "Descarga finalizada"
                ),
            )

        _DownloadDestModal(
            self.app,
            self.app,
            title=f"Descargar {len(selected)} elemento(s)",
            subtitle="Los archivos se descifrarán y guardarán en la carpeta elegida.",
            on_submit=_start,
        )

    def _download_all(self) -> None:
        sid = self.app.cloud_session_id
        if not sid:
            return

        def _start(dest_dir: str) -> None:
            self.app.run_webdav_transfer(
                title="Restaurando bóveda completa",
                launch_fn=lambda op_id: backend.download_all(sid, dest_dir, op_id),
                on_completed=lambda res: self._show_download_summary(
                    res, dest_dir, "Bóveda completa restaurada"
                ),
            )

        _DownloadDestModal(
            self.app,
            self.app,
            title="Descargar bóveda completa",
            subtitle="Se descargará y descifrará toda la estructura de la bóveda en esta carpeta.",
            on_submit=_start,
        )

    def _show_download_summary(self, res: Optional[dict], dest_dir: str, title: str) -> None:
        r = res or {}
        self.app.cloud_selected_ids.clear()
        SummaryModal(
            self.app,
            self.app.theme,
            title=title,
            files_count=int(r.get("archivos") or 0),
            folders_count=int(r.get("dirs") or 0),
            bytes_count=int(r.get("bytes") or 0),
            elapsed_sec=float(r.get("segundos") or 0.0),
            destination=dest_dir,
            errors=_parse_errors(r.get("errores")),
            open_folder=dest_dir,
        )
        self.render()

    def _confirm_delete(self) -> None:
        sid = self.app.cloud_session_id
        selected = [e for e in self.app.cloud_entries if str(e["id"]) in self.app.cloud_selected_ids]
        if not sid or not selected:
            return

        def _do_delete() -> None:
            self._busy_local = True
            self.app.set_status("Borrando selección en la nube…")
            self.render()

            def _worker() -> None:
                res = backend.delete_selection(sid, selected)

                def _done() -> None:
                    self._busy_local = False
                    self.app.set_status("")
                    errs = _parse_errors((res.data or {}).get("errors") if isinstance(res.data, dict) else [])
                    if not res.ok or errs:
                        msg = "\n".join(errs) if errs else (res.message or "No se pudo borrar la selección.")
                        MessageModal(self.app, self.app.theme, "Borrado incompleto", msg, is_error=True)
                    self.app.cloud_selected_ids.clear()
                    self.refresh_directory()

                self.app.run_on_ui(_done)

            threading.Thread(target=_worker, daemon=True).start()

        ConfirmModal(
            self.app,
            self.app.theme,
            title="Borrar selección",
            message=(
                f"Se borrarán de la nube {len(selected)} elemento(s) marcado(s), "
                "incluido todo lo que contengan las carpetas. Esta acción no se puede deshacer."
            ),
            confirm_text="Borrar",
            danger=True,
            on_confirm=_do_delete,
        )
