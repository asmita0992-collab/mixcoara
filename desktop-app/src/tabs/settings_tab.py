"""Pestaña 3: Configuración unificada + selector de los 8 temas oficiales."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import customtkinter as ctk

from .. import backend, paths, quick_unlock
from ..quick_unlock_ui import render_settings_card as render_quick_unlock_card
from ..themes import THEMES, ThemePalette
from ..widgets import (
    ConfirmModal,
    HeroCard,
    MessageModal,
    PasswordEntry,
    RecoveryKeyModal,
    font_body,
    font_small,
    make_card,
    make_primary_button,
    make_scrollable,
    make_secondary_button,
    make_section_label,
)
from ..win_helpers import format_bytes, open_in_explorer

if TYPE_CHECKING:
    from ..app import MixcoaraDesktopApp


def _invalidate_quick(app) -> None:
    """Cambiar la contraseña o la clave de recuperación invalida el desbloqueo rápido."""
    try:
        cfg = app.cloud_config
        quick_unlock.invalidate(quick_unlock.cloud_vault_id(cfg.url, cfg.username, cfg.folder))
    except Exception:
        pass


class SettingsTab(ctk.CTkFrame):
    def __init__(self, master, app: "MixcoaraDesktopApp") -> None:
        super().__init__(master, fg_color=app.theme.background, corner_radius=0)
        self.app = app
        self._subtab = getattr(app, "settings_subtab", "config")
        self._show_passphrase_opts = False
        self._holder: ctk.CTkFrame | None = None
        self._build()

    def _build(self) -> None:
        theme = self.app.theme
        top = ctk.CTkFrame(self, fg_color=theme.surface, corner_radius=0)
        top.pack(fill="x")

        seg = ctk.CTkSegmentedButton(
            top,
            values=["Configuración", "Temas"],
            command=self._on_subtab,
            fg_color=theme.background,
            selected_color=theme.primary,
            selected_hover_color=theme.primary_hover,
            unselected_color=theme.surface,
            unselected_hover_color=theme.surface_hover,
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
            height=36,
        )
        seg.set("Configuración" if self._subtab == "config" else "Temas")
        seg.pack(fill="x", padx=24, pady=12)

        self._holder = ctk.CTkFrame(self, fg_color=theme.background, corner_radius=0)
        self._holder.pack(fill="both", expand=True)
        self._render_subtab()

    def _on_subtab(self, value: str) -> None:
        self._subtab = "config" if value == "Configuración" else "themes"
        self.app.settings_subtab = self._subtab
        self._render_subtab()

    def _render_subtab(self) -> None:
        assert self._holder is not None
        for child in self._holder.winfo_children():
            child.destroy()
        scroll = make_scrollable(self._holder, self.app.theme)
        scroll.pack(fill="both", expand=True)
        body = ctk.CTkFrame(scroll, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=18)

        if self._subtab == "config":
            self._render_config(body)
        else:
            self._render_themes(body)

    # ------------------------------------------------------------------
    # Sub-pestaña 1: Configuración básica
    # ------------------------------------------------------------------
    def _render_config(self, body: ctk.CTkFrame) -> None:
        theme = self.app.theme
        cfg = self.app.cloud_config
        cloud_open = bool(self.app.cloud_session_id)

        HeroCard(
            body,
            theme,
            title="Configuración",
            body="Conexión a la nube, protección de la bóveda, almacenamiento y bóvedas locales en un solo lugar.",
            icon_image=self.app.icon_image(54),
        ).pack(fill="x", pady=(0, 16))

        # --- Conexión a la nube ---
        make_section_label(body, theme, "CONEXIÓN A LA NUBE").pack(fill="x", pady=(0, 6))
        conn_card = make_card(body, theme)
        conn_card.pack(fill="x", pady=(0, 16))
        c_in = ctk.CTkFrame(conn_card, fg_color="transparent")
        c_in.pack(fill="x", padx=16, pady=14)

        ctk.CTkLabel(
            c_in,
            text=cfg.url or "Sin configurar",
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
            anchor="w",
        ).pack(fill="x")
        meta = " · ".join(p for p in (cfg.username, cfg.folder) if p)
        ctk.CTkLabel(
            c_in,
            text=meta or "Todavía no has configurado el servidor WebDAV.",
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
        ).pack(fill="x", pady=(2, 10))
        ctk.CTkLabel(
            c_in,
            text="Credenciales protegidas con Windows DPAPI en tu perfil local.",
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
        ).pack(fill="x", pady=(0, 10))
        make_secondary_button(
            c_in,
            theme,
            text="Editar conexión WebDAV",
            command=self.app.open_edit_connection,
        ).pack(fill="x")

        # --- Bóveda en la nube ---
        make_section_label(body, theme, "BÓVEDA EN LA NUBE").pack(fill="x", pady=(0, 6))
        cloud_card = make_card(body, theme)
        cloud_card.pack(fill="x", pady=(0, 14))
        cl_in = ctk.CTkFrame(cloud_card, fg_color="transparent")
        cl_in.pack(fill="x", padx=16, pady=14)

        # Reporte de bóveda
        ctk.CTkLabel(
            cl_in,
            text="Reporte de bóveda (.txt)",
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
            anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            cl_in,
            text="Genera un .txt con el árbol de carpetas y la tabla UUID → ruta de todo lo que hay en la nube. "
            "Se guarda en Descargas\\Mixcoara\\reportes y sirve para recordar dónde estaba cada archivo aunque sus nombres estén cifrados.",
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
            justify="left",
            wraplength=660,
        ).pack(fill="x", pady=(4, 10))

        self._report_btn = make_secondary_button(
            cl_in,
            theme,
            text="Exportar reporte de bóveda (.txt)",
            command=self._export_report,
            state="normal" if cloud_open else "disabled",
        )
        self._report_btn.pack(fill="x")
        if not cloud_open:
            ctk.CTkLabel(
                cl_in,
                text="Abre primero la bóveda WebDAV para poder exportar el reporte.",
                text_color=theme.on_surface_variant,
                font=font_small(11),
                anchor="w",
            ).pack(fill="x", pady=(4, 0))

        # Divider
        ctk.CTkFrame(cl_in, height=1, fg_color=theme.border_color).pack(fill="x", pady=14)

        # Transferencias sin suspensión (equivalente Windows a exención de batería / WakeLock)
        sleep_row = ctk.CTkFrame(cl_in, fg_color="transparent")
        sleep_row.pack(fill="x")
        sleep_var = ctk.BooleanVar(value=self.app.prevent_sleep)

        def _toggle_sleep() -> None:
            self.app.set_prevent_sleep_pref(sleep_var.get())

        ctk.CTkSwitch(
            sleep_row,
            text="Evitar suspensión de Windows durante transferencias largas",
            variable=sleep_var,
            command=_toggle_sleep,
            progress_color=theme.primary,
            button_color=theme.on_surface,
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
        ).pack(anchor="w")
        ctk.CTkLabel(
            cl_in,
            text="Mantiene activo el sistema mientras haya una subida, descarga o cifrado en curso (SetThreadExecutionState).",
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
            justify="left",
            wraplength=660,
        ).pack(fill="x", pady=(4, 0))

        # --- Frase y clave de recuperación ---
        if cloud_open:
            self._render_passphrase_card(body)
        else:
            ctk.CTkLabel(
                body,
                text="Abre primero tu bóveda WebDAV para modificar su frase o regenerar la clave de recuperación.",
                text_color=theme.on_surface_variant,
                font=font_small(12),
                anchor="w",
            ).pack(fill="x", pady=(0, 14))

        # --- Almacenamiento y temporales ---
        make_section_label(body, theme, "ALMACENAMIENTO Y TEMPORALES").pack(fill="x", pady=(4, 6))
        store_card = make_card(body, theme)
        store_card.pack(fill="x", pady=(0, 16))
        st_in = ctk.CTkFrame(store_card, fg_color="transparent")
        st_in.pack(fill="x", padx=16, pady=14)

        dl_dir = paths.mixcoara_downloads_dir()
        ctk.CTkLabel(
            st_in,
            text="Carpeta de salidas, reportes y descifrados",
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
            anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            st_in,
            text=str(dl_dir),
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        row_st = ctk.CTkFrame(st_in, fg_color="transparent")
        row_st.pack(fill="x")
        make_secondary_button(
            row_st,
            theme,
            text="Abrir carpeta Mixcoara",
            command=lambda: open_in_explorer(dl_dir),
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        make_secondary_button(
            row_st,
            theme,
            text="Limpiar archivos temporales",
            command=self._clean_temps,
        ).pack(side="left", fill="x", expand=True, padx=(6, 0))

        # --- Desbloqueo rápido (Windows Hello / PIN) ---
        render_quick_unlock_card(body, self.app, self._render_subtab)

        # --- Bóvedas locales ---
        make_section_label(body, theme, "BÓVEDAS LOCALES").pack(fill="x", pady=(0, 6))
        loc_card = make_card(body, theme)
        loc_card.pack(fill="x", pady=(0, 16))
        lc_in = ctk.CTkFrame(loc_card, fg_color="transparent")
        lc_in.pack(fill="x", padx=16, pady=14)

        ctk.CTkLabel(
            lc_in,
            text="Bóveda local abierta",
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
            anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            lc_in,
            text=self.app.local_path or "Ninguna bóveda local abierta en este momento.",
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        recents = self.app.store.load_recent_local_vaults()
        ctk.CTkLabel(
            lc_in,
            text=f"Bóvedas locales recientes recordadas: {len(recents)}",
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))
        if recents:
            make_secondary_button(
                lc_in,
                theme,
                text="Limpiar lista de recientes (no borra archivos)",
                command=self._clear_recents,
            ).pack(fill="x")

        # Reporte de bóveda local (.txt)
        ctk.CTkFrame(lc_in, height=1, fg_color=theme.border_color).pack(fill="x", pady=14)
        ctk.CTkLabel(
            lc_in,
            text="Reporte de bóveda local (.txt)",
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
            anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            lc_in,
            text="Genera un .txt con el árbol de carpetas y la tabla ID → ruta de la bóveda local abierta. "
            "Se guarda en Descargas\\Mixcoara\\reportes.",
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
            justify="left",
            wraplength=660,
        ).pack(fill="x", pady=(4, 10))
        local_open = bool(self.app.local_session_id)
        self._local_report_btn = make_secondary_button(
            lc_in,
            theme,
            text="Exportar reporte de bóveda local (.txt)",
            command=self._export_local_report,
            state="normal" if local_open else "disabled",
        )
        self._local_report_btn.pack(fill="x")
        if not local_open:
            ctk.CTkLabel(
                lc_in,
                text="Abre primero una bóveda local para poder exportar el reporte.",
                text_color=theme.on_surface_variant,
                font=font_small(11),
                anchor="w",
            ).pack(fill="x", pady=(4, 0))

    def _render_passphrase_card(self, body: ctk.CTkFrame) -> None:
        theme = self.app.theme
        card = make_card(body, theme)
        card.pack(fill="x", pady=(0, 16))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=14)

        ctk.CTkLabel(
            inner,
            text="Frase y clave de recuperación",
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
            anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            inner,
            text="Reenvuelve la llave maestra sin recifrar los archivos.",
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        if not self._show_passphrase_opts:
            make_secondary_button(
                inner,
                theme,
                text="Mostrar opciones de la frase",
                command=self._expand_passphrase_opts,
            ).pack(fill="x")
            return

        cur_pw = PasswordEntry(inner, theme, "Frase actual")
        cur_pw.pack(fill="x", pady=(0, 8))
        new_pw = PasswordEntry(inner, theme, "Frase nueva (mínimo 12 caracteres)")
        new_pw.pack(fill="x", pady=(0, 8))
        rep_pw = PasswordEntry(inner, theme, "Repite la frase nueva")
        rep_pw.pack(fill="x", pady=(0, 10))

        def _change() -> None:
            actual = cur_pw.get()
            nueva = new_pw.get()
            repetida = rep_pw.get()
            if not actual:
                MessageModal(self.app, theme, "Falta la frase actual", "Escribe tu frase actual.", is_error=True)
                return
            if len(nueva) < 12:
                MessageModal(self.app, theme, "Frase muy corta", "La frase nueva debe tener al menos 12 caracteres.", is_error=True)
                return
            if nueva != repetida:
                MessageModal(self.app, theme, "No coinciden", "Las frases nuevas no coinciden.", is_error=True)
                return
            sid = self.app.cloud_session_id
            if not sid:
                return
            self.app.set_status("Cambiando frase segura…")

            def _worker() -> None:
                res = backend.change_passphrase(sid, actual, nueva)

                def _done() -> None:
                    self.app.set_status("")
                    if res.ok:
                        _invalidate_quick(self.app)
                        self.app.cloud_verified_password = nueva
                        cur_pw.clear()
                        new_pw.clear()
                        rep_pw.clear()
                        MessageModal(self.app, self.app.theme, "Frase actualizada", "La frase de la bóveda se actualizó correctamente.")
                    else:
                        MessageModal(self.app, self.app.theme, "No se pudo cambiar la frase", res.message, is_error=True)

                self.app.run_on_ui(_done)

            threading.Thread(target=_worker, daemon=True).start()

        make_primary_button(inner, theme, text="Actualizar frase segura", command=_change).pack(fill="x")

        ctk.CTkFrame(inner, height=1, fg_color=theme.border_color).pack(fill="x", pady=14)
        ctk.CTkLabel(
            inner,
            text="Regenerar clave de recuperación (la anterior dejará de servir):",
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        rec_pw = PasswordEntry(inner, theme, "Frase actual de la bóveda")
        rec_pw.pack(fill="x", pady=(0, 10))

        def _regen() -> None:
            actual = rec_pw.get()
            sid = self.app.cloud_session_id
            if not actual or not sid:
                MessageModal(self.app, theme, "Falta la frase actual", "Escribe tu frase actual para regenerar la clave.", is_error=True)
                return
            self.app.set_status("Generando nueva clave de recuperación…")

            def _worker() -> None:
                res = backend.regenerate_recovery_key(sid, actual)

                def _done() -> None:
                    self.app.set_status("")
                    if res.ok:
                        _invalidate_quick(self.app)
                        rec_pw.clear()
                        new_key = (res.data or {}).get("recovery_key", "")
                        RecoveryKeyModal(
                            self.app,
                            self.app.theme,
                            recovery_key=new_key,
                            title="Nueva clave de recuperación",
                            subtitle="La clave anterior dejó de servir. Guarda esta nueva clave en un lugar seguro.",
                        )
                    else:
                        MessageModal(self.app, self.app.theme, "No se pudo regenerar", res.message, is_error=True)

                self.app.run_on_ui(_done)

            threading.Thread(target=_worker, daemon=True).start()

        make_secondary_button(
            inner, theme, text="Generar nueva clave de recuperación", command=_regen
        ).pack(fill="x")

    def _expand_passphrase_opts(self) -> None:
        self._show_passphrase_opts = True
        self._render_subtab()

    def _export_report(self) -> None:
        sid = self.app.cloud_session_id
        if not sid:
            return
        self._report_btn.configure(state="disabled", text="Generando reporte…")
        self.app.set_status("Recorriendo bóveda y generando reporte .txt…")

        def _worker() -> None:
            res = backend.export_vault_report(sid)

            def _done() -> None:
                self.app.set_status("")
                if self._report_btn.winfo_exists():
                    self._report_btn.configure(state="normal", text="Exportar reporte de bóveda (.txt)")
                if res.ok:
                    path = (res.data or {}).get("export_path", "")
                    MessageModal(
                        self.app,
                        self.app.theme,
                        title="Reporte de bóveda generado",
                        message=f"Reporte guardado en:\n{path}",
                        open_path=path,
                    )
                else:
                    MessageModal(
                        self.app,
                        self.app.theme,
                        title="Error al exportar reporte",
                        message=res.message,
                        is_error=True,
                    )

            self.app.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _export_local_report(self) -> None:
        sid = self.app.local_session_id
        if not sid:
            return
        self._local_report_btn.configure(state="disabled", text="Generando reporte…")
        self.app.set_status("Generando reporte .txt de la bóveda local…")

        def _worker() -> None:
            ok, data, msg = backend.local_dispatch("report", {"sid": sid})

            def _done() -> None:
                self.app.set_status("")
                if self._local_report_btn.winfo_exists():
                    self._local_report_btn.configure(
                        state="normal", text="Exportar reporte de bóveda local (.txt)"
                    )
                if ok:
                    path = str(data.get("export_path") or "")
                    MessageModal(
                        self.app,
                        self.app.theme,
                        title="Reporte de bóveda local generado",
                        message=f"Reporte guardado en:\n{path}",
                        open_path=path,
                    )
                else:
                    MessageModal(
                        self.app,
                        self.app.theme,
                        title="Error al exportar reporte",
                        message=msg,
                        is_error=True,
                    )

            self.app.run_on_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _clean_temps(self) -> None:
        if self.app.is_busy():
            MessageModal(
                self.app,
                self.app.theme,
                title="Operación en curso",
                message="Espera a que termine la operación actual antes de limpiar temporales.",
            )
            return
        files, nbytes = backend.cleanup_temp_files()
        MessageModal(
            self.app,
            self.app.theme,
            title="Temporales limpiados",
            message=(
                f"Se eliminaron {files} archivo(s) temporales ({format_bytes(nbytes)})."
                if files
                else "No había archivos temporales pendientes."
            ),
        )

    def _clear_recents(self) -> None:
        def _do() -> None:
            self.app.store.clear_recent_local_vaults()
            self._render_subtab()

        ConfirmModal(
            self.app,
            self.app.theme,
            title="Limpiar lista de recientes",
            message="Solo se limpia el historial de rutas recientes en Mixcoara. Tus carpetas y archivos cifrados no se tocan.",
            confirm_text="Limpiar lista",
            on_confirm=_do,
        )

    # ------------------------------------------------------------------
    # Sub-pestaña 2: Los 8 temas oficiales
    # ------------------------------------------------------------------
    def _render_themes(self, body: ctk.CTkFrame) -> None:
        theme = self.app.theme
        HeroCard(
            body,
            theme,
            title="Temas",
            body="Elige el aspecto de Mixcoara. El cambio se aplica al instante y se recuerda.",
            icon_image=self.app.icon_image(54),
        ).pack(fill="x", pady=(0, 14))

        make_section_label(body, theme, "TEMAS VISUALES (8 TEMAS OFICIALES)").pack(
            fill="x", pady=(0, 8)
        )

        for palette in THEMES:
            self._add_theme_card(body, palette, active=(palette.id == theme.id))

    def _add_theme_card(
        self, parent: ctk.CTkFrame, palette: ThemePalette, active: bool
    ) -> None:
        theme = self.app.theme
        card = ctk.CTkFrame(
            parent,
            fg_color=theme.primary_container if active else theme.card_bg,
            corner_radius=14,
            border_width=2 if active else 1,
            border_color=theme.primary if active else theme.border_color,
        )
        card.pack(fill="x", pady=5)

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=12)

        # Dos círculos de vista previa (fondo y acento)
        dots = ctk.CTkFrame(row, fg_color="transparent")
        dots.pack(side="left", padx=(0, 14))
        for color in (palette.preview_bg, palette.preview_accent):
            dot = ctk.CTkFrame(
                dots,
                width=26,
                height=26,
                corner_radius=13,
                fg_color=color,
                border_width=1,
                border_color=theme.border_color,
            )
            dot.pack(side="left", padx=3)
            dot.pack_propagate(False)

        info_col = ctk.CTkFrame(row, fg_color="transparent")
        info_col.pack(side="left", fill="x", expand=True)
        title_lbl = ctk.CTkLabel(
            info_col,
            text=palette.title,
            text_color=theme.on_primary_container if active else theme.on_surface,
            font=font_body(14, bold=True),
            anchor="w",
        )
        title_lbl.pack(fill="x")
        desc_lbl = ctk.CTkLabel(
            info_col,
            text=palette.description,
            text_color=theme.on_surface_variant,
            font=font_small(12),
            anchor="w",
        )
        desc_lbl.pack(fill="x")

        if active:
            status_w = ctk.CTkLabel(
                row,
                text="✓ Activo",
                text_color=theme.primary,
                font=font_body(12, bold=True),
            )
            status_w.pack(side="right", padx=(8, 0))
        else:
            make_secondary_button(
                row,
                theme,
                text="Aplicar",
                width=90,
                height=32,
                command=lambda tid=palette.id: self.app.set_theme(tid),
            ).pack(side="right", padx=(8, 0))

        def _click(_e=None) -> None:
            if palette.id != self.app.theme.id:
                self.app.set_theme(palette.id)

        for w in (card, row, info_col, title_lbl, desc_lbl):
            w.bind("<Button-1>", _click)
            w.configure(cursor="hand2")
