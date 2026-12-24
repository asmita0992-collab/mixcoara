"""Los 8 temas oficiales de Mixcoara (paridad exacta con MixcoaraTheme.kt)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List


def _blend_hex(hex_a: str, hex_b: str, t: float) -> str:
    """Mezcla dos colores #RRGGBB (t=0 -> hex_a, t=1 -> hex_b)."""
    a = hex_a.lstrip("#")
    b = hex_b.lstrip("#")
    ar, ag, ab = int(a[0:2], 16), int(a[2:4], 16), int(a[4:6], 16)
    br, bg, bb = int(b[0:2], 16), int(b[2:4], 16), int(b[4:6], 16)
    r = max(0, min(255, round(ar + (br - ar) * t)))
    g = max(0, min(255, round(ag + (bg - ag) * t)))
    bl = max(0, min(255, round(ab + (bb - ab) * t)))
    return f"#{r:02X}{g:02X}{bl:02X}"


@dataclass(frozen=True)
class ThemePalette:
    id: str
    title: str
    description: str
    is_light: bool
    preview_bg: str
    preview_accent: str
    primary: str
    on_primary: str
    primary_container: str
    on_primary_container: str
    secondary: str
    on_secondary: str
    secondary_container: str
    on_secondary_container: str
    tertiary: str
    on_tertiary: str
    background: str
    on_background: str
    surface: str
    on_surface: str
    surface_variant: str
    on_surface_variant: str
    outline: str
    error: str

    @property
    def appearance_mode(self) -> str:
        return "Light" if self.is_light else "Dark"

    @property
    def primary_hover(self) -> str:
        return _blend_hex(self.primary, "#000000" if self.is_light else "#FFFFFF", 0.14)

    @property
    def secondary_hover(self) -> str:
        return _blend_hex(self.secondary, "#000000" if self.is_light else "#FFFFFF", 0.14)

    @property
    def surface_hover(self) -> str:
        return _blend_hex(self.surface, "#000000" if self.is_light else "#FFFFFF", 0.08)

    @property
    def card_bg(self) -> str:
        return self.surface

    @property
    def card_alt_bg(self) -> str:
        if self.surface_variant.upper() == self.background.upper():
            return _blend_hex(self.surface, "#FFFFFF" if not self.is_light else "#000000", 0.05)
        return self.surface_variant

    @property
    def input_bg(self) -> str:
        return _blend_hex(self.background, self.surface, 0.55)

    @property
    def border_color(self) -> str:
        if self.outline.upper() in (self.background.upper(), self.surface.upper()):
            return _blend_hex(self.surface, "#FFFFFF" if not self.is_light else "#000000", 0.16)
        return self.outline

    @property
    def danger_bg(self) -> str:
        return "#B3261E" if self.is_light else "#8C1D18"

    @property
    def danger_hover(self) -> str:
        return "#961E18" if self.is_light else "#A8241E"


