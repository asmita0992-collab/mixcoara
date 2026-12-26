"""Componentes reutilizables y modales temáticos para Mixcoara Desktop."""

from __future__ import annotations

from typing import Callable, List, Optional, Tuple

import customtkinter as ctk

from .themes import ThemePalette
from .win_helpers import format_bytes, format_seconds, open_in_explorer

FONT_SERIF = "Georgia"
FONT_SANS = "Segoe UI"
FONT_MONO = "Consolas"


def font_title(size: int = 20, bold: bool = True) -> ctk.CTkFont:
    return ctk.CTkFont(family=FONT_SERIF, size=size, weight="bold" if bold else "normal")


def font_body(size: int = 13, bold: bool = False) -> ctk.CTkFont:
    return ctk.CTkFont(family=FONT_SANS, size=size, weight="bold" if bold else "normal")


def font_small(size: int = 11, bold: bool = False) -> ctk.CTkFont:
    return ctk.CTkFont(family=FONT_SANS, size=size, weight="bold" if bold else "normal")


def font_mono(size: int = 11) -> ctk.CTkFont:
    return ctk.CTkFont(family=FONT_MONO, size=size)


def make_primary_button(
    master,
    theme: ThemePalette,
    text: str,
    command: Optional[Callable[[], None]] = None,
    height: int = 40,
    width: int = 0,
    **kwargs,
) -> ctk.CTkButton:
    kw = dict(
        text=text,
        command=command,
        height=height,
        corner_radius=10,
        fg_color=theme.primary,
        hover_color=theme.primary_hover,
        text_color=theme.on_primary,
        font=font_body(13, bold=True),
    )
    if width:
        kw["width"] = width
    kw.update(kwargs)
    return ctk.CTkButton(master, **kw)


def make_secondary_button(
    master,
    theme: ThemePalette,
    text: str,
    command: Optional[Callable[[], None]] = None,
    height: int = 38,
    width: int = 0,
    **kwargs,
) -> ctk.CTkButton:
    kw = dict(
        text=text,
        command=command,
        height=height,
        corner_radius=10,
        fg_color="transparent",
        hover_color=theme.surface_hover,
        border_width=1,
        border_color=theme.border_color,
        text_color=theme.on_surface,
        font=font_body(13, bold=False),
    )
    if width:
        kw["width"] = width
    kw.update(kwargs)
    return ctk.CTkButton(master, **kw)


def make_accent_button(
    master,
    theme: ThemePalette,
    text: str,
    command: Optional[Callable[[], None]] = None,
    height: int = 38,
    width: int = 0,
    **kwargs,
) -> ctk.CTkButton:
    kw = dict(
        text=text,
        command=command,
        height=height,
        corner_radius=10,
        fg_color=theme.secondary,
        hover_color=theme.secondary_hover,
        text_color=theme.on_secondary,
        font=font_body(13, bold=True),
    )
    if width:
        kw["width"] = width
    kw.update(kwargs)
    return ctk.CTkButton(master, **kw)


def make_danger_button(
    master,
    theme: ThemePalette,
    text: str,
    command: Optional[Callable[[], None]] = None,
    height: int = 38,
    width: int = 0,
    **kwargs,
) -> ctk.CTkButton:
    kw = dict(
        text=text,
        command=command,
        height=height,
        corner_radius=10,
        fg_color=theme.danger_bg,
        hover_color=theme.danger_hover,
        text_color="#FFFFFF",
        font=font_body(13, bold=True),
    )
    if width:
        kw["width"] = width
    kw.update(kwargs)
    return ctk.CTkButton(master, **kw)


def make_entry(
    master,
    theme: ThemePalette,
    placeholder: str = "",
    show: str = "",
    height: int = 38,
    **kwargs,
) -> ctk.CTkEntry:
    kw = dict(
        placeholder_text=placeholder,
        show=show,
        height=height,
        corner_radius=8,
        fg_color=theme.input_bg,
        border_color=theme.border_color,
        text_color=theme.on_surface,
        placeholder_text_color=theme.on_surface_variant,
        font=font_body(13),
    )
    kw.update(kwargs)
    return ctk.CTkEntry(master, **kw)


