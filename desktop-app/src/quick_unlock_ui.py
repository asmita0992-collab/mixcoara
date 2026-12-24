"""Interfaz del desbloqueo rápido (Windows Hello / PIN de la app)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Callable, Optional

import customtkinter as ctk

from . import app_pin, backend
from . import quick_unlock as qu
from .widgets import (
    BaseModal,
    ConfirmModal,
    MessageModal,
    PasswordEntry,
    font_body,
    font_small,
    font_title,
    make_card,
    make_primary_button,
    make_secondary_button,
    make_section_label,
)

if TYPE_CHECKING:  # pragma: no cover
    from .app import MixcoaraDesktopApp


class SecretPromptModal(BaseModal):
    """Pide un secreto (PIN o contraseña maestra) y lo entrega a on_submit."""

    def __init__(self, app, title: str, message: str, label: str,
                 on_submit: Callable[[str], None],
                 on_cancel: Optional[Callable[[], None]] = None,
                 confirm_label: Optional[str] = None,
                 cancel_text: str = "Cancelar") -> None:
        super().__init__(app, app.theme, title, width=470, height=330 if confirm_label else 270)
        theme = app.theme
        self._on_cancel = on_cancel
        self._done = False
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=22, pady=18)
        ctk.CTkLabel(box, text=title, text_color=theme.primary, font=font_title(16, bold=True),
                     anchor="w").pack(fill="x")
        ctk.CTkLabel(box, text=message, text_color=theme.on_surface_variant, font=font_small(12),
                     anchor="w", justify="left", wraplength=420).pack(fill="x", pady=(4, 10))
        self._e1 = PasswordEntry(box, theme, label, on_return=self._submit)
        self._e1.pack(fill="x", pady=(0, 8))
        self._e2 = None
        if confirm_label:
            self._e2 = PasswordEntry(box, theme, confirm_label, on_return=self._submit)
            self._e2.pack(fill="x", pady=(0, 8))
        self._on_submit = on_submit
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", pady=(6, 0))
        make_secondary_button(row, theme, text=cancel_text, command=self._cancel).pack(
            side="left", expand=True, fill="x", padx=(0, 6))
        make_primary_button(row, theme, text="Continuar", command=self._submit).pack(
            side="left", expand=True, fill="x", padx=(6, 0))
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.after(80, lambda: self._e1.entry.focus_set())

    def _submit(self) -> None:
        value = self._e1.get()
        if not value:
            return
        if self._e2 is not None and self._e2.get() != value:
            MessageModal(self.master, self.theme, "No coinciden", "Los dos valores deben ser iguales.", is_error=True)
            return
        self._done = True
        self.destroy()
        self._on_submit(value)

    def _cancel(self) -> None:
        if not self._done and self._on_cancel:
            self._on_cancel()
        self._done = True
        self.destroy()


def attempt_quick_unlock(app: "MixcoaraDesktopApp", vault_id: str,
                         on_secret: Callable[[str], None],
                         on_fallback: Callable[[], None]) -> None:
    """Intenta Hello o PIN según lo activado. Si falla o se cancela: on_fallback (maestra)."""
    method = qu.method_for(vault_id)
    if method is None:
        on_fallback()
        return

    def _fail(message: str) -> None:
        if message:
            MessageModal(app, app.theme, "Desbloqueo rápido", message, is_error=True)
        on_fallback()

    if method == qu.METHOD_HELLO:
        app.set_status("Esperando Windows Hello…")

        def _worker() -> None:
            secret, err = "", ""
            try:
                secret = qu.unlock_hello(vault_id)
            except qu.win_hello.HelloCancelled:
                err = ""
            except Exception as exc:  # noqa: BLE001
                err = str(exc) or "No se pudo usar Windows Hello."
                backend.log_error("quick_unlock_hello_error", exc=exc)

            def _ui() -> None:
                app.set_status("")
                if secret:
                    on_secret(secret)
                else:
                    _fail(err)

            app.run_on_ui(_ui)

        threading.Thread(target=_worker, daemon=True).start()
        return

    def _ask() -> None:
        def _submit(pin: str) -> None:
            app.set_status("Verificando PIN…")

            def _worker() -> None:
                secret, err, retry = "", "", False
                try:
                    secret = qu.unlock_pin(vault_id, pin)
                except qu.QuickUnlockInvalid as exc:
                    err = str(exc)
                except app_pin.PinWrongError as exc:
                    err, retry = str(exc), True
                except Exception as exc:  # noqa: BLE001
                    err = str(exc) or "No se pudo verificar el PIN."

                def _ui() -> None:
                    app.set_status("")
                    if secret:
                        on_secret(secret)
                    elif retry:
                        MessageModal(app, app.theme, "PIN incorrecto", err, is_error=True)
                        _ask()
                    else:
                        _fail(err)

                app.run_on_ui(_ui)

            threading.Thread(target=_worker, daemon=True).start()

        SecretPromptModal(
            app, "Desbloqueo rápido", "Escribe el PIN de la app para esta bóveda.",
            "PIN (6 a 12 dígitos)", _submit, on_cancel=on_fallback,
            cancel_text="Usar contraseña maestra",
        )

    _ask()


def offer_hello_if_needed(app: "MixcoaraDesktopApp", vault_id: str, master: str) -> None:
    """Si Windows Hello está disponible y aún no se ha ofrecido para esta bóveda, pregunta al desbloquear."""
    if not vault_id or not master:
        return
    if not qu.should_offer_hello(vault_id):
        return

    def _activate() -> None:
        qu.mark_offered(vault_id)
        app.set_status("Esperando Windows Hello…")

        def _worker() -> None:
            err = ""
            try:
                qu.enable_hello(vault_id, master)
            except qu.win_hello.HelloCancelled:
                err = ""
            except Exception as exc:  # noqa: BLE001
                err = str(exc) or "No se pudo activar Windows Hello."
                backend.log_error("quick_unlock_offer_error", exc=exc)

            def _ui() -> None:
                app.set_status("")
                if err:
                    MessageModal(app, app.theme, "Windows Hello", err, is_error=True)
                elif qu.method_for(vault_id) == qu.METHOD_HELLO:
                    MessageModal(
                        app,
                        app.theme,
                        "Windows Hello activado",
                        "La próxima vez podrás desbloquear esta bóveda con Windows Hello.",
                    )

            app.run_on_ui(_ui)

        threading.Thread(target=_worker, daemon=True).start()

    modal = ConfirmModal(
        app,
        app.theme,
        title="¿Activar Windows Hello?",
        message=(
            "¿Quieres usar Windows Hello (PIN, huella o rostro de Windows) para abrir esta bóveda "
            "más rápido la próxima vez? Podrás cambiarlo después en Configuración."
        ),
        confirm_text="Activar Windows Hello",
        cancel_text="Ahora no",
        on_confirm=_activate,
    )
    # Si el usuario cierra o cancela, marcar como ofrecido para no insistir en cada apertura.
    orig_destroy = modal.destroy

    def _mark_and_destroy() -> None:
        qu.mark_offered(vault_id)
        orig_destroy()

    modal.destroy = _mark_and_destroy  # type: ignore[method-assign]


def render_settings_card(parent, app: "MixcoaraDesktopApp", refresh: Callable[[], None]) -> None:
    """Sección «Desbloqueo rápido» para las bóvedas abiertas."""
    theme = app.theme
    make_section_label(parent, theme, "DESBLOQUEO RÁPIDO").pack(fill="x", pady=(4, 6))
    card = make_card(parent, theme)
    card.pack(fill="x", pady=(0, 14))
    inner = ctk.CTkFrame(card, fg_color="transparent")
    inner.pack(fill="x", padx=16, pady=14)
    ctk.CTkLabel(
        inner,
        text=("Opcional. La contraseña maestra siempre funciona. Windows Hello o el PIN de la app "
              "guardan una copia envuelta de ella (cifrada y ligada a este usuario de Windows); "
              "esto reduce la seguridad al nivel de Hello/PIN. Se desactiva al cambiar la "
              "contraseña o regenerar la clave de recuperación."),
        text_color=theme.on_surface_variant, font=font_small(12), anchor="w",
        justify="left", wraplength=640,
    ).pack(fill="x", pady=(0, 10))

    targets = []
    cfg = getattr(app, "cloud_config", None)
    if app.cloud_session_id and cfg is not None:
        targets.append((
            "Bóveda en la nube: " + (cfg.folder or "Mixcoara"),
            qu.cloud_vault_id(cfg.url, cfg.username, cfg.folder),
            getattr(app, "cloud_verified_password", None),
        ))
    if getattr(app, "local_session_id", "") and getattr(app, "local_path", ""):
        try:
            targets.append((
                "Bóveda local: " + str(app.local_path),
                qu.local_vault_id(app.local_path),
                getattr(app, "local_verified_password", None),
            ))
        except Exception:  # noqa: BLE001
            pass
    if not targets:
        ctk.CTkLabel(inner, text="Abre una bóveda para configurar su desbloqueo rápido.",
                     text_color=theme.on_surface, font=font_body(13), anchor="w").pack(fill="x")
        return

    for title, vid, verified_master in targets:
        _render_target(inner, app, title, vid, refresh, verified_master=verified_master)


def _render_target(
    inner,
    app,
    title: str,
    vid: str,
    refresh: Callable[[], None],
    verified_master: Optional[str] = None,
) -> None:
    theme = app.theme
    method = qu.method_for(vid)
    names = {qu.METHOD_HELLO: "Windows Hello", qu.METHOD_PIN: "PIN de la app"}
    ctk.CTkLabel(inner, text=title, text_color=theme.on_surface, font=font_body(13, bold=True),
                 anchor="w", wraplength=640, justify="left").pack(fill="x", pady=(6, 2))
    ctk.CTkLabel(inner, text="Activado: " + names[method] if method else "Desactivado",
                 text_color=theme.on_surface_variant, font=font_small(12), anchor="w").pack(fill="x")
    row = ctk.CTkFrame(inner, fg_color="transparent")
    row.pack(fill="x", pady=(6, 8))

    def _refresh() -> None:
        refresh()

    def _enable(kind: str) -> None:
        def _with_master(master: str) -> None:
            if kind == qu.METHOD_HELLO:
                app.set_status("Esperando Windows Hello…")

                def _worker() -> None:
                    err = ""
                    try:
                        qu.enable_hello(vid, master)
                    except qu.win_hello.HelloCancelled:
                        err = "Activación cancelada."
                    except Exception as exc:  # noqa: BLE001
                        err = str(exc) or "No se pudo activar Windows Hello."

                    def _ui() -> None:
                        app.set_status("")
                        _after(err)

                    app.run_on_ui(_ui)

                threading.Thread(target=_worker, daemon=True).start()
            else:
                def _with_pin(pin: str) -> None:
                    try:
                        app_pin.validate_pin(pin)
                    except app_pin.PinError as exc:
                        MessageModal(app, theme, "PIN no válido", str(exc), is_error=True)
                        return
                    app.set_status("Protegiendo con el PIN…")

                    def _worker() -> None:
                        err = ""
                        try:
                            qu.enable_pin(vid, pin, master)
                        except Exception as exc:  # noqa: BLE001
                            err = str(exc) or "No se pudo activar el PIN."
                        app.run_on_ui(lambda: (app.set_status(""), _after(err)))

                    threading.Thread(target=_worker, daemon=True).start()

                SecretPromptModal(app, "Crear PIN de la app",
                                  "Elige un PIN de 6 a 12 dígitos. Tras 5 fallos se borra y se exige la contraseña maestra.",
                                  "PIN", _with_pin, confirm_label="Repite el PIN")

        def _after(err: str) -> None:
            if err:
                MessageModal(app, theme, "Desbloqueo rápido", err, is_error=True)
            else:
                MessageModal(app, theme, "Desbloqueo rápido", "Desbloqueo rápido activado.")
            _refresh()

        if verified_master:
            _with_master(verified_master)
        else:
            SecretPromptModal(app, "Contraseña maestra",
                              "Escribe la contraseña maestra de esta bóveda para activar el desbloqueo rápido.",
                              "Contraseña maestra", _with_master)

    def _disable() -> None:
        qu.disable(vid)
        _refresh()

    if method:
        make_secondary_button(row, theme, text="Desactivar", height=34, command=_disable).pack(
            side="left", padx=(0, 8))
    else:
        if qu.hello_available():
            make_primary_button(row, theme, text="Activar Windows Hello", height=34,
                                command=lambda: _enable(qu.METHOD_HELLO)).pack(side="left", padx=(0, 8))
        make_secondary_button(row, theme, text="Activar PIN de la app", height=34,
                              command=lambda: _enable(qu.METHOD_PIN)).pack(side="left")
