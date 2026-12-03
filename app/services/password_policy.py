
import re


def validar_password(password: str, longitud_minima: int) -> None:
    """Valida la política de seguridad de una contraseña."""

    if len(password) < longitud_minima:
        raise ValueError(
            f"La contraseña debe tener al menos {longitud_minima} caracteres"
        )

    if not re.search(r"[A-Z]", password):
        raise ValueError("La contraseña debe contener una letra mayúscula")

    if not re.search(r"[a-z]", password):
        raise ValueError("La contraseña debe contener una letra minúscula")

    if not re.search(r"[0-9]", password):
        raise ValueError("La contraseña debe contener un número")

