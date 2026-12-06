import pytest

from app.core.security import verify_password
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthServiceError, registrar_usuario


def datos_registro(**cambios):
    datos = {
        "nombre": "Usuario de Prueba",
        "tipo_documento": "CC",
        "numero_documento": "123456789",
        "correo": "registro@example.com",
        "telefono": "3001234567",
        "password": "ClaveSegura123",
        "acepta_terminos": True,
    }
    datos.update(cambios)
    return RegisterRequest(**datos)


def test_register_success(db, security_parameters):
    usuario = registrar_usuario(db, datos_registro())
    assert usuario.id is not None
    assert usuario.correo == "registro@example.com"


def test_register_normalizes_email(db, security_parameters):
    usuario = registrar_usuario(
        db, datos_registro(correo="PRUEBA@EXAMPLE.COM")
    )
    assert usuario.correo == "prueba@example.com"


def test_register_normalizes_document(db, security_parameters):
    usuario = registrar_usuario(
        db, datos_registro(numero_documento="abc123")
    )
    assert usuario.numero_documento == "ABC123"


def test_register_assigns_passenger_role(db, security_parameters):
    usuario = registrar_usuario(db, datos_registro())
    assert usuario.rol == "pasajero"


def test_register_assigns_pending_verification_status(db, security_parameters):
    usuario = registrar_usuario(db, datos_registro())
    assert usuario.estado == "pendiente_verificacion"


def test_register_hashes_password(db, security_parameters):
    usuario = registrar_usuario(db, datos_registro())
    assert usuario.password_hash != "ClaveSegura123"
    assert verify_password("ClaveSegura123", usuario.password_hash)


def test_register_records_terms_acceptance(db, security_parameters):
    usuario = registrar_usuario(db, datos_registro())
    assert usuario.terminos_aceptados_en is not None


def test_register_rejects_terms_not_accepted(db, security_parameters):
    with pytest.raises(AuthServiceError) as error:
        registrar_usuario(
            db, datos_registro(acepta_terminos=False)
        )
    assert error.value.status_code == 422


def test_register_rejects_short_password(db, security_parameters):
    with pytest.raises(AuthServiceError) as error:
        registrar_usuario(db, datos_registro(password="Ab1"))
    assert error.value.status_code == 422


def test_register_rejects_password_without_uppercase(db, security_parameters):
    with pytest.raises(AuthServiceError) as error:
        registrar_usuario(db, datos_registro(password="clave1234"))
    assert error.value.status_code == 422


def test_register_rejects_password_without_lowercase(db, security_parameters):
    with pytest.raises(AuthServiceError) as error:
        registrar_usuario(db, datos_registro(password="CLAVE1234"))
    assert error.value.status_code == 422


def test_register_rejects_password_without_number(db, security_parameters):
    with pytest.raises(AuthServiceError) as error:
        registrar_usuario(db, datos_registro(password="ClaveSegura"))
    assert error.value.status_code == 422