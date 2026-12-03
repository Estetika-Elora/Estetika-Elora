"""Dependencias de autenticación de las rutas protegidas.

El token no se genera aquí: lo entrega el login (HU-02). Aquí se lee en cada petición desde la
cabecera `Authorization: Bearer <token>` y se valida con AutorizacionService. En Swagger se
carga una sola vez con el botón «Authorize».

- `usuario_actual`: cualquier cuenta activa con un token válido.
- `solo_usuario`, `solo_administrador_empresa`, `solo_administrador_plataforma`: además
  exigen el rol que pide la HU. El rol «administrador_sede» queda fuera de alcance: sus
  funciones las cubre el administrador de empresa.
"""

import os

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.respuestas import RespuestaError, a_http
from app.domain.auth import MENSAJE_CUENTA_NO_ACTIVA, MENSAJE_TOKEN_REQUERIDO
from app.domain.errores import ErrorDominio
from app.domain.usuario import MENSAJE_SIN_PERMISOS, Rol
from app.repository.empresa_repository import empresa_repository
from app.repository.producto_repository import producto_repository
from app.repository.reserva_repository import reserva_repository
from app.repository.sede_repository import sede_repository
from app.repository.servicio_repository import servicio_repository
from app.repository.usuario_repository import usuario_repository
from app.service.autorizacion_service import AutorizacionService

esquema_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="Token JWT",
    description="Token que entrega POST /api/v1/auth/login (HU-02). Se pega sin la palabra Bearer.",
)

autorizacion = AutorizacionService(
    os.getenv("SECRET_KEY", "").strip(),
    usuario_repository,
    empresa_repository,
    sede_repository,
    servicio_repository,
    producto_repository,
    reserva_repository,
)


def _usuario_del_token(credenciales: HTTPAuthorizationCredentials | None, mensaje_suspendida: str) -> dict:
    token = credenciales.credentials if credenciales is not None else None
    try:
        return autorizacion.autenticar(token, mensaje_suspendida)
    except ErrorDominio as error:
        raise a_http(error) from error


def usuario_actual(credenciales: HTTPAuthorizationCredentials | None = Depends(esquema_bearer)) -> dict:
    return _usuario_del_token(credenciales, MENSAJE_CUENTA_NO_ACTIVA)


def con_rol(*roles: Rol, mensaje: str = MENSAJE_SIN_PERMISOS, mensaje_suspendida: str = MENSAJE_CUENTA_NO_ACTIVA):
    def dependencia(credenciales: HTTPAuthorizationCredentials | None = Depends(esquema_bearer)) -> dict:
        usuario = _usuario_del_token(credenciales, mensaje_suspendida)
        try:
            autorizacion.verificar_rol(usuario, roles, mensaje)
        except ErrorDominio as error:
            raise a_http(error) from error
        return usuario

    return dependencia


solo_usuario = con_rol(Rol.USUARIO)
solo_administrador_empresa = con_rol(Rol.ADMINISTRADOR_EMPRESA)
solo_administrador_plataforma = con_rol(Rol.ADMINISTRADOR_PLATAFORMA)


def _ejemplo(descripcion: str, mensaje: str, data: dict) -> dict:
    return {
        "model": RespuestaError,
        "description": descripcion,
        "content": {"application/json": {"example": {"message": mensaje, "data": data, "success": False}}},
    }


ERROR_401 = _ejemplo(
    "Falta el token, está mal firmado, venció o es anterior a la suspensión de la cuenta (HU-07)",
    MENSAJE_TOKEN_REQUERIDO,
    {},
)


def error_403(descripcion: str = "La cuenta está suspendida o su rol no tiene permiso para esta acción",
              mensaje: str = MENSAJE_SIN_PERMISOS, data: dict | None = None) -> dict:
    return _ejemplo(descripcion, mensaje, data or {"usuario_id": 140, "rol": "usuario"})


RESPUESTAS_AUTENTICACION = {401: ERROR_401, 403: error_403()}
RESPUESTAS_EMPRESA_PROPIA = {
    401: ERROR_401,
    403: error_403(
        "La cuenta no es administrador de empresa, está suspendida o los datos son de otra "
        "empresa. Donde aplica RN-07, también si la empresa no está aprobada",
        data={"empresa_id": 19},
    ),
}