def make_card(master, theme: ThemePalette, alt: bool = False, **kwargs) -> ctk.CTkFrame:
    kw = dict(
        fg_color=theme.card_alt_bg if alt else theme.card_bg,
        corner_radius=14,
        border_width=1,
        border_color=theme.border_color,
    )
    kw.update(kwargs)
    return ctk.CTkFrame(master, **kw)


def make_scrollable(master, theme: ThemePalette) -> ctk.CTkScrollableFrame:
    return ctk.CTkScrollableFrame(
        master,
        fg_color=theme.background,
        corner_radius=0,
        scrollbar_button_color=theme.border_color,
        scrollbar_button_hover_color=theme.primary,
    )


def make_section_label(master, theme: ThemePalette, text: str) -> ctk.CTkLabel:
    return ctk.CTkLabel(
        master,
        text=text.upper(),
        text_color=theme.on_surface_variant,
        font=font_small(11, bold=True),
        anchor="w",
    )


class HeroCard(ctk.CTkFrame):
    def __init__(
        self,
        master,
        theme: ThemePalette,
        title: str,
        body: str,
        icon_image: Optional[ctk.CTkImage] = None,
        accent_color: Optional[str] = None,
    ) -> None:
        super().__init__(
            master,
            fg_color=theme.card_alt_bg,
            corner_radius=18,
            border_width=1,
            border_color=theme.border_color,
        )
        accent = accent_color or theme.primary
        inner = ctk.CTkFrame(self, fg_color="transparent")
        inner.pack(fill="x", padx=18, pady=16)

        if icon_image is not None:
            icon_lbl = ctk.CTkLabel(inner, image=icon_image, text="")
            icon_lbl.pack(side="left", padx=(0, 14))

        col = ctk.CTkFrame(inner, fg_color="transparent")
        col.pack(side="left", fill="x", expand=True)

        ctk.CTkLabel(
            col,
            text=title,
            text_color=accent,
            font=font_title(18, bold=True),
            anchor="w",
            justify="left",
        ).pack(fill="x")
        ctk.CTkLabel(
            col,
            text=body,
            text_color=theme.on_surface_variant,
            font=font_body(12),
            anchor="w",
            justify="left",
            wraplength=640,
        ).pack(fill="x", pady=(4, 0))


