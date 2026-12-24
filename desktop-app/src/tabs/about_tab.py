"""Pestaña 5: Acerca de Mixcoara y Registro de cambios."""

from __future__ import annotations

from typing import List, Tuple, TYPE_CHECKING

import customtkinter as ctk

from .. import backend
from ..widgets import (
    font_body,
    font_small,
    font_title,
    make_card,
    make_scrollable,
)

if TYPE_CHECKING:
    from ..app import MixcoaraDesktopApp


INFO_SECTIONS: List[Tuple[str, str]] = [
    (
        "¿Qué es Mixcoara?",
        "Mixcoara es una bóveda cifrada personal multiplataforma (Android y Windows). Permite guardar "
        "directorios cifrados de forma local e independiente, o usar una bóveda en tu servidor WebDAV "
        "(por ejemplo Nextcloud). Se inspira en Cryptomator, pero los formatos no son compatibles.",
    ),
    (
        "Compatibilidad exacta con Android",
        "Esta versión de Windows reutiliza directamente el mismo motor criptográfico Python de Mixcoara "
        "para Android. Las bóvedas WebDAV, las bóvedas locales (MIXCOARA-DIRECTORY-1) y los archivos "
        ".mixcoara son 100% intercambiables entre tu teléfono y tu PC.",
    ),
    (
        "Bóvedas locales independientes",
        "Desde Inicio elige Local o WebDAV. Puedes crear una bóveda local, añadir una existente y abrirla "
        "con su propia contraseña, sin configurar la nube. Su clave de recuperación es independiente y "
        "debes guardarla al crearla.",
    ),
    (
        "Importar carpetas y archivos",
        "Importar y cifrar carpeta completa conserva sus archivos, subcarpetas y directorios vacíos dentro "
        "del índice cifrado. Los originales no se borran. Si ya existe un elemento con el mismo nombre en "
        "el destino, se rechaza la importación para no sobrescribirlo. Los enlaces simbólicos no se admiten.",
    ),
    (
        "Explorar y exportar una bóveda local",
        "Abre las carpetas desde el explorador de Mixcoara. Exportar copia descifrada crea una copia fuera "
        "de la bóveda; esa copia queda SIN cifrar. No se reemplazan destinos existentes. Bloquear descarta "
        "la sesión local sin borrar la bóveda.",
    ),
    (
        "Cómo protege tus datos",
        "La nube usa AES-256-GCM para contenido y AES-256-SIV para nombres. La bóveda local usa el formato "
        "MIXCOARA-DIRECTORY-1: una llave maestra aleatoria de 256 bits, protegida mediante scrypt y AES-GCM, "
        "cifra los archivos y el índice. En Windows, tus credenciales WebDAV se cifran con Windows DPAPI "
        "(ligado a tu usuario del sistema).",
    ),
    (
        "Recuperación de una bóveda local",
        "En Abrir bóveda local, elige Olvidé la contraseña. Introduce su clave de recuperación y establece "
        "una contraseña nueva (mínimo 12 caracteres). La operación no recifra los archivos. Sin contraseña "
        "ni clave de recuperación no existe puerta trasera.",
    ),
    (
        "Privacidad de la pantalla principal",
        "Las vistas de las bóvedas en nube y local comienzan ocultas por defecto. El botón Mostrar/Ocultar "
        "revela u oculta archivos y rutas frente a miradas casuales; utiliza Bloquear al terminar.",
    ),
    (
        "Compatibilidad .mixcoara anterior",
        "La herramienta anterior para archivos individuales sigue disponible dentro de Local cuando tienes "
        "una bóveda WebDAV abierta, bajo Compatibilidad: archivos .mixcoara anteriores.",
    ),
    (
        "Ubicaciones y copias de seguridad",
        "Conserva una copia íntegra del directorio de tu bóveda local: .mixcoara/metadata.enc, index.gcm y d/. "
        "En Windows, los temporales, reportes, bitácoras exportadas y archivos descifrados se guardan en "
        "Descargas\\Mixcoara y la configuración cifrada en %LOCALAPPDATA%\\Mixcoara\\privado.",
    ),
    (
        "Límites conocidos",
        "Ni la bóveda local ni la bóveda WebDAV son un disco virtual ni sincronizan automáticamente: subes, "
        "descargas, importas y exportas bajo demanda. Los nombres incompatibles con Windows se sanitizan "
        "automáticamente al descargar o exportar.",
    ),
]


