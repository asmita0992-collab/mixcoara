"""Pestaña 2: Bóvedas locales independientes (MIXCOARA-DIRECTORY-1) + compatibilidad .mixcoara."""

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
from ..widgets import (
    BaseModal,
    ConfirmModal,
    ExistingItemsModal,
    FolderPickerModal,
    HeroCard,
    MessageModal,
    PasswordEntry,
    ProgressModal,
    RecoveryKeyModal,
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
from ..win_helpers import format_bytes, format_file_meta, set_prevent_sleep

if TYPE_CHECKING:
    from ..app import MixcoaraDesktopApp


class _LocalAuthModal(BaseModal):
    """Modal para crear, abrir o recuperar una bóveda local."""

    def __init__(
        self,
        master,
        app: "MixcoaraDesktopApp",
        base_path: str,
        creating: bool,
        on_submit: Callable[[str, str, bool, str], None],
    ) -> None:
        self._app = app
        self._base_path = base_path
        self._creating = creating
        self._recovering = False
        self._on_submit = on_submit
        title = "Crear bóveda local" if creating else "Abrir bóveda local"
        super().__init__(master, app.theme, title, width=510, height=430 if creating else 360)
        self._box = ctk.CTkFrame(self, fg_color="transparent")
        self._box.pack(fill="both", expand=True, padx=22, pady=18)
        self._render()

    def _render(self) -> None:
        for c in self._box.winfo_children():
            c.destroy()
        theme = self._app.theme
        title = (
            "Recuperar bóveda local"
            if self._recovering
            else ("Crear bóveda local" if self._creating else "Abrir bóveda local")
        )
        self.title(title)

        ctk.CTkLabel(
            self._box, text=title, text_color=theme.primary, font=font_title(17, bold=True), anchor="w"
        ).pack(fill="x")
        ctk.CTkLabel(
            self._box,
            text=self._base_path,
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
            wraplength=460,
            justify="left",
        ).pack(fill="x", pady=(4, 12))

        name_e = None
        if self._creating:
            ctk.CTkLabel(
                self._box,
                text="Nombre de la carpeta nueva",
                text_color=theme.on_surface_variant,
                font=font_small(12, bold=True),
                anchor="w",
            ).pack(fill="x", pady=(0, 4))
            name_e = make_entry(self._box, theme, placeholder="MiBovedaLocal")
            name_e.insert(0, "MiBovedaLocal")
            name_e.pack(fill="x", pady=(0, 10))

        rec_e = None
        if self._recovering:
            rec_e = PasswordEntry(self._box, theme, "Clave de recuperación de esta bóveda")
            rec_e.pack(fill="x", pady=(0, 10))

        pw_label = (
            "Contraseña nueva de la bóveda local (mínimo 12)"
            if (self._creating or self._recovering)
            else "Contraseña actual de esta bóveda local"
        )
        pw_e = PasswordEntry(self._box, theme, pw_label, on_return=lambda: _go())
        pw_e.pack(fill="x", pady=(0, 10))

        rep_e = None
        if self._creating or self._recovering:
            rep_e = PasswordEntry(self._box, theme, "Repite la contraseña nueva", on_return=lambda: _go())
            rep_e.pack(fill="x", pady=(0, 10))
        else:
            ctk.CTkLabel(
                self._box,
                text="Es la contraseña propia con la que se creó esta bóveda, no la de WebDAV.",
                text_color=theme.on_surface_variant,
                font=font_small(11),
                anchor="w",
                wraplength=460,
            ).pack(fill="x", pady=(0, 8))

            def _switch_recover() -> None:
                self._recovering = True
                self.geometry("510x450")
                self._render()

            make_secondary_button(
                self._box, theme, text="Olvidé la contraseña (usar recuperación)", height=32, command=_switch_recover
            ).pack(anchor="w", pady=(0, 8))

        def _go() -> None:
            pw = pw_e.get()
            if not pw:
                MessageModal(self, theme, "Contraseña vacía", "Introduce la contraseña.", is_error=True)
                return
            if self._creating or self._recovering:
                if len(pw) < 12:
                    MessageModal(
                        self, theme, "Contraseña muy corta", "Usa una contraseña de al menos 12 caracteres.", is_error=True
                    )
                    return
                if rep_e is not None and pw != rep_e.get():
                    MessageModal(self, theme, "No coinciden", "Las contraseñas no coinciden.", is_error=True)
                    return
            target = self._base_path
            if self._creating and name_e is not None:
                folder_name = name_e.get().strip()
                if not folder_name or folder_name in (".", "..") or "/" in folder_name or "\\" in folder_name:
                    MessageModal(self, theme, "Nombre inválido", "Usa un nombre de carpeta válido.", is_error=True)
                    return
                target = str(Path(self._base_path) / folder_name)
            recovery = rec_e.get().strip() if rec_e is not None else ""
            if self._recovering and not recovery:
                MessageModal(self, theme, "Falta la clave", "Introduce la clave de recuperación.", is_error=True)
                return
            self.destroy()
            self._on_submit(target, pw, self._creating, recovery)

        btn_row = ctk.CTkFrame(self._box, fg_color="transparent")
        btn_row.pack(side="bottom", fill="x", pady=(10, 0))
        make_secondary_button(btn_row, theme, text="Cancelar", width=110, command=self.destroy).pack(
            side="right", padx=(8, 0)
        )
        action_lbl = "Crear" if self._creating else ("Recuperar" if self._recovering else "Abrir")
        make_primary_button(btn_row, theme, text=action_lbl, width=130, command=_go).pack(side="right")

        self.after(40, lambda: pw_e.entry.focus_set())


class _LocalImportModal(BaseModal):
    def __init__(
        self,
        master,
        app: "MixcoaraDesktopApp",
        is_folder: bool,
        on_submit: Callable[[str, bool], None],
    ) -> None:
        title = "Añadir carpeta a la bóveda local" if is_folder else "Añadir archivo a la bóveda local"
        super().__init__(master, app.theme, title, width=520, height=310)
        theme = app.theme

        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box, text=title, text_color=theme.primary, font=font_title(17, bold=True), anchor="w"
        ).pack(fill="x")
        ctk.CTkLabel(
            box,
            text="El contenido se cifrará dentro de la carpeta actual de la bóveda.",
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
            justify="left",
            wraplength=470,
        ).pack(fill="x", pady=(4, 12))

        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", pady=(0, 10))
        entry = make_entry(
            row,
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
            row, theme, text="Examinar…", width=105, height=38, command=_browse
        ).pack(side="left", padx=(8, 0))

        delete_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            box,
            text="Destruir (eliminar) el original tras cifrar correctamente",
            variable=delete_var,
            text_color=theme.on_surface,
            fg_color=theme.danger_bg,
            hover_color=theme.danger_hover,
            checkmark_color="#FFFFFF",
            border_color=theme.border_color,
            font=font_body(12),
        ).pack(anchor="w", pady=(4, 14))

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
            delete_src = bool(delete_var.get())
            self.destroy()
            on_submit(str(p), delete_src)

        make_secondary_button(btn_row, theme, text="Cancelar", width=110, command=self.destroy).pack(
            side="right", padx=(8, 0)
        )
        make_primary_button(btn_row, theme, text="Importar y cifrar", width=155, command=_go).pack(
            side="right"
        )