class PasswordEntry(ctk.CTkFrame):
    """Campo de contraseña con etiqueta y botón Mostrar/Ocultar."""

    def __init__(
        self,
        master,
        theme: ThemePalette,
        label: str,
        placeholder: str = "",
        initial: str = "",
        on_return: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._visible = False
        self._theme = theme

        ctk.CTkLabel(
            self,
            text=label,
            text_color=theme.on_surface_variant,
            font=font_small(12, bold=True),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x")

        self.entry = make_entry(row, theme, placeholder=placeholder, show="•")
        self.entry.pack(side="left", fill="x", expand=True)
        if initial:
            self.entry.insert(0, initial)
        if on_return is not None:
            self.entry.bind("<Return>", lambda _e: on_return())

        self._toggle_btn = make_secondary_button(
            row,
            theme,
            text="Mostrar",
            width=78,
            height=38,
            command=self._toggle,
            font=font_small(11, bold=True),
        )
        self._toggle_btn.pack(side="left", padx=(8, 0))

    def _toggle(self) -> None:
        self._visible = not self._visible
        self.entry.configure(show="" if self._visible else "•")
        self._toggle_btn.configure(text="Ocultar" if self._visible else "Mostrar")

    def get(self) -> str:
        return self.entry.get()

    def clear(self) -> None:
        self.entry.delete(0, "end")

    def set_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.entry.configure(state=state)
        self._toggle_btn.configure(state=state)


class BaseModal(ctk.CTkToplevel):
    """Diálogo modal centrado sobre la ventana principal."""

    def __init__(
        self,
        master,
        theme: ThemePalette,
        title: str,
        width: int = 480,
        height: int = 300,
        closable: bool = True,
        resizable: bool = False,
    ) -> None:
        super().__init__(master)
        self.theme = theme
        self._closed = False
        self.title(title)
        self.configure(fg_color=theme.background)
        if not resizable:
            self.resizable(False, False)
        self.transient(master)

        master.update_idletasks()
        mx = master.winfo_rootx()
        my = master.winfo_rooty()
        mw = master.winfo_width()
        mh = master.winfo_height()
        x = max(20, mx + (mw - width) // 2)
        y = max(20, my + (mh - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")

        if not closable:
            self.protocol("WM_DELETE_WINDOW", lambda: None)

        self.after(20, self._focus_modal)

    def _focus_modal(self) -> None:
        try:
            if self._closed or not self.winfo_exists():
                return
            if getattr(self, "_windows_set_titlebar_color_called", False):
                self.after(20, self._focus_modal)
                return
            if self.state() == "withdrawn":
                self.deiconify()
            self.lift()
            self.grab_set()
            self.focus_force()
        except Exception:
            pass

    def destroy(self) -> None:
        self._closed = True
        try:
            self.grab_release()
        except Exception:
            pass
        super().destroy()


class MessageModal(BaseModal):
    def __init__(
        self,
        master,
        theme: ThemePalette,
        title: str,
        message: str,
        is_error: bool = False,
        open_path: Optional[str] = None,
    ) -> None:
        super().__init__(master, theme, title, width=480, height=230 if not open_path else 250)
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box,
            text=title,
            text_color=theme.error if is_error else theme.primary,
            font=font_title(16, bold=True),
            anchor="w",
        ).pack(fill="x")

        ctk.CTkLabel(
            box,
            text=message,
            text_color=theme.on_surface,
            font=font_body(13),
            anchor="nw",
            justify="left",
            wraplength=430,
        ).pack(fill="both", expand=True, pady=(10, 14))

        btn_row = ctk.CTkFrame(box, fg_color="transparent")
        btn_row.pack(fill="x")
        if open_path:
            make_secondary_button(
                btn_row,
                theme,
                text="Abrir carpeta",
                command=lambda: open_in_explorer(open_path),
            ).pack(side="left")
        make_primary_button(
            btn_row, theme, text="Entendido", width=120, command=self.destroy
        ).pack(side="right")


class ConfirmModal(BaseModal):
    def __init__(
        self,
        master,
        theme: ThemePalette,
        title: str,
        message: str,
        confirm_text: str = "Confirmar",
        danger: bool = False,
        on_confirm: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, theme, title, width=470, height=230)
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box,
            text=title,
            text_color=theme.error if danger else theme.primary,
            font=font_title(16, bold=True),
            anchor="w",
        ).pack(fill="x")

        ctk.CTkLabel(
            box,
            text=message,
            text_color=theme.on_surface,
            font=font_body(13),
            anchor="nw",
            justify="left",
            wraplength=420,
        ).pack(fill="both", expand=True, pady=(10, 14))

        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x")
        make_secondary_button(row, theme, text="Cancelar", width=110, command=self.destroy).pack(
            side="right", padx=(8, 0)
        )

        def _ok() -> None:
            self.destroy()
            if on_confirm:
                on_confirm()

        btn_factory = make_danger_button if danger else make_primary_button
        btn_factory(row, theme, text=confirm_text, width=130, command=_ok).pack(side="right")


class RecoveryKeyModal(BaseModal):
    def __init__(
        self,
        master,
        theme: ThemePalette,
        recovery_key: str,
        title: str = "Guarda tu clave de recuperación",
        subtitle: str = "Sin la frase y sin esta clave, los archivos no se pueden recuperar.",
        on_confirmed: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master, theme, title, width=540, height=340, closable=False)
        self._on_confirmed = on_confirmed

        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box,
            text=title,
            text_color=theme.secondary,
            font=font_title(17, bold=True),
            anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            box,
            text=subtitle,
            text_color=theme.on_surface_variant,
            font=font_body(12),
            anchor="w",
            justify="left",
            wraplength=490,
        ).pack(fill="x", pady=(6, 12))

        key_card = make_card(box, theme, alt=True)
        key_card.pack(fill="x", pady=(0, 12))
        key_box = ctk.CTkTextbox(
            key_card,
            height=66,
            fg_color="transparent",
            text_color=theme.secondary,
            font=ctk.CTkFont(family=FONT_MONO, size=14, weight="bold"),
            wrap="word",
        )
        key_box.pack(fill="x", padx=12, pady=8)
        key_box.insert("1.0", recovery_key)
        key_box.configure(state="disabled")

        copy_row = ctk.CTkFrame(key_card, fg_color="transparent")
        copy_row.pack(fill="x", padx=12, pady=(0, 10))
        copied_lbl = ctk.CTkLabel(
            copy_row, text="", text_color=theme.primary, font=font_small(11)
        )
        copied_lbl.pack(side="right")

        def _copy() -> None:
            self.clipboard_clear()
            self.clipboard_append(recovery_key)
            copied_lbl.configure(text="Clave copiada al portapapeles")

        make_secondary_button(
            copy_row, theme, text="Copiar clave", width=130, height=32, command=_copy
        ).pack(side="left")

        self._check_var = ctk.BooleanVar(value=False)
        chk = ctk.CTkCheckBox(
            box,
            text="Ya la guardé en un lugar seguro",
            variable=self._check_var,
            command=self._sync_btn,
            text_color=theme.on_surface,
            fg_color=theme.primary,
            hover_color=theme.primary_hover,
            checkmark_color=theme.on_primary,
            border_color=theme.border_color,
            font=font_body(13),
        )
        chk.pack(anchor="w", pady=(4, 14))

        self._ok_btn = make_primary_button(
            box, theme, text="Continuar", command=self._confirm, state="disabled"
        )
        self._ok_btn.pack(fill="x")

    def _sync_btn(self) -> None:
        self._ok_btn.configure(state="normal" if self._check_var.get() else "disabled")

    def _confirm(self) -> None:
        self.destroy()
        if self._on_confirmed:
            self._on_confirmed()


class ProgressModal(BaseModal):
    """Ventana modal de progreso en vivo para transferencias y operaciones locales."""

    def __init__(
        self,
        master,
        theme: ThemePalette,
        title: str,
        on_cancel: Callable[[], None],
        note: str = "",
    ) -> None:
        super().__init__(master, theme, title, width=500, height=290, closable=False)
        self._on_cancel = on_cancel
        self._indeterminate = True

        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        self.phase_lbl = ctk.CTkLabel(
            box,
            text=title,
            text_color=theme.primary,
            font=font_title(16, bold=True),
            anchor="w",
        )
        self.phase_lbl.pack(fill="x")

        self.item_lbl = ctk.CTkLabel(
            box,
            text="Preparando…",
            text_color=theme.on_surface,
            font=font_body(12),
            anchor="w",
            wraplength=450,
            justify="left",
        )
        self.item_lbl.pack(fill="x", pady=(6, 4))

        self.stage_lbl = ctk.CTkLabel(
            box,
            text="",
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
        )
        self.stage_lbl.pack(fill="x")

        self.bar = ctk.CTkProgressBar(
            box,
            height=12,
            corner_radius=6,
            fg_color=theme.card_alt_bg,
            progress_color=theme.primary,
            mode="indeterminate",
        )
        self.bar.pack(fill="x", pady=(10, 6))
        self.bar.start()

        self.pct_lbl = ctk.CTkLabel(
            box,
            text="Iniciando…",
            text_color=theme.primary,
            font=font_small(12, bold=True),
            anchor="w",
        )
        self.pct_lbl.pack(fill="x")

        self.stats_lbl = ctk.CTkLabel(
            box,
            text="",
            text_color=theme.on_surface_variant,
            font=font_small(11),
            anchor="w",
            justify="left",
            wraplength=450,
        )
        self.stats_lbl.pack(fill="x", pady=(4, 0))

        if note:
            ctk.CTkLabel(
                box,
                text=note,
                text_color=theme.on_surface_variant,
                font=font_small(11),
                anchor="w",
                justify="left",
                wraplength=450,
            ).pack(fill="x", pady=(4, 0))

        self.cancel_btn = make_danger_button(
            box, theme, text="Cancelar", width=130, height=36, command=self._cancel_clicked
        )
        self.cancel_btn.pack(side="bottom", anchor="e", pady=(12, 0))

    def _cancel_clicked(self) -> None:
        self.cancel_btn.configure(state="disabled", text="Cancelando…")
        self._on_cancel()

    def update_webdav(self, p: dict) -> None:
        if self._closed or not self.winfo_exists():
            return
        phase = p.get("fase") or "Transfiriendo…"
        current = p.get("actual") or ""
        state = p.get("estado") or ""
        bytes_done = int(p.get("bytes_hechos") or 0)
        bytes_total = int(p.get("bytes_total") or 0)
        frac = max(0.0, min(1.0, float(p.get("fraccion") or 0.0)))
        speed = float(p.get("velocidad") or 0.0)
        eta = p.get("eta")
        elapsed = float(p.get("transcurrido") or 0.0)
        f_done = int(p.get("archivos_hechos") or 0)
        f_tot = int(p.get("archivos_total") or 0)
        d_done = int(p.get("carpetas_hechas") or 0)
        d_tot = int(p.get("carpetas_total") or 0)

        self.phase_lbl.configure(text=phase)
        self.item_lbl.configure(text=current or "Procesando…")
        self.stage_lbl.configure(text=f"Etapa: {state}" if state else "")

        if bytes_total > 0:
            if self._indeterminate:
                self.bar.stop()
                self.bar.configure(mode="determinate")
                self._indeterminate = False
            self.bar.set(frac)
            self.pct_lbl.configure(
                text=f"{int(frac * 100)}% · {format_bytes(bytes_done)} de {format_bytes(bytes_total)}"
            )
        else:
            if not self._indeterminate:
                self.bar.configure(mode="indeterminate")
                self.bar.start()
                self._indeterminate = True
            if f_done > 0 or d_done > 0:
                self.pct_lbl.configure(
                    text=f"Mapeados: {f_done} archivo(s) · {d_done} carpeta(s)"
                )
            else:
                self.pct_lbl.configure(text="Mapeando estructura por lotes…")

        parts: List[str] = []
        if speed > 0:
            parts.append(f"Velocidad: {format_bytes(speed)}/s")
        if eta is not None and eta > 0:
            parts.append(f"Faltan: {format_seconds(eta)}")
        if f_tot > 0:
            sub = f"Archivos: {f_done}/{f_tot}"
            if d_tot > 0:
                sub += f" · Carpetas: {d_done}/{d_tot}"
            parts.append(sub)
        elif f_done > 0 or d_done > 0:
            parts.append(f"Archivos: {f_done} · Carpetas: {d_done}")
        parts.append(f"Tiempo: {format_seconds(elapsed)}")
        self.stats_lbl.configure(text="  |  ".join(parts))

    def update_local(self, p: dict) -> None:
        if self._closed or not self.winfo_exists():
            return
        phase = p.get("phase") or "Procesando bóveda local"
        current = p.get("current") or ""
        stage = p.get("stage") or ""
        done = int(p.get("done") or 0)
        total = int(p.get("total") or 0)
        files = int(p.get("files") or 0)
        files_total = int(p.get("files_total") or 0)
        speed = float(p.get("speed") or 0.0)
        eta = p.get("eta")
        elapsed = float(p.get("elapsed") or 0.0)

        self.phase_lbl.configure(text=phase)
        self.item_lbl.configure(text=current or "Procesando…")
        self.stage_lbl.configure(text=f"Etapa: {stage}" if stage else "")

        if total > 0:
            frac = max(0.0, min(1.0, done / total))
            if self._indeterminate:
                self.bar.stop()
                self.bar.configure(mode="determinate")
                self._indeterminate = False
            self.bar.set(frac)
            self.pct_lbl.configure(
                text=f"{int(frac * 100)}% · {format_bytes(done)} de {format_bytes(total)}"
            )
        else:
            if not self._indeterminate:
                self.bar.configure(mode="indeterminate")
                self.bar.start()
                self._indeterminate = True
            if files_total > 0 and files == 0:
                self.pct_lbl.configure(text=f"Mapeados: {files_total} archivo(s) nuevos")
            else:
                self.pct_lbl.configure(text="Mapeando estructura por lotes…")

        parts: List[str] = []
        if speed > 0:
            parts.append(f"Velocidad: {format_bytes(speed)}/s")
        if eta is not None and eta > 0:
            parts.append(f"Faltan: {format_seconds(eta)}")
        if files_total > 0:
            parts.append(f"Archivos: {files}/{files_total}")
        elif files > 0:
            parts.append(f"Archivos procesados: {files}")
        if elapsed > 0:
            parts.append(f"Tiempo: {format_seconds(elapsed)}")
        self.stats_lbl.configure(text="  |  ".join(parts))

    def safe_close(self) -> None:
        self._closed = True
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            if self._indeterminate and self.bar.winfo_exists():
                self.bar.stop()
        except Exception:
            pass
        try:
            if self.winfo_exists():
                self.destroy()
        except Exception:
            pass


class SummaryModal(BaseModal):
    def __init__(
        self,
        master,
        theme: ThemePalette,
        title: str,
        files_count: int,
        folders_count: int,
        bytes_count: int,
        elapsed_sec: float,
        destination: str,
        errors: List[str],
        open_folder: Optional[str] = None,
        skipped: Optional[List[str]] = None,
    ) -> None:
        skipped_list = list(skipped or [])
        height = 260
        if skipped_list:
            height += 70
        if errors:
            height += 70
        super().__init__(master, theme, title, width=520, height=min(520, height))
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box,
            text=title,
            text_color=theme.error if errors else theme.primary,
            font=font_title(17, bold=True),
            anchor="w",
        ).pack(fill="x")

        lines = [
            f"Elementos procesados: {files_count} archivos"
            + (f", {folders_count} carpetas" if folders_count else "")
        ]
        if skipped_list:
            lines.append(f"Omitidos (ya existían): {len(skipped_list)}")
        if bytes_count > 0:
            lines.append(f"Volumen transferido: {format_bytes(bytes_count)}")
        if elapsed_sec > 0:
            lines.append(f"Tiempo empleado: {format_seconds(elapsed_sec)}")
        if destination:
            lines.append(f"Ubicación: {destination}")

        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(side="bottom", fill="x", pady=(10, 0))
        if open_folder:
            make_secondary_button(
                row,
                theme,
                text="Abrir carpeta",
                command=lambda: open_in_explorer(open_folder),
            ).pack(side="left")
        make_primary_button(row, theme, text="Entendido", width=120, command=self.destroy).pack(
            side="right"
        )

        ctk.CTkLabel(
            box,
            text="\n".join(lines),
            text_color=theme.on_surface,
            font=font_body(13),
            anchor="w",
            justify="left",
            wraplength=470,
        ).pack(fill="x", pady=(10, 8))

        if skipped_list:
            preview = "\n".join(f"• {s}" for s in skipped_list[:6])
            if len(skipped_list) > 6:
                preview += f"\n… y {len(skipped_list) - 6} más"
            ctk.CTkLabel(
                box,
                text=f"Omitidos por ya existir:\n{preview}",
                text_color=theme.on_surface_variant,
                font=font_small(11),
                anchor="w",
                justify="left",
                wraplength=470,
            ).pack(fill="x", pady=(2, 6))

        if errors:
            err_text = f"Incidencias ({len(errors)}):\n" + "\n".join(
                f"• {e}" for e in errors[:5]
            )
            ctk.CTkLabel(
                box,
                text=err_text,
                text_color=theme.error,
                font=font_small(11),
                anchor="w",
                justify="left",
                wraplength=470,
            ).pack(fill="x", pady=(4, 8))


class ExistingItemsModal(BaseModal):
    """Informa qué elementos ya existen y confirma si omitirlos (y si destruir sus originales)."""

    def __init__(
        self,
        master,
        theme: ThemePalette,
        existing_names: List[str],
        new_files: int,
        delete_source: bool,
        on_proceed: Callable[[bool], None],
    ) -> None:
        has_work = new_files > 0 or delete_source
        height = 440 if delete_source else 390
        super().__init__(
            master, theme, "Elementos ya existentes", width=580, height=height, resizable=True
        )
        self.minsize(520, 360)
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box,
            text=f"{len(existing_names)} elemento(s) ya existen en el destino",
            text_color=theme.secondary,
            font=font_title(17, bold=True),
            anchor="w",
        ).pack(fill="x")

        if new_files > 0:
            intro = (
                f"Los siguientes elementos ya existen y se omitirán (no se sobrescriben). "
                f"Se procesarán los {new_files} archivo(s) nuevos restantes."
            )
        else:
            intro = "Todos los elementos seleccionados ya existen en el destino y serán omitidos."
        if delete_source:
            intro += (
                "\n\nTienes marcada la opción de destruir originales. "
                "¿También deseas destruir los originales de los elementos que ya existen?"
            )

        ctk.CTkLabel(
            box,
            text=intro,
            text_color=theme.on_surface,
            font=font_body(12),
            anchor="w",
            justify="left",
            wraplength=530,
        ).pack(fill="x", pady=(6, 10))

        # Empaquetar primero la barra inferior para que los botones nunca queden
        # recortados fuera de vista aunque la lista o el texto crezcan.
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(side="bottom", fill="x", pady=(12, 0))

        if not has_work:
            make_primary_button(row, theme, text="Entendido", width=120, command=self.destroy).pack(
                side="right"
            )
        else:
            make_secondary_button(row, theme, text="Cancelar", width=96, command=self.destroy).pack(
                side="right", padx=(8, 0)
            )

            if delete_source:
                def _keep_skipped() -> None:
                    self.destroy()
                    on_proceed(False)

                def _destroy_skipped() -> None:
                    self.destroy()
                    on_proceed(True)

                make_danger_button(
                    row, theme, text="Destruir existentes", width=160, command=_destroy_skipped
                ).pack(side="right", padx=(8, 0))
                if new_files > 0:
                    make_primary_button(
                        row, theme, text="Omitir sin destruirlos", width=170, command=_keep_skipped
                    ).pack(side="right")
            else:
                def _continue() -> None:
                    self.destroy()
                    on_proceed(False)

                make_primary_button(
                    row, theme, text="Continuar (omitir)", width=160, command=_continue
                ).pack(side="right")

        list_card = make_card(box, theme, alt=True)
        list_card.pack(fill="both", expand=True)
        tb = ctk.CTkTextbox(
            list_card,
            height=120,
            fg_color="transparent",
            text_color=theme.on_surface_variant,
            font=font_small(11),
            wrap="word",
        )
        tb.pack(fill="both", expand=True, padx=8, pady=6)
        lines = [f"• {name}" for name in existing_names[:50]]
        if len(existing_names) > 50:
            lines.append(f"… y {len(existing_names) - 50} más")
        tb.insert("1.0", "\n".join(lines))
        tb.configure(state="disabled")