class AboutTab(ctk.CTkFrame):
    def __init__(self, master, app: "MixcoaraDesktopApp") -> None:
        super().__init__(master, fg_color=app.theme.background, corner_radius=0)
        self.app = app
        self._subtab = "about"  # "about" | "changelog"
        self._expanded: set[str] = set()
        self._content_holder: ctk.CTkFrame | None = None
        self._seg: ctk.CTkSegmentedButton | None = None
        self._build()

    def _build(self) -> None:
        theme = self.app.theme

        top = ctk.CTkFrame(self, fg_color=theme.surface, corner_radius=0)
        top.pack(fill="x")
        self._seg = ctk.CTkSegmentedButton(
            top,
            values=["Acerca de", "Registro de cambios"],
            command=self._on_subtab,
            fg_color=theme.background,
            selected_color=theme.primary,
            selected_hover_color=theme.primary_hover,
            unselected_color=theme.surface,
            unselected_hover_color=theme.surface_hover,
            text_color=theme.on_surface,
            text_color_disabled=theme.on_surface_variant,
            font=font_body(13, bold=True),
            height=36,
        )
        self._seg.set("Acerca de" if self._subtab == "about" else "Registro de cambios")
        self._seg.pack(fill="x", padx=24, pady=12)

        self._content_holder = ctk.CTkFrame(self, fg_color=theme.background, corner_radius=0)
        self._content_holder.pack(fill="both", expand=True)
        self._render_subtab()

    def _on_subtab(self, value: str) -> None:
        self._subtab = "about" if value == "Acerca de" else "changelog"
        self._render_subtab()

    def _render_subtab(self) -> None:
        assert self._content_holder is not None
        for child in self._content_holder.winfo_children():
            child.destroy()

        theme = self.app.theme
        scroll = make_scrollable(self._content_holder, theme)
        scroll.pack(fill="both", expand=True)

        body = ctk.CTkFrame(scroll, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=24, pady=18)

        if self._subtab == "about":
            self._render_about(body)
        else:
            self._render_changelog(body)

    def _render_about(self, parent: ctk.CTkFrame) -> None:
        theme = self.app.theme
        brand = make_card(parent, theme)
        brand.pack(fill="x", pady=(0, 14))

        logo_img = self.app.logo_image(150)
        if logo_img is not None:
            ctk.CTkLabel(brand, image=logo_img, text="").pack(pady=(18, 8))

        ctk.CTkLabel(
            brand,
            text="Mixcoara",
            text_color=theme.secondary,
            font=font_title(24, bold=True),
        ).pack()
        ctk.CTkLabel(
            brand,
            text=f"v{backend.APP_VERSION} · Edición Windows · Bóvedas locales y WebDAV",
            text_color=theme.on_surface_variant,
            font=font_small(12),
        ).pack(pady=(4, 18))

        for title, content in INFO_SECTIONS:
            self._add_accordion(parent, title, content)

    def _add_accordion(self, parent: ctk.CTkFrame, title: str, content: str) -> None:
        theme = self.app.theme
        card = make_card(parent, theme)
        card.pack(fill="x", pady=5)

        is_open = title in self._expanded
        header = ctk.CTkFrame(card, fg_color="transparent")
        header.pack(fill="x", padx=16, pady=12)

        arrow_lbl = ctk.CTkLabel(
            header,
            text="▾" if is_open else "▸",
            text_color=theme.primary,
            font=font_body(14, bold=True),
            width=20,
        )
        arrow_lbl.pack(side="right")

        title_lbl = ctk.CTkLabel(
            header,
            text=title,
            text_color=theme.on_surface,
            font=font_body(13, bold=True),
            anchor="w",
        )
        title_lbl.pack(side="left", fill="x", expand=True)

        body_lbl = ctk.CTkLabel(
            card,
            text=content,
            text_color=theme.on_surface_variant,
            font=font_body(12),
            anchor="w",
            justify="left",
            wraplength=680,
        )
        if is_open:
            body_lbl.pack(fill="x", padx=16, pady=(0, 14))

        def _toggle(_event=None) -> None:
            if title in self._expanded:
                self._expanded.remove(title)
                body_lbl.pack_forget()
                arrow_lbl.configure(text="▸")
            else:
                self._expanded.add(title)
                body_lbl.pack(fill="x", padx=16, pady=(0, 14))
                arrow_lbl.configure(text="▾")

        for w in (header, title_lbl, arrow_lbl):
            w.bind("<Button-1>", _toggle)
            w.configure(cursor="hand2")

    def _render_changelog(self, parent: ctk.CTkFrame) -> None:
        theme = self.app.theme
        entries = backend.load_changelog()
        if not entries:
            ctk.CTkLabel(
                parent,
                text="No se pudo leer el registro de cambios.",
                text_color=theme.on_surface_variant,
                font=font_body(13),
            ).pack(pady=20)
            return

        for entry in entries:
            card = make_card(parent, theme)
            card.pack(fill="x", pady=6)

            hdr = ctk.CTkFrame(card, fg_color="transparent")
            hdr.pack(fill="x", padx=16, pady=(14, 6))
            ctk.CTkLabel(
                hdr,
                text=f"v{entry.version}",
                text_color=theme.secondary,
                font=font_title(16, bold=True),
                anchor="w",
            ).pack(side="left")
            if entry.date:
                ctk.CTkLabel(
                    hdr,
                    text=entry.date,
                    text_color=theme.on_surface_variant,
                    font=font_small(11),
                    anchor="e",
                ).pack(side="right")

            for item in entry.changes:
                ctk.CTkLabel(
                    card,
                    text=f"• {item}",
                    text_color=theme.on_surface_variant,
                    font=font_body(12),
                    anchor="w",
                    justify="left",
                    wraplength=680,
                ).pack(fill="x", padx=16, pady=(0, 6))

            ctk.CTkFrame(card, height=6, fg_color="transparent").pack()