class _LocalMultiImportModal(BaseModal):
    def __init__(
        self,
        master,
        app: "MixcoaraDesktopApp",
        on_submit: Callable[[List[str], bool], None],
    ) -> None:
        title = "Añadir varios archivos a la bóveda local"
        super().__init__(master, app.theme, title, width=560, height=490)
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
            text="El original no se elimina. Selecciona uno o varios archivos (puedes añadir desde distintas carpetas) para cifrarlos en la carpeta actual.",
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
        list_card.pack(fill="both", expand=True, pady=(0, 12))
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
                ).pack(pady=48)
                summary_lbl.configure(text="0 archivos")
                return
            total_bytes = sum(_file_size(fp) for fp in self._selected)
            summary_lbl.configure(
                text=f"{len(self._selected)} archivo(s) · {format_bytes(total_bytes)}"
            )
            _render_batch(0, max(50, self._preview_limit), gen, [None])

        _render_list()

        delete_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            box,
            text="Destruir (eliminar) los originales tras cifrar correctamente",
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
                    "Selecciona al menos un archivo para importar.",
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
                        f"Hay más de un archivo llamado «{p.name}». Quita el duplicado o impórtalo en otra carpeta.",
                        is_error=True,
                    )
                    return
                seen_names.add(p.name)
                valid.append(str(p))
            delete_src = bool(delete_var.get())
            self.destroy()
            on_submit(valid, delete_src)

        make_secondary_button(btn_row, theme, text="Cancelar", width=110, command=self.destroy).pack(
            side="right", padx=(8, 0)
        )
        make_primary_button(btn_row, theme, text="Importar y cifrar", width=155, command=_go).pack(
            side="right"
        )


class _LocalExportModal(BaseModal):
    def __init__(
        self,
        master,
        app: "MixcoaraDesktopApp",
        items: List[Dict[str, Any]],
        on_submit: Callable[[str], None],
    ) -> None:
        title = (
            "Exportar copia descifrada"
            if len(items) == 1
            else f"Exportar {len(items)} elementos descifrados"
        )
        super().__init__(master, app.theme, title, width=520, height=265)
        theme = app.theme
        default_dir = str(paths.decrypted_dir())

        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box,
            text=title,
            text_color=theme.primary,
            font=font_title(17, bold=True),
            anchor="w",
        ).pack(fill="x")
        subtitle = (
            f"«{items[0]['name']}»: la copia exportada quedará SIN cifrar fuera de la bóveda. No sobrescribe destinos existentes."
            if len(items) == 1
            else f"Se exportarán {len(items)} elementos SIN cifrar en la carpeta elegida. No sobrescribe destinos existentes."
        )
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

        make_secondary_button(row, theme, text="Elegir…", width=100, height=38, command=_browse).pack(
            side="left", padx=(8, 0)
        )

        btn_row = ctk.CTkFrame(box, fg_color="transparent")
        btn_row.pack(side="bottom", fill="x")

        def _go() -> None:
            raw = entry.get().strip().strip('"') or default_dir
            folder = Path(raw)
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                MessageModal(self, theme, "Destino no accesible", str(exc), is_error=True)
                return
            self.destroy()
            on_submit(str(folder))

        make_secondary_button(btn_row, theme, text="Cancelar", width=110, command=self.destroy).pack(
            side="right", padx=(8, 0)
        )
        make_primary_button(btn_row, theme, text="Exportar aquí", width=145, command=_go).pack(
            side="right"
        )