class TextPromptModal(BaseModal):
    """Diálogo simple para pedir un nombre (Nueva carpeta / Renombrar)."""

    def __init__(
        self,
        master,
        theme: ThemePalette,
        title: str,
        message: str,
        label: str,
        initial: str = "",
        confirm_text: str = "Aceptar",
        on_submit: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(master, theme, title, width=460, height=235)
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)

        ctk.CTkLabel(
            box, text=title, text_color=theme.primary, font=font_title(17, bold=True), anchor="w"
        ).pack(fill="x")
        if message:
            ctk.CTkLabel(
                box,
                text=message,
                text_color=theme.on_surface_variant,
                font=font_small(12),
                anchor="w",
                justify="left",
                wraplength=410,
            ).pack(fill="x", pady=(4, 10))

        ctk.CTkLabel(
            box, text=label, text_color=theme.on_surface_variant, font=font_small(12, bold=True), anchor="w"
        ).pack(fill="x", pady=(0, 4))
        entry = make_entry(box, theme, placeholder=label)
        if initial:
            entry.insert(0, initial)
        entry.pack(fill="x")

        def _go(_e=None) -> None:
            val = entry.get().strip()
            if not val:
                return
            self.destroy()
            if on_submit is not None:
                on_submit(val)

        entry.bind("<Return>", _go)

        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(side="bottom", fill="x", pady=(12, 0))
        make_secondary_button(row, theme, text="Cancelar", width=110, command=self.destroy).pack(
            side="right", padx=(8, 0)
        )
        make_primary_button(row, theme, text=confirm_text, width=130, command=_go).pack(side="right")
        self.after(60, lambda: (entry.focus_set(), entry.select_range(0, "end")))