THEMES: List[ThemePalette] = [
    ThemePalette(
        id="mixco",
        title="Mixcoara",
        description="Noche profunda, turquesa nube y oro sol",
        is_light=False,
        preview_bg="#0B1021",
        preview_accent="#00E5FF",
        primary="#00E5FF",
        on_primary="#0B1021",
        primary_container="#151E32",
        on_primary_container="#00E5FF",
        secondary="#FFD700",
        on_secondary="#0B1021",
        secondary_container="#1C2842",
        on_secondary_container="#FFD700",
        tertiary="#00E5FF",
        on_tertiary="#0B1021",
        background="#0B1021",
        on_background="#FFFFFF",
        surface="#151E32",
        on_surface="#FFFFFF",
        surface_variant="#11192B",
        on_surface_variant="#A8B3C7",
        outline="#243352",
        error="#FFB4AB",
    ),
    ThemePalette(
        id="blueprint",
        title="Mixco noche",
        description="Azul noche y oro sol",
        is_light=False,
        preview_bg="#151E32",
        preview_accent="#FFD700",
        primary="#FFD700",
        on_primary="#151E32",
        primary_container="#1F2C47",
        on_primary_container="#FFD700",
        secondary="#00E5FF",
        on_secondary="#151E32",
        secondary_container="#1B2840",
        on_secondary_container="#00E5FF",
        tertiary="#FFD700",
        on_tertiary="#151E32",
        background="#151E32",
        on_background="#FFFFFF",
        surface="#0B1021",
        on_surface="#FFFFFF",
        surface_variant="#10182B",
        on_surface_variant="#A8B3C7",
        outline="#29395C",
        error="#FFB4AB",
    ),
    ThemePalette(
        id="light",
        title="Mixco día",
        description="Claro · lectura diurna con identidad Mixcoara",
        is_light=True,
        preview_bg="#EDF4F7",
        preview_accent="#00B4D8",
        primary="#00B4D8",
        on_primary="#FFFFFF",
        primary_container="#DEF2F2",
        on_primary_container="#0B1021",
        secondary="#D4A300",
        on_secondary="#0B1021",
        secondary_container="#D2E9ED",
        on_secondary_container="#151E32",
        tertiary="#00B4D8",
        on_tertiary="#FFFFFF",
        background="#EDF4F7",
        on_background="#151E32",
        surface="#FFFFFF",
        on_surface="#102D3C",
        surface_variant="#E1F1F2",
        on_surface_variant="#426075",
        outline="#B2CBD4",
        error="#B3261E",
    ),
    ThemePalette(
        id="dark",
        title="Mixco oscuridad",
        description="Oscuro · turquesa nube, noche y oro",
        is_light=False,
        preview_bg="#0B1021",
        preview_accent="#00E5FF",
        primary="#00E5FF",
        on_primary="#0B1021",
        primary_container="#151E32",
        on_primary_container="#00E5FF",
        secondary="#FFD700",
        on_secondary="#0B1021",
        secondary_container="#1A243B",
        on_secondary_container="#FFD700",
        tertiary="#00E5FF",
        on_tertiary="#0B1021",
        background="#070B16",
        on_background="#FFFFFF",
        surface="#111829",
        on_surface="#FFFFFF",
        surface_variant="#0D1424",
        on_surface_variant="#A0AABF",
        outline="#202D48",
        error="#FFB4AB",
    ),
    ThemePalette(
        id="emerald",
        title="Mixco esmeralda",
        description="Oscuro · verde",
        is_light=False,
        preview_bg="#061510",
        preview_accent="#34D399",
        primary="#34D399",
        on_primary="#061510",
        primary_container="#1C563F",
        on_primary_container="#E4FFEE",
        secondary="#6EE7B7",
        on_secondary="#06281E",
        secondary_container="#153F30",
        on_secondary_container="#F4FFF8",
        tertiary="#34D399",
        on_tertiary="#061510",
        background="#061510",
        on_background="#E4F7ED",
        surface="#0E251D",
        on_surface="#F4FFF8",
        surface_variant="#16372A",
        on_surface_variant="#A6C8B7",
        outline="#2B624A",
        error="#FFB4AB",
    ),
    ThemePalette(
        id="amber",
        title="Mixco ámbar",
        description="Oscuro · dorado",
        is_light=False,
        preview_bg="#13100B",
        preview_accent="#FBBF24",
        primary="#FBBF24",
        on_primary="#13100B",
        primary_container="#5C401E",
        on_primary_container="#FFF2D9",
        secondary="#F59E0B",
        on_secondary="#1F1406",
        secondary_container="#3B2B19",
        on_secondary_container="#FFF9EE",
        tertiary="#FBBF24",
        on_tertiary="#13100B",
        background="#13100B",
        on_background="#FFF0DB",
        surface="#2A2115",
        on_surface="#FFF9EE",
        surface_variant="#352819",
        on_surface_variant="#D0BDA5",
        outline="#685033",
        error="#FFB4AB",
    ),
    ThemePalette(
        id="violet",
        title="Mixco violeta",
        description="Oscuro · violeta",
        is_light=False,
        preview_bg="#0E0C19",
        preview_accent="#C084FC",
        primary="#C084FC",
        on_primary="#0E0C19",
        primary_container="#4A3471",
        on_primary_container="#FFF0FF",
        secondary="#D8B4FE",
        on_secondary="#1F1235",
        secondary_container="#3A2963",
        on_secondary_container="#FFF7FF",
        tertiary="#C084FC",
        on_tertiary="#0E0C19",
        background="#0E0C19",
        on_background="#F4EDFF",
        surface="#241D3D",
        on_surface="#FFF7FF",
        surface_variant="#2D2450",
        on_surface_variant="#C4B6E2",
        outline="#5C4686",
        error="#FFB4AB",
    ),
    ThemePalette(
        id="monochrome",
        title="Mixco grafito",
        description="Oscuro · gris y plata",
        is_light=False,
        preview_bg="#18181B",
        preview_accent="#D4D4D8",
        primary="#D4D4D8",
        on_primary="#18181B",
        primary_container="#3F3F46",
        on_primary_container="#FAFAFA",
        secondary="#A1A1AA",
        on_secondary="#18181B",
        secondary_container="#27272A",
        on_secondary_container="#FAFAFA",
        tertiary="#71717A",
        on_tertiary="#18181B",
        background="#18181B",
        on_background="#E4E4E7",
        surface="#27272A",
        on_surface="#FAFAFA",
        surface_variant="#3F3F46",
        on_surface_variant="#D4D4D8",
        outline="#52525B",
        error="#FFB4AB",
    ),
]

THEMES_BY_ID: Dict[str, ThemePalette] = {t.id: t for t in THEMES}


def get_theme(theme_id: str | None) -> ThemePalette:
    return THEMES_BY_ID.get(theme_id or "mixco", THEMES[0])