class LocalTab(ctk.CTkFrame):
    _UI_BATCH_SIZE = 50
    _UI_AUTO_LIMIT = 200

    def __init__(self, master, app: "MixcoaraDesktopApp") -> None:
        super().__init__(master, fg_color=app.theme.background, corner_radius=0)
        self.app = app
        self._show_manual = False
        self._busy_local = False
        self._active_op_id = ""
        self._progress_modal: Optional[ProgressModal] = None
        self._list_render_gen: int = 0
        self._sel = ExplorerSelectionController(
            self.app.local_selected_ids, on_change=self._refresh_selection_bar
        )
        self._sel_bar_holder: Optional[ctk.CTkFrame] = None
        self._bound_shortcuts: List[Tuple[str, str]] = []
        self.bind("<Destroy>", self._on_destroy)
        self.render()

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
        if not self.app.local_session_id or not self.app.local_visible:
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
        if self.app.local_selected_ids:
            self._sel.clear(self.app.theme)
            return "break"
        return None

    def _on_key_delete(self, _event=None):
        if not self._can_handle_shortcut():
            return None
        if self.app.local_selected_ids:
            self._confirm_delete_selected()
            return "break"
        return None

    def _on_key_rename(self, _event=None):
        if not self._can_handle_shortcut():
            return None
        if len(self.app.local_selected_ids) == 1:
            self._rename_selected()
            return "break"
        return None

    def render(self) -> None:
        self._unbind_shortcuts()
        self._sel_bar_holder = None
        for child in self.winfo_children():
            child.destroy()

        if self.app.local_legacy_mode and self.app.cloud_session_id and not self.app.local_session_id:
            self._render_legacy_mixcoara()
        elif not self.app.local_session_id:
            self._render_picker()
        else:
            self._render_explorer()

    # ------------------------------------------------------------------
    # Vista 1: Lista / Crear / Abrir bóveda local
    # ------------------------------------------------------------------
    def _render_picker(self) -> None:
        theme = self.app.theme
        scroll = make_scrollable(self, theme)
        scroll.pack(fill="both", expand=True)

        body = ctk.CTkFrame(scroll, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)

        HeroCard(
            body,
            theme,
            title="Bóvedas locales",
            body="Directorios cifrados independientes (MIXCOARA-DIRECTORY-1) con contraseña propia. Sin nube ni WebDAV.",
            icon_image=self.app.icon_image(56),
        ).pack(fill="x", pady=(0, 16))

        btn_row = ctk.CTkFrame(body, fg_color="transparent")
        btn_row.pack(fill="x", pady=(0, 10))
        make_primary_button(
            btn_row,
            theme,
            text="Crear bóveda local nueva",
            command=lambda: self._pick_vault(creating=True),
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        make_secondary_button(
            btn_row,
            theme,
            text="Añadir / abrir existente",
            height=40,
            command=lambda: self._pick_vault(creating=False),
        ).pack(side="left", fill="x", expand=True, padx=(6, 0))

        # Entrada manual opcional
        manual_toggle = make_secondary_button(
            body,
            theme,
            text="Ocultar entrada manual" if self._show_manual else "Usar ruta local manual",
            height=32,
            command=self._toggle_manual,
        )
        manual_toggle.pack(anchor="w", pady=(4, 8))

        if self._show_manual:
            m_card = make_card(body, theme)
            m_card.pack(fill="x", pady=(0, 14))
            m_in = ctk.CTkFrame(m_card, fg_color="transparent")
            m_in.pack(fill="x", padx=16, pady=12)

            m_entry = make_entry(m_in, theme, placeholder=r"C:\Users\...\MiCarpeta")
            m_entry.pack(fill="x", pady=(0, 10))

            m_btns = ctk.CTkFrame(m_in, fg_color="transparent")
            m_btns.pack(fill="x")
            make_primary_button(
                m_btns,
                theme,
                text="Crear dentro",
                height=34,
                command=lambda: self._open_auth_if_valid(m_entry.get(), creating=True),
            ).pack(side="left", fill="x", expand=True, padx=(0, 6))
            make_secondary_button(
                m_btns,
                theme,
                text="Abrir esta bóveda",
                height=34,
                command=lambda: self._open_auth_if_valid(m_entry.get(), creating=False),
            ).pack(side="left", fill="x", expand=True, padx=(6, 0))

        # Bóvedas recientes
        recents = self.app.store.load_recent_local_vaults()
        if recents:
            make_section_label(body, theme, "BÓVEDAS LOCALES RECIENTES").pack(
                fill="x", pady=(10, 6)
            )
            for rpath in recents:
                self._render_recent_card(body, rpath)

        # Compatibilidad .mixcoara (visible cuando la bóveda WebDAV está abierta)
        if self.app.cloud_session_id:
            ctk.CTkFrame(body, height=1, fg_color=theme.border_color).pack(fill="x", pady=16)
            make_secondary_button(
                body,
                theme,
                text="Compatibilidad: archivos .mixcoara anteriores (usa llave WebDAV)",
                height=38,
                command=self._enter_legacy,
            ).pack(fill="x")

    def _render_recent_card(self, parent: ctk.CTkFrame, rpath: str) -> None:
        theme = self.app.theme
        card = make_card(parent, theme)
        card.pack(fill="x", pady=4)
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=10)

        p_obj = Path(rpath)
        info = ctk.CTkFrame(row, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True)

        name_lbl = ctk.CTkLabel(
            info,
            text=p_obj.name or rpath,
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
            anchor="w",
        )
        name_lbl.pack(fill="x")
        path_lbl = ctk.CTkLabel(
            info,
            text=rpath,
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
        )
        path_lbl.pack(fill="x")

        make_secondary_button(
            row,
            theme,
            text="✕",
            width=34,
            height=32,
            command=lambda p=rpath: self._remove_recent(p),
        ).pack(side="right", padx=(6, 0))
        make_primary_button(
            row,
            theme,
            text="Abrir",
            width=84,
            height=32,
            command=lambda p=rpath: self._open_auth_modal(p, creating=False),
        ).pack(side="right")

        for w in (info, name_lbl, path_lbl):
            w.bind("<Button-1>", lambda _e, p=rpath: self._open_auth_modal(p, creating=False))
            w.configure(cursor="hand2")

    def _toggle_manual(self) -> None:
        self._show_manual = not self._show_manual
        self.render()

    def _remove_recent(self, path_str: str) -> None:
        self.app.store.remove_recent_local_vault(path_str)
        self.render()

    def _pick_vault(self, creating: bool) -> None:
        title = (
            "Elige la carpeta donde crear la bóveda local"
            if creating
            else "Selecciona la carpeta de tu bóveda local"
        )
        picked = filedialog.askdirectory(parent=self.app, title=title)
        if picked:
            self._open_auth_modal(picked, creating=creating)

    def _open_auth_if_valid(self, raw_path: str, creating: bool) -> None:
        cleaned = raw_path.strip().strip('"')
        if not cleaned or not Path(cleaned).is_dir():
            MessageModal(
                self.app,
                self.app.theme,
                "Ruta no válida",
                "Indica una carpeta existente.",
                is_error=True,
            )
            return
        self._open_auth_modal(cleaned, creating=creating)

    def _open_auth_modal(self, base_path: str, creating: bool) -> None:
        if not creating:
            try:
                vid = quick_unlock.local_vault_id(base_path)
            except Exception:
                vid = ""
            if vid and quick_unlock.method_for(vid):
                def _secret(master: str) -> None:
                    self._quick_vid = vid
                    self._do_open_or_create(base_path, master, False, "")

                attempt_quick_unlock(
                    self.app, vid, _secret, lambda: self._open_auth_modal_full(base_path, creating)
                )
                return
        self._open_auth_modal_full(base_path, creating)

    def _open_auth_modal_full(self, base_path: str, creating: bool) -> None:
        _LocalAuthModal(
            self.app,
            self.app,
            base_path=base_path,
            creating=creating,
            on_submit=self._do_open_or_create,
        )

    def _do_open_or_create(
        self, target_path: str, password: str, creating: bool, recovery: str
    ) -> None:
        self._busy_local = True
        self.app.set_busy(True)
        self.app.set_status("Derivando llave y abriendo bóveda local…")

        def _worker() -> None:
            if recovery:
                ok, data, msg = backend.local_dispatch(
                    "recover",
                    {"path": target_path, "recovery": recovery, "new_password": password},
                )
            elif creating:
                ok, data, msg = backend.local_dispatch(
                    "create", {"path": target_path, "password": password}
                )
            else:
                ok, data, msg = backend.local_dispatch(
                    "open", {"path": target_path, "password": password}
                )

            def _done() -> None:
                self._busy_local = False
                self.app.set_busy(False)
                self.app.set_status("")
                qvid = getattr(self, "_quick_vid", "")
                self._quick_vid = ""
                if (not ok and qvid) or (ok and recovery):
                    # Maestra liberada que falla, o recuperación: se invalida el desbloqueo rápido.
                    try:
                        quick_unlock.invalidate(qvid or quick_unlock.local_vault_id(target_path))
                    except Exception:
                        pass
                if not ok:
                    MessageModal(
                        self.app,
                        self.app.theme,
                        "No se pudo abrir la bóveda local",
                        msg,
                        is_error=True,
                    )
                    return
                stored_path = str(data.get("path") or target_path)
                self.app.store.add_recent_local_vault(stored_path)
                self.app.local_session_id = str(data.get("session") or "")
                self.app.local_verified_password = password
                self.app.local_path = stored_path
                self.app.local_parent = ""
                self.app.local_crumbs = []
                self.app.local_selected_ids.clear()
                self.app.local_visible = False
                self.app.local_search_query = ""
                self.app.start_inbox_monitor("local", self.app.local_session_id)
                self._reload_entries()

                rec_key = str(data.get("recovery") or "")
                if rec_key:
                    RecoveryKeyModal(
                        self.app,
                        self.app.theme,
                        recovery_key=rec_key,
                        title="Guarda tu clave de recuperación local",
                        subtitle="Esta clave pertenece solo a esta bóveda local. Sin contraseña ni clave no podrás recuperar sus archivos.",
                    )
                else:
                    try:
                        vid = quick_unlock.local_vault_id(stored_path)
                        self.app.after(200, lambda v=vid, pw=password: offer_hello_if_needed(self.app, v, pw))
                    except Exception:
                        pass

            self.app.run_on_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Vista 2: Explorador de bóveda local abierta
    # ------------------------------------------------------------------
    def _reload_entries(self) -> None:
        sid = self.app.local_session_id
        if not sid:
            return
        parent = self.app.local_parent

        def _worker() -> None:
            ok, data, msg = backend.local_dispatch("list", {"sid": sid, "parent": parent})

            def _done() -> None:
                if ok:
                    self.app.local_entries = list(data.get("entries") or [])
                else:
                    MessageModal(self.app, self.app.theme, "Error de lectura", msg, is_error=True)
                self.render()

            self.app.run_on_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _render_explorer(self) -> None:
        theme = self.app.theme
        visible = self.app.local_visible
        entries = self.app.local_entries

        # Toolbar
        toolbar = ctk.CTkFrame(self, fg_color=theme.surface, corner_radius=0)
        toolbar.pack(fill="x")
        tb_in = ctk.CTkFrame(toolbar, fg_color="transparent")
        tb_in.pack(fill="x", padx=20, pady=10)

        if self.app.local_crumbs:
            make_secondary_button(
                tb_in,
                theme,
                text="↑ Subir nivel",
                width=110,
                height=34,
                command=self._go_up,
            ).pack(side="left", padx=(0, 8))

        ctk.CTkLabel(
            tb_in,
            text=f"Bóveda local: {Path(self.app.local_path).name}",
            text_color=theme.on_surface,
            font=font_body(14, bold=True),
        ).pack(side="left")

        make_danger_button(
            tb_in, theme, text="Bloquear", width=96, height=34, command=self._lock_local
        ).pack(side="right", padx=(6, 0))
        make_secondary_button(
            tb_in, theme, text="↻ Actualizar", width=105, height=34, command=self._reload_entries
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

        # Ruta y breadcrumbs
        if visible:
            ctk.CTkLabel(
                body,
                text=self.app.local_path,
                text_color=theme.on_surface_variant,
                font=font_small(11),
                anchor="w",
            ).pack(fill="x")
            crumb_str = "Raíz" + "".join(f" / {name}" for _cid, name in self.app.local_crumbs)
            ctk.CTkLabel(
                body,
                text=crumb_str,
                text_color=theme.primary,
                font=font_body(13, bold=True),
                anchor="w",
            ).pack(fill="x", pady=(2, 12))

        # Botones Añadir archivo / Añadir varios archivos / Añadir carpeta / Nueva carpeta
        add_row = ctk.CTkFrame(body, fg_color="transparent")
        add_row.pack(fill="x", pady=(0, 14))
        make_primary_button(
            add_row,
            theme,
            text="Añadir archivo",
            command=lambda: self._open_import(is_folder=False),
        ).pack(side="left", fill="x", expand=True, padx=(0, 5))
        make_secondary_button(
            add_row,
            theme,
            text="Varios archivos",
            height=40,
            command=self._open_import_multiple,
        ).pack(side="left", fill="x", expand=True, padx=5)
        make_secondary_button(
            add_row,
            theme,
            text="Añadir carpeta",
            height=40,
            command=lambda: self._open_import(is_folder=True),
        ).pack(side="left", fill="x", expand=True, padx=5)
        make_secondary_button(
            add_row,
            theme,
            text="+ Nueva carpeta",
            height=40,
            command=self._create_local_folder,
        ).pack(side="left", fill="x", expand=True, padx=5)
        make_accent_button(
            add_row,
            theme,
            text="☁ Enviar a la nube",
            height=40,
            command=self._open_send_to_cloud,
        ).pack(side="left", fill="x", expand=True, padx=(5, 0))

        if not visible:
            HeroCard(
                body,
                theme,
                title="Contenido local oculto",
                body="Los archivos y rutas de esta bóveda están ocultos por privacidad. Pulsa «Mostrar contenido» para verlos.",
                icon_image=self.app.icon_image(54),
                accent_color=theme.secondary,
            ).pack(fill="x", pady=(4, 12))
            make_secondary_button(
                body, theme, text="Mostrar contenido", height=42, command=self._toggle_visibility
            ).pack(fill="x")
            return

        # Barra de búsqueda (busca en toda la bóveda local)
        search_row = ctk.CTkFrame(body, fg_color="transparent")
        search_row.pack(fill="x", pady=(0, 12))
        search_var = ctk.StringVar(value=self.app.local_search_query)
        search_entry = make_entry(
            search_row,
            theme,
            placeholder="Buscar archivos o carpetas en la bóveda local…",
            textvariable=search_var,
        )
        search_entry.pack(side="left", fill="x", expand=True)

        self._local_list_holder = ctk.CTkFrame(body, fg_color="transparent")
        self._local_list_holder.pack(fill="both", expand=True)

        def _do_search(*_args) -> None:
            q = search_var.get().strip()
            self.app.local_search_query = q
            if not q:
                self._render_local_entries_list(self.app.local_entries, is_search=False)
                return
            sid = self.app.local_session_id
            if not sid:
                return

            def _worker() -> None:
                ok, data, _msg = backend.local_dispatch("search", {"sid": sid, "query": q})

                def _ui() -> None:
                    if self.app.local_search_query != q:
                        return
                    if ok:
                        self._render_local_entries_list(list(data.get("entries") or []), is_search=True)

                self.app.run_on_ui(_ui)

            threading.Thread(target=_worker, daemon=True).start()

        def _clear_search() -> None:
            search_var.set("")
            _do_search()

        search_entry.bind("<KeyRelease>", _do_search)
        make_secondary_button(
            search_row, theme, text="✕", width=36, height=38, command=_clear_search
        ).pack(side="left", padx=(6, 0))

        if self.app.local_search_query:
            _do_search()
        else:
            self._render_local_entries_list(entries, is_search=False)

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
                row,
                theme,
                text="Exportar",
                width=92,
                height=32,
                command=self._export_selected,
            ).pack(side="right", padx=(6, 0))
            make_danger_button(
                row,
                theme,
                text="Borrar",
                width=74,
                height=32,
                command=self._confirm_delete_selected,
            ).pack(side="right", padx=4)
            make_secondary_button(
                row,
                theme,
                text="Mover",
                width=72,
                height=32,
                command=self._move_selected,
            ).pack(side="right", padx=4)
            if count == 1:
                make_secondary_button(
                    row,
                    theme,
                    text="Renombrar",
                    width=88,
                    height=32,
                    command=self._rename_selected,
                ).pack(side="right", padx=4)
            make_secondary_button(
                row,
                theme,
                text="Todo",
                width=62,
                height=32,
                command=lambda: self._sel.select_all(theme),
            ).pack(side="right", padx=4)
            make_secondary_button(
                row,
                theme,
                text="Limpiar",
                width=70,
                height=32,
                command=lambda: self._sel.clear(theme),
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

    def _render_local_entries_list(self, entries: List[Dict[str, Any]], is_search: bool = False) -> None:
        holder = getattr(self, "_local_list_holder", None)
        if holder is None or not holder.winfo_exists():
            return
        self._list_render_gen += 1
        gen = self._list_render_gen
        for child in holder.winfo_children():
            child.destroy()
        theme = self.app.theme
        self._sel.reset_list(entries)
        self._refresh_selection_bar()

        if not entries:
            empty = make_card(holder, theme, alt=True)
            empty.pack(fill="x", pady=8)
            ctk.CTkLabel(
                empty,
                text="Sin coincidencias" if is_search else "Esta carpeta de la bóveda está vacía",
                text_color=theme.on_surface,
                font=font_title(15, bold=True),
            ).pack(pady=(22, 4))
            ctk.CTkLabel(
                empty,
                text=(
                    "No se encontraron archivos ni carpetas que coincidan con tu búsqueda."
                    if is_search
                    else "Usa «Añadir archivo», «Añadir varios archivos» o «Añadir carpeta» para importar contenido cifrado."
                ),
                text_color=theme.on_surface_variant,
                font=font_body(12),
            ).pack(pady=(0, 22))
            return

        more_holder: List[Optional[ctk.CTkFrame]] = [None]

        def _render_chunk(start_idx: int, limit_idx: int) -> None:
            if gen != self._list_render_gen or not self.winfo_exists() or not holder.winfo_exists():
                return
            if more_holder[0] is not None and more_holder[0].winfo_exists():
                more_holder[0].destroy()
                more_holder[0] = None

            end_idx = min(start_idx + self._UI_BATCH_SIZE, limit_idx, len(entries))
            for item in entries[start_idx:end_idx]:
                self._render_local_item(holder, item, show_rel=is_search)

            if end_idx < min(limit_idx, len(entries)):
                self.after(8, lambda: _render_chunk(end_idx, limit_idx))
            elif end_idx < len(entries):
                remaining = len(entries) - end_idx
                footer = make_card(holder, theme, alt=True)
                footer.pack(fill="x", pady=(8, 6))
                more_holder[0] = footer
                f_row = ctk.CTkFrame(footer, fg_color="transparent")
                f_row.pack(fill="x", padx=14, pady=10)
                ctk.CTkLabel(
                    f_row,
                    text=f"Mostrando {end_idx} de {len(entries)} elementos (en lotes de {self._UI_BATCH_SIZE})",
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

    def _render_local_item(self, parent: ctk.CTkFrame, item: Dict[str, Any], show_rel: bool = False) -> None:
        theme = self.app.theme
        eid = str(item["id"])
        is_dir = bool(item.get("dir"))
        is_sel = eid in self.app.local_selected_ids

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
            text=str(item["name"]),
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
            anchor="w",
        )
        name_lbl.pack(fill="x")
        meta_text = format_file_meta(int(item.get("size") or 0), float(item.get("mtime") or 0), is_dir=is_dir)
        if show_rel and item.get("rel_path"):
            meta_text = f"{meta_text} · {item['rel_path']}"
        sub_lbl = ctk.CTkLabel(
            info,
            text=meta_text,
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
        )
        sub_lbl.pack(fill="x")

        make_danger_button(
            row,
            theme,
            text="Borrar",
            width=66,
            height=30,
            command=lambda it=item: self._confirm_delete_local([it]),
        ).pack(side="right", padx=(4, 0))

        make_secondary_button(
            row,
            theme,
            text="Renombrar",
            width=84,
            height=30,
            command=lambda it=item: self._rename_local_item(it),
        ).pack(side="right", padx=(4, 0))

        make_secondary_button(
            row,
            theme,
            text="Mover",
            width=64,
            height=30,
            command=lambda it=item: self._move_local_items([it]),
        ).pack(side="right", padx=(4, 0))

        make_secondary_button(
            row,
            theme,
            text="Exportar",
            width=76,
            height=30,
            command=lambda it=item: self._open_export([it]),
        ).pack(side="right", padx=(4, 0))

        if is_dir:
            make_primary_button(
                row,
                theme,
                text="Abrir ▸",
                width=76,
                height=30,
                command=lambda it=item: self._enter_dir(it),
            ).pack(side="right")

        for w in (card, row, info, name_lbl, sub_lbl, badge):
            w.bind("<Button-1>", lambda e, i=eid: self._sel.handle_row_click(i, e, self.app.theme))
            w.bind("<Button-3>", lambda e, i=eid: self._show_item_context_menu(i, e))
            if is_dir:
                w.bind("<Double-Button-1>", lambda _e, it=item: self._enter_dir(it))
            w.configure(cursor="hand2")

    def _show_item_context_menu(self, eid: str, event) -> None:
        self._sel.handle_right_click(eid, self.app.theme)
        selected = self._sel.selected_items()
        if not selected:
            return
        menu_items: List[Any] = []
        if len(selected) == 1 and bool(selected[0].get("dir")):
            menu_items.append(("Abrir carpeta", lambda it=selected[0]: self._enter_dir(it)))
            menu_items.append(None)
        suffix = "" if len(selected) == 1 else f" ({len(selected)})"
        menu_items.append((f"Exportar{suffix}", self._export_selected))
        menu_items.append((f"Mover{suffix}", self._move_selected))
        if len(selected) == 1:
            menu_items.append(("Renombrar (F2)", self._rename_selected))
        menu_items.append((f"Borrar{suffix} (Supr)", self._confirm_delete_selected))
        menu_items.append(None)
        menu_items.append(("Seleccionar todo (Ctrl+A)", lambda: self._sel.select_all(self.app.theme)))
        menu_items.append(("Limpiar selección (Esc)", lambda: self._sel.clear(self.app.theme)))
        popup_context_menu(self, event, self.app.theme, menu_items)

    def _toggle_visibility(self) -> None:
        self.app.local_visible = not self.app.local_visible
        self.app.local_selected_ids.clear()
        self.render()

    def _enter_dir(self, item: Dict[str, Any]) -> None:
        self.app.local_selected_ids.clear()
        self.app.local_parent = str(item["id"])
        self.app.local_crumbs.append((str(item["id"]), str(item["name"])))
        self._reload_entries()

    def _go_up(self) -> None:
        if not self.app.local_crumbs:
            return
        self.app.local_selected_ids.clear()
        self.app.local_crumbs.pop()
        self.app.local_parent = self.app.local_crumbs[-1][0] if self.app.local_crumbs else ""
        self._reload_entries()

    def _lock_local(self) -> None:
        self.app.lock_local_vault()

    def _create_local_folder(self) -> None:
        sid = self.app.local_session_id
        if not sid or self._busy_local:
            return

        def _submit(name: str) -> None:
            def _worker() -> None:
                ok, _data, msg = backend.local_dispatch(
                    "mkdir", {"sid": sid, "parent": self.app.local_parent, "name": name}
                )

                def _done() -> None:
                    if not ok:
                        MessageModal(self.app, self.app.theme, "No se pudo crear la carpeta", msg, is_error=True)
                    else:
                        self._reload_entries()

                self.app.run_on_ui(_done)

            threading.Thread(target=_worker, daemon=True).start()

        TextPromptModal(
            self.app,
            self.app.theme,
            title="Nueva carpeta",
            message="Se creará dentro de la carpeta actual de la bóveda local.",
            label="Nombre de la carpeta",
            confirm_text="Crear",
            on_submit=_submit,
        )

    def _rename_local_item(self, item: Dict[str, Any]) -> None:
        sid = self.app.local_session_id
        if not sid or self._busy_local:
            return

        def _submit(new_name: str) -> None:
            def _worker() -> None:
                ok, _data, msg = backend.local_dispatch(
                    "rename", {"sid": sid, "entry": str(item["id"]), "new_name": new_name}
                )

                def _done() -> None:
                    if not ok:
                        MessageModal(self.app, self.app.theme, "No se pudo renombrar", msg, is_error=True)
                    else:
                        self._reload_entries()

                self.app.run_on_ui(_done)

            threading.Thread(target=_worker, daemon=True).start()

        TextPromptModal(
            self.app,
            self.app.theme,
            title="Renombrar elemento",
            message=f"Nuevo nombre para «{item['name']}»:",
            label="Nombre",
            initial=str(item["name"]),
            confirm_text="Renombrar",
            on_submit=_submit,
        )

    def _rename_selected(self) -> None:
        selected = self._sel.selected_items()
        if len(selected) == 1:
            self._rename_local_item(selected[0])

    def _move_selected(self) -> None:
        selected = self._sel.selected_items()
        if selected:
            self._move_local_items(selected)

    def _confirm_delete_selected(self) -> None:
        selected = self._sel.selected_items()
        if selected:
            self._confirm_delete_local(selected)

    def _export_selected(self) -> None:
        selected = self._sel.selected_items()
        if selected:
            self._open_export(selected)

    def _move_local_items(self, items: List[Dict[str, Any]]) -> None:
        sid = self.app.local_session_id
        if not sid or not items or self._busy_local:
            return

        def _worker_dirs() -> None:
            ok, data, msg = backend.local_dispatch("list_dirs", {"sid": sid})

            def _show_picker() -> None:
                if not ok:
                    MessageModal(self.app, self.app.theme, "Error", msg, is_error=True)
                    return
                dirs = list(data.get("dirs") or [])
                excl = {str(it["id"]) for it in items if it.get("dir")}
                ids = [str(it["id"]) for it in items]

                def _do_move(target_parent: str) -> None:
                    def _w() -> None:
                        ok_m, _dm, msg_m = backend.local_dispatch(
                            "move",
                            {"sid": sid, "entries": ids, "target_parent": target_parent},
                        )

                        def _done_m() -> None:
                            if not ok_m:
                                MessageModal(self.app, self.app.theme, "No se pudo mover", msg_m, is_error=True)
                            else:
                                self.app.local_selected_ids.clear()
                                self._reload_entries()

                        self.app.run_on_ui(_done_m)

                    threading.Thread(target=_w, daemon=True).start()

                title = "Mover elemento" if len(items) == 1 else f"Mover {len(items)} elementos"
                subtitle = (
                    f"Elige la carpeta destino para «{items[0]['name']}»:"
                    if len(items) == 1
                    else f"Elige la carpeta destino para los {len(items)} elementos seleccionados:"
                )
                FolderPickerModal(
                    self.app,
                    self.app.theme,
                    title=title,
                    subtitle=subtitle,
                    dirs=dirs,
                    exclude_ids=excl,
                    on_select=_do_move,
                )

            self.app.run_on_ui(_show_picker)

        threading.Thread(target=_worker_dirs, daemon=True).start()

    def _confirm_delete_local(self, items: List[Dict[str, Any]]) -> None:
        sid = self.app.local_session_id
        if not sid or not items or self._busy_local:
            return
        ids = [str(it["id"]) for it in items]

        def _do_delete() -> None:
            def _worker() -> None:
                ok, _data, msg = backend.local_dispatch("delete", {"sid": sid, "entries": ids})

                def _done() -> None:
                    if not ok:
                        MessageModal(self.app, self.app.theme, "No se pudo borrar", msg, is_error=True)
                    else:
                        self.app.local_selected_ids.clear()
                        self._reload_entries()

                self.app.run_on_ui(_done)

            threading.Thread(target=_worker, daemon=True).start()

        if len(items) == 1:
            msg = (
                f"Se eliminará «{items[0]['name']}» de la bóveda local "
                "(y su contenido si es carpeta). Esta acción no se puede deshacer."
            )
        else:
            preview = ", ".join(str(it["name"]) for it in items[:4])
            if len(items) > 4:
                preview += f" y {len(items) - 4} más"
            msg = (
                f"Se eliminarán {len(items)} elementos de la bóveda local ({preview}) "
                "junto con el contenido de las carpetas seleccionadas. Esta acción no se puede deshacer."
            )
        ConfirmModal(
            self.app,
            self.app.theme,
            title="Borrar de la bóveda local",
            message=msg,
            confirm_text="Borrar",
            danger=True,
            on_confirm=_do_delete,
        )

    def _open_import(self, is_folder: bool) -> None:
        _LocalImportModal(
            self.app,
            self.app,
            is_folder=is_folder,
            on_submit=lambda src, delete_src: self._check_and_import(source=src, delete_source=delete_src),
        )

    def _open_import_multiple(self) -> None:
        _LocalMultiImportModal(
            self.app,
            self.app,
            on_submit=lambda srcs, delete_src: self._check_and_import(sources=srcs, delete_source=delete_src),
        )

    def _check_and_import(
        self,
        source: str = "",
        sources: Optional[List[str]] = None,
        delete_source: bool = False,
    ) -> None:
        sid = self.app.local_session_id
        if not sid or self._busy_local or self.app.is_busy():
            return
        self._busy_local = True
        self.app.set_busy(True)
        self.app.set_status("Mapeando selección en lotes de 50…")

        check_state: Dict[str, Any] = {
            "oid": "",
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
            oid_cur = str(check_state.get("oid") or "")
            if oid_cur:
                threading.Thread(
                    target=lambda: backend.local_dispatch("cancel", {"oid": oid_cur}),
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
                note="Analizando carpetas y archivos en lotes de 50 para no saturar el programa.",
            )
            # Re-verificar tras construir CTkToplevel (en Windows puede bombear eventos Tk).
            if check_state["done"] or check_state["cancelled"] or not self.winfo_exists():
                modal.safe_close()
                return
            check_state["modal"] = modal
            last_p = check_state.get("last_progress")
            if isinstance(last_p, dict):
                modal.update_local(last_p)

        check_state["timer_id"] = self.after(350, _open_delayed_modal)

        def _finish_check(ok_res: bool, data_res: Dict[str, Any], err_msg: str) -> None:
            if check_state["done"]:
                return
            check_state["done"] = True
            _cancel_timer()
            had_modal = check_state.get("modal") is not None
            _close_check_modal()
            self._busy_local = False
            self.app.set_busy(False)
            self.app.set_status("")

            if check_state["cancelled"] or bool(data_res.get("cancel")):
                return
            if not ok_res:
                MessageModal(self.app, self.app.theme, "No se pudo revisar el origen", err_msg, is_error=True)
                return

            result_obj = data_res.get("result") or {}
            existing = list(result_obj.get("existing") or [])
            new_files = int(result_obj.get("new_files") or 0)

            def _continue_after_check() -> None:
                if not self.winfo_exists():
                    return
                if not existing:
                    self._start_local_op(
                        "import",
                        source=source,
                        sources=sources,
                        delete_source=delete_source,
                        delete_skipped=False,
                    )
                    return
                names = [str(item.get("rel_path") or item.get("name") or "") for item in existing]
                ExistingItemsModal(
                    self.app,
                    self.app.theme,
                    existing_names=names,
                    new_files=new_files,
                    delete_source=delete_source,
                    on_proceed=lambda del_skip: self._start_local_op(
                        "import",
                        source=source,
                        sources=sources,
                        delete_source=delete_source,
                        delete_skipped=del_skip,
                    ),
                )

            if had_modal:
                self.app.after(15, _continue_after_check)
            else:
                _continue_after_check()

        def _poll_check(oid_val: str) -> None:
            if check_state["done"]:
                return

            def _poll_worker() -> None:
                ok_p, pdata, pmsg = backend.local_dispatch("poll", {"oid": oid_val})

                def _poll_ui() -> None:
                    if check_state["done"]:
                        return
                    if not ok_p:
                        _finish_check(False, {}, pmsg)
                        return
                    check_state["last_progress"] = pdata
                    modal_ref: Optional[ProgressModal] = check_state.get("modal")
                    if modal_ref is not None:
                        modal_ref.update_local(pdata)
                    if pdata.get("finished"):
                        threading.Thread(
                            target=lambda: backend.local_dispatch("forget", {"oid": oid_val}),
                            daemon=True,
                        ).start()
                        err = str(pdata.get("error") or "")
                        if bool(pdata.get("cancel")):
                            check_state["cancelled"] = True
                        _finish_check(not bool(err), pdata, err)
                    else:
                        check_state["polls"] = int(check_state.get("polls") or 0) + 1
                        delay_ms = 40 if check_state["polls"] <= 2 else 150
                        self.app.after(delay_ms, lambda: _poll_check(oid_val))

                self.app.run_on_ui(_poll_ui)

            threading.Thread(target=_poll_worker, daemon=True).start()

        def _launch_worker() -> None:
            payload: Dict[str, Any] = {
                "sid": sid,
                "kind": "check_import",
                "source": source,
                "parent": self.app.local_parent,
            }
            if sources:
                payload["sources"] = sources
            try:
                ok_s, sdata, smsg = backend.local_dispatch("start", payload)
            except Exception as exc:
                backend.log_error("local_check_import_error", exc=exc)
                ok_s, sdata, smsg = False, {}, str(exc)

            def _after_start() -> None:
                if not ok_s:
                    _finish_check(False, {}, smsg)
                    return
                oid_val = str(sdata.get("operation") or "")
                check_state["oid"] = oid_val
                if check_state["cancelled"] and oid_val:
                    _cancel_check()
                _poll_check(oid_val)

            self.app.run_on_ui(_after_start)

        threading.Thread(target=_launch_worker, daemon=True).start()

    def _open_send_to_cloud(self) -> None:
        sid = self.app.local_session_id
        local_path = self.app.local_path
        if not sid or not local_path or self._busy_local or self.app.is_busy():
            return
        cfg = self.app.cloud_config
        cloud_sid = self.app.cloud_session_id
        if not cfg.is_complete() and not cloud_sid:
            MessageModal(
                self.app,
                self.app.theme,
                "Configura WebDAV primero",
                "Para enviar tu bóveda local a la nube sin recifrar, configura primero tus datos de conexión WebDAV en la pestaña «Bóveda».",
                is_error=True,
            )
            return

        theme = self.app.theme
        modal = BaseModal(self.app, theme, "Enviar bóveda local a la nube (sin recifrar)", width=560, height=420)
        box = ctk.CTkFrame(modal, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box,
            text="Enviar bóveda local sin volver a cifrar",
            text_color=theme.primary,
            font=font_title(17, bold=True),
            anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            box,
            text="Tus archivos ya están cifrados con AES-256-GCM. Elige cómo quieres enviarlos a tu nube WebDAV:",
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
            justify="left",
            wraplength=510,
        ).pack(fill="x", pady=(4, 12))

        mode_var = ctk.StringVar(value="raw")

        # Opción 1: Tal cual a WebDAV
        opt1 = make_card(box, theme, alt=True)
        opt1.pack(fill="x", pady=(0, 8))
        o1_in = ctk.CTkFrame(opt1, fg_color="transparent")
        o1_in.pack(fill="x", padx=12, pady=10)
        ctk.CTkRadioButton(
            o1_in,
            text="Subir bóveda local tal cual a WebDAV (respaldo directo)",
            variable=mode_var,
            value="raw",
            text_color=theme.on_surface,
            fg_color=theme.primary,
            hover_color=theme.primary_hover,
            font=font_body(12, bold=True),
        ).pack(anchor="w")
        ctk.CTkLabel(
            o1_in,
            text="Sube .mixcoara, index.gcm y d/*.gcm tal cual en una carpeta remota de WebDAV. Conserva su propia contraseña y omite .gcm ya subidos.",
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
            justify="left",
            wraplength=480,
        ).pack(fill="x", padx=(24, 0), pady=(2, 0))

        # Opción 2: Integrar en bóveda WebDAV abierta
        opt2 = make_card(box, theme, alt=True)
        opt2.pack(fill="x", pady=(0, 12))
        o2_in = ctk.CTkFrame(opt2, fg_color="transparent")
        o2_in.pack(fill="x", padx=12, pady=10)
        ctk.CTkRadioButton(
            o2_in,
            text="Integrar dentro de la bóveda WebDAV abierta",
            variable=mode_var,
            value="integrate",
            state="normal" if cloud_sid else "disabled",
            text_color=theme.on_surface,
            fg_color=theme.primary,
            hover_color=theme.primary_hover,
            font=font_body(12, bold=True),
        ).pack(anchor="w")
        sub2 = (
            "Integra los archivos ya cifrados dentro de tu bóveda WebDAV abierta para explorarlos y descargarlos desde la pestaña «Bóveda» sin recifrar."
            if cloud_sid
            else "Abre primero tu bóveda WebDAV en la pestaña «Bóveda» para usar esta opción (o usa la opción 1 directamente)."
        )
        ctk.CTkLabel(
            o2_in,
            text=sub2,
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
            justify="left",
            wraplength=480,
        ).pack(fill="x", padx=(24, 0), pady=(2, 0))

        ctk.CTkLabel(
            box,
            text="Nombre de carpeta destino en la nube",
            text_color=theme.on_surface_variant,
            font=font_small(12, bold=True),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))
        folder_entry = make_entry(box, theme, placeholder=Path(local_path).name or "MiBovedaLocal")
        folder_entry.insert(0, Path(local_path).name or "MiBovedaLocal")
        folder_entry.pack(fill="x", pady=(0, 14))

        btn_row = ctk.CTkFrame(box, fg_color="transparent")
        btn_row.pack(side="bottom", fill="x")
        make_secondary_button(btn_row, theme, text="Cancelar", width=110, command=modal.destroy).pack(
            side="right", padx=(8, 0)
        )

        def _go() -> None:
            dest_name = folder_entry.get().strip() or Path(local_path).name or "BovedaLocal"
            chosen = mode_var.get()
            modal.destroy()
            if chosen == "raw":
                if not cfg.is_complete():
                    MessageModal(
                        self.app,
                        self.app.theme,
                        "Falta conexión WebDAV",
                        "Completa la configuración del servidor WebDAV en la pestaña «Bóveda».",
                        is_error=True,
                    )
                    return
                self.app.run_webdav_transfer(
                    title=f"Enviando bóveda local «{dest_name}» (sin recifrar)",
                    launch_fn=lambda op_id: backend.upload_local_vault_raw(
                        cfg, local_path, dest_name, op_id
                    ),
                    on_completed=lambda res: self._show_cloud_send_summary(res, dest_name, is_raw=True),
                )
            else:
                target_dir = self.app.cloud_breadcrumbs[-1][0] if self.app.cloud_breadcrumbs else ""
                self.app.run_webdav_transfer(
                    title=f"Integrando «{dest_name}» en WebDAV (sin recifrar)",
                    launch_fn=lambda op_id: backend.integrate_local_vault(
                        cloud_sid, sid, target_dir, dest_name, op_id
                    ),
                    on_completed=lambda res: self._show_cloud_send_summary(res, dest_name, is_raw=False),
                )

        make_primary_button(btn_row, theme, text="Enviar a la nube", width=155, command=_go).pack(
            side="right"
        )

    def _show_cloud_send_summary(self, res: Optional[dict], dest_name: str, is_raw: bool) -> None:
        r = res or {}
        raw_errs = r.get("fallidos") or []
        errors: List[str] = []
        for item in raw_errs:
            if isinstance(item, list) and len(item) >= 2:
                errors.append(f"{item[0]}: {item[1]}")
            else:
                errors.append(str(item))
        SummaryModal(
            self.app,
            self.app.theme,
            title="Bóveda local enviada a la nube" if is_raw else "Bóveda local integrada en WebDAV",
            files_count=int(r.get("ok") or 0),
            folders_count=int(r.get("carpetas") or 0),
            bytes_count=int(r.get("bytes") or 0),
            elapsed_sec=float(r.get("segundos") or 0.0),
            destination=dest_name,
            errors=errors,
            skipped=list(r.get("omitidos") or []),
        )

    def _open_export(self, items: List[Dict[str, Any]]) -> None:
        if not items:
            return
        ids = [str(it["id"]) for it in items]
        _LocalExportModal(
            self.app,
            self.app,
            items=items,
            on_submit=lambda out_dir: self._start_local_op(
                "export",
                entry=ids[0] if len(ids) == 1 else "",
                entries=ids if len(ids) > 1 else None,
                output=out_dir,
            ),
        )

    def _start_local_op(
        self,
        kind: str,
        source: str = "",
        entry: str = "",
        entries: Optional[List[str]] = None,
        output: str = "",
        sources: Optional[List[str]] = None,
        delete_source: bool = False,
        delete_skipped: bool = False,
    ) -> None:
        sid = self.app.local_session_id
        if not sid or self._busy_local:
            return
        self._busy_local = True
        self.app.set_busy(True)
        if self.app.prevent_sleep:
            set_prevent_sleep(True)

        title = "Importando y cifrando…" if kind == "import" else "Exportando copia descifrada…"
        note = (
            "Los archivos originales se eliminarán solo si el cifrado termina correctamente."
            if (kind == "import" and delete_source)
            else "Los archivos originales no se borran."
        )
        self._progress_modal = ProgressModal(
            self.app,
            self.app.theme,
            title=title,
            on_cancel=self._cancel_local_op,
            note=note,
        )

        def _launch() -> None:
            payload: Dict[str, Any] = {
                "sid": sid,
                "kind": kind,
                "source": source,
                "parent": self.app.local_parent,
                "entry": entry,
                "output": output,
                "delete_source": bool(delete_source),
                "delete_skipped": bool(delete_skipped),
            }
            if sources:
                payload["sources"] = sources
            if entries:
                payload["entries"] = entries
            ok, data, msg = backend.local_dispatch("start", payload)

            def _after_launch() -> None:
                if not ok:
                    self._finish_local_op(error=msg, open_folder=None)
                    return
                self._active_op_id = str(data.get("operation") or "")
                self.app.after(180, lambda: self._poll_local_op(output if kind == "export" else None))

            self.app.run_on_ui(_after_launch)

        threading.Thread(target=_launch, daemon=True).start()

    def _cancel_local_op(self) -> None:
        oid = self._active_op_id
        if oid:
            threading.Thread(
                target=lambda: backend.local_dispatch("cancel", {"oid": oid}), daemon=True
            ).start()

    def _poll_local_op(self, open_folder: Optional[str]) -> None:
        oid = self._active_op_id
        if not oid:
            return

        def _worker() -> None:
            ok, data, msg = backend.local_dispatch("poll", {"oid": oid})

            def _ui() -> None:
                if not ok:
                    self._finish_local_op(error=msg, open_folder=None)
                    return
                if self._progress_modal is not None:
                    self._progress_modal.update_local(data)
                if data.get("finished"):
                    err = str(data.get("error") or "")
                    res_msg = str((data.get("result") or {}).get("message") or "Operación terminada.")
                    threading.Thread(
                        target=lambda: backend.local_dispatch("forget", {"oid": oid}), daemon=True
                    ).start()
                    self._finish_local_op(
                        error=err or None,
                        success_msg=res_msg,
                        open_folder=open_folder if not err else None,
                        report_path=str(data.get("report_path") or ""),
                    )
                else:
                    self.app.after(180, lambda: self._poll_local_op(open_folder))

            self.app.run_on_ui(_ui)

        threading.Thread(target=_worker, daemon=True).start()

    def _finish_local_op(
        self,
        error: Optional[str] = None,
        success_msg: str = "",
        open_folder: Optional[str] = None,
        report_path: str = "",
    ) -> None:
        self._active_op_id = ""
        self._busy_local = False
        self.app.set_busy(False)
        set_prevent_sleep(False)
        if self._progress_modal is not None:
            self._progress_modal.safe_close()
            self._progress_modal = None
        if error:
            extra = f"\n\nReporte guardado: {report_path}" if report_path else ""
            MessageModal(
                self.app, self.app.theme, "No se completó la operación", error + extra,
                is_error=True, open_path=report_path or None,
            )
        elif success_msg:
            if report_path:
                success_msg += f"\n\nReporte guardado: {report_path}"
            MessageModal(
                self.app,
                self.app.theme,
                "Mixcoara Local",
                success_msg,
                open_path=open_folder or (report_path or None),
            )
        self._reload_entries()

    # ------------------------------------------------------------------
    # Vista 3: Compatibilidad archivos .mixcoara anteriores (usa llave WebDAV)
    # ------------------------------------------------------------------
    def _enter_legacy(self) -> None:
        self.app.local_legacy_mode = True
        self.render()

    def _exit_legacy(self) -> None:
        self.app.local_legacy_mode = False
        self.render()

    def _render_legacy_mixcoara(self) -> None:
        theme = self.app.theme
        scroll = make_scrollable(self, theme)
        scroll.pack(fill="both", expand=True)

        body = ctk.CTkFrame(scroll, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)

        make_secondary_button(
            body,
            theme,
            text="← Volver a bóvedas locales independientes",
            height=34,
            command=self._exit_legacy,
        ).pack(anchor="w", pady=(0, 12))

        HeroCard(
            body,
            theme,
            title="Compatibilidad .mixcoara",
            body="Función anterior para archivos sueltos. Requiere la bóveda de nube abierta y usa su llave de contenido.",
            icon_image=self.app.icon_image(54),
            accent_color=theme.tertiary,
        ).pack(fill="x", pady=(0, 16))

        make_section_label(body, theme, "ARCHIVO A PROCESAR").pack(fill="x", pady=(0, 6))
        card = make_card(body, theme)
        card.pack(fill="x", pady=(0, 14))
        c_in = ctk.CTkFrame(card, fg_color="transparent")
        c_in.pack(fill="x", padx=16, pady=14)

        row = ctk.CTkFrame(c_in, fg_color="transparent")
        row.pack(fill="x", pady=(0, 10))
        path_e = make_entry(row, theme, placeholder=r"C:\Users\...\archivo")
        path_e.pack(side="left", fill="x", expand=True)

        def _browse() -> None:
            picked = filedialog.askopenfilename(parent=self.app, title="Elegir archivo")
            if picked:
                path_e.delete(0, "end")
                path_e.insert(0, picked)

        make_secondary_button(row, theme, text="Examinar…", width=105, height=38, command=_browse).pack(
            side="left", padx=(8, 0)
        )

        dl_base = paths.mixcoara_downloads_dir()
        ctk.CTkLabel(
            c_in,
            text=(
                f"Destinos automáticos:\n"
                f"• Cifrado: {dl_base / 'BovedaLocal'}\\<archivo>.mixcoara\n"
                f"• Descifrado: {dl_base / 'Descifrados'}\\<archivo>"
            ),
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
            justify="left",
        ).pack(fill="x", pady=(0, 14))

        def _run_legacy(encrypt: bool) -> None:
            sid = self.app.cloud_session_id
            src = path_e.get().strip().strip('"')
            if not sid or not src or not Path(src).is_file():
                MessageModal(
                    self.app, theme, "Archivo no válido", "Selecciona un archivo existente.", is_error=True
                )
                return
            if encrypt:
                self.app.run_webdav_transfer(
                    title="Cifrado local (.mixcoara)",
                    launch_fn=lambda op_id: backend.encrypt_local_legacy(sid, src, "", op_id),
                    on_completed=lambda res: SummaryModal(
                        self.app,
                        self.app.theme,
                        title="Archivo cifrado localmente",
                        files_count=1,
                        folders_count=0,
                        bytes_count=int((res or {}).get("bytes") or 0),
                        elapsed_sec=0.0,
                        destination=str((res or {}).get("destino") or ""),
                        errors=[],
                        open_folder=str((res or {}).get("destino") or ""),
                    ),
                )
            else:
                self.app.run_webdav_transfer(
                    title="Descifrado local (.mixcoara)",
                    launch_fn=lambda op_id: backend.decrypt_local_legacy(sid, src, "", op_id),
                    on_completed=lambda res: SummaryModal(
                        self.app,
                        self.app.theme,
                        title="Archivo descifrado localmente",
                        files_count=1,
                        folders_count=0,
                        bytes_count=int((res or {}).get("bytes") or 0),
                        elapsed_sec=0.0,
                        destination=str((res or {}).get("destino") or ""),
                        errors=[],
                        open_folder=str((res or {}).get("destino") or ""),
                    ),
                )

        make_primary_button(
            c_in, theme, text="Cifrar a Bóveda Local (.mixcoara)", command=lambda: _run_legacy(True)
        ).pack(fill="x", pady=(0, 8))
        make_secondary_button(
            c_in, theme, text="Descifrar archivo (.mixcoara)", height=40, command=lambda: _run_legacy(False)
        ).pack(fill="x")
