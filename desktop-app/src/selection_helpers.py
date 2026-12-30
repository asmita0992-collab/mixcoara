"""Controlador de selección múltiple estilo explorador de archivos (Windows)."""

from __future__ import annotations

import tkinter as tk
from typing import Any, Callable, Dict, List, Optional, Tuple

import customtkinter as ctk

from .themes import ThemePalette
from .win_helpers import format_bytes


def is_text_input_focused(root: tk.Misc) -> bool:
    """Devuelve True si el foco está dentro de un campo de texto o de una ventana modal."""
    try:
        focused = root.focus_get()
    except Exception:
        return True
    if focused is None:
        return False
    try:
        if focused.winfo_toplevel() != root.winfo_toplevel():
            return True
    except Exception:
        return True
    return isinstance(focused, (tk.Entry, tk.Text))


class ExplorerSelectionController:
    """Gestiona selección simple, Ctrl+Clic, Shift+Clic, casillas y menú contextual."""

    def __init__(
        self,
        selected_ids: set[str],
        on_change: Callable[[], None],
    ) -> None:
        self.selected_ids = selected_ids
        self._on_change = on_change
        self.ordered_ids: List[str] = []
        self.items_by_id: Dict[str, Dict[str, Any]] = {}
        self.anchor_id: Optional[str] = None
        self._row_widgets: Dict[str, Tuple[ctk.CTkFrame, ctk.BooleanVar]] = {}

    def reset_list(self, entries: List[Dict[str, Any]]) -> None:
        self.ordered_ids = [str(e["id"]) for e in entries]
        self.items_by_id = {str(e["id"]): e for e in entries}
        self._row_widgets.clear()
        valid = set(self.ordered_ids)
        stale = [eid for eid in self.selected_ids if eid not in valid]
        for eid in stale:
            self.selected_ids.discard(eid)
        if self.anchor_id not in valid:
            self.anchor_id = None

    def register_row(self, eid: str, card: ctk.CTkFrame, var: ctk.BooleanVar) -> None:
        self._row_widgets[eid] = (card, var)

    def selected_items(self) -> List[Dict[str, Any]]:
        return [self.items_by_id[eid] for eid in self.ordered_ids if eid in self.selected_ids and eid in self.items_by_id]

    def selected_total_bytes(self) -> int:
        total = 0
        for item in self.selected_items():
            is_dir = bool(item.get("dir") or item.get("is_directory"))
            if not is_dir:
                total += int(item.get("size") or 0)
        return total

    def all_selected(self) -> bool:
        return bool(self.ordered_ids) and all(eid in self.selected_ids for eid in self.ordered_ids)

    def handle_row_click(self, eid: str, event: Any, theme: ThemePalette) -> None:
        state = int(getattr(event, "state", 0) or 0)
        is_ctrl = bool(state & 0x0004)
        is_shift = bool(state & 0x0001)

        if is_shift and self.anchor_id in self.ordered_ids and eid in self.ordered_ids:
            i1 = self.ordered_ids.index(self.anchor_id)
            i2 = self.ordered_ids.index(eid)
            lo, hi = (i1, i2) if i1 <= i2 else (i2, i1)
            span = set(self.ordered_ids[lo : hi + 1])
            if is_ctrl:
                self.selected_ids.update(span)
            else:
                self.selected_ids.clear()
                self.selected_ids.update(span)
        elif is_ctrl:
            if eid in self.selected_ids:
                self.selected_ids.remove(eid)
            else:
                self.selected_ids.add(eid)
            self.anchor_id = eid
        else:
            self.selected_ids.clear()
            self.selected_ids.add(eid)
            self.anchor_id = eid

        self.sync_row_styles(theme)
        self._on_change()

    def handle_checkbox_toggle(self, eid: str, theme: ThemePalette) -> None:
        if eid in self.selected_ids:
            self.selected_ids.remove(eid)
        else:
            self.selected_ids.add(eid)
        self.anchor_id = eid
        self.sync_row_styles(theme)
        self._on_change()

    def handle_right_click(self, eid: str, theme: ThemePalette) -> None:
        if eid not in self.selected_ids:
            self.selected_ids.clear()
            self.selected_ids.add(eid)
            self.anchor_id = eid
            self.sync_row_styles(theme)
            self._on_change()

    def select_all(self, theme: ThemePalette) -> None:
        self.selected_ids.clear()
        self.selected_ids.update(self.ordered_ids)
        if self.ordered_ids:
            self.anchor_id = self.ordered_ids[-1]
        self.sync_row_styles(theme)
        self._on_change()

    def clear(self, theme: ThemePalette) -> None:
        if not self.selected_ids:
            return
        self.selected_ids.clear()
        self.anchor_id = None
        self.sync_row_styles(theme)
        self._on_change()

    def toggle_select_all(self, theme: ThemePalette) -> None:
        if self.all_selected():
            self.clear(theme)
        else:
            self.select_all(theme)

    def sync_row_styles(self, theme: ThemePalette) -> None:
        for eid, (card, var) in list(self._row_widgets.items()):
            try:
                if not card.winfo_exists():
                    continue
                is_sel = eid in self.selected_ids
                card.configure(
                    fg_color=theme.secondary_container if is_sel else theme.card_bg,
                    border_color=theme.secondary if is_sel else theme.border_color,
                )
                if var.get() != is_sel:
                    var.set(is_sel)
            except Exception:
                pass

    def summary_text(self) -> str:
        items = self.selected_items()
        count = len(items)
        if count == 0:
            total_items = len(self.ordered_ids)
            return f"{total_items} elemento" if total_items == 1 else f"{total_items} elementos"
        total_bytes = self.selected_total_bytes()
        base = f"{count} seleccionado" if count == 1 else f"{count} seleccionados"
        if total_bytes > 0:
            return f"{base} · {format_bytes(total_bytes)}"
        return base


def popup_context_menu(
    master: tk.Misc,
    event: Any,
    theme: ThemePalette,
    entries: List[Optional[Tuple[str, Callable[[], None]]]],
) -> None:
    """Muestra un menú contextual temático en la posición del cursor.

    `entries` contiene tuplas `(etiqueta, callback)` o `None` para separadores.
    """
    menu = tk.Menu(
        master,
        tearoff=0,
        bg=theme.surface,
        fg=theme.on_surface,
        activebackground=theme.primary_container,
        activeforeground=theme.on_primary_container,
        disabledforeground=theme.on_surface_variant,
        bd=1,
        relief="solid",
        font=("Segoe UI", 10),
    )
    for item in entries:
        if item is None:
            menu.add_separator()
        else:
            label, cmd = item
            menu.add_command(label=label, command=cmd)
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        try:
            menu.grab_release()
        except Exception:
            pass
