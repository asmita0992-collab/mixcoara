"""Punto de entrada de Mixcoara Desktop (Windows / CustomTkinter)."""

from __future__ import annotations

import sys
from pathlib import Path

# Permite ejecutar tanto `python desktop-app/run.py` como congelado con PyInstaller
_APP_DIR = Path(__file__).resolve().parent
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

from src.app import MixcoaraDesktopApp  # noqa: E402


def main() -> None:
    app = MixcoaraDesktopApp()
    app.mainloop()


if __name__ == "__main__":
    main()
