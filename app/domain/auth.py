"""Dominio de Autenticación (HU-02): schemas del login, regla de bloqueo y validación del token.

RN-03: después de 5 intentos fallidos seguidos la cuenta se bloquea durante 15 minutos.
En el login la contraseña no se valida contra la política RN-02; solo se compara con el hash.

Validación del token en las rutas protegidas:
- Sin token, o con un token mal firmado o vencido: 401.
- Cuenta que ya no está ACTIVE (p. ej. suspendida, HU-07): 403.
- Token emitido antes de la suspensión de la cuenta (HU-07): 401, aunque luego la reactiven.
- Rol que no corresponde a la HU o datos de otra empresa u otro usuario: 403.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator

from app.domain.usuario import Rol, normalizar_correo

MAXIMO_INTENTOS_FALLIDOS = 5
MINUTOS_BLOQUEO = 15

MENSAJE_TOKEN_REQUERIDO = "Debe iniciar sesión para realizar esta acción"
MENSAJE_TOKEN_INVALIDO = "El token no es válido o ya venció. Inicie sesión de nuevo"
MENSAJE_SESION_INVALIDADA = "La sesión ya no es válida porque la cuenta fue suspendida. Inicie sesión de nuevo"
MENSAJE_CUENTA_NO_ACTIVA = "La cuenta está suspendida. Comuníquese con el administrador"


def token_anterior_a(emitido_en: int, invalidadas_en: datetime | None) -> bool:
    """HU-07: el token se emitió antes de que se invalidaran las sesiones de la cuenta.

    El JWT guarda la emisión en segundos enteros: un token del mismo segundo de la suspensión
    también se rechaza.
    """
    return invalidadas_en is not None and emitido_en <= int(invalidadas_en.timestamp())


class LoginRequest(BaseModel):
    correo: str
    contrasena: str

    model_config = ConfigDict(
        json_schema_extra={"example": {"correo": "laura.gomez@gmail.com", "contrasena": "Clave2026"}}
    )

    @field_validator("correo")
    @classmethod
    def validar_correo(cls, valor: str) -> str:
        return normalizar_correo(valor)

    @field_validator("contrasena")
    @classmethod
    def validar_contrasena(cls, valor: str) -> str:
        if not valor:
            raise ValueError("El campo contrasena es obligatorio")
        return valor


class LoginResponse(BaseModel):
    usuario_id: int
    nombre: str
    rol: Rol
    token: str
    expira_en: int