class FolderPickerModal(BaseModal):
    """Selector de carpeta destino dentro de una bóveda (renderizado en lotes de 50)."""

    _BATCH_SIZE = 50
    _AUTO_LIMIT = 200

    def __init__(
        self,
        master,
        theme: ThemePalette,
        title: str,
        subtitle: str,
        dirs: List[dict],
        exclude_ids: Optional[set] = None,
        on_select: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(master, theme, title, width=520, height=460)
        excl = exclude_ids or set()
        self._valid_dirs = [d for d in dirs if str(d.get("id") or "") not in excl]
        self._render_gen = 0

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
            wraplength=470,
            justify="left",
        ).pack(fill="x", pady=(4, 10))

        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(side="bottom", fill="x", pady=(10, 0))
        make_secondary_button(row, theme, text="Cancelar", width=110, command=self.destroy).pack(side="right")

        filter_var = ctk.StringVar(value="")
        if len(self._valid_dirs) > 15:
            f_entry = make_entry(
                box,
                theme,
                placeholder="Filtrar carpetas…",
                textvariable=filter_var,
                height=34,
            )
            f_entry.pack(fill="x", pady=(0, 8))
            f_entry.bind("<KeyRelease>", lambda _e: _restart_render())

        card = make_card(box, theme, alt=True)
        card.pack(fill="both", expand=True)
        scroll = make_scrollable(card, theme)
        scroll.pack(fill="both", expand=True, padx=6, pady=6)

        def _pick(dir_id: str) -> None:
            self.destroy()
            if on_select is not None:
                on_select(dir_id)

        def _render_chunk(items: List[dict], start_idx: int, max_idx: int, gen: int, more_holder: List[Optional[ctk.CTkFrame]]) -> None:
            if gen != self._render_gen or not self.winfo_exists() or not scroll.winfo_exists():
                return
            if more_holder[0] is not None and more_holder[0].winfo_exists():
                more_holder[0].destroy()
                more_holder[0] = None

            end_idx = min(start_idx + self._BATCH_SIZE, max_idx, len(items))
            for d in items[start_idx:end_idx]:
                did = str(d.get("id") or "")
                make_secondary_button(
                    scroll,
                    theme,
                    text="📁  " + str(d.get("path") or "Raíz"),
                    anchor="w",
                    height=36,
                    command=lambda target_id=did: _pick(target_id),
                ).pack(fill="x", pady=3, padx=2)

            if end_idx < min(max_idx, len(items)):
                self.after(8, lambda: _render_chunk(items, end_idx, max_idx, gen, more_holder))
            elif end_idx < len(items):
                rem = len(items) - end_idx
                mf = ctk.CTkFrame(scroll, fg_color="transparent")
                mf.pack(fill="x", pady=(8, 4), padx=2)
                more_holder[0] = mf
                make_secondary_button(
                    mf,
                    theme,
                    text=f"Mostrar siguientes {min(self._BATCH_SIZE, rem)} carpetas (faltan {rem})…",
                    height=34,
                    command=lambda: _render_chunk(items, end_idx, end_idx + self._AUTO_LIMIT, gen, more_holder),
                ).pack(fill="x")

        def _restart_render() -> None:
            self._render_gen += 1
            gen = self._render_gen
            for ch in scroll.winfo_children():
                ch.destroy()
            q = filter_var.get().strip().casefold()
            filtered = (
                [d for d in self._valid_dirs if q in str(d.get("path") or "").casefold()]
                if q
                else self._valid_dirs
            )
            if not filtered:
                ctk.CTkLabel(
                    scroll,
                    text="No hay carpetas coincidentes." if q else "No hay otras carpetas disponibles.",
                    text_color=theme.on_surface_variant,
                    font=font_small(12),
                ).pack(pady=36)
                return
            _render_chunk(filtered, 0, self._AUTO_LIMIT, gen, [None])

        _restart_render()
