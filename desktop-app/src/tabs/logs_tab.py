"""Pestaña 4: Bitácora de actividad."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import customtkinter as ctk

from .. import backend
from ..widgets import (
    ConfirmModal,
    HeroCard,
    MessageModal,
    font_mono,
    make_card,
    make_danger_button,
    make_scrollable,
    make_secondary_button,
)

if TYPE_CHECKING:
    from ..app import MixcoaraDesktopApp


class LogsTab(ctk.CTkFrame):
    def __init__(self, master, app: "MixcoaraDesktopApp") -> None:
        super().__init__(master, fg_color=app.theme.background, corner_radius=0)
        self.app = app
        self._textbox: ctk.CTkTextbox | None = None
        self._build()
        self.refresh_logs()

    def _build(self) -> None:
        theme = self.app.theme
        scroll = make_scrollable(self, theme)
        scroll.pack(fill="both", expand=True)

        body = ctk.CTkFrame(scroll, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=20)

        HeroCard(
            body,
            theme,
            title="Bitácora de actividad",
            body="Registro técnico rotativo de operaciones, tiempos y códigos HTTP. Contraseñas y frases se censuran automáticamente.",
            icon_image=self.app.icon_image(54),
        ).pack(fill="x", pady=(0, 14))

        actions = ctk.CTkFrame(body, fg_color="transparent")
        actions.pack(fill="x", pady=(0, 12))
        make_secondary_button(
            actions, theme, text="Refrescar", command=self.refresh_logs
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        make_secondary_button(
            actions, theme, text="Copiar", command=self._copy_logs
        ).pack(side="left", fill="x", expand=True, padx=6)
        make_secondary_button(
            actions, theme, text="Exportar (.txt)", command=self._export_logs
        ).pack(side="left", fill="x", expand=True, padx=(6, 0))

        log_card = make_card(body, theme, fg_color="#030A0C")
        log_card.pack(fill="both", expand=True, pady=(0, 14))

        self._textbox = ctk.CTkTextbox(
            log_card,
            height=380,
            fg_color="#030A0C",
            text_color="#82E5DF",
            font=font_mono(11),
            wrap="word",
            corner_radius=12,
        )
        self._textbox.pack(fill="both", expand=True, padx=10, pady=10)
        self._set_text(self.app.log_text or "Cargando bitácora…")

        make_danger_button(
            body, theme, text="Limpiar bitácora", command=self._confirm_clear
        ).pack(fill="x")

    def _set_text(self, text: str) -> None:
        if self._textbox is None or not self._textbox.winfo_exists():
            return
        self._textbox.configure(state="normal")
        self._textbox.delete("1.0", "end")
        self._textbox.insert("1.0", text or "No hay registros disponibles aún.")
        self._textbox.see("end")
        self._textbox.configure(state="disabled")

    def refresh_logs(self) -> None:
        def _worker() -> None:
            res = backend.read_logs(350)
            text = (res.data or {}).get("log_text", "") if res.ok else f"Error: {res.message}"
            self.app.log_text = text
            self.app.run_on_ui(lambda: self._set_text(text))

        threading.Thread(target=_worker, daemon=True).start()

    def _copy_logs(self) -> None:
        self.app.clipboard_clear()
        self.app.clipboard_append(self.app.log_text)
        self.app.set_status("Bitácora copiada al portapapeles.")

    def _export_logs(self) -> None:
        def _worker() -> None:
            res = backend.export_logs()

            def _done() -> None:
                if res.ok:
                    path = (res.data or {}).get("export_path", "")
                    MessageModal(
                        self.app,
                        self.app.theme,
                        title="Bitácora exportada",
                        message=f"Archivo guardado en:\n{path}",
                        open_path=path,
                    )
                else:
                    MessageModal(
                        self.app,
                        self.app.theme,
                        title="No se pudo exportar",
                        message=res.message,
                        is_error=True,
                    )

            self.app.run_on_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _confirm_clear(self) -> None:
        def _do_clear() -> None:
            def _worker() -> None:
                backend.clear_logs()
                self.app.run_on_ui(self.refresh_logs)

            threading.Thread(target=_worker, daemon=True).start()

        ConfirmModal(
            self.app,
            self.app.theme,
            title="Limpiar bitácora",
            message="Se eliminarán los registros guardados en el equipo. ¿Deseas continuar?",
            confirm_text="Limpiar",
            danger=True,
            on_confirm=_do_clear,
        )
